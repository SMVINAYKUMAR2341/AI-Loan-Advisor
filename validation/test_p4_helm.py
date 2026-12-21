"""Offline Helm checks. Requires Helm 3 and PyYAML."""
import os
from pathlib import Path
import shutil
import subprocess
import unittest

import yaml


INFRA = Path(__file__).resolve().parents[1] / "infrastructure"
HELM = shutil.which("helm") or str(Path(os.getenv("TEMP", ".")) / "loan-deploy-tools/helm.exe")
ROLES = ("prediction", "ocr", "pdf")


def helm(*args, invalid=False):
    result = subprocess.run(
        [HELM, *args, str(INFRA / "chart"), "-f", str(INFRA / "release.example.yaml")],
        capture_output=True, text=True,
    )
    if bool(result.returncode) != invalid:
        raise AssertionError(result.stderr or "Unexpected Helm result")
    return result.stdout


def render(*args):
    docs = yaml.safe_load_all(helm("template", "loan", *args))
    return {(d["kind"], d["metadata"]["name"]): d["spec"] for d in docs if d}


class WorkerChart(unittest.TestCase):
    def test_fixed_and_disabled(self):
        docs = render()
        for role in ROLES:
            self.assertNotIn(("Service", "loan-" + role), docs)
        docs = render("--set", "privateWorkers.pdf=1,privateWorkers.ocr=2,privateWorkerMax.ocr=2")
        for role, count in [("pdf", 1), ("ocr", 2)]:
            name = "loan-" + role
            self.assertEqual(docs["Deployment", name]["replicas"], count)
            self.assertNotIn(("HorizontalPodAutoscaler", name), docs)
        self.assertEqual(docs["PodDisruptionBudget", "loan-pdf"]["minAvailable"], 1)

    def test_provider_examples(self):
        # Representative local render targets. Managed cluster versions can vary.
        for provider, version, registry in [
            ("aws", "1.35.0", "123456789012.dkr.ecr.us-east-1.amazonaws.com"),
            ("azure", "1.34.0", "example.azurecr.io"),
            ("gcp", "1.33.0", "us-central1-docker.pkg.dev/example/images"),
        ]:
            with self.subTest(provider=provider):
                settings = ["secretName=runtime-test", "targetCPU=71"]
                settings += [f"images.{app}={registry}/{app}:v1" for app in ("api", "customer", "admin")]
                settings += [f"privateWorkers.{role}=2,privateWorkerMax.{role}={i}"
                             for i, role in enumerate(ROLES, 3)]
                args = ("--kube-version", version, "--set", ",".join(settings))
                helm("lint", "--strict", *args)
                docs = render(*args)
                for maximum, role in enumerate(ROLES, 3):
                    name = "loan-" + role
                    deployment = docs["Deployment", name]
                    self.assertNotIn("replicas", deployment)
                    pod = deployment["template"]["spec"]
                    self.assertEqual(len(pod["topologySpreadConstraints"]), 2)
                    container = pod["containers"][0]
                    self.assertNotIn("envFrom", container)
                    key = "PDF_WORKER_TOKEN" if role == "pdf" else "COMPUTE_SERVICE_TOKEN"
                    self.assertEqual(container["env"][0]["valueFrom"],
                                     {"secretKeyRef": {"name": "runtime-test", "key": key}})
                    port = 8092 if role == "pdf" else 8091
                    self.assertEqual(container["readinessProbe"]["httpGet"], {"path": "/health", "port": port})
                    for probe in ("startupProbe", "livenessProbe"):
                        self.assertEqual(container[probe]["tcpSocket"]["port"], port)
                    self.assertEqual(docs["Service", name]["type"], "ClusterIP")
                    budget = docs["PodDisruptionBudget", name]
                    self.assertEqual(budget["selector"], deployment["selector"])
                    self.assertEqual(budget["maxUnavailable"], 1)
                    hpa = docs["HorizontalPodAutoscaler", name]
                    self.assertEqual(hpa["scaleTargetRef"]["name"], name)
                    self.assertEqual((hpa["minReplicas"], hpa["maxReplicas"]), (2, maximum))
                    self.assertEqual(hpa["metrics"][0]["resource"]["target"]["averageUtilization"], 71)

    def test_invalid_bounds(self):
        for setting in ("pdf=3", "ocr=-1", "unknown=1", "prediction=1,privateWorkers.prediction=2"):
            with self.subTest(setting=setting):
                helm("template", "loan", "--set", "privateWorkerMax." + setting, invalid=True)


if __name__ == "__main__":
    unittest.main()
