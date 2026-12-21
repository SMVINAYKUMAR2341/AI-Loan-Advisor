import asyncio
import sys
import os

# Use the same module names as the API, including when invoked with python -m.
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from database import engine
from app.core.schema_patches import initialize_database_schema

async def create_tables():
    print(f"Connecting to database...")
    print("Creating all tables...")
    try:
        async with engine.begin() as conn:
            await initialize_database_schema(conn)
    finally:
        await engine.dispose()
    print("Done!")

if __name__ == "__main__":
    asyncio.run(create_tables())
