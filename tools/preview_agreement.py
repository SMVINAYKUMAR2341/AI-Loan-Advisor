"""Generate a synthetic, countersigned agreement without database access."""
import sys
from datetime import datetime, timezone
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

from PIL import Image, ImageDraw
from reportlab.pdfgen.canvas import Canvas

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "backend"))

from app.services.agreement_evidence import bind
from app.services.loan_documents import agreement_pdf
from app.term_packet import current_packet


def ink(officer=False):
    image = Image.new("RGB", (360, 90), "white")
    draw = ImageDraw.Draw(image)
    points = [(12,68),(82,13),(52,73),(102,44),(94,65),(177,24),(134,69),(339,41)]
    if officer:
        points = [(14,50),(117,14),(67,73),(181,21),(128,64),(229,36),(200,71),(340,52)]
    draw.line(points, fill="#1645de" if officer else "#121419", width=4)
    data = BytesIO()
    image.save(data, "PNG")
    return data.getvalue()


def evidence(label):
    data = BytesIO()
    pdf = Canvas(data, invariant=1)
    pdf.setTitle(label)
    pdf.setFont("Helvetica-Bold", 22)
    pdf.drawString(50, 750, label)
    pdf.setFont("Helvetica", 13)
    pdf.drawString(50, 700, "Synthetic document for preview only")
    pdf.drawString(50, 665, "Demo Borrower   /   Vehicle reference DEMO-001")
    pdf.save()
    return data.getvalue()


def sample(version="v4.3", detailed=False):
    case = {"roles": {"guarantor": {"name": "Demo Guarantor", "spouse": True, "signed": True, "share_agreement": True}},
            "assets": {"a": {"kind": "Vehicle", "owner": "Self"}},
            "reviews": {"guarantor": {"status": "Verified"}},
            "custody": {"items": {"i": {"asset": "a", "received": True}}}}
    a = SimpleNamespace(id=UUID(int=101), application_id=UUID(int=102),
                        agreement_version=version, loan_amount=100000, interest_rate=12,
                        tenure_months=36, emi_amount=3321.43, processing_fee=2000,
                        signed_at=datetime(2026, 10, 10, 9, tzinfo=timezone.utc))
    if detailed:
        stamp = "2026-10-10T08:10:00+00:00"
        case.update(amount=a.loan_amount, rate=a.interest_rate, months=a.tenure_months, emi=a.emi_amount,
                    files={key:True for key in ("a","a-valuation","a-extra-1","guarantor","guarantor-income")})
        case["roles"]["guarantor"].update(employment="Salaried", income=55000, debt=4000, signed=stamp,
                                           pan_last4="123X", aadhaar_last4="4321")
        case["assets"]["a"].update(owner_name="Demo Borrower", description="Demo vehicle",
                                    registration="TEST-001", chassis="DEMO-CHASSIS", engine="DEMO-ENGINE",
                                    value=165000, charges=0, financed=True)
        case["reviews"]["a"] = dict(status="Verified", value=150000, ownership=True, legal=True, at=stamp)
        case["custody"]["items"]["i"].update(received=stamp, receipt="DEMO-001", accepted=stamp,
                                               retained=True, label="Vehicle ownership record", pages=2)
        case["custody"]["inspections"] = {"a":dict(branch="Demo branch", at=stamp, findings="Vehicle inspected")}
    text, _ = current_packet("Demo Borrower", a.application_id, "VEHICLE", "Vehicle",
                             a.loan_amount, a.interest_rate, a.tenure_months,
                             a.emi_amount, a.processing_fee, case)
    if version != "v4.3":
        text = text.replace("Version 4.3", "Version " + version[1:], 1)
    files = [(name, label, "application/pdf", evidence(label)) for name, label in
             [("loan-purpose.pdf", "Vehicle quotation"), ("collateral-01.pdf", "Vehicle ownership")]]
    if detailed:
        for name,label in [("collateral-01-valuation","Valuation report"), ("collateral-01-extra-1","Registration"),
                           ("collateral-01-inspection","Inspection report"),("collateral-01-receipt-1","Custody receipt"),
                           ("guarantor-identity","Guarantor identity"),("guarantor-income","Guarantor income")]:
            files.append((name+".pdf",label,"application/pdf",evidence(label)))
        image = Image.new("RGB",(360,90),"white")
        ImageDraw.Draw(image).line([(25,70),(120,12),(80,65),(145,38),(130,70),(190,43),(315,50)],fill="navy",width=4)
        stream = BytesIO()
        image.save(stream,"PNG")
        files.append(("Signature / Guarantor",stamp,"inline/signature",stream.getvalue()))
    a.agreement_summary = bind(text, files)
    return a, files


def countersign(a, files, parent):
    counter = dict(officer="DEMO01", signature=ink(True), stamp="2026-10-10 10:00 UTC",
                   parent=sha256(parent).hexdigest())
    return agreement_pdf(a, ink(), files, counter)


if __name__ == "__main__":
    agreement, uploads = sample(detailed=True)
    signed = agreement_pdf(agreement, ink(), uploads)
    result = countersign(agreement, uploads, signed)
    output = ROOT / "Loan-Agreement-Preview.pdf"
    output.write_bytes(result)
    print(output, len(result), "bytes")
