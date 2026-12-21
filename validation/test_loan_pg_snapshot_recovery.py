"""Run directly with PostgreSQL binaries on PATH. Only synthetic loopback data."""
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import tempfile
import unittest


from unittest.mock import MagicMock, patch
import importlib.util

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "loan_pg_ops.py"
spec = importlib.util.spec_from_file_location("loan_pg_ops", SCRIPT)
ops = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ops)


class LoanPgChecks(unittest.TestCase):
    def test_aggregate_publication(self):
        src, dst = MagicMock(), MagicMock()
        inp = src.cursor.return_value.__enter__.return_value
        out = dst.cursor.return_value.__enter__.return_value
        inp.fetchone.return_value = ("source",)
        out.fetchone.return_value = ("reports", True)
        inp.fetchall.return_value = [("2025-01-01", "SUBMITTED", 2, 1, 42, "2025-02-01")]
        with patch.object(ops, "connect", side_effect=[src, dst]):
            ops.refresh("reader", "writer")
        src.set_session.assert_called_once_with(readonly=True)
        self.assertIn("GROUP BY", inp.execute.call_args.args[0])
        self.assertEqual(out.executemany.call_args.args[1], inp.fetchall.return_value)
        dst.__exit__.assert_called_once_with(None, None, None)

    def test_integrity_and_failed_restore_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "copy"
            def fake_dump(service, command, *args):
                if command == "pg_dump":
                    Path(args[-1]).write_bytes(b"fixture")
            with patch.object(ops, "run", side_effect=fake_dump):
                ops.backup("source", folder)
            with patch.object(ops, "connect") as connect, patch.object(
                    ops, "run", side_effect=RuntimeError("restore failed")):
                with self.assertRaisesRegex(RuntimeError, "restore failed"):
                    ops.verify("sandbox", folder)
                cursor = connect.return_value.cursor.return_value.__enter__.return_value
                self.assertIn("DROP DATABASE", str(cursor.execute.call_args))
                (folder / "database.dump").write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "checksum"):
                    ops.verify("sandbox", folder)
                connect.assert_called_once_with("sandbox")


@unittest.skipUnless(__name__ == "__main__", "Run directly for isolated PostgreSQL drill")
class LoanPgDrill(unittest.TestCase):
    def test_snapshot_and_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}
            password = secrets.token_hex(24)
            (root / "pw").write_text(password + "\n")
            with socket.socket() as sock:
                for _ in range(32):
                    try:
                        sock.bind(("127.0.0.1", 40000 + secrets.randbelow(9000)))
                        break
                    except OSError:
                        continue
                else:
                    self.fail("No free loopback test port")
                port = sock.getsockname()[1]
            print(f"Disposable PostgreSQL port {port}", flush=True)
            env.update(PGHOST="127.0.0.1", PGPORT=str(port), PGUSER="fixture",
                       PGPASSWORD=password, PGSERVICEFILE=str(root / "services"))
            (root / "services").write_text("".join(
                f"[{db}]\ndbname={db}\n" for db in ("postgres", "reports")))
            script = SCRIPT

            def run(*args, fail=False):
                # A Windows server can inherit pg_ctl pipes and prevent EOF.
                with tempfile.TemporaryFile(dir=root) as log:
                    result = subprocess.run(
                        args, env=env, cwd=root, stdin=subprocess.DEVNULL,
                        stdout=log, stderr=subprocess.STDOUT,
                        timeout=120 if args[0] == "initdb" else 90)
                    log.seek(0)
                    output = log.read().decode(errors="replace").strip()
                self.assertEqual(result.returncode == 0, not fail, output)
                return output

            def query(db, statement):
                return run("psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-d", db, "-c", statement)

            run("initdb", "-D", "cluster", "-U", "fixture", "-A", "scram-sha-256",
                "--no-sync", "--pwfile=pw", "--locale=C", "-E", "UTF8")
            ctl = ("pg_ctl", "-D", "cluster", "-w")
            run(*ctl, "-l", "server.log", "-o", f"-F -h 127.0.0.1 -p {port}", "start")

            try:
                query("postgres", "CREATE DATABASE reports")
                query("postgres", """CREATE TABLE loan_applications
                      (created_at timestamptz, lifecycle_status text, loan_amount float8);
                      INSERT INTO loan_applications VALUES
                      ('2025-02-02 01:00+05','SUBMITTED',42.5),
                      ('2025-02-01 20:00Z','SUBMITTED',NULL)""")
                cmd = (sys.executable, script)
                run(*cmd, "refresh", "postgres", "postgres", fail=True)
                refresh = (*cmd, "refresh", "postgres", "reports")
                run(*refresh)
                run(*refresh)
                report = "SELECT application_day,applications,priced_applications,requested_amount FROM reporting.daily_applications"
                self.assertEqual(query("reports", report), "2025-02-01|2|1|42.5")
                run(*cmd, "backup", "postgres", "snapshot")
                run(*cmd, "backup", "postgres", "snapshot", fail=True)
                query("postgres", "INSERT INTO loan_applications DEFAULT VALUES")
                run(*refresh, fail=True)
                self.assertEqual(query("reports", report), "2025-02-01|2|1|42.5")
                query("postgres", "DELETE FROM loan_applications")
                run(*refresh)
                self.assertEqual(query("reports", report), "")
                verify = (*cmd, "verify", "postgres", "snapshot")
                self.assertIn("2 applications", run(*verify))
                self.assertEqual(query("postgres", "SELECT count(*) FROM loan_applications"), "0")
                (root / "snapshot/database.dump").write_bytes(b"broken")
                run(*verify, fail=True)
                run(*cmd, "backup", "reports", "wrong")
                run(*cmd, "verify", "postgres", "wrong", fail=True)
                self.assertEqual(query("postgres", "SELECT count(*) FROM pg_database WHERE datname LIKE 'dr_check_%'"), "0")
            finally:
                run(*ctl, "stop")
if __name__ == '__main__':
    unittest.main()

