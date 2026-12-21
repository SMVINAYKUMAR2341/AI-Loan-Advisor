"""Check the hash chain of ``docs.audit_events`` and report the first broken link.

Run from backend\\:  python -m app.tools.verify_audit

Reads the events in ``seq`` order, in batches, and recomputes every link and
hash with ``app.core.audit_chain.verify_chain``. Read-only. Exit status: 0 when
the chain is intact, 1 at the first broken link, 2 when the check cannot run.
"""

import asyncio
import re
import sys

from sqlalchemy import select

from app.core.audit_chain import GENESIS_HASH, ChainCheck, verify_chain

BATCH_SIZE = 1000
_URL_CREDENTIALS = re.compile(r"(://[^:/@\s]+:)[^@\s]+@")


async def check_chain(batch_size: int = BATCH_SIZE) -> ChainCheck:
    """Verify the whole chain; ``checked`` counts the events verified before any break."""
    from app import database
    from app import models

    table = models.AuditEvent.__table__
    checked = 0
    prev_hash = GENESIS_HASH
    last_seq = None
    try:
        async with database.engine.connect() as conn:
            while True:
                query = select(table).order_by(table.c.seq).limit(batch_size)
                if last_seq is not None:
                    query = query.where(table.c.seq > last_seq)
                rows = (await conn.execute(query)).mappings().all()
                if not rows:
                    break
                result = verify_chain(rows, prev_hash=prev_hash)
                checked += result.checked
                if not result.ok:
                    return ChainCheck(checked, result.last_seq or last_seq, result.last_hash, result.broken)
                prev_hash, last_seq = result.last_hash, result.last_seq
    finally:
        await database.engine.dispose()
    return ChainCheck(checked, last_seq, prev_hash)


def main() -> int:
    try:
        result = asyncio.run(check_chain())
    except Exception as exc:  # report, never show connection credentials
        message = _URL_CREDENTIALS.sub(r"\1***@", str(exc))
        print(f"Audit chain check could not run: {type(exc).__name__}: {message}")
        return 2

    if result.ok:
        if result.checked == 0:
            print("Audit chain intact: docs.audit_events has no events.")
        else:
            print(
                f"Audit chain intact: {result.checked} events checked through seq {result.last_seq}; "
                f"last hash {result.last_hash}."
            )
        return 0

    broken = result.broken
    print(f"Audit chain BROKEN at seq {broken.seq} (event {broken.event_id}): {broken.reason}.")
    print(f"  expected: {broken.expected}")
    print(f"  stored:   {broken.found}")
    print(f"  The {result.checked} events before it are intact.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
