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

    def test_invalid_values(self):
        for bad in [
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
