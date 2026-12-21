import importlib.util
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "private_upload_storage", Path(__file__).resolve().parents[1] / "backend/app/utils/storage.py")
storage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(storage)

KEY = "uploads/7/8/sample.pdf"


class PrivateUploadTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, "BACKEND_DIR", root / "backend"))
        self.enterContext(patch.dict(os.environ, LOAN_STORAGE_DIR=str(root / "store"),
                                     LOAN_STORAGE_BACKEND="local"))
        self.enterContext(patch.object(storage, "_remote", return_value=(self, "fake")))
        self.objects = []
        self.enabled = True

    def get_bucket_versioning(self, Bucket):
        return {"Status": "Enabled" if self.enabled else "Suspended"}

    def put_object(self, Bucket, Key, Body, Metadata, IfNoneMatch=None):
        self.assertEqual(Key, KEY)
        if IfNoneMatch:
            self.assertFalse(self.objects)
        self.objects.append((Body, Metadata))
        return {"VersionId": str(len(self.objects))}

    def get_object(self, Bucket, Key, VersionId=None):
        if not self.objects:
            raise FileNotFoundError(Key)
        data, meta = self.objects[int(VersionId) - 1 if VersionId else -1]
        return {"Body": io.BytesIO(data), "Metadata": meta}

    def test_legacy_and_paths(self):
        old = storage.BACKEND_DIR / KEY
        old.parent.mkdir(parents=True)
        old.write_bytes(b"legacy")
        self.assertEqual(storage.read_upload(KEY), b"legacy")
        storage.save_upload(KEY, b"new")
        self.assertEqual(storage.read_upload(KEY), b"new")
        self.assertEqual(old.read_bytes(), b"legacy")
        for key in ("uploads/../secret", "uploads\\..\\secret", "outside", "uploads"):
            with self.assertRaises(ValueError):
                storage.save_upload(key, b"x")

    def test_migration(self):
        storage.save_upload(KEY, b"a")
        os.environ["LOAN_STORAGE_BACKEND"] = "s3"
        with self.assertRaises(FileNotFoundError):
            storage.read_upload(KEY)
        self.assertEqual(storage.migrate_upload(KEY), "1")
        self.assertIsNone(storage.migrate_upload(KEY))
        storage.save_upload(KEY, b"b")
        with self.assertRaises(FileExistsError):
            storage.migrate_upload(KEY)

    def test_recovery(self):
        os.environ["LOAN_STORAGE_BACKEND"] = "s3"
        version = storage.save_upload(KEY, b"a")
        storage.save_upload(KEY, b"b")
        self.assertEqual(storage.restore_upload(KEY, version).read_bytes(), b"a")
        with self.assertRaises(FileExistsError):
            storage.restore_upload(KEY, "2")
        self.assertEqual(storage.read_upload(KEY), b"b")
        self.objects[-1][1].clear()
        with self.assertRaises(IOError):
            storage.read_upload(KEY)

    def test_requires_versioning(self):
        os.environ["LOAN_STORAGE_BACKEND"] = "s3"
        self.enabled = False
        with self.assertRaises(RuntimeError):
            storage.save_upload(KEY, b"x")


if __name__ == "__main__":
    unittest.main()
