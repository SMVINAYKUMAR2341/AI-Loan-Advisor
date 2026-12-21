import asyncio
from app.services.mail_queue import main

if __name__ == "__main__":
    asyncio.run(main())
