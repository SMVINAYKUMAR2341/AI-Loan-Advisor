"""Private uploads. Run python -m app.utils.storage from backend for recovery."""
import argparse
import hashlib
import os
import tempfile
from contextlib import closing
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]


def _roots():
    return (Path(os.getenv("LOAN_STORAGE_DIR", BACKEND_DIR.parent / "storage")).resolve(),
            BACKEND_DIR.parent, BACKEND_DIR)


def _logical(value):
    path = Path(str(value).replace("\\", "/"))
    if path.is_absolute():
        for root in _roots():
            if path.is_relative_to(root / "uploads"):
                path = path.relative_to(root)
                break
    if path.parts[:1] != ("uploads",) or any(
        p == ".." or ":" in p or p.endswith((" ", ".")) or "\0" in p
        for p in path.parts
    ):
        raise ValueError("Expected a path inside uploads/")
    return path


def _safe(root, path):
    target = root / path
    if target.resolve() != target:
        raise ValueError("Upload links are forbidden")
    return target


def upload_path(value: str) -> Path:
    """Local compatibility resolver only. Use save_upload/read_upload for S3."""
    path = _logical(value)
    for root in _roots():
        target = _safe(root, path)
        if target.exists():
            return target
    return _safe(_roots()[0], path)


def upload_key(value):
    path = _logical(value)
    if len(path.parts) < 2:
        raise ValueError("Missing filename")
    return path.as_posix()


def borrower_upload_key(value, user_id):
    """Normalize legacy absolute paths before checking borrower ownership."""
    try:
        key = upload_key(value)
        if not key.startswith(f"uploads/{user_id}/"):
            return None
        if is_local() and not upload_path(key).is_file():
            return None
        return key
    except (ValueError, OSError):
        return None


def is_local():
    backend = os.getenv("LOAN_STORAGE_BACKEND", "local")
    if backend not in ("local", "s3"):
        raise ValueError("Unknown LOAN_STORAGE_BACKEND")
    return backend == "local"


def _remote():
    if is_local():
        raise ValueError("Set LOAN_STORAGE_BACKEND=s3")
    bucket = os.environ["LOAN_S3_BUCKET"]
    endpoint = os.getenv("LOAN_S3_ENDPOINT_URL") or None
    if endpoint and not endpoint.startswith("https://"):
        raise ValueError("Use HTTPS for private uploads")
    import boto3
    from botocore.config import Config
    client = boto3.client("s3", endpoint_url=endpoint,
                          config=Config(signature_version="s3v4"))
    return client, bucket


def _put(client, bucket, key, data, **options):
    if client.get_bucket_versioning(Bucket=bucket).get("Status") != "Enabled":
        raise RuntimeError("Bucket versioning required")
    if kms := os.getenv("LOAN_S3_KMS_KEY_ID"):
        options.update(ServerSideEncryption="aws:kms", SSEKMSKeyId=kms)
    result = client.put_object(Bucket=bucket, Key=key, Body=data,
                               Metadata={"sha256": hashlib.sha256(data).hexdigest()},
                               **options)
    version = result.get("VersionId")
    if not version or version == "null":
        raise RuntimeError("Missing object version")
    return version


def _get(client, bucket, key, version=None):
    options = {} if version is None else {"VersionId": version}
    try:
        response = client.get_object(Bucket=bucket, Key=key, **options)
    except Exception as exc:
        if getattr(exc, "response", {}).get("Error", {}).get("Code") in (
            "NoSuchKey", "NoSuchVersion", "404"
        ):
            raise FileNotFoundError(key) from exc
        raise
    with closing(response["Body"]) as stream:
        data = stream.read(12 * 1024 * 1024 + 1)
        if len(data) > 12 * 1024 * 1024:
            raise IOError("Document too large")
    if hashlib.sha256(data).hexdigest() != response.get("Metadata", {}).get("sha256"):
        raise IOError("Upload checksum mismatch")
    return data


def _write(target, data, replace):
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(data)
            stream.close()
            if replace:
                os.replace(temp, target)
            else:
                os.link(temp, target)
        finally:
            stream.close()
            temp.unlink(missing_ok=True)


def save_upload(value: str, data: bytes):
    key = upload_key(value)
    if is_local():
        return _write(_safe(_roots()[0], Path(key)), data, True)
    return _put(*_remote(), key, data)


def delete_upload(value: str):
    key = upload_key(value)
    if is_local():
        upload_path(key).unlink(missing_ok=True)
    else:
        client, bucket = _remote()
        client.delete_object(Bucket=bucket, Key=key)


def read_upload(value: str, version_id=None) -> bytes:
    key = upload_key(value)
    if is_local():
        if version_id is not None:
            raise ValueError("Versions require S3")
        return upload_path(key).read_bytes()
    return _get(*_remote(), key, version_id)


def migrate_upload(value: str):
    """Copy one local file without replacing a current remote object."""
    key = upload_key(value)
    data = upload_path(key).read_bytes()
    client, bucket = _remote()
    try:
        existing = _get(client, bucket, key)
    except FileNotFoundError:
        version = _put(client, bucket, key, data, IfNoneMatch="*")
        if _get(client, bucket, key, version) != data:
            raise IOError("Migration verification failed")
        return version
    if existing != data:
        raise FileExistsError(key)
    return None


def restore_upload(value: str, version_id: str):
    """Recover a selected version locally, never overwriting existing files."""
    key = upload_key(value)
    if not version_id or version_id == "null":
        raise ValueError("Specify a version")
    target = _safe(_roots()[0], Path(key))
    _write(target, read_upload(key, version_id), False)
    return target


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("migrate").add_argument("keys", nargs="+")
    restore = commands.add_parser("restore")
    restore.add_argument("key")
    restore.add_argument("version")
    args = parser.parse_args()
    if args.action == "restore":
        restore_upload(args.key, args.version)
        print("Restored")
    else:
        for key in args.keys:
            print("Copied and verified" if migrate_upload(key) else "Already verified")
