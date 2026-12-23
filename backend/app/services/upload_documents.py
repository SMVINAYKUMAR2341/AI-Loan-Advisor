"""Async document I/O. Keep storage exceptions and credentials out of responses."""
import base64
import hashlib
import uuid
import os
import subprocess
import hmac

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


def scan_document(data):
    """Optional local clamdscan executable. Never put filenames on its command line."""
    scanner = os.getenv("LOAN_CLAMDSCAN")
    if not scanner:
        return
    try:
        result = subprocess.run([scanner, "--no-summary", "-"], input=data,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=25, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise HTTPException(503, "Document scanning unavailable") from None
    if result.returncode == 1:
        raise HTTPException(400, "Document rejected by scanner")
    if result.returncode:
        raise HTTPException(503, "Document scanning unavailable")


def _seal_kyc(key, data):
    # Authenticate the logical path as well as content to reject swapped objects.
    return seal_document(hashlib.sha256(key.encode()).digest() + data)


def _open_kyc(key, data):
    if not key.endswith(".kyc1"):
        return data
    payload = open_document(data)
    if not hmac.compare_digest(payload[:32], hashlib.sha256(key.encode()).digest()):
        raise ValueError("Invalid document binding")
    return payload[32:]


async def store_kyc(user_id, application_id, mime, data):
    ext = {"application/pdf": "pdf", "image/png": "png",
           "image/jpeg": "jpg", "image/jpg": "jpg"}[mime]
    name = f"{uuid.uuid4().hex}.{ext}"
    key = f"uploads/{user_id}/{application_id}/{name}.kyc1"
    def write():
        storage.save_upload(key, _seal_kyc(key, data))

    await _io(write)
    return name, key


async def read_kyc(key):
    def read():
        canonical = storage.upload_key(key)
        return _open_kyc(canonical, storage.read_upload(canonical))

    return await _io(read)


async def copy_kyc_encrypted(document):
    """Stage migration or key rotation. Caller switches DB references after verification."""
    key = await _io(storage.borrower_upload_key, document.file_path, document.user_id)
    if not key:
        raise HTTPException(404, "Document unavailable")
    data = await read_kyc(key)
    if not data or len(data) > 5 * 1024 * 1024:
        raise HTTPException(400, "Review legacy document manually")
    await run_in_threadpool(scan_document, data)
    name, new_key = await store_kyc(document.user_id, document.application_id, document.mime_type, data)
    if not hmac.compare_digest(await read_kyc(new_key), data):
        raise HTTPException(503, "Migration verification failed")
    return name, new_key


def _evidence_key(application_id, ident):
    return f"uploads/evidence/{application_id}/{ident}.enc"


async def store_evidence(application_id, ident, raw):
    await run_in_threadpool(scan_document, raw)
    if storage.is_local():
        return await _io(encrypt_text, base64.b64encode(raw).decode("ascii"))
    key = _evidence_key(application_id, ident)
    version = await _io(storage.save_upload, key, await _io(seal_document, raw))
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
