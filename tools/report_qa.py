"""Local synthetic generator benchmark and QA export. Run in a fresh process."""
import argparse
import hashlib
import importlib.util
import json
import statistics
import sys
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "report-qa"
SOURCE = ROOT / "backend/app/services/report_generator.py"
OLD = "55835545201D5F2962C1E3AFB2C450429AD59E7428F579ED262AF37C637A6FAB"


def fixture():
    principal, months, income, debt = 500000, 36, 85000, 7500
    r = Decimal("12") / 1200
    def money(x):
        return x.quantize(Decimal(".01"), rounding=ROUND_HALF_UP)
    emi = money(principal * r / (1 - (1+r)**-months))
    balance = Decimal(principal)
    interest = Decimal(0)
    for month in range(months):
        charge = money(balance * r)
        interest += charge
        balance -= emi - charge if month < months-1 else balance
    created = datetime(2026, 1, 12, tzinfo=timezone.utc)
    app = SimpleNamespace(
        id="00000000-0000-4000-8000-000000000001", tracking_id="QA-2026-001",
        full_name="Asha Sample", first_name="Asha", last_name="Sample",
        customer_id="QA-C001", mobile_number="0000000000", email="asha@example.invalid",
        date_of_birth=date(1994, 1, 1), age=32, gender="Female",
        address="12 Sample Road, Bengaluru, Karnataka", employment_status="Salaried",
        monthly_income=income, loan_amount=principal, loan_duration=months,
        loan_purpose="Education", kyc_verified=True, status="APPROVED",
        debt=debt, created_at=created)
    result = dict(
        loan_details=dict(amount=principal, duration_years=months / 12),
        emi=dict(monthly=float(emi), total_interest=float(interest),
                 total_repayment=float(principal+interest)),
        interest_rate=dict(annual=12), decision="APPROVED", approval_probability=82,
        credit_score=dict(score=768, rating="Good"),
        income_analysis=dict(monthly_income=income, emi_to_income_ratio=float(emi)*100/income,
                             debt_to_income_ratio=(float(emi)+debt)*100/income),
        explanations=[
            dict(factor=f, impact="positive" if v>0 else "negative", shap_value=v, description=d)
            for f,v,d in [("Credit history", .34, "A strong credit score supports the application."),
                          ("Income stability", .22, "Regular salary supports monthly payments."),
                          ("Existing debt", -.14, "Existing obligations reduce available income.")]],
        debt=debt, created_at=created.isoformat(),
        risk=dict(credit=78, income=85, debt=72, emi=80, overall=82),
        risk_basis=dict(credit="Credit score of 768", income="Regular salary",
                        debt="Existing monthly obligations", emi="EMI relative to income",
                        overall="Model assessment"),
        terms={"Processing fees": "See the fee schedule in the offer.",
               "Prepayment": "Review the prepayment provisions before signing."})
    return app, result


def benchmark(source, label):
    digest = hashlib.sha256(source.read_bytes()).hexdigest().upper()
    sys.path.insert(0, str(ROOT / "backend"))
    inputs = [fixture() for _ in range(6)]
    start = perf_counter()
    spec = importlib.util.spec_from_file_location("app.services.report_generator", source)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    imported = perf_counter() - start
    times = []
    for args in inputs:
        t = perf_counter()
        data = bytes(module.generate_loan_report_pdf(*args))
        times.append(perf_counter()-t)
        assert data.startswith(b"%PDF-")
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(data) as pdf:
        pages = len(pdf)
    metrics = dict(source_sha256=digest, pages=pages, bytes=len(data),
                   import_s=imported, first_render_s=times[0], cold_s=imported+times[0],
                   warm_s=times[1:], warm_median_s=statistics.median(times[1:]),
                   pdf_sha256=hashlib.sha256(data).hexdigest())
    QA.mkdir(exist_ok=True)
    report = json.dumps(metrics, indent=2)
    print(label, report, flush=True)
    (QA / (label+".json")).write_text(report, encoding="utf8")
    return data


def export(data):
    import pypdfium2 as pdfium
    from PIL import Image
    from zipfile import ZipFile
    with pdfium.PdfDocument(data) as pdf:
        sheet = Image.new("RGB", (4*316, ((len(pdf)+3)//4)*448), "#c6c8cd")
        paths = []
        for i in range(len(pdf)):
            page = pdf[i]
            w,h = page.get_size()
            assert abs(w-595.28)<1 and abs(h-841.89)<1, (i+1,w,h)
            txt = page.get_textpage()
            assert txt.count_chars()>0, f"Page {i+1} has no searchable text"
            txt.close()
            bitmap = page.render(scale=300/72)
            image = bitmap.to_pil()
            assert abs(image.width-2480)<=2 and abs(image.height-3508)<=2
            path = QA / f"{i+1:02}.png"
            image.save(path, dpi=(300,300), compress_level=3)
            image.thumbnail((304,430))
            sheet.paste(image, (i%4*316+6,i//4*448+9))
            image.close()
            bitmap.close()
            page.close()
            paths.append(path)
        sheet.save(QA / "overview.png")
        sheet.close()
    (ROOT / "Loan-Report-Preview.pdf").write_bytes(data)
    archive = ROOT / "report-qa.zip"
    with ZipFile(archive, "w") as z:
        for path in paths:
            z.write(path, path.name)
    with ZipFile(archive) as z:
        assert z.testzip() is None and len(z.namelist()) == len(paths)
    print(f"Verified {len(paths)} PNGs in {archive}")


if __name__ == "__main__":
    from time import sleep
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", type=Path, help="Path to the saved original generator")
    parser.add_argument("--wait", type=int, default=0, help="Seconds to wait for a changed generator")
    args = parser.parse_args()
    if args.baseline:
        benchmark(args.baseline, "old")
    else:
        deadline = perf_counter() + args.wait
        while hashlib.sha256(SOURCE.read_bytes()).hexdigest().upper() == OLD:
            if perf_counter() >= deadline:
                parser.error("Original generator still installed. Retry after the redesign is saved.")
            sleep(2)
        export(benchmark(SOURCE, "new"))

