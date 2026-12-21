"""Render supported combinations and check security-sensitive invariants."""

import subprocess
import unittest

import yaml


def render(*settings):
    args = ["helm", "template", "lab", "charts/uplink"]
    for setting in settings:
        args.extend(["--set", setting])
    return subprocess.run(args, capture_output=True, text=True)


class Chart(unittest.TestCase):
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
            "backup.enabled=true,storage.backups.volumeName=unused",
            "backup.enabled=true,backup.claim=uplink-data",
            "tls.enabled=true,auth.secureCookie=false",
            "auth.mode=none",
            "auth.mode=jwt",
            "replicas.transfer=0",
            "maxConnections=-1",
            "replicas.typo=3",
            "oci.enabled=maybe",
        ]:
            with self.subTest(bad=bad):
                self.assertNotEqual(render(bad).returncode, 0)


if __name__ == "__main__":
    unittest.main()
