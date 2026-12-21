"""Synthetic document recovery checks, isolated from deployed storage."""
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from cryptography.fernet import Fernet
from fastapi import HTTPException

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app.services import upload_documents as documents
from app.utils import storage


class DocumentRecovery(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(storage, "BACKEND_DIR", root / "backend"))
        self.enterContext(patch.dict(os.environ, LOAN_STORAGE_DIR=str(root / "store"),
                                     LOAN_STORAGE_BACKEND="local"))
        self.enterContext(patch("app.core.crypto._fernet", return_value=Fernet(Fernet.generate_key())))
        self.client = Mock()
        self.enterContext(patch.object(storage, "_remote", return_value=(self.client, "fake")))

    async def test_absolute_legacy_kyc(self):
        key = "uploads/7/8/sample.pdf"
        path = storage.BACKEND_DIR / key
        path.parent.mkdir(parents=True)
        path.write_bytes(b"synthetic")
        self.assertIsNone(storage.borrower_upload_key(path, 70))
        self.assertEqual(storage.borrower_upload_key(path, 7), key)
        self.assertEqual(await documents.read_kyc(key), b"synthetic")
        os.environ["LOAN_STORAGE_BACKEND"] = "s3"
        self.assertEqual(storage.borrower_upload_key(path, 7), key)

    async def test_restored_collateral(self):
        os.environ["LOAN_STORAGE_BACKEND"] = "s3"
        self.client.get_bucket_versioning.return_value = {"Status": "Enabled"}
        self.client.put_object.return_value = {"VersionId": "v1"}
        payload = await documents.store_evidence(8, 9, b"synthetic")
        doc = SimpleNamespace(application_id=8, id=9, payload=payload)
        put = self.client.put_object.call_args.kwargs
        self.client.get_object.return_value = dict(Body=io.BytesIO(put["Body"]), Metadata=put["Metadata"])
        path = storage.restore_upload(put["Key"], "v1")
        os.environ["LOAN_STORAGE_BACKEND"] = "local"
        self.assertEqual(await documents.read_evidence(doc), b"synthetic")
        for bad in (documents.seal_document(b"wrong version"), b"broken"):
            path.write_bytes(bad)
            with self.assertRaises(HTTPException) as error:
                await documents.read_evidence(doc)
            self.assertEqual(error.exception.status_code, 503)
        self.client.get_object.assert_called_once_with(Bucket="fake", Key=put["Key"], VersionId="v1")
