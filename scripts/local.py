"""Initialize a local Compose project. Never rotate an existing database's credentials."""
import base64
import os
from pathlib import Path
import secrets
import subprocess
import sys

root = Path(__file__).resolve().parents[1]
env = root / ".env"
if not env.exists():
    with os.fdopen(os.open(env, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w") as f:
        print("POSTGRES_PASSWORD=" + secrets.token_hex(24), file=f)
        print("JWT_SECRET_KEY=" + secrets.token_urlsafe(48), file=f)
        print("FIELD_ENCRYPTION_KEYS=" + base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(), file=f)
        print(f"DEFAULT_ADMIN_PIN={secrets.randbelow(1000000):06d}", file=f)
        print("DEFAULT_ADMIN_ID=LOCAL01", file=f)
        print("DEFAULT_ADMIN_EMAIL=admin@example.invalid", file=f)
        print("DEFAULT_ADMIN_PASSWORD=" + secrets.token_hex(20) + "Az9!", file=f)
    print("Created local .env. Keep it private and retain it for future starts.")
if "--init-only" not in sys.argv:
    subprocess.run(["docker","compose","build","api","customer","admin"],cwd=root,check=True)
    subprocess.run(["docker","compose","up","-d","--no-build","--wait","--wait-timeout","600"],cwd=root,check=True)
