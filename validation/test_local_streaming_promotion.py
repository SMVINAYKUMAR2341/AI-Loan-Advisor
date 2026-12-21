"""Run explicitly with pytest validation/test_local_streaming_promotion.py."""
import asyncio
import os
from pathlib import Path
import shutil
import socket
import subprocess

import asyncpg
import pytest
from sqlalchemy import exc, text

from test_loan_asyncpg_writer_replica_pool import load


def test_streaming_promotion(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("PG"):
            monkeypatch.delenv(key)
    binary = shutil.which("pg_ctl") or r"C:\Program Files\PostgreSQL\16\bin\pg_ctl.exe"
    if not Path(binary).exists():
        pytest.skip("PostgreSQL binaries required")
    host = "127.0.0.1"
    with socket.socket() as first, socket.socket() as second:
        ports = []
        for sock in (first, second):
            sock.bind((host, 0))
            ports.append(sock.getsockname()[1])
        assert 56674 not in ports
    a, b = ports
    print("Synthetic PostgreSQL ports", a, b)
    primary, standby = tmp_path / "primary", tmp_path / "standby"

    def run(tool, *args):
        subprocess.run([str(Path(binary).parent / tool), *map(str, args)],
                       check=True, timeout=180, stdin=subprocess.DEVNULL)

    def control(node, action, *args):
        run("pg_ctl", "-D", node, "-w", "-t", "40", action, *args)

    def start(node, port):
        control(node, "start", "-l", tmp_path / (node.name + ".log"),
                "-o", f"-h {host} -p {port} -c fsync=off")

    async def exercise():
        url = f"postgresql+asyncpg://drill@/postgres?host={host}:{a}&host={host}:{b}"
        db = load(url, f"postgresql+asyncpg://drill@{host}:{b}/postgres")
        try:
            async with db.engine.begin() as writer:
                assert await writer.scalar(text("select inet_server_port()")) == a
                await writer.execute(text("create table drill(id integer primary key)"))
                await writer.execute(text("insert into drill values (1)"))

            async with db.engine.connect() as writer:
                lsn = await writer.scalar(text("select pg_current_wal_insert_lsn()"))
            async with db.read_engine.connect() as reader:
                async with asyncio.timeout(20):
                    while not await reader.scalar(text(
                        "select pg_last_wal_replay_lsn() >= cast(:lsn as pg_lsn)"
                    ), {"lsn": lsn}):
                        await asyncio.sleep(.1)
                assert await reader.scalar(text("select inet_server_port()")) == b
                assert await reader.scalar(text("select id from drill")) == 1
                with pytest.raises(exc.DBAPIError) as error:
                    await reader.execute(text("insert into drill values (2)"))
                assert error.value.orig.sqlstate == "25006"
            await asyncio.to_thread(control, primary, "stop", "-m", "fast")
            await asyncio.to_thread(control, standby, "promote")
            async with db.engine.begin() as writer:
                assert await writer.scalar(text("select inet_server_port()")) == b
                await writer.execute(text("insert into drill values (2)"))
            async with db.engine.connect() as writer:
                assert await writer.scalar(text("select array_agg(id order by id) from drill")) == [1, 2]
            with pytest.raises(asyncpg.TargetServerAttributeNotMatched):
                async with db.read_engine.connect():
                    pytest.fail("Promoted server reused as standby")
        finally:
            await db.engine.dispose()
            await db.read_engine.dispose()

    try:
        run("initdb", "--no-sync", "-D", primary, "-U", "drill", "-A", "trust", "--no-locale", "-E", "UTF8")
        start(primary, a)
        run("pg_basebackup", "--no-sync", "-D", standby, "-h", host, "-p", a, "-U", "drill",
            "-R", "-X", "stream", "-c", "fast")
        start(standby, b)
        asyncio.run(exercise())
    finally:
        for node in (standby, primary):
            if (node / "postmaster.pid").exists():
                control(node, "stop", "-m", "fast")
            if node.exists():
                shutil.rmtree(node)
