"""Render supported combinations and check security-sensitive invariants."""

import subprocess
import unittest

import yaml


def render(*settings, version=None):
    args = ["helm", "template", "lab", "charts/uplink"]
    if version:
        args.extend(["--kube-version", version])
    for setting in settings:
        args.extend(["--set", setting])
    return subprocess.run(args, check=False, capture_output=True, text=True)


class Chart(unittest.TestCase):
    def test_local_session_routing(self):
        settings = ["preferSameNode=true", "transferNodeSelector.pool=workers"]
        self.assertNotEqual(render(*settings, version="1.33").returncode, 0)
        self.assertNotIn("trafficDistribution:", render().stdout)
        result = render(*settings, version="1.35")
        self.assertEqual(result.returncode, 0, result.stderr)
        services = set()
        for doc in yaml.safe_load_all(result.stdout):
            name = doc["metadata"]["name"]
            if doc["kind"] == "Service":
                services.add(name)
                self.assertEqual(doc["spec"]["trafficDistribution"], "PreferSameNode")
            if doc["kind"] == "Deployment":
                spec = doc["spec"]["template"]["spec"]
                if name == "lab-worker":
                    self.assertNotIn("nodeSelector", spec)
                    continue
                self.assertEqual(spec["nodeSelector"], {"pool": "workers"})
                (spread,) = spec["topologySpreadConstraints"]
                self.assertEqual(spread["labelSelector"]["matchLabels"]["app"], name)
        self.assertEqual(services, {"lab-api", "lab-web", "lab-transfer"})
        session = result.stdout.split("location = /session {")[1].split("}")[0]
        for rule in (
            "proxy_next_upstream off",
            "proxy_connect_timeout 2s",
            "proxy_read_timeout 15s",
            "limit_req_status 429",
        ):
            self.assertIn(rule, session)

    def test_oidc_deployment(self):
        args = [
            "auth.oidcIssuer=https://id.example/tenant",
            "auth.consoleOrigin=https://repo.example",
        ]
        for setting in (
            "auth.mode=jwt",
            "auth.secureCookie=false",
            "auth.consoleOrigin=http://repo.example",
            "auth.consoleOrigin=https://repo.example/path",
        ):
            self.assertNotEqual(render(*args, setting).returncode, 0)
        self.assertNotEqual(render(args[0]).returncode, 0)
        self.assertNotIn("UPLINK_OIDC_ISSUER", render().stdout)
        result = render(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.count("name: UPLINK_OIDC_ISSUER"), 2)
        self.assertEqual(result.stdout.count("name: UPLINK_OIDC_ORIGIN"), 2)

    def test_transfer_placement(self):
        result = render("transferNodeSelector.transfer=enabled")
        self.assertEqual(result.returncode, 0, result.stderr)
        for doc in yaml.safe_load_all(result.stdout):
            if doc["kind"] == "Deployment":
                spec = doc["spec"]["template"]["spec"]
                expected = (
                    {"transfer": "enabled"}
                    if spec["containers"][0]["name"] == "transfer"
                    else None
                )
                self.assertEqual(spec.get("nodeSelector"), expected)

    def test_gateway_readiness(self):
        result = render("tls.enabled=true")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("auth_request /_transfer_ready;", result.stdout)
        for role in ("transfer", "api"):
            self.assertIn(f"https://lab-{role}:8080/ready;", result.stdout)

    def test_split_workers(self):
        for backup in (True, False):
            result = render(
                "workerMode=split",
                "backup.enabled=" + str(backup).lower(),
                "replicationSecret=peer-key",
                "registryCredentialSecret=registry-key",
                "collectBlobs=true",
                "tls.enabled=true",
                "auth.mode=jwt,auth.issuer=https://example.org,auth.audience=lab",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            roles = set()
            for doc in yaml.safe_load_all(result.stdout):
                if doc["kind"] != "Deployment":
                    continue
                deploy = doc["spec"]
                pod = deploy["template"]["spec"]
                container = pod["containers"][0]
                role = container["name"]
                if role in ("api", "web", "transfer"):
                    continue
                roles.add(role)
                self.assertEqual(deploy["replicas"], 1)
                self.assertEqual(deploy["strategy"]["type"], "Recreate")
                env = {e["name"]: e for e in container["env"]}
                self.assertEqual(env["UPLINK_ROLE"]["value"], role)
                self.assertEqual("UPLINK_REPLICATION_KEY" in env, role == "replication")
                self.assertEqual("UPLINK_COLLECT" in env, role == "maintenance")
                self.assertFalse(
                    {
                        "UPLINK_PASSWORD",
                        "UPLINK_TOKEN",
                        "UPLINK_REGISTRY_KEY",
                        "UPLINK_PUBLIC_KEY",
                    }
                    & env.keys()
                )
                mounts = {m["name"]: m for m in container["volumeMounts"]}
                self.assertEqual("backup-key" in mounts, role == "backup")
                self.assertEqual("backups" in mounts, role == "backup")
                self.assertEqual("mirror" in mounts, role != "maintenance")
                self.assertEqual(mounts["data"]["readOnly"], role == "backup")
                if role == "replication":
                    tls = next(
                        v["secret"] for v in pod["volumes"] if v["name"] == "tls"
                    )
                    self.assertEqual(
                        tls["items"], [{"key": "ca.crt", "path": "ca.crt"}]
                    )
                else:
                    self.assertNotIn("tls", mounts)
                if role == "backup":
                    self.assertTrue(mounts["mirror"]["readOnly"])
            self.assertEqual(
                roles,
                {"replication", "maintenance"} | ({"backup"} if backup else set()),
            )

    def test_backup_claim(self):
        for mode in ("existing", "dynamic", "pinned"):
            flags = ["backup.enabled=true", "backup.claim=archive"]
            if mode != "existing":
                flags.append("storage.backups.create=true")
                flags.append("storage.backups.size=76Gi")
                flags.append(
                    "storage.backups.volumeName=recovery"
                    if mode == "pinned"
                    else "storage.backups.className=encrypted"
                )
            result = render(*flags)
            self.assertEqual(result.returncode, 0, result.stderr)
            objects = list(yaml.safe_load_all(result.stdout))
            claims = [o for o in objects if o["kind"] == "PersistentVolumeClaim"]
            self.assertEqual(len(claims), 0 if mode == "existing" else 1)
            if claims:
                claim = claims[0]
                self.assertEqual(claim["metadata"]["name"], "archive")
                spec = claim["spec"]
                self.assertEqual(spec["resources"]["requests"]["storage"], "76Gi")
                self.assertEqual(
                    spec["storageClassName"], "" if mode == "pinned" else "encrypted"
                )
                self.assertEqual(
                    spec.get("volumeName"), "recovery" if mode == "pinned" else None
                )
            owners = []
            for obj in objects:
                if obj["kind"] == "Deployment":
                    for vol in obj["spec"]["template"]["spec"].get("volumes", []):
                        if (
                            vol.get("persistentVolumeClaim", {}).get("claimName")
                            == "archive"
                        ):
                            owners.append(obj["metadata"]["name"])
            self.assertEqual(owners, ["lab-worker"])

    def test_modes(self):
        for jwt in (False, True):
            for registry in (False, True):
                with self.subTest(jwt=jwt, registry=registry):
                    flags = ["replicas.transfer=5"]
                    if jwt:
                        flags.extend(
                            [
                                "auth.mode=jwt",
                                "auth.issuer=https://issuer.example",
                                "auth.audience=app",
                            ]
                        )
                    if registry:
                        flags.append("oci.enabled=true")
                        flags.append("registryCredentialSecret=test-key")
                    result = render(*flags)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    objects = list(yaml.safe_load_all(result.stdout))
                    deploy = {
                        d["metadata"]["name"]: d["spec"]
                        for d in objects
                        if d["kind"] == "Deployment"
                    }
                    self.assertEqual(
                        set(deploy),
                        {"lab-api", "lab-transfer", "lab-web", "lab-worker"},
                    )
                    self.assertEqual(deploy["lab-transfer"]["replicas"], 5)
                    self.assertEqual(
                        deploy["lab-worker"]["strategy"]["type"], "Recreate"
                    )
                    services = [d for d in objects if d["kind"] == "Service"]
                    self.assertEqual(len(services), 3)
                    for svc in services:
                        self.assertEqual(
                            svc["spec"]["selector"],
                            deploy[svc["metadata"]["name"]]["selector"]["matchLabels"],
                        )
                    for name, d in deploy.items():
                        pod = d["template"]["spec"]
                        self.assertFalse(pod["automountServiceAccountToken"])
                        self.assertTrue(pod["securityContext"]["runAsNonRoot"])
                        self.assertEqual(
                            pod["securityContext"]["seccompProfile"]["type"],
                            "RuntimeDefault",
                        )
                        for container in pod["containers"]:
                            sc = container["securityContext"]
                            self.assertFalse(sc["allowPrivilegeEscalation"])
                            self.assertIn("ALL", sc["capabilities"]["drop"])
                        c = pod["containers"][0]
                        env = {e["name"] for e in c.get("env", [])}
                        self.assertEqual(
                            "UPLINK_REGISTRY_KEY" in env,
                            registry and name in ("lab-api", "lab-transfer"),
                        )
                        mounts = {m["name"]: m for m in c.get("volumeMounts", [])}
                        self.assertEqual(
                            "UPLINK_PASSWORD" in env,
                            not jwt and name in ("lab-api", "lab-transfer"),
                        )
                        self.assertEqual(
                            "issuer" in mounts,
                            jwt and name in ("lab-api", "lab-transfer"),
                        )
                        if name == "lab-worker":
                            self.assertTrue(mounts["data"]["readOnly"])
                        if name == "lab-api":
                            self.assertNotIn("data", mounts)
                        if name == "lab-web":
                            self.assertEqual(len(pod["containers"]), 1 + int(registry))
                            self.assertIn(
                                "checksum/gateway",
                                d["template"]["metadata"]["annotations"],
                            )
                    self.assertEqual(
                        "auth_request /_uplink_registry" in result.stdout, registry
                    )

    def test_online_backup_storage_and_tls(self):
        result = render(
            "tls.enabled=true",
            "backup.enabled=true",
            "oci.enabled=true",
            "storage.data.create=true",
            "storage.data.className=shared",
            "storage.backups.create=true",
            "blobs.provider=azure",
            "blobs.container=objects",
            "blobs.endpoint=https://storage.example.org",
            "blobs.credentialsSecret=credentials",
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        all_docs = list(yaml.safe_load_all(result.stdout))
        claims = {
            o["metadata"]["name"]: o
            for o in all_docs
            if o["kind"] == "PersistentVolumeClaim"
        }
        self.assertEqual(set(claims), {"uplink-data", "uplink-backups"})
        self.assertEqual(claims["uplink-data"]["spec"]["storageClassName"], "shared")
        for d in all_docs:
            if d["kind"] != "Deployment":
                continue
            pod = d["spec"]["template"]["spec"]
            container = pod["containers"][0]
            mounts = {m["name"] for m in container.get("volumeMounts", [])}
            self.assertEqual("backup-key" in mounts, container["name"] == "worker")
            self.assertEqual(
                "UPLINK_CONTAINER" in {x["name"] for x in container.get("env", [])},
                container["name"] in ("worker", "transfer"),
            )
            if "readinessProbe" in container:
                self.assertEqual(
                    container["readinessProbe"]["httpGet"]["scheme"], "HTTPS"
                )
        self.assertIn("proxy_ssl_verify on", result.stdout)
        self.assertNotEqual(render("blobs.provider=s3").returncode, 0)

    def test_invalid_values(self):
        for bad in [
            "storageClaim=uplink-mirror",
            "workerMode=sidecar",
            "backup.enabled=true,storage.backups.volumeName=unused",
            "backup.enabled=true,backup.claim=uplink-data",
            "tls.enabled=true,auth.secureCookie=false",
            "auth.mode=none",
            "auth.mode=jwt",
            "replicas.transfer=0",
            "maxConnections=-1",
            "databaseConnections=3",
            "replicas.typo=3",
            "oci.enabled=maybe",
        ]:
            with self.subTest(bad=bad):
                self.assertNotEqual(render(bad).returncode, 0)


if __name__ == "__main__":
    unittest.main()
