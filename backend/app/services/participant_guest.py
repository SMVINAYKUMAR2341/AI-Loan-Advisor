"""SMS guest credentials live only inside the encrypted case, scoped to a role."""
import hashlib
import hmac
import os
import re
import secrets
import time
from urllib.parse import urlsplit
from uuid import UUID

import httpx
from fastapi import HTTPException
from pydantic import BaseModel, Field

from app.core.settings import get_settings


class Link(BaseModel):
    token: str = Field(max_length=128, repr=False)


class Verification(Link):
    code: str = Field(pattern=r"^[0-9]{6}$", repr=False)


def mobile(value, *, registered=False):
    compact = re.sub(r"[\s()-]", "", value or "")
    number = re.sub(r"^(?:\+?91|0)(?=[0-9]{10}$)", "", compact)
    if not re.fullmatch("[6-9][0-9]{9}", number):
        if registered:
            raise HTTPException(422, "Check the registered account’s mobile number before inviting a participant.")
        raise HTTPException(422, "Enter 10 digits after +91, starting with 6, 7, 8 or 9.")
    return number


async def registered_recipient(db, number, applicant):
    from sqlalchemy import select
    from app.models import User
    number = mobile(number)
    if number == mobile(applicant.mobile_number, registered=True):
        raise HTTPException(422, "You cannot invite yourself.")
    variants = (number, "+91" + number, "91" + number, "0" + number)
    matches = (await db.scalars(select(User.id).where(
        User.mobile_number.in_(variants), User.is_active.is_(True), User.id != applicant.id
    ).limit(2))).all()
    if len(matches) != 1:
        raise HTTPException(400, "Could not identify a single active account. Check the registered number.")
    return matches[0]


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def issue(ident, state, kind, seconds):
    value = f"{ident.hex}.{secrets.token_urlsafe(32)}"
    state[kind] = digest(value)
    state[kind + "_until"] = time.time() + seconds
    return value


def ident(value):
    try:
        return UUID(hex=value.split(".")[0])
    except ValueError:
        raise HTTPException(401, "Invitation unavailable") from None


def lookup(data, value, kind):
    for key, person in data["roles"].items():
        state = person.get("_access", {})
        if (person.get("guest") and state.get(kind + "_until", 0) > time.time()
                and hmac.compare_digest(state.get(kind, ""), digest(value))):
            return key, person, state
    raise HTTPException(401, "Invitation or session unavailable")


def sms_ready():
    try:
        portal = urlsplit(os.getenv("PARTICIPANT_PUBLIC_URL", ""))
        gateway = urlsplit(os.getenv("PARTICIPANT_SMS_URL", ""))
        return bool(portal.scheme == gateway.scheme == "https" and portal.hostname
                    and portal.hostname not in ("localhost", "127.0.0.1", "::1")
                    and portal.path in ("", "/") and not portal.query and not portal.fragment
                    and not portal.username and gateway.hostname and os.getenv("PARTICIPANT_SMS_TOKEN", "").strip())
    except ValueError:
        return False


async def send(number, message):
    url = os.getenv("PARTICIPANT_SMS_URL", "")
    secret = os.getenv("PARTICIPANT_SMS_TOKEN")
    if not url.startswith("https://") or not secret:
        raise HTTPException(503, "SMS invitations are unavailable. Use the account inbox if the participant is registered.")
    try:
        async with httpx.AsyncClient(timeout=8) as client:
            response = await client.post(url, headers={"Authorization": f"Bearer {secret}"},
                                         json={"to": "+91" + number, "message": message})
            response.raise_for_status()
    except (httpx.HTTPError, httpx.InvalidURL):
        raise HTTPException(503, "SMS delivery failed") from None


async def invite(loan, person, number):
    origin = os.getenv("PARTICIPANT_PUBLIC_URL", "").rstrip("/")
    if not sms_ready():
        raise HTTPException(503, "SMS invitations are unavailable. Use the account inbox if the participant is registered.")
    state = person["_access"] = {"phone": number}
    token = issue(loan.id, state, "link", 7 * 86400)
    await send(number, f"Loan participation request. Review privately: {origin}/participant#token={token}")


def otp_digest(state, code):
    return hmac.digest(get_settings().jwt_secret_key.encode(),
                       (state["link"] + code).encode(), "sha256").hex()


async def challenge(state):
    now = time.time()
    recent = [t for t in state.get("sent", []) if now - t < 3600]
    if len(recent) >= 5 or (recent and now - recent[-1] < 60):
        raise HTTPException(429, "Wait before requesting another code")
    code = f"{secrets.randbelow(1000000):06d}"
    await send(state["phone"], f"Loan participation code {code}. Valid for 5 minutes. Do not share.")
    state.update(sent=recent + [now], attempts=5, otp=otp_digest(state, code), until=now + 300)


def verify(state, code):
    if state.get("attempts", 0) <= 0 or state["until"] <= time.time():
        return False
    state["attempts"] -= 1
    if not hmac.compare_digest(state["otp"], otp_digest(state, code)):
        return False
    state["attempts"] = 0
    state.pop("otp")
    return True
