"""Direct handler tests with synthetic records, temporary keys and no network."""
import base64
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as Row
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from cryptography.fernet import Fernet
from fastapi import HTTPException
from app.api.routes import kyc, loan_centre as centre, underwriting as uw
from app.services import agreement_evidence as agreement, external_services
from app.utils import storage

PDF = b"%PDF-1.4 synthetic"


class UploadHandlers(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        root = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, LOAN_STORAGE_DIR=root, LOAN_STORAGE_BACKEND="local"))
        self.enterContext(patch("app.core.crypto._fernet", return_value=Fernet(Fernet.generate_key())))
        self.enterContext(patch.object(storage, "_remote", return_value=(self, "mock")))
        self.objects = {}
        self.db = Mock(execute=AsyncMock(return_value=Mock()), scalar=AsyncMock(), scalars=AsyncMock(),
                       commit=AsyncMock(), flush=AsyncMock(), refresh=AsyncMock(), rollback=AsyncMock())
        self.user = Row(id=uuid4())
        self.loan = Row(id=uuid4(), user_id=self.user.id, lifecycle_status="APPROVED")
        self.enterContext(patch.object(centre, "owned", AsyncMock()))
        self.enterContext(patch.object(centre, "attachments", AsyncMock(return_value={})))

    def get_bucket_versioning(self, Bucket):
        return {"Status": "Enabled"}

    def put_object(self, Bucket, Key, Body, Metadata):
        versions = self.objects.setdefault(Key, [])
        versions.append((Body, Metadata))
        return {"VersionId": str(len(versions))}

    def get_object(self, Bucket, Key, VersionId=None):
        body, meta = self.objects[Key][int(VersionId)-1 if VersionId else -1]
        return {"Body": io.BytesIO(body), "Metadata": meta}

    async def test_collateral(self):
        for mode in ("local", "s3"):
            os.environ["LOAN_STORAGE_BACKEND"] = mode
            d = {"files": {}, "reviews": {}}
            encoded = base64.b64encode(PDF).decode()
            await uw.evidence(self.db, self.loan, d, "asset", encoded)
            doc = self.db.add.call_args.args[0]
            if mode == "s3":
                key = next(iter(self.objects))
                self.assertNotIn(PDF, self.objects[key][0][0])
                storage.save_upload(key, b"later version")
            os.environ["LOAN_STORAGE_BACKEND"] = "s3"
            self.db.scalar.return_value = doc
            with patch.object(uw, "load", AsyncMock(return_value=(None, None, d))):
                result = await uw.download(self.loan.id, doc.id, db=self.db)
                self.assertEqual(result["file"], encoded)
            self.db.scalars.return_value = [doc]
            with patch.object(agreement, "evidence_plan", return_value=([(doc.id,"asset","label")], [])):
                files = await agreement.originals(self.db, self.loan.id, {})
                self.assertEqual(files[0][-1], PDF)
            self.db.scalar.side_effect = [None, doc]
            with patch.object(centre, "attachments", AsyncMock(return_value=d["files"].values())):
                reply = await centre.attachment(self.loan.id, doc.id, self.user, self.db)
                self.assertEqual(reply.body, PDF)
            self.db.scalar.side_effect = None

    async def test_kyc(self):
        for name in ("app.services.underwriting.check_editable", "app.kyc.ocr.persist_ocr_result",
                     "app.api.routes.kyc.log_audit", "app.lifecycle.sync_kyc"):
            self.enterContext(patch(name, AsyncMock()))
        self.enterContext(patch("app.kyc.ocr.run_ocr", AsyncMock(return_value={"status":"OK","confidence":99})))
        self.enterContext(patch("app.kyc.status.recompute_kyc_status", AsyncMock(
            return_value={"required_document_types": [], "documents_current": True})))
        self.enterContext(patch.object(kyc, "verify_kyc_eligibility", AsyncMock(
            return_value=(self.loan, None, Row(overall_status="NOT_STARTED")))))
        self.enterContext(patch.dict(sys.modules, {"app.kyc.validator": Row(
            validate_document_image=Mock(return_value={}), validate_pan=Mock(), validate_aadhaar=Mock())}))
        self.enterContext(patch.object(kyc.schemas.KYCDocumentResponse, "model_validate"))
        self.enterContext(patch.object(kyc.lifecycle, "decision_for", return_value=kyc.lifecycle.APPROVED))
        first = self.db.execute.return_value.scalars.return_value.first
        for mode in ("local", "s3"):
            os.environ["LOAN_STORAGE_BACKEND"] = mode
            for primary in (True, False):
                file = Row(filename="test.pdf", content_type="application/pdf", read=AsyncMock(return_value=PDF))
                if primary:
                    first.return_value = self.loan
                    await kyc.upload_document(str(self.loan.id), "PAN", None, file, self.user, self.db)
                else:
                    first.return_value = None
                    await kyc.upload_kyc_document(str(self.loan.id), "ID_PROOF", "PAN", file, self.user, self.db)
                doc = self.db.add.call_args.args[0]
                doc.id = uuid4()
                first.return_value = self.db.scalar.return_value = doc
                self.assertTrue(doc.file_path.startswith(f"uploads/{self.user.id}/"))
                reply = await kyc.view_document_admin(str(doc.id), db=self.db)
                self.assertEqual(reply.body, PDF)
                reply = await centre.attachment(self.loan.id, doc.id, self.user, self.db)
                self.assertEqual(reply.body, PDF)
                result = await kyc.validate_document_with_external_ocr(str(doc.id), db=self.db)
                self.assertTrue(result["success"])
                result = await external_services.validate_document_with_ocr(doc.file_path)
                self.assertTrue(result["success"])
                with self.assertRaises(HTTPException) as error:
                    await centre.attachment(self.loan.id, doc.id, Row(id=uuid4()), self.db)
                self.assertEqual(error.exception.status_code, 404)


if __name__ == "__main__":
    unittest.main()


