"""Run python validation/test_financial_shard_reconcile.py from the repository root."""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from uuid import uuid4

CLI = Path(__file__).resolve().parents[1] / "database/scripts/reconcile_financial_events.py"


class Reconciliation(unittest.TestCase):
    def test_snapshots(self):
        with tempfile.TemporaryDirectory() as folder:
            header = "event_id,transfer_id,shard_id,peer_shard,side,amount_minor,currency\n"
            transfer, event = uuid4(), uuid4()
            debit = f"{event},{transfer},east,west,debit,9007199254740993,INR\n"
            credit = f"{uuid4()},{transfer},west,east,credit,9007199254740993,INR\n"

            def run(rows, code):
                for name, data in [("east", debit), ("west", rows), ("north", "")]:
                    Path(folder, name).write_text(header + data, encoding="ascii")
                result = subprocess.run([sys.executable, CLI, "east=east", "west=west", "north=north"],
                                        cwd=folder, capture_output=True, text=True)
                self.assertEqual(result.returncode, code, result.stderr + result.stdout)
                return json.loads(result.stderr if code == 2 else result.stdout)

            self.assertEqual(run(credit, 0)["events"], 2)
            self.assertEqual(run("", 1)["issues"][str(transfer)], ["missing_credit"])
            duplicate = run(credit * 2, 1)
            self.assertTrue(duplicate["duplicate_event_ids"])
            self.assertEqual(duplicate["issues"][str(transfer)], ["duplicate_credit"])
            bad = credit.replace("east", "north").replace("93,INR", "92,USD")
            self.assertEqual(run(bad, 1)["issues"][str(transfer)],
                             ["shard_mismatch", "amount_mismatch", "currency_mismatch"])
            self.assertIn("error", run(credit.replace("93,", "93.0,"), 2))


if __name__ == "__main__":
    unittest.main()
