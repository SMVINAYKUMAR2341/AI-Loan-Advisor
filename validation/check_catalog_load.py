"""Small local catalog concurrency probe against the disposable QA database."""
import asyncio
import math
import time

import httpx

from app import database
from app.main import app


async def run():
    url = database.engine.url
    assert url.host == "127.0.0.1" and url.username == "qa" and url.port == 56674
    assert database.read_engine is database.engine
    timings = []
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
        async def worker():
            for _ in range(25):
                start = time.perf_counter()
                response = await client.get("/catalog")
                response.raise_for_status()
                assert isinstance(response.json(), list)
                timings.append(1000 * (time.perf_counter() - start))

        await asyncio.gather(*(client.get("/catalog") for _ in range(8)))
        start = time.perf_counter()
        await asyncio.gather(*(worker() for _ in range(8)))
        elapsed = time.perf_counter() - start
        timings.sort()
        print(f"{len(timings)} responses, {len(timings)/elapsed:.1f} req/s",
              *(f"p{p}={timings[math.ceil(len(timings)*p/100)-1]:.1f}ms" for p in (50,95,99)))
    await database.engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
