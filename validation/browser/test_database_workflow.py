"""Opt-in integration test against an isolated PostgreSQL database.

Set TEST_DATABASE_URL to a local database whose name ends in _test, then run
python -m pytest tests/workflow/test_database_workflow.py -q. Creates test records; never
clears or truncates existing records. OCR is stubbed. Joint submission uses the packaged ML artifacts. A separate deterministic case covers settlement.
"""

import asyncio
import base64
import os
import sys
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

import pytest


def test_customer_to_admin_workflow(monkeypatch, tmp_path):
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to an isolated local PostgreSQL database")
    from sqlalchemy.engine import make_url

    parsed = make_url(url)
    assert parsed.host in ("127.0.0.1", "localhost") and parsed.database.endswith("_test"), "Use an isolated local test database"
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("LOAN_STORAGE_DIR",str(tmp_path/"storage"))
    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("PREDICTION_EXECUTION_TIMEOUT_SECONDS", "120")
    monkeypatch.setenv("JWT_SECRET_KEY", "database-workflow-test-secret-1234567890")
    monkeypatch.setenv("FIELD_ENCRYPTION_KEYS", base64.urlsafe_b64encode(b"0" * 32).decode())
    for name, value in {"ID": "WORKFLOW_TEST", "EMAIL": "officer@example.com", "PASSWORD": "Workflow-test-password", "PIN": "123456"}.items():
        monkeypatch.setenv("DEFAULT_ADMIN_" + name, value)

    from app.core.settings import get_settings, get_database_settings
    get_settings.cache_clear()
    get_database_settings.cache_clear()
    import main
    import database
    import models
    import httpx
    from sqlalchemy import select, func
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from PIL import Image, ImageDraw
    from app import lifecycle
    from app.kyc import ocr

    engine = create_async_engine(url)
    sessions = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "AsyncSessionLocal", sessions)
    monkeypatch.chdir(tmp_path)

    async def fixture_ocr(*args, **kwargs):
        return {"status": "PENDING", "engine": "test-fixture", "extracted_fields": {}}

    monkeypatch.setattr(ocr, "run_ocr", fixture_ocr)
    image = Image.new("RGBA", (520, 160), (255, 255, 255, 0))
    ImageDraw.Draw(image).line([(30, 100), (100, 30), (200, 120), (400, 50)], fill="black", width=4)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    png = buffer.getvalue()
    suffix = uuid4().hex[:10]

    async def run():
        try:
            # Also verifies repeat startup does not recreate or invalidate data.
            await main.startup()
            await main.startup()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test") as client:
                async def request(method, path, expected=200, **kwargs):
                    response = await client.request(method, path, **kwargs)
                    assert response.status_code == expected, f"{method} {path}: {response.status_code} {response.text[:500]}"
                    return response

                from app.services import inference
                from unittest.mock import patch
                sample = {"applicant_income": 50000, "loan_amount": 100}
                with patch.object(inference.gate, "limit", 0):
                    busy = await request("POST", "/predict-loan", expected=503, json=sample)
                    assert busy.headers["retry-after"] == "2"
                await request("POST", "/predict-loan", expected=422, json=dict(sample, applicant_income=0))
                await request("POST", "/predict-loan", json=sample)

                mobile = str(int(suffix, 16)).zfill(12)[-12:]
                user = (await request("POST", "/signup", json={
                    "mobile_number": mobile, "email": f"customer-{suffix}@example.com",
                    "password": "Workflow-test-password", "first_name": "Test", "last_name": "Borrower",
                })).json()
                login = (await request("POST", "/login", json={"mobile_number": mobile, "password": "Workflow-test-password"})).json()
                customer = {"Authorization": "Bearer " + login["access_token"]}
                admin_login = (await request("POST", "/admin/login", json={
                    "admin_id": "WORKFLOW_TEST", "email": "officer@example.com", "password": "Workflow-test-password", "pin": "123456",
                })).json()
                admin = {"Authorization": "Bearer " + admin_login["access_token"]}

                async def synced(ref, stage):
                    mine = (await request("GET", "/loan-applications?summary_only=true", headers=customer)).json()
                    queue = (await request("GET", "/admin/applications", headers=admin)).json()
                    own = next(x for x in mine if x["id"] == ref)
                    staff = next(x for x in queue if x["id"] == ref)
                    details = (await request("GET", f"/admin/applications/{ref}/details", headers=admin)).json()
                    assert own["lifecycle_status"] == staff["lifecycle_status"] == details["application"]["lifecycle_status"] == stage
                    assert "approval_probability" not in own
                    for path, headers in [(f"/loan-applications/{ref}/timeline", customer),
                                          (f"/admin/applications/{ref}/timeline", admin)]:
                        timeline = (await request("GET", path, headers=headers)).json()
                        assert timeline["lifecycle_status"] == stage
                        assert timeline["events"][-1]["to_status"] == stage
                        if headers is customer:
                            assert all("actor_id" not in event and "details" not in event for event in timeline["events"])
                            assert "Reviewed test application" not in str(timeline)
                    return own, staff, details

                # Validate a real submission, idempotent retry and separately requested snapshot.
                payload = dict(age=33, employment_status="Employed", education_level="Bachelor",
                    experience=8, job_tenure=4, monthly_income=50000, monthly_debt_payments=7000,
                    loan_amount=500000, loan_duration=36, loan_purpose="MEDICAL", marital_status="Married",
                    number_of_dependents=1, home_ownership_status="Rent", cibil_score=712,
                    joint_requested=True)
                headers = {**customer, "Idempotency-Key": "joint-" + suffix}
                example = dict(payload)
                receipt = (await request("POST", "/loan-application?receipt_only=true", headers=headers, json=payload)).json()
                joint_id = receipt["id"]
                assert "approval_probability" not in receipt and "decision_reason" not in receipt
                retry = await request("POST", "/loan-application?receipt_only=true", headers=headers, json=payload)
                assert retry.json()["id"] == joint_id and retry.headers["Idempotent-Replayed"] == "true"
                own, staff, details = await synced(joint_id, "PENDING_REVIEW")
                report_path = f"/loan-application/{joint_id}/analysis"
                analysis_response = await request("GET", report_path, headers=customer)
                assert "no-store" in analysis_response.headers["cache-control"]
                report = analysis_response.json()
                assert report["joint"] and not report["rules_only"]
                assert own["joint_requested"] and staff["joint_requested"] and details["application"]["joint_requested"]
                assert staff["foir"] == details["application"]["foir"] == report["budget"]["foir"]
                assert staff["loan_purpose"] == own["loan_purpose"] == "MEDICAL"
                assert own["tracking_id"] == staff["tracking_id"] == report["reference"]
                await request("PUT", f"/admin/applications/{joint_id}/decision", headers=admin,
                              params={"decision": "APPROVED", "justification": "Test unverified joint request"}, expected=409)
                await synced(joint_id, "PENDING_REVIEW")
                await request("POST", f"/admin/applications/{joint_id}/request-documents", headers=admin,
                    params={"document_types": "Income proof,Pay slips", "message": "Confirm the latest month",
                            "require_office_visit": True})
                await synced(joint_id, "DOCUMENTS_REQUIRED")
                public = (await request("GET", f"/loan-applications/{joint_id}/timeline", headers=customer)).json()
                note = public["events"][-1]["reason"]
                assert "Income proof" in note and "branch" in note and "Confirm the latest month" not in note
                notifications = (await request("GET","/notifications/me",headers=customer)).json()
                assert any(report["reference"] in item["message"] and "Pay slips" in item["message"] for item in notifications)
                assert (await request("GET",report_path,headers=customer)).json() == report
                assert report["budget"]["foir"] == pytest.approx((7000 + report["emi"]) / 500, abs=.01)
                assert "approval_probability" not in report and "decision_reason" not in report
                assert (await request("GET", report_path+"?pdf=true", headers=customer)).content.startswith(b"%PDF-")
                await request("GET", report_path, expected=401)
                other_mobile = str((100000000000 + int(mobile))%1000000000000).zfill(12)
                await request("POST", "/signup", json={"mobile_number": other_mobile,
                    "email": f"other-{suffix}@example.com", "password": "Workflow-test-password",
                    "first_name": "Other", "last_name": "Borrower"})
                other_login = (await request("POST", "/login", json={"mobile_number":other_mobile,"password":"Workflow-test-password"})).json()
                other = {"Authorization":"Bearer " + other_login["access_token"]}
                for path in (report_path, report_path+"?pdf=true"):
                    await request("GET", path, headers=other, expected=404)

                from app.core import auth
                async with sessions() as db:
                    db.add(models.AdminUser(admin_id="CHECK_"+suffix, email=f"check-{suffix}@example.com",
                        password_hash=auth.get_password_hash("Workflow-test-password"), pin_hash=auth.get_password_hash("123456")))
                    await db.commit()
                second = (await request("POST", "/admin/login", json={"admin_id":"CHECK_"+suffix,
                    "email":f"check-{suffix}@example.com","password":"Workflow-test-password","pin":"123456"})).json()
                reviewer = {"Authorization":"Bearer " + second["access_token"]}
                await check_catalog(request, customer, other, admin, reviewer)

                invite = (await request("POST",f"/joint/{joint_id}/invite",headers=customer,
                    json={"mobile":other_mobile,"consent":True})).json()
                assert (await request("GET","/joint",headers=other)).json()["invitations"][0]["id"] == invite["id"]
                action = "/joint/"+invite["id"]+"/respond"
                await request("POST",action,headers=customer,json={"action":"ACCEPT","consent":True},expected=403)
                await request("POST",action,headers=other,json={"action":"ACCEPT","consent":True})
                assert (await request("GET",f"/admin/joint/{joint_id}",headers=admin)).json()["invitation"]["status"] == "ACCEPTED"
                await request("PUT", f"/admin/applications/{joint_id}/decision", headers=admin,
                    params={"decision":"APPROVED","justification":"Consent alone cannot approve a joint loan"}, expected=409)
                await request("POST",action,headers=other,json={"action":"WITHDRAW"})
                assert (await request("GET",f"/joint/{joint_id}",headers=customer)).json()["invitation"]["status"] == "WITHDRAWN"

                ticket = (await request("POST", "/tickets", headers=customer, json={
                    "subject":"Statement", "category":"General", "initial_message":"Please check"})).json()
                thread = "/tickets/" + ticket["id"]
                await request("GET", thread, headers=other, expected=403)
                await request("POST", "/admin" + thread + "/messages", headers=admin, json={"message":"Checked"})
                await request("PUT", "/admin" + thread + "/status", headers=admin, json={"status":"RESOLVED"})
                resolved = (await request("GET", thread, headers=customer)).json()
                assert resolved["status"] == "RESOLVED" and resolved["messages"][-1]["message"] == "Checked"
                await request("POST", thread + "/messages", headers=customer, json={"message":"Please clarify"})
                reopened = (await request("GET", "/admin" + thread, headers=admin)).json()
                assert reopened["status"] == "IN_PROGRESS" and reopened["messages"][-1]["message"] == "Please clarify"

                # Deterministic credit decision fixture; the officer and all later writes use real APIs.
                async with sessions() as db:
                    application = models.LoanApplication(user_id=UUID(user["id"]), features_json={},
                        lifecycle_status=lifecycle.PENDING_REVIEW, loan_amount=100000, loan_duration=12,
                        loan_purpose="PERSONAL", monthly_income=50000)
                    db.add(application)
                    await db.flush()
                    application_id = str(application.id)
                    db.add(models.LoanPrediction(application_id=application.id, approval_probability=50, ml_probability=50,
                        decision="PENDING_REVIEW", interest_rate=12, emi=8884.88, total_repayment=106618.56, total_interest=6618.56))
                    await db.commit()

                await request("PUT", f"/admin/applications/{application_id}/decision", headers=customer,
                              params={"decision": "APPROVED", "justification": "Reviewed test application"}, expected=403)
                await request("PUT", f"/admin/applications/{application_id}/decision", headers=admin,
                              params={"decision": "APPROVED", "justification": "Reviewed test application"})
                await synced(application_id, "APPROVED")
                prefix = f"/kyc/{application_id}"
                await request("GET", prefix + "/status", headers=customer)
                documents = []
                for kind, category in [("ID_PROOF", "PAN"), ("ADDRESS_PROOF", "AADHAAR"), ("ADDRESS_PROOF", "BANK_STATEMENT")]:
                    uploaded = (await request("POST", prefix + "/documents", headers=customer,
                        data={"document_type": kind, "document_category": category}, files={"file": ("document.png", png, "image/png")})).json()
                    documents.append(uploaded["document_id"])
                await request("DELETE", prefix + "/documents/" + documents.pop(), headers=customer)
                state = (await request("GET", prefix + "/status", headers=customer)).json()
                assert not state["can_proceed_to_bank"]
                replacement = (await request("POST", prefix + "/documents", headers=customer,
                    data={"document_type": "ADDRESS_PROOF", "document_category": "BANK_STATEMENT"},
                    files={"file": ("statement.png", png, "image/png")})).json()
                documents.append(replacement["document_id"])

                bank = {"account_holder_name": "Wrong Person", "account_number": "123456789012",
                    "confirm_account_number": "123456789012", "ifsc_code": "HDFC0001234", "bank_name": "HDFC Bank", "account_type": "SAVINGS"}
                assert not (await request("POST", prefix + "/bank-details", headers=customer, json=bank)).json()["is_verified"]
                bank["account_holder_name"] = "Test Borrower"
                assert (await request("POST", prefix + "/bank-details", headers=customer, json=bank)).json()["is_verified"]
                draft = (await request("GET", prefix + "/agreement", headers=customer)).json()["agreement"]
                report = await request("GET", "/loan-application/" + application_id + "/report", headers=customer)
                import pypdfium2 as pdf
                report_pdf = pdf.PdfDocument(report.content)
                assert not report_pdf.count_attachments()
                cover = report_pdf[0].get_textpage().get_text_range()
                assert all(word in cover for word in ("Loan Advisor", "Assessment", "Report"))
                assert len(report_pdf) >= 14
                preview = await request("GET", "/loan-application/"+application_id+"/report?preview=true", headers=customer)
                assert preview.content == report.content and "inline" in preview.headers["content-disposition"]
                await request("GET", "/loan-application/"+application_id+"/report", headers=other, expected=404)
                report_pdf.close()
                assert draft["agreement_version"] == "v4.3"
                assert "Effective APR" in draft["agreement_text"]
                assert "Signatures and verification" in draft["agreement_text"].split("\f")[20]
                await request("POST", prefix + "/agreement/sign", headers=customer, json={
                    "consent_checkbox": True, "consent_text_acknowledged": "I agree to these loan terms.",
                    "signature_png": "data:image/png;base64," + base64.b64encode(png).decode(),
                })
                await request("POST", prefix + "/complete", headers=customer, expected=409)
                for document_id in documents:
                    await request("POST", f"/admin/documents/{document_id}/verify", headers=admin, params={"status": "VERIFIED"})
                state = (await request("GET", prefix + "/status", headers=customer)).json()
                assert not state["can_proceed_to_disbursement"]
                parent = await request("GET", prefix + "/agreement/download", headers=customer)
                await request("POST", "/admin/instruments/"+application_id, headers=admin,
                              json=dict(selected=[], confirmed=True, reference="Sanction 001",
                                        **officer_signature(parent, png)))
                state = (await request("GET", prefix + "/status", headers=customer)).json()
                assert state["can_proceed_to_disbursement"] and state["lifecycle_status"] == "AGREEMENT_SIGNED"
                await synced(application_id, "AGREEMENT_SIGNED")
                await request("POST", prefix + "/complete", headers=customer)
                pdf = await request("GET", prefix + "/agreement/download", headers=customer)
                assert pdf.content.startswith(b"%PDF-")
                admin_copy = await request("GET", f"/admin/applications/{application_id}/agreement/download", headers=admin)
                assert admin_copy.content == pdf.content
                import hashlib
                assert hashlib.sha256(pdf.content).hexdigest() == pdf.headers["X-Content-SHA256"]
                payout_headers = {**admin, "Idempotency-Key": "workflow-" + suffix}
                await request("POST", f"/admin/disbursements/{application_id}", headers=payout_headers)
                replay = await request("POST", f"/admin/disbursements/{application_id}", headers=payout_headers)
                assert replay.headers.get("Idempotent-Replayed") == "true"
                await request("POST", f"/admin/disbursements/{application_id}", headers=admin, expected=409)
                paid_app, _, _ = await synced(application_id, "DISBURSED")
                lookup = (await request("GET", "/admin/applications/tracking/" + paid_app["tracking_id"], headers=admin)).json()
                assert lookup["application"]["id"] == application_id
                payout = replay.json()
                assert lookup["application"]["loan_amount"] == payout["principal_amount"] == 100000
                assert lookup["disbursement"]["amount"] == payout["net_amount"] == 100000 - payout["processing_fee"]
                assert bank["account_number"] not in str(lookup["bank_details"])
                schedule = (await request("GET", "/repayments/me", headers=customer)).json()
                rows = schedule if isinstance(schedule, list) else schedule["repayments"]
                assert len(rows) == 12
                await request("GET", "/repayments/upcoming", headers=customer)
                for index, row in enumerate(rows):
                    if index < 2:
                        path = "/repayments/pay" if index == 0 else "/repayments"
                        payload = (dict(repayment_id=row["id"], payment_method="UPI") if index == 0 else
                                   dict(application_id=application_id, emi_number=row["emi_number"],
                                        amount=row["emi_amount"], payment_method="UPI"))
                        if index == 1:
                            await request("POST",path,headers=customer,json=dict(payload, amount=1),expected=409)
                        copies = await asyncio.gather(*(client.post(path, headers=customer, json=payload) for _ in range(3)))
                        assert [r.status_code for r in copies] == [200,200,200]
                        assert len({r.json()['payment_reference'] for r in copies}) == 1
                    else:
                        await request("POST", "/repayments/pay", headers=customer, json={"repayment_id": row["id"], "payment_method": "UPI"})
                    if index == 0:
                        await synced(application_id, "REPAYING")
                await synced(application_id, "CLOSED")
                # Verify the desk and borrower see the same payments even with a long schedule elsewhere.
                from datetime import date
                async with sessions() as db:
                    long_loan = models.LoanApplication(user_id=UUID(user["id"]), features_json={},
                        lifecycle_status=lifecycle.DISBURSED, loan_amount=120000, loan_duration=120,
                        loan_purpose="EDUCATION", monthly_income=50000)
                    db.add(long_loan)
                    await db.flush()
                    db.add_all([models.Repayment(application_id=long_loan.id, emi_number=i, emi_amount=1000,
                        principal_component=1000, interest_component=0, outstanding_principal=(120-i)*1000,
                        due_date=date(2027+(i-1)//12,(i-1)%12+1,1)) for i in range(1,121)])
                    await db.commit()
                personal = (await request("GET", "/repayments/me", headers=customer)).json()
                staff_rows = []
                query = {"page_size": 100}
                while True:
                    batch = (await request("GET", "/admin/repayments", headers=admin, params=query)).json()
                    staff_rows.extend(batch)
                    if len(batch) < 100:
                        break
                    assert batch[-1]["id"] > query.get("after_id", "")
                    query["after_id"] = batch[-1]["id"]
                assert len(personal) == 132
                assert len(staff_rows) == len({item["id"] for item in staff_rows})
                assert {r["id"]:r["payment_status"] for r in personal} == {
                    r["id"]:r["status"] for r in staff_rows if r["user_id"] == str(user["id"])}
                assert sum(r["payment_status"] == "PAID" for r in personal) == 12
                await request("POST", "/repayments/pay", headers=customer,
                    json={"repayment_id": rows[0]["id"], "payment_method": "UPI"}, expected=200)
                async with sessions() as db:
                    assert (await db.get(models.LoanApplication, UUID(application_id))).lifecycle_status == "CLOSED"
                    assert await db.scalar(select(func.count(models.Disbursement.id)).where(models.Disbursement.application_id == UUID(application_id))) == 1
                    assert await db.scalar(select(func.count(models.AgreementArtifact.id)).where(models.AgreementArtifact.application_id == UUID(application_id))) == 1
                from app.services import participant_otp
                codes=[]
                monkeypatch.setattr(participant_otp,"required",lambda:True)
                monkeypatch.setattr(participant_otp,"deliver",lambda address,code:codes.append(code))
                from app.services import custody
                monkeypatch.setattr(custody,"now",lambda:"2026-12-14T08:00:00+05:30")
                await check_underwriting(request,customer,other,admin,example,other_mobile,png,bank,codes,monkeypatch,reviewer)
                if os.getenv("TEST_PORTALS")=="1":
                    await check_portals(client,customer,other,admin,example,png)
        finally:
            await engine.dispose()

    asyncio.run(run())


def officer_signature(parent, png):
    from PIL import Image
    out = BytesIO()
    Image.open(BytesIO(png)).transpose(Image.Transpose.FLIP_LEFT_RIGHT).save(out, "PNG")
    return dict(signature="data:image/png;base64," + base64.b64encode(out.getvalue()).decode(),
                password="Workflow-test-password", borrower_sha256=parent.headers["X-Content-SHA256"])


async def check_underwriting(
    request, borrower, participant, officer, example, mobile, png, bank, codes, monkeypatch, reviewer
):
    from app.services import custody

    for code in ("MAIN", "EAST"):
        await request(
            "PUT",
            "/admin/custody/branches",
            headers=officer,
            json=dict(code=code, address="Test office", vault=True),
        )
    products = (await request("GET", "/underwriting/products", headers=borrower)).json()
    assert len(products) == 9
    file = base64.b64encode(png).decode()
    password = "Workflow-test-password"
    for product, config in products.items():
        details = {
            k: (
                "200000"
                if k
                in ("#Price", "#On-road price", "#Budget", "#Project cost", "#Fees", "#Treatment estimate")
                else "12"
                if k == "#Course months"
                else "0"
                if k.startswith("#")
                else "Fixture"
            )
            for k in config["fields"]
        }
        role = {"EDUCATION": "co-applicant", "WEDDING": "guarantor", "VENTURE": "guarantor"}.get(
            product, "individual"
        )
        intake = dict(details=details, role=role, spouse=product in ("EDUCATION", "WEDDING"))
        if product == "DEBTCONSOLIDATION":
            intake["debts"] = [dict(lender="Fixture", balance=100000, emi=7000)]
        payload = dict(
            example,
            loan_amount=100000,
            loan_duration=12,
            loan_purpose=product,
            intake=intake,
            marital_status="Single" if product in ("PERSONAL", "VENTURE") else "Married",
        )
        await request("PUT", "/loan-draft", headers=borrower, json={"form": example, "intake": intake})
        assert (await request("GET", "/loan-draft", headers=participant)).json() is None
        assert (await request("GET", "/loan-draft", headers=borrower)).json()["intake"] == intake
        if intake["spouse"]:
            await request(
                "POST",
                "/loan-application",
                headers=borrower,
                json=dict(payload, marital_status="Single"),
                expected=422,
            )
        ref = (
            await request("POST", "/loan-application?receipt_only=true", headers=borrower, json=payload)
        ).json()["id"]
        path = "/underwriting/" + ref
        admin = "/admin" + path
        decision = "/admin/applications/" + ref + "/decision"
        approval = dict(decision="APPROVED", justification="Checked fixture security")
        await request("GET", path, headers=participant, expected=404)
        await request("GET", admin, headers=borrower, expected=403)
        await request("PUT", decision, headers=officer, params=approval, expected=409)

        async def state():
            return (await request("GET", admin, headers=officer)).json()

        async def act(action, key="", who=borrower, expected=200, **kwargs):
            url = admin if who is officer else "/participation/" + ref if who is participant else path
            body = dict(action=action, key=key, version=(await state())["version"], **kwargs)
            if who is officer:
                body["note"] = "Fixture review"
            return (await request("POST", url, headers=who, json=body, expected=expected)).json()

        await act("Upload", "purpose", file=file)
        await request(
            "POST",
            admin,
            headers=officer,
            json=dict(version=1, action="Verified", key="purpose", note="Stale review"),
            expected=409,
        )
        await act("Corrections", "purpose", officer)
        await act("Upload", "purpose", file=file)
        await act("Verified", "purpose", officer)
        if product in ("HOME", "VEHICLE"):
            kind = "Vehicle" if product == "VEHICLE" else "Residential property"
            await act(
                "Asset",
                kind=kind,
                note="Financed asset", registration="REG-TEST",
                address="Property street" if product=="HOME" else "",
                chassis="CHASSIS-TEST" if product=="VEHICLE" else "",
                value=150000,
                financed=True,
                owner="Spouse" if product == "HOME" else "Self",
            )
            key = next(iter((await state())["assets"]))
            await act("Upload", key, file=file, extra_files=[file,file])
            await act("Verified", key, officer, value=100000, ownership=True, legal=True, file=file)
            assert "Insufficient collateral coverage" in (await state())["missing"]
            await act("Asset", kind="Gold", note="Additional security", value=50000)
            second = list((await state())["assets"])[1]
            await act("Upload", second, file=file)
            await act("Verified", second, officer, value=50000, ownership=True, legal=True, file=file)
        for key in (await state())["roles"]:
            await act("Invite", key, mobile=mobile, consent=True)
            await act("Decline", key, participant)
            await act("Invite", key, mobile=mobile, consent=True)
            assert any(
                x["id"] == ref for x in (await request("GET", "/participation", headers=participant)).json()
            )
            await act("Code", key, participant)
            await act("Accept", key, participant, expected=409, code="bad")
            await act(
                "Accept",
                key,
                participant,
                consent=True,
                password=password,
                note="Employed", employment="Salaried", income_file=file,
                aadhaar_last4="4567", pan_last4="123A",
                income=30000,
                debt=1000,
                file=file,
                code=codes[-1],
            )
            await act("Verified", key, officer)
            if key.endswith("-owner"):
                assert "Residential property clearance" in (await state())["missing"]
                await act(
                    "Verified",
                    key.removesuffix("-owner"),
                    officer,
                    value=100000,
                    ownership=True,
                    legal=True,
                    file=file,
                )
            assert "income" not in (await request("GET", path, headers=borrower)).json()["roles"][key]
        assert (await state())["budget"]["monthly_income"] == (80000 if role == "co-applicant" else 50000)
        if product=="PERSONAL":
            await request("POST",f"/admin/applications/{ref}/request-documents",headers=officer,
                    params=dict(document_types="Employment letter",message="Show original",require_office_visit=True))
        await request("PUT", decision, headers=officer, params=approval)
        prefix = "/kyc/" + ref
        await request("GET", prefix + "/status", headers=borrower)
        await request("GET", prefix + "/agreement", headers=borrower, expected=409)
        await act("Final", who=officer, expected=409)
        docs = []
        for kind, category in [
            ("ID_PROOF", "PAN"),
            ("ADDRESS_PROOF", "AADHAAR"),
            ("ADDRESS_PROOF", "BANK_STATEMENT"),
        ]:
            docs.append(
                (
                    await request(
                        "POST",
                        prefix + "/documents",
                        headers=borrower,
                        data=dict(document_type=kind, document_category=category),
                        files={"file": ("doc.png", png, "image/png")},
                    )
                ).json()["document_id"]
            )
        await request("POST", prefix + "/bank-details", headers=borrower, json=bank)
        for doc in docs:
            await request(
                "POST",
                "/admin/documents/" + doc + "/verify",
                headers=officer,
                params={"status": "VERIFIED"},
            )
        centre = "/my-loans/" + ref
        await request("GET", centre, headers=participant, expected=404)
        dossier = (await request("GET", centre, headers=borrower)).json()
        assert dossier["form"]["loan_purpose"] == product
        assert dossier["original"]["details"] == details and bank["account_number"] not in str(dossier)
        assert len([x for x in dossier["files"] if x["key"] == "purpose"]) == 2
        assert (await request("GET", centre + "/print/application", headers=borrower)).content.startswith(
            b"%PDF"
        )
        for doc in dossier["kyc"] + dossier["files"]:
            await request(
                "GET",
                centre + "/files/" + doc["id"],
                headers=borrower,
                expected=200 if doc.get("available", True) else 404,
            )
            await request("GET", centre + "/files/" + doc["id"], headers=participant, expected=404)
        for slot in (await state())["roles"]:
            await request(
                "GET", centre + "/files/" + (await state())["files"][slot], headers=borrower, expected=404
            )

        async def move(action, key="", who=officer, expected=200, **fields):
            url = ("/admin" if who is officer or who is reviewer else "") + "/custody/" + ref
            body = dict(
                action=action,
                version=(await state())["version"],
                key=key,
                note="Verified at branch",
                confirm=True,
                **fields,
            )
            return (await request("POST", url, headers=who, json=body, expected=expected)).json()

        async def appointment(collection=False):
            from datetime import datetime, timedelta

            day = datetime.now(custody.IST).date() + timedelta(days=1 if not collection else 8)
            while not custody.working(day, []):
                day += timedelta(days=1)
            monkeypatch.setattr(custody, "now", lambda: f"{day}T08:00:00+05:30")
            first = await move("Book", who=borrower, branch="MAIN", when=f"{day}T10:00:00+05:30")
            key = first["custody"]["visits"][-1]["id"]
            await move("Confirm", key, borrower, 409)
            other = await move("Reschedule", key, branch="MAIN", when=f"{day}T11:00:00+05:30")
            key = other["custody"]["visits"][-1]["id"]
            if collection and product == "VEHICLE":
                await move("Heir appointment", key, file=file)
            else:
                await move("Confirm", key, borrower)
            await move("Visit", key, expected=409)
            monkeypatch.setattr(custody, "now", lambda: f"{day}T11:10:00+05:30")
            await move("Visit", key)
            await request("GET", centre + "/print/appointment?key=" + key, headers=borrower)

        assets = (await state())["assets"]
        if product=="PERSONAL":
            await act("Final",who=officer,expected=409)
            await appointment()
            await move("Check original",label="Employment letter")
        if assets:
            await act("Final", who=officer, expected=409)
            for k, a in assets.items():
                await move("Request", k, label=a["kind"] + " original")
            await appointment()
            await move("Issue", label="Sanction letter", file=file)
            await move("Issue", label="Key facts statement", file=file)
            for item, record in (await state())["custody"]["items"].items():
                k = record["asset"]
                kind = assets[k]["kind"]
                await move("Inspect", k, borrower, 403)
                await move(
                    "Inspect", k, **(dict(file=file, gross=12, net=10, carats=22) if kind == "Gold" else dict(file=file))
                )
                await move("Receive", item, file=file, storage="SECRET-VAULT", retain=kind != "Vehicle")
                await request("GET", centre + "/print/receipt?key=" + item, headers=borrower)
                if kind != "Vehicle":
                    await move("Accept receipt", item, borrower)
                    await move("Audit", item)
                    if kind != "Gold":
                        await move("Transfer", item, branch="EAST", storage="SECRET-VAULT")
                        await move("Transfer", item, branch="MAIN", storage="SECRET-VAULT")
            assert "SECRET-VAULT" not in (await request("GET", centre, headers=borrower)).text
        await act("Final", who=officer)
        await request("POST", prefix + "/bank-details", headers=borrower, json=bank, expected=409)
        participants = (await state())["roles"]
        for key in participants:
            await request("GET", prefix + "/agreement", headers=borrower, expected=409)
            from tools.preview_agreement import ink
            invitation = next(r for r in (await request("GET","/participation",headers=participant)).json()
                              if r["id"]==ref and r["key"]==key)
            assert invitation["can_sign"] and invitation["sharing_terms"]
            await act("Code", key, participant)
            await act("Sign", key, participant, consent=True, password=password, code=codes[-1],
                      share_agreement=False, expected=409)
            await act("Sign", key, participant, consent=True, password=password, code=codes[-1],
                      share_agreement=True, signature="data:image/png;base64," + base64.b64encode(ink()).decode())
            assert "signature_png" not in (await state())["roles"][key]
        draft = (await request("GET", prefix + "/agreement", headers=borrower)).json()["agreement"]
        await request(
            "POST",
            prefix + "/agreement/sign",
            headers=borrower,
            json=dict(
                consent_checkbox=True,
                consent_text_acknowledged="I agree to these loan terms.",
                signature_png="data:image/png;base64," + file,
            ),
        )
        payout = "/admin/disbursements/" + ref
        if (await state())["pending"]:
            await request("POST", payout, headers=officer, expected=409)
        if config["collateral"]:
            await act("Lien", who=officer, expected=409)
            for key in assets:
                await move("Register", key, label="Security reference")
            await act("Lien", who=officer)
        await request("POST", payout, headers=officer, expected=409)
        instruments = "/instruments/" + ref
        panel = "/admin" + instruments
        selected = ["note", "debit", "standing"] if product == "WEDDING" else []
        parent = await request("GET", prefix + "/agreement/download", headers=borrower)
        issue = dict(selected=selected, confirmed=True, reference="Sanction 002", **officer_signature(parent, png))
        await request("POST", panel, headers=officer, json=dict(issue, password="wrong"), expected=409)
        await request("POST", panel, headers=officer, json=issue)
        await request("POST", panel, headers=officer, json=issue, expected=409)
        checklist = (await request("GET", panel, headers=officer)).json()
        final = await request("GET", prefix + "/agreement/download", headers=borrower)
        assert final.headers["X-Content-SHA256"] == checklist["final_sha256"] != issue["borrower_sha256"]
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(final.content)
        from app.services.loan_documents import HEADINGS
        assert len(doc) == 30
        assert len(HEADINGS) == 21
        for i, title in enumerate(HEADINGS):
            page = doc[1 + (i + 1)//2]
            assert title.lower() in " ".join(page.get_textpage().get_text_range().lower().split())
        assert len(list(doc[11].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))) == 2
        admin_copy = await request("GET", f"/admin/applications/{ref}/agreement/download", headers=officer)
        assert admin_copy.content == final.content
        attachments = {doc.get_attachment(i).get_name():bytes(doc.get_attachment(i).get_data())
                       for i in range(doc.count_attachments())}
        assert all(value == png for name,value in attachments.items() if name.endswith(".png"))
        assert "loan-purpose.png" in attachments
        if assets:
            for suffix in ("-valuation.png","-extra-1.png","-extra-2.png","-assay.png","-inspection.png"):
                assert any(name.endswith(suffix) for name in attachments), suffix
            assert any("-receipt-" in name for name in attachments)
            assert "REG-TEST" in draft["agreement_text"]
        if participants:
            assert "****4567" in draft["agreement_text"] and "****123A" in draft["agreement_text"]
            assert len(list(doc[6].get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]))) == len(participants)
            for key in participants:
                stem = "owner-01" if key.endswith("-owner") else key
                if key.endswith("-owner"):
                    stem = next(name.split("-identity")[0] for name in attachments if name.startswith("owner-"))
                assert stem+"-identity.png" in attachments and stem+"-income.png" in attachments
        else:
            assert not any("-identity" in name for name in attachments)
        doc.close()
        if selected:
            assert {item["kind"] for item in checklist["entries"]} == {*selected, "guarantee"}
        for item in checklist["entries"]:
            key = item["kind"]
            endpoint = instruments + "/" + key
            signer = participant if key == "guarantee" else borrower
            other_actor = borrower if key == "guarantee" else participant
            for attempt in range(2 if key == "note" else 1):
                challenge = dict(action="Code", digest=item["digest"], revision=attempt+1)
                await request("POST", endpoint, headers=other_actor, json=challenge, expected=403)
                await request("POST", endpoint, headers=signer, json=challenge)
                signature = dict(challenge, action="Sign", password=password, consent=True,
                                 signature="data:image/png;base64," + file, code=codes[-1])
                await request("POST", endpoint, headers=signer, json=dict(signature, consent=False), expected=409)
                await request("POST", endpoint, headers=signer, json=dict(signature, code="bad"), expected=409)
                await request("POST", endpoint, headers=signer, json=signature)
                await request("POST", endpoint, headers=signer, json=signature, expected=409)
                await request("POST", payout, headers=officer, expected=409)
                signed = await request("GET", endpoint+"/pdf", headers=signer)
                await request("GET", endpoint+"/pdf", headers=other_actor, expected=403)
                copy = await request("GET", "/admin"+endpoint+"/pdf", headers=officer)
                assert signed.content == copy.content and signed.content.startswith(b"%PDF-")
                review = dict(revision=attempt+1, sha256=copy.headers["X-Content-SHA256"], checked=True,
                              decision="Return" if key=="note" and not attempt else "Verify", note="Evidence ref 123")
                await request("POST", "/admin"+endpoint, headers=officer, json=dict(review, sha256="stale"), expected=409)
                await request("POST", "/admin"+endpoint, headers=officer, json=review)
                await request("POST", "/admin"+endpoint, headers=officer, json=review, expected=409)
        await request("POST", payout, headers=officer)
        if product == "VEHICLE":
            await act("Registration", file=file)
            await act("Verified", "registration", officer)
        await act("Release", who=officer, consent=True, expected=409)
        schedule = (await request("GET", "/repayments/me", headers=borrower)).json()
        for item in schedule if isinstance(schedule, list) else schedule["repayments"]:
            if item["application_id"] == ref:
                await request(
                    "POST",
                    "/repayments/pay",
                    headers=borrower,
                    json=dict(repayment_id=item["id"], payment_method="UPI"),
                )
        await act("Clearance", who=officer)
        if assets:
            from app.services import custody_reminders
            from uuid import UUID
            sent=[]
            monkeypatch.setattr(custody_reminders,"deliver",lambda address,message:sent.append(message))
            async with custody_reminders.database.AsyncSessionLocal() as db:
                for expected in (1,0):
                    result=await custody_reminders.run(db,apply=True,send_email=True,only=UUID(ref))
                    assert result["queued"]==result["recorded"]==expected
                assert not sent
                from app.services.mail_queue import process_one
                assert await process_one(db, custody_reminders.deliver)
                await db.commit()
                assert not await process_one(db, custody_reminders.deliver)
            assert len(sent)==1
            await act("Release", who=officer, consent=True, expected=409)
            await appointment(True)
            for key in assets:
                await move("Satisfy", key)
            for item, record in (await state())["custody"]["items"].items():
                if not record["retained"]:
                    continue
                if assets[record["asset"]]["kind"] != "Gold":
                    await move("Incident", item)
                    await move("Return", item, expected=409)
                    await move("Remedy", item)
                if product == "VEHICLE":
                    await move("Return", item, expected=409)
                    await move("Return", item, file=file)
                    await move("Verify heir", item, expected=409)
                    await move("Verify heir", item, reviewer)
                    proof = (await state())["files"][item + "-handover"]
                    await request("GET", centre + "/files/" + proof, headers=borrower, expected=404)
                    continue
                await move("Return", item)
                await act("Release", who=officer, consent=True, expected=409)
                await move("Acknowledge return", item, borrower)
            await move("Delay", next(iter(assets)), bank_delay=True)
            await move("Compensation", next(iter(assets)), label="5000")
        await act("Release", who=officer, consent=True)
        await request("GET", centre + "/print/release", headers=borrower)
        assert (await state())["released"]
        await request("GET", path + "/no-dues", headers=participant, expected=404)
        assert (await request("GET", path + "/no-dues", headers=borrower)).content.startswith(b"%PDF-")


async def check_portals(client, customer, other, admin, example, png):
    """Serve compiled SPAs in fresh Chromium contexts, routing HTTP to the isolated ASGI app."""
    import json
    from urllib.parse import urlsplit
    from playwright.async_api import async_playwright

    root = Path(__file__).resolve().parents[2] / "frontend"
    loans = (await client.get("/loan-applications", headers=customer)).json()
    async with async_playwright() as engine:
        browser = await engine.chromium.launch(channel=os.getenv("TEST_BROWSER", "chrome"))
        errors = []

        async def page_for(portal, headers, url):
            page = await browser.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.set_default_timeout(90000)
            folder = root / portal / "dist"

            async def route(r):
                req = r.request
                u = urlsplit(req.url)
                if u.hostname == "portal.test":
                    path = (
                        folder / u.path.lstrip("/")
                        if u.path.startswith("/assets/")
                        else folder / "index.html"
                    )
                    return await r.fulfill(path=path)
                if u.hostname not in ("localhost", "127.0.0.1"):
                    return await r.abort()
                cors = {
                    "access-control-allow-origin": "http://portal.test",
                    "access-control-allow-headers": "*",
                    "access-control-allow-methods": "*",
                }
                if req.method == "OPTIONS":
                    return await r.fulfill(status=204, headers=cors)
                response = await client.request(
                    req.method,
                    u.path + "?" + u.query,
                    content=req.post_data_buffer,
                    headers={
                        k: v
                        for k, v in req.headers.items()
                        if k in ("authorization", "content-type", "idempotency-key")
                    },
                )
                await r.fulfill(
                    status=response.status_code,
                    headers=cors,
                    body=response.content,
                    content_type=response.headers.get("content-type", "application/json"),
                )

            await page.route("**/*", route)
            token = headers["Authorization"].split()[1]
            values = (
                {"user_id": "fixture", "access_token": token}
                if portal == "customer"
                else {"adminLoggedIn": "true", "admin_token": token}
            )
            await page.add_init_script("Object.assign(localStorage," + json.dumps(values) + ")")
            await page.goto("http://portal.test" + url)
            return page

        page = await page_for("customer", customer, "/dashboard?section=apply")
        await page.get_by_text("Funding details", exact=True).wait_for()
        for loan in loans:
            if not loan.get("underwriting"):
                continue
            await (
                page.locator("select")
                .filter(has=page.locator("option[value=PERSONAL]"))
                .first.select_option(loan["loan_purpose"])
            )
        await (
            page.locator("select")
            .filter(has=page.locator("option[value=Married]"))
            .first.select_option("Married")
        )
        await page.get_by_label("Would you like to add your spouse?").select_option("yes")
        await page.get_by_label("Spouse role").select_option("guarantor")
        await page.get_by_label("Would you like to add your spouse?").select_option("no")
        assert await page.get_by_label("Borrowing arrangement").input_value() == "individual"
        await page.get_by_text("Save draft", exact=True).click()
        await page.get_by_text("Draft saved to your account.", exact=True).wait_for()
        await page.get_by_text("Resume saved draft", exact=True).click()
        await page.get_by_text("Saved draft restored.", exact=False).wait_for()
        await page.close()
        fixture = dict(
            example,
            joint_requested=False,
            loan_amount=100000,
            loan_purpose="PERSONAL",
            intake={
                "details": {
                    "Expense category": "Fixture",
                    "#Budget": "120000",
                    "#Savings": "0",
                    "#Other contributions": "0",
                }
            },
        )
        fresh = (
            await client.post("/loan-application?receipt_only=true", headers=customer, json=fixture)
        ).json()["id"]
        page = await page_for("customer", customer, "/dashboard")
        await page.get_by_text("My applications →", exact=True).click()
        await (
            page.get_by_role("row")
            .filter(has_text=fresh[:8].upper())
            .get_by_role("button", name="View", exact=True)
            .click()
        )
        await page.get_by_text("Application checks", exact=True).wait_for()
        await page.get_by_label("Expense estimate", exact=False).set_input_files(
            {"name": "estimate.png", "mimeType": "image/png", "buffer": png}
        )
        await page.get_by_role("button", name="Submit evidence").click()
        await page.get_by_text("Submitted ·", exact=False).first.wait_for()
        await page.close()
        page = await page_for("admin", admin, "/loans/" + fresh)
        await page.get_by_label("Verify reason", exact=True).fill("Checked estimate")
        await page.get_by_role("button", name="Verify", exact=True).click()
        await page.get_by_text("Ready for preliminary decision", exact=False).wait_for()
        await page.close()
        page = await page_for("customer", other, "/dashboard")
        await page.get_by_text("Released", exact=True).first.wait_for()
        await page.close()
        page = await page_for("admin", admin, "/loans")
        await page.get_by_text("Branch appointments and custody", exact=False).first.click()
        await page.get_by_text("Manage branches and holiday calendars").click()
        await page.get_by_text("MAIN · Edit").wait_for()
        await page.close()
        async def check_agreement_viewer(page):
            await page.get_by_role("button", name="Preview agreement", exact=True).first.click()
            viewer = page.get_by_role("dialog", name="Loan agreement", exact=True)
            await viewer.get_by_label("Page number", exact=True).select_option("12", timeout=20000)
            await viewer.locator(".la-stage canvas").first.wait_for()
            async with page.expect_download() as attachment:
                await viewer.get_by_label("Download attachment").select_option("loan-purpose.png")
            assert (await (await attachment.value).path()).read_bytes() == png
            dropdown = viewer.get_by_label("Download attachment")
            names = await dropdown.locator("option").all_text_contents()
            for suffix in ("-identity.png", "-income.png", "-valuation.png", "-extra-1.png",
                           "-inspection.png", "-assay.png"):
                filename = next(n for n in names if n.endswith(suffix))
                async with page.expect_download() as original:
                    await dropdown.select_option(filename)
                assert (await (await original.value).path()).read_bytes() == png
            async with page.expect_download() as agreement_file:
                await viewer.get_by_role("button", name="Download PDF").click()
            data = (await (await agreement_file.value).path()).read_bytes()
            await viewer.get_by_role("button", name="Close agreement").click()
            return data

        home = next(x for x in loans if x["loan_purpose"] == "HOME")
        page = await page_for("customer", customer, "/dashboard")
        await page.get_by_text("My applications →", exact=True).click()
        await (
            page.get_by_role("row")
            .filter(has_text=home["tracking_id"])
            .get_by_role("button", name="View", exact=True)
            .click()
        )
        modal = page.get_by_role("dialog", name="Application details")
        await modal.get_by_role("button", name="Application", exact=True).click()
        await modal.get_by_text("Original funding request").wait_for()
        await modal.get_by_role("button", name="Documents", exact=True).click()
        await modal.get_by_text("Borrower and lender signed", exact=False).first.wait_for()
        await modal.get_by_text("Assay certificate", exact=True).wait_for()
        async with page.expect_response(lambda r: r.request.method == "GET" and "/files/" in r.url) as preview:
            await modal.get_by_text("Preview", exact=True).first.click()
        download = await preview.value
        assert download.status == 200, (download.status, (await download.body())[:120])
        # Chromium may omit intercepted response bodies. Verify the displayed blob itself.
        assert download.headers["content-type"] == "image/png"
        image = modal.get_by_alt_text("Uploaded document")
        await image.wait_for(state="attached")
        displayed = await image.evaluate("""async img => {
            await img.decode();
            if (!img.naturalWidth) throw Error("Broken document image");
            return Array.from(new Uint8Array(await (await fetch(img.src)).arrayBuffer()));
        }""")
        assert bytes(displayed) == png
        await modal.get_by_role("button", name="Close preview", exact=True).click()
        await image.wait_for(state="detached")
        await modal.get_by_role("button", name="Branch & custody").click()
        await modal.get_by_text("Return confirmed", exact=False).first.wait_for()
        async with page.expect_download() as receipt:
            await modal.get_by_text("Download custody receipt").first.click()
        assert (await (await receipt.value).path()).read_bytes().startswith(b"%PDF-")
        records = modal.get_by_role("navigation", name="Loan records")
        assert await records.count() == 1, "Background sync duplicated the loan record panel"
        await records.get_by_role("button", name="Payments", exact=True).click()
        await modal.get_by_text("EMI 12 ·", exact=False).first.wait_for()
        await modal.get_by_role("button", name="Documents", exact=True).click()
        borrower_packet = await check_agreement_viewer(page)
        await page.close()
        for loan in loans:
            if loan.get("lifecycle_status") != "CLOSED" or not loan.get("underwriting"):
                continue
            page = await page_for("admin", admin, "/loans/" + loan["id"])
            await page.get_by_text("Underwriting review", exact=True).wait_for()
            await page.get_by_text("Both parties signed", exact=False).first.wait_for()
            if loan["id"] == home["id"]:
                assert await check_agreement_viewer(page) == borrower_packet
            await page.get_by_text("All checks complete", exact=True).wait_for()
            await page.get_by_text("Branch verification and return", exact=True).wait_for()
            await page.close()
        await browser.close()
        assert not errors, errors


async def check_catalog(request, customer, other, admin, reviewer):
    from app.services.catalog import today
    from datetime import timedelta

    async def public():
        response = await request("GET", "/catalog")
        assert "no-store" in response.headers["cache-control"]
        return {item["id"]: item for item in response.json()}

    from unittest.mock import patch
    from types import SimpleNamespace

    listed = await public()
    imported = [
        r for r in (await request("GET", "/admin/catalog", headers=admin)).json() if r["editor_id"] is None
    ]
    assert len(imported) == 39
    assert {r.get("support_type") for r in imported} >= {"CSIS", "PMVL"}
    with patch("app.core.runtime.settings", SimpleNamespace(environment="production")):
        assert not {r["id"] for r in imported}.intersection(await public())
    assert (
        len(
            (await request("GET", "/admin/catalog/" + imported[0]["id"] + "/history", headers=admin)).json()
        )
        == 1
    )
    assert all("editor_id" not in row for row in listed.values())
    await request("GET", "/admin/catalog", headers=customer, expected=403)
    product = dict(
        title="Fixture",
        kind="scheme",
        purpose="EDUCATION",
        category="Students",
        description="For testing",
        benefit="Interest support",
        source_url="https://pmvidyalaxmi.co.in/",
        valid_until=(today() + timedelta(days=5)).isoformat(),
    )
    draft = (await request("POST", "/admin/catalog", headers=admin, json=product)).json()
    key = draft["id"]
    path = "/admin/catalog/" + key
    assert key not in await public()
    publish = dict(version=1, status="PUBLISHED")
    await request("POST", path + "/status", headers=admin, json=publish, expected=403)
    await request("POST", path + "/status", headers=reviewer, json=publish)
    assert (await public())[key]["version"] == 2
    await request("PUT", path, headers=admin, json=dict(product, version=1), expected=409)
    track = dict(entry_id=key, version=2, consent=True)
    await request("POST", "/claims", headers=customer, json=dict(track, consent=False), expected=422)
    row = (await request("POST", "/claims", headers=customer, json=track)).json()
    assert row == (await request("POST", "/claims", headers=customer, json=track)).json()
    assert (await request("GET", "/claims", headers=other)).json() == []
    claim_path = "/claims/" + row["id"]
    await request("DELETE", claim_path, headers=other, expected=404)
    progress = dict(status="REVIEWING", updated_at=row["updated_at"], note="Checking records")
    await request("PUT", "/admin" + claim_path, headers=admin, json=progress)
    await request("PUT", "/admin" + claim_path, headers=admin, json=progress, expected=409)
    assert (await request("GET", "/claims", headers=customer)).json()[0]["status"] == "REVIEWING"
    await request("DELETE", claim_path, headers=customer)
    assert (await request("GET", "/admin/claims", headers=admin)).json()[0]["status"] == "WITHDRAWN"
    row = (await request("POST", "/claims", headers=other, json=track)).json()
    await request(
        "PUT",
        "/admin/claims/" + row["id"],
        headers=admin,
        json=dict(status="CREDITED", updated_at=row["updated_at"], note="Fixture evidence", amount=245.25),
    )
    assert (await request("GET", "/claims", headers=other)).json()[0]["amount"] == 245.25
    await request("POST", path + "/status", headers=admin, json=dict(status="SUSPENDED", version=2))
    assert key not in await public()
    assert any(
        e["target"] == key and e["action"] == "SUSPENDED"
        for e in (await request("GET", "/admin/catalog/audit", headers=reviewer)).json()
    )

    history = (await request("GET", path + "/history", headers=admin)).json()
    assert [r["revision"]["version"] for r in history] == [3, 2, 1]
    bank = dict(product, kind="bank", rate=7.25)
    await request(
        "POST",
        "/admin/catalog",
        headers=admin,
        json=dict(bank, valid_until=(today() + timedelta(days=35)).isoformat()),
        expected=422,
    )
    bank_id = (await request("POST", "/admin/catalog", headers=admin, json=bank)).json()["id"]
    path = "/admin/catalog/" + bank_id
    await request("POST", path + "/status", headers=reviewer, json=publish)
    assert (await public())[bank_id]["rate"] == 7.25
    await request("PUT", path, headers=admin, json=dict(bank, version=2, rate=7.5))
    assert bank_id not in await public()
    await request("POST", path + "/status", headers=reviewer, json=dict(publish, version=3))
    assert (await public())[bank_id]["rate"] == 7.5
    await request(
        "POST", "/claims", headers=other, json=dict(track, entry_id=bank_id, version=4), expected=409
    )
    await request("GET", path + "/history", headers=other, expected=403)


