"""Independent PostgreSQL reporting and recovery drills. Uses libpq services."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import uuid

import psycopg2
from psycopg2 import sql


def connect(service, **kwargs):
    return psycopg2.connect(service=service, connect_timeout=10, **kwargs)


def refresh(source, target):
    from contextlib import closing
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


def backup(service, folder):
    folder.mkdir(mode=0o700)
    archive = folder / "database.dump"
    run(service, "pg_dump", "-w", "-Fc", "-f", str(archive))
    run(service, "pg_restore", "--list", str(archive))
    (folder / "SHA256").write_text(digest(archive), encoding="ascii")
    print("Backup complete")


def verify(service, folder):
    archive = folder / "database.dump"
    if (folder / "SHA256").read_text(encoding="ascii").strip() != digest(archive):
        raise ValueError("Backup checksum mismatch")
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
