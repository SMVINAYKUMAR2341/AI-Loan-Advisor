"""Offline phase 2/3 deployment contracts. Never invoke Docker or read .env."""
import json
import shutil
import subprocess
import unittest
from pathlib import Path

import yaml
from jsonschema import Draft7Validator

ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "infrastructure/chart"
RELEASE = CHART.parent / "release.example.yaml"


class DeploymentContracts(unittest.TestCase):
    def test_web_upstream_refresh(self):
        startup = (ROOT / "frontend/nginx-start.sh").read_text()
        self.assertIn("server api:8080 resolve;", startup)
        self.assertIn("server api:8080;", startup)
        self.assertIn("include /tmp/loan-api-address.conf;", (ROOT / "frontend/nginx.conf").read_text())
        self.assertIn("frontend/nginx-start.sh", (ROOT / "scripts/package_release.py").read_text())
        self.assertIn("!frontend/nginx-start.sh", (ROOT / "frontend/Dockerfile.dockerignore").read_text())

    def test_worker_values(self):
        validator = Draft7Validator(json.loads((CHART / "values.schema.json").read_text()))
        defaults = yaml.safe_load((CHART / "values.yaml").read_text())
        validator.validate(defaults)
        release = {**defaults, **yaml.safe_load(RELEASE.read_text())}
        validator.validate(release)
        for bad in [{"ocr": -1}, {"pdf": 1.5}, {"prediction": "2"}, {"typo": 1}]:
            workers = {**release["privateWorkers"], **bad}
            self.assertFalse(validator.is_valid(dict(release, privateWorkers=workers)))
        self.assertFalse(validator.is_valid(dict(release, reminderWorkers=-1)))

    def test_compose_and_context(self):
        services = yaml.safe_load((ROOT / "compose.yaml").read_text())["services"]
        self.assertEqual(services["api"]["depends_on"]["migrate"]["condition"],
                         "service_completed_successfully")
        self.assertIn("/readyz", (ROOT / "Dockerfile").read_text())
        rules = (ROOT / ".dockerignore").read_text().splitlines()
        self.assertIn("**/.env*", rules)
        for path in ["backend/scripts/migrate.py", "backend/compute_worker.py",
                     "backend/app/pdf_worker.py", "backend/app/services/reminder_worker.py"]:
            self.assertTrue((ROOT / path).is_file(), path)
        self.assertIn("!backend/scripts/migrate.py", rules)
        for name, port in [("prediction", 8091), ("ocr", 8091), ("pdf-worker", 8092)]:
            service = services[name]
            self.assertNotIn("ports", service)
            self.assertIn(str(port), service["command"])
            self.assertIn(f":{port}/health", service["healthcheck"]["test"][-1])
            if name != "pdf-worker":
                self.assertEqual(service["environment"]["COMPUTE_ROLE"], name)

    @unittest.skipUnless(shutil.which("helm"), "Helm unavailable")
    def test_worker_routing(self):
        args = [str(CHART), "-f", str(RELEASE)]
        subprocess.run(["helm", "lint", *args], check=True)
        for count in (0, 1):
            flags = [f"privateWorkers.{role}={count}" for role in ("prediction", "ocr", "pdf")]
            output = subprocess.check_output(["helm", "template", "loan", *args,
                                              "--set", ",".join(flags)], text=True)
            docs = {(d["kind"], d["metadata"]["name"]): d for d in yaml.safe_load_all(output) if d}
            api = docs["Deployment", "api"]["spec"]["template"]["spec"]["containers"][0]
            env = {v["name"]: v.get("value") for v in api["env"]}
            for role in ("prediction", "ocr", "pdf"):
                key = "PDF_WORKER_URL" if role == "pdf" else role.upper() + "_SERVICE_URL"
                name = "loan-" + role
                if count:
                    service = docs["Service", name]["spec"]
                    self.assertEqual(service["type"], "ClusterIP")
                    self.assertEqual(env[key], f"http://{name}:{service['ports'][0]['port']}")
                else:
                    self.assertNotIn(key, env)
                    self.assertNotIn(("Service", name), docs)


if __name__ == "__main__":
    unittest.main()
