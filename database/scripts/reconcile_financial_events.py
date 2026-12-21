r"""Compare complete, trusted shard snapshots offline (Python 3.10+).

Export each shard at a coordinated, settled cutoff using psql, e.g.
\copy (SELECT event_id,transfer_id,shard_id,peer_shard,side,amount_minor,currency FROM financial_audit.events) TO 'east.csv' CSV HEADER
python database/scripts/reconcile_financial_events.py east=east.csv west=west.csv

Include every participating shard. One transfer UUID identifies exactly one
debit and one reciprocal credit with distinct event UUIDs. Use a fresh transfer
UUID for a reversal. Amounts are positive integer minor units. JSON exit codes
are 0 balanced, 1 discrepancies, 2 invalid input. Memory scales with event count.
In-flight transfers may appear unmatched. Events missing on both sides and
omitted shards with no surviving references cannot be detected.
"""
import argparse
import csv
import json
import re
import sys
from collections import defaultdict
from uuid import UUID

FIELDS = "event_id transfer_id shard_id peer_shard side amount_minor currency".split()


def reconcile(exports):
    transfers = defaultdict(list)
    seen = set()
    duplicates = set()
    count = 0
    for shard, path in exports.items():
        with open(path, encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            if next(rows, None) != FIELDS:
                raise ValueError(f"{shard}: invalid header")
            for row in rows:
                try:
                    event, transfer, source, peer, side, amount, currency = row
                    event, transfer = str(UUID(event)), str(UUID(transfer))
                    if (source != shard or peer == source or peer not in exports
                            or side not in ("debit", "credit")
                            or not re.fullmatch("[A-Z]{3}", currency)
                            or not re.fullmatch("[1-9][0-9]{0,18}", amount)
                            or int(amount) >= 2**63):
                        raise ValueError
                except ValueError:
                    raise ValueError(f"{shard}: invalid posting at line {rows.line_num}") from None
                if event in seen:
                    duplicates.add(event)
                seen.add(event)
                transfers[transfer].append((side, source, peer, amount, currency))
                count += 1

    issues = {}
    for transfer, postings in transfers.items():
        errors = []
        for side in ("debit", "credit"):
            n = sum(p[0] == side for p in postings)
            if n != 1:
                errors.append(("missing_" if not n else "duplicate_") + side)
        if not errors:
            a, b = postings
            if (a[1], a[2]) != (b[2], b[1]):
                errors.append("shard_mismatch")
            if a[3] != b[3]:
                errors.append("amount_mismatch")
            if a[4] != b[4]:
                errors.append("currency_mismatch")
        if errors:
            issues[transfer] = errors
    return dict(events=count, transfers=len(transfers), issues=issues,
                duplicate_event_ids=sorted(duplicates))


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("exports", nargs="+", metavar="SHARD=CSV")
    args = parser.parse_args()
    exports = {}
    for spec in args.exports:
        shard, _, path = spec.partition("=")
        if not path or not re.fullmatch("[A-Za-z0-9_-]{1,64}", shard) or shard in exports:
            parser.error("expected unique SHARD=CSV arguments")
        exports[shard] = path
    if len(exports) < 2:
        parser.error("provide at least two shards")
    try:
        report = reconcile(exports)
    except (OSError, ValueError, csv.Error) as exc:
        print(json.dumps({"error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return int(bool(report["issues"] or report["duplicate_event_ids"]))


if __name__ == "__main__":
    sys.exit(main())
