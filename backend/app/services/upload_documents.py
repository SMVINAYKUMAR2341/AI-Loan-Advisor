"""Async document I/O. Keep storage exceptions and credentials out of responses."""
import base64
import hashlib
import uuid

from fastapi import HTTPException
from starlette.concurrency import run_in_threadpool

from app.core.crypto import decrypt_text, encrypt_text, open_document, seal_document
from app.utils import storage


async def _io(operation, *args):
    try:
        return await run_in_threadpool(operation, *args)
    except FileNotFoundError:
        raise HTTPException(404, "Document unavailable") from None
    except Exception:
        raise HTTPException(503, "Document storage unavailable") from None


async def store_kyc(user_id, application_id, mime, data):
    ext = {"application/pdf": "pdf", "image/png": "png"}.get(mime, "jpg")
    name = f"{uuid.uuid4().hex}.{ext}"
    key = f"uploads/{user_id}/{application_id}/{name}"
    await _io(storage.save_upload, key, data)
    return name, key


async def read_kyc(key):
    return await _io(storage.read_upload, key)


def _evidence_key(application_id, ident):
    return f"uploads/evidence/{application_id}/{ident}.enc"


async def store_evidence(application_id, ident, raw):
    if storage.is_local():
        return encrypt_text(base64.b64encode(raw).decode("ascii"))
    key = _evidence_key(application_id, ident)
    version = await _io(storage.save_upload, key, seal_document(raw))
    return encrypt_text(f"s3:{hashlib.sha256(raw).hexdigest()}:{version}")


async def read_evidence(doc):
    payload = decrypt_text(doc.payload)
    if not payload.startswith("s3:"):
        return base64.b64decode(payload, validate=True)
    _, digest, version = payload.split(":", 2)
    key = _evidence_key(doc.application_id, doc.id)
    # A local restore has no version API. Verify against the encrypted DB digest below.
    data = await _io(storage.read_upload, key, None if storage.is_local() else version)
    raw = await _io(open_document, data)
    if hashlib.sha256(raw).hexdigest() != digest:
        raise HTTPException(503, "Document integrity check failed")
    return raw
