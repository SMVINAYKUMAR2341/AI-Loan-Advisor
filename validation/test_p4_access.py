import contextlib
import io
import subprocess
import unittest
from unittest.mock import patch

from scripts import check_cloud_access as cli

IDS = {"aws": "123456789012", "azure": "ABCDEF12-3456-7890-abcd-123456789012", "gcp": "target"}


class AccessTests(unittest.TestCase):
    def setUp(self):
        self.which = self.enterContext(patch.object(cli.shutil, "which", return_value="cli"))
        self.run = self.enterContext(patch.object(cli.subprocess, "run"))

    def invoke(self, cloud, *outputs):
        self.run.side_effect = [
            subprocess.CompletedProcess([], 0, item.encode()) if isinstance(item, str) else item
            for item in outputs
        ]
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()) as err:
            try:
                cli.main([cloud, "--account", IDS[cloud]])
            finally:
                self.assertNotIn("SECRET", out.getvalue() + err.getvalue())

    def test_matching(self):
        for cloud, outputs in [
            ("aws", ["123456789012\r\n"]),
            ("azure", [IDS["azure"].lower()]),
            ("gcp", ["SECRET", "target", "target"]),
        ]:
            self.run.reset_mock()
            self.invoke(cloud, *outputs)
            self.which.assert_any_call(cli.TOOLS[cloud])
            self.assertEqual(self.run.call_count, len(outputs))
            for call in self.run.call_args_list:
                self.assertEqual(call.kwargs["stderr"], subprocess.DEVNULL)
                self.assertEqual(call.kwargs["stdin"], subprocess.DEVNULL)
                self.assertEqual(call.kwargs["timeout"], 30)
                self.assertTrue(call.kwargs["check"])
                self.assertFalse(call.kwargs.get("shell"))
            if cloud == "azure":
                cmd = self.run.call_args.args[0]
                self.assertEqual(cmd[cmd.index("--query") + 1], "subscription")

    def test_missing_cli(self):
        self.which.return_value = None
        for cloud in cli.TOOLS:
            with self.assertRaisesRegex(SystemExit, cli.TOOLS[cloud]):
                self.invoke(cloud)
        self.run.assert_not_called()

    def test_missing_plugin(self):
        for cloud, plugin in [("azure", "kubelogin"), ("gcp", "gke-gcloud-auth-plugin")]:
            self.which.side_effect = lambda name: None if name == plugin else name
            with self.assertRaisesRegex(SystemExit, plugin):
                self.invoke(cloud)
        self.run.assert_not_called()

    def test_resolved_paths(self):
        for path in [r"C:\Cloud SDK\gcloud.cmd", "/opt/cloud sdk/bin/gcloud"]:
            self.which.side_effect = lambda name: path if name == "gcloud" else name
            self.invoke("gcp", "SECRET", "target", "target")
            self.assertEqual(self.run.call_args.args[0], [
                path, "projects", "describe", "target", "--format=value(projectId)", "--quiet"
            ])

    def test_invalid_ids_before_lookup(self):
        for cloud, target in [("aws", "123"), ("azure", "abc"), ("gcp", "target&echo"),
                              ("gcp", "target-"), ("gcp", "--help"), ("aws", "\uff11" * 12)]:
            with self.assertRaises(SystemExit):
                cli.check_access(cloud, target)
        self.which.assert_not_called()
        self.run.assert_not_called()

    def test_fail_closed(self):
        failure = subprocess.CalledProcessError(1, "SECRET", stderr=b"SECRET")
        for cloud, outputs in [
            ("aws", ["other"]), ("azure", ["other"]), ("gcp", ["user", "other"]),
            ("aws", [failure]), ("azure", [failure]), ("gcp", [""]), ("gcp", ["(unset)"]),
            ("gcp", ["a\nb"]), ("gcp", ["user", "target", failure]),
            ("gcp", ["user", "target", "other"]), ("aws", [subprocess.TimeoutExpired("SECRET", 30)]),
            ("azure", [OSError("SECRET")]), ("aws", [""]), ("azure", ["target\nother"]),
            ("aws", [subprocess.CompletedProcess([], 0, b"\xff")]),
        ]:
            with self.subTest(cloud=cloud, count=len(outputs)):
                with self.assertRaises(SystemExit) as caught:
                    self.invoke(cloud, *outputs)
                self.assertNotIn("SECRET", str(caught.exception))

    def test_account_required(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli.main(["aws"])
        self.run.assert_not_called()
