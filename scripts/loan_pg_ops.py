"""Independent PostgreSQL reporting and recovery drills. Uses libpq services."""
import argparse
import hashlib
import json
from contextlib import closing
import os
from pathlib import Path
import subprocess
import uuid

import psycopg2
from psycopg2 import sql


def connect(service, **kwargs):
    return psycopg2.connect(service=service, connect_timeout=10, **kwargs)


def refresh(source, target):
    with closing(connect(source)) as src, closing(connect(target)) as dst:
        src.set_session(readonly=True)
        with dst, dst.cursor() as out, src.cursor() as inp:
            out.execute("SELECT current_database(), pg_try_advisory_xact_lock(814723115)")
            name, acquired = out.fetchone()
            inp.execute("SELECT current_database()")
            if name == inp.fetchone()[0] or not acquired:
                raise RuntimeError("Use distinct database names and one refresh at a time")
            inp.execute("""
                SELECT (created_at AT TIME ZONE 'UTC')::date, lifecycle_status,
                       count(*), count(loan_amount), sum(loan_amount::numeric),
                       statement_timestamp()
                FROM public.loan_applications GROUP BY 1, 2
            """)
            rows = inp.fetchall()
            src.rollback()
            out.execute("""
                CREATE SCHEMA IF NOT EXISTS reporting;
                CREATE TABLE IF NOT EXISTS reporting.daily_applications (
                    application_day date NOT NULL, lifecycle_status text NOT NULL,
                    applications bigint NOT NULL, priced_applications bigint NOT NULL,
                    requested_amount numeric, refreshed_at timestamptz NOT NULL,
                    PRIMARY KEY (application_day, lifecycle_status)
                );
                DELETE FROM reporting.daily_applications
            """)
            out.executemany("""
                INSERT INTO reporting.daily_applications
                (application_day,lifecycle_status,applications,priced_applications,
                 requested_amount,refreshed_at) VALUES (%s,%s,%s,%s,%s,%s)
            """, rows)
    print(f"Published {len(rows)} groups")


def run(service, *args):
    env = dict(os.environ, PGSERVICE=service, PGCONNECT_TIMEOUT="10")
    # Keep the service database independent of the caller's default database.
    env.pop("PGDATABASE", None)
    subprocess.run(args, check=True, env=env, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL if "--list" in args else None)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


FINANCIAL_TABLES = {
    "loan_applications": "id",
    "disbursements": "id",
    "repayments": "id",
    "repayment_receipts": "repayment_id",
    "sandbox_payment_attempts": "id",
    "sandbox_payment_events": "event_id",
    "sandbox_ledger_entries": "event_id",
}


def financial_manifest(db):
    """Stream full rows in stable key order without storing customer data."""
    with db.cursor() as cur:
        cur.execute("SET LOCAL TIME ZONE 'UTC'; SET LOCAL DateStyle = 'ISO, YMD'")
        cur.execute("SET LOCAL extra_float_digits = 3")
    result = {}
    for table, key in FINANCIAL_TABLES.items():
        h = hashlib.sha256()
        count = 0
        with db.cursor(name="financial_rows") as rows:
            rows.execute(sql.SQL(
                'SELECT to_jsonb(t)::text FROM public.{} t ORDER BY {}::text COLLATE "C"'
            ).format(sql.Identifier(table), sql.Identifier(key)))
            for (row,) in rows:
                h.update(row.encode("utf-8") + b"\n")
                count += 1
        result[table] = {"rows": count, "sha256": h.hexdigest()}
    return result


def backup(service, folder):
    folder.mkdir(mode=0o700)
    archive = folder / "database.dump"
    with closing(connect(service)) as db:
        db.set_session(isolation_level="REPEATABLE READ", readonly=True)
        with db.cursor() as cur:
            cur.execute("SELECT pg_export_snapshot()")
            snapshot, = cur.fetchone()
        run(service, "pg_dump", "-w", "-Fc", "--snapshot", snapshot, "-f", str(archive))
        manifest = financial_manifest(db)
    run(service, "pg_restore", "--list", str(archive))
    (folder / "financial.json").write_text(json.dumps(manifest), encoding="ascii")
    (folder / "SHA256").write_text(digest(archive), encoding="ascii")
    print("Backup complete")


def verify(service, folder):
    archive = folder / "database.dump"
    if (folder / "SHA256").read_text(encoding="ascii").strip() != digest(archive):
        raise ValueError("Backup checksum mismatch")
    manifest = folder / "financial.json"
    if not manifest.is_file():
        raise ValueError("Missing financial manifest. A new backup is required for full verification.")
    expected = json.loads(manifest.read_text(encoding="ascii"))
    name = "dr_check_" + uuid.uuid4().hex
    admin = connect(service)
    try:
        admin.autocommit = True
        with admin.cursor() as cur:
            cur.execute(sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)))
            try:
                run(service, "pg_restore", "-w", "--single-transaction", "--no-owner",
                    "--no-privileges", "-d", name, str(archive))
                db = connect(service, dbname=name)
                try:
                    with db.cursor() as check:
                        check.execute("""
                            SELECT count(*), count(lifecycle_status), count(created_at),
                                   sum(loan_amount::numeric) FROM public.loan_applications
                        """)
                        total, statuses, dates, _ = check.fetchone()
                        if total != statuses or total != dates:
                            raise ValueError("Incomplete application metadata")
                        check.execute("""
                            SELECT EXISTS (
                                SELECT FROM public.sandbox_ledger_entries l
                                LEFT JOIN public.sandbox_payment_events e ON e.event_id = l.event_id
                                LEFT JOIN public.sandbox_payment_attempts a ON a.id = l.attempt_id
                                WHERE e.event_id IS NULL OR a.id IS NULL
                                   OR e.attempt_id IS DISTINCT FROM l.attempt_id
                                   OR l.amount_paise IS DISTINCT FROM e.amount_paise
                                   OR l.amount_paise IS DISTINCT FROM a.amount_paise
                                   OR l.amount_paise <= 0 OR l.debit = l.credit
                                   OR e.status NOT IN ('SUCCESS', 'REVERSED')
                            )
                        """)
                        if check.fetchone()[0]:
                            raise ValueError("Inconsistent financial ledger")
                    actual = financial_manifest(db)
                    if actual != expected:
                        raise ValueError("Restored financial data differs from backup snapshot")
                finally:
                    db.close()
            finally:
                cur.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(name)))
    finally:
        admin.close()
    print(f"Restore verified and removed ({total} applications)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for action in (refresh, backup, verify):
        command = commands.add_parser(action.__name__)
        command.add_argument("service")
        command.add_argument("destination" if action is refresh else "folder",
                             type=str if action is refresh else Path)
        command.set_defaults(action=action)
    args = parser.parse_args()
    args.action(args.service, args.destination if args.action is refresh else args.folder)
