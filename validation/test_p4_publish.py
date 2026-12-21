import contextlib
import io
import json
import sys
import yaml
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from scripts import publish_images as cli


class PublishTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name, "values.yaml")

    def invoke(self, cloud, prefix, tag="v1", extra=()):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            cli.main([cloud, "--registry", prefix, "--tag", tag, "--output", str(self.output), *extra])

    @patch.object(cli, "run")
    def test_providers(self, run):
        for cloud, prefix, tool, user in [
            ("aws", "123456789012.dkr.ecr.us-east-1.amazonaws.com/team", "aws", "AWS"),
            ("azure", "loanacr-abc123.azurecr.io/team", "az", "00000000-0000-0000-0000-000000000000"),
            ("gcp", "us-central1-docker.pkg.dev/my-project/loan-advisor", "gcloud", "oauth2accesstoken"),
        ]:
            run.reset_mock()
            self.invoke(cloud, prefix + "/", extra=["--dry-run"])
            run.assert_not_called()
            preview = self.output.read_text()
            run.return_value.stdout = b"fake-token\r\n"
            if cloud == "azure":
                run.return_value.stdout = json.dumps({
                    "loginServer": prefix.split("/")[0], "accessToken": "fake-token"
                }).encode()
            self.invoke(cloud, prefix)
            self.assertEqual(preview, self.output.read_text())
            commands = [call.args[0] for call in run.call_args_list]
            self.assertEqual(len(commands), 8)
            self.assertNotIn("fake-token", str(commands))
            self.assertEqual(commands[3][0], tool)
            if cloud == "aws":
                self.assertEqual(commands[3][1:], ["ecr", "get-login-password", "--region", "us-east-1"])
            elif cloud == "azure":
                self.assertEqual(commands[3][1:6], ["acr", "login", "--name", "loanacr", "--expose-token"])
            else:
                self.assertEqual(commands[3][1:], ["auth", "print-access-token"])
            self.assertEqual(len({c.kwargs["env"]["DOCKER_CONFIG"] for c in run.call_args_list}), 1)
            self.assertEqual(commands[4], ["docker", "login", prefix.split("/")[0],
                                           "--username", user, "--password-stdin"])
            login = run.call_args_list[4].kwargs
            self.assertEqual(login["input"], b"fake-token\n")
            self.assertFalse(Path(login["env"]["DOCKER_CONFIG"]).exists())
            for i, name in enumerate(("api", "customer", "admin")):
                image = f"{prefix}/loan-{name}:v1"
                self.assertIn(f"  {name}: {image}\n", preview)
                self.assertIn(image, commands[i])
                self.assertIn("Dockerfile" if not i else "PORTAL=" + name, commands[i])
                self.assertEqual(commands[5+i], ["docker", "push", image])

    @patch.object(cli, "run")
    def test_invalid_inputs(self, run):
        for prefix, tag in [("loanacr.azurecr.io", "latest"), ("loanacr.azurecr.io", "x"*129),
                            ("loanacr.azurecr.io.evil.com", "v1"), ("loanacr.azurecr.io", "a\nb"),
                            ("loanacr.azurecr.io/../team", "v1"), ("https://loanacr.azurecr.io", "v1")]:
            with self.assertRaises(SystemExit):
                self.invoke("azure", prefix, tag)
        run.assert_not_called()
        self.assertFalse(self.output.exists())

    @patch.object(cli, "run")
    def test_failed_push(self, run):
        self.output.write_text("previous")
        run.side_effect = [None] * 3 + [subprocess.CompletedProcess([], 0, b"fake"), None,
                                        subprocess.CalledProcessError(1, ["docker", "push"])]
        with self.assertRaises(SystemExit):
            self.invoke("aws", "123456789012.dkr.ecr.us-east-1.amazonaws.com")
        self.assertEqual(self.output.read_text(), "previous")
        self.assertEqual(run.call_count, 6)

    @patch.object(cli, "run")
    def test_bad_credentials(self, run):
        for cloud, prefix, response in [
            ("azure", "loanacr.azurecr.io", b'{"loginServer":"other.azurecr.io","accessToken":"fake"}'),
            ("aws", "123456789012.dkr.ecr.us-east-1.amazonaws.com", b""),
            ("gcp", "us-docker.pkg.dev/my-project/repo", b"warning\nfake"),
        ]:
            run.reset_mock()
            run.return_value.stdout = response
            with self.assertRaises(SystemExit):
                self.invoke(cloud, prefix)
            self.assertEqual(run.call_count, 4)
            self.assertFalse(self.output.exists())
            self.assertFalse(Path(run.call_args.kwargs["env"]["DOCKER_CONFIG"]).exists())

    def test_cli_preview(self):
        for cloud, prefix in [
            ("azure", "loanacr.azurecr.io"),
            ("aws", "123456789012.dkr.ecr.eu-west-1.amazonaws.com"),
            ("gcp", "asia-south1-docker.pkg.dev/my-project/loan-advisor"),
        ]:
            tag = "release-" + "a" * 32
            result = subprocess.run(
                [sys.executable, cli.__file__, cloud, "--registry", prefix, "--tag", tag,
                 "--output", str(self.output), "--dry-run"],
                check=True, capture_output=True, text=True,
            )
            self.assertEqual(result.stdout.count("docker push "), 3)
            self.assertEqual(yaml.safe_load(self.output.read_text()), {"images": {
                name: f"{prefix}/loan-{name}:{tag}" for name in ("api", "customer", "admin")
            }})
