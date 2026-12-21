"""Print layouts shared by loan reports, v4 agreements and signed instruments."""
from datetime import datetime, timezone
from io import BytesIO
from fpdf import FPDF
from fpdf.enums import MethodReturnValue

NAVY = (7, 24, 39)
BLUE = (11, 38, 58)
TEAL = (0, 111, 103)
MINT = (35, 215, 191)
SOFT = (235, 247, 245)
PALE = (242, 246, 248)
LINE = (210, 222, 226)
SLATE = (72, 96, 111)
WHITE = (255, 255, 255)

HEADINGS = [
    "Agreement identification", "Lender and borrower information", "Loan purpose and sanction details",
    "Key Facts Statement", "Interest rate and APR", "Fees, charges and taxes", "Disbursement conditions",
    "EMI repayment schedule", "Co-applicant obligations", "Guarantor and surety obligations",
    "Collateral and security details", "Original document custody", "Insurance requirements",
    "Prepayment and foreclosure", "Default and recovery procedures", "Privacy and information sharing",
    "Grievance redressal", "Loan closure and collateral release", "Legal-heir provisions",
    "Declarations and consent", "Signatures and verification",
]


def clean(value):
    return str(value).replace("₹", "INR ").replace("–", "-").replace("’", "'").encode(
        "latin1", "backslashreplace").decode("latin1")


def cash(v):
    return f"INR {v:,.2f}" if v is not None else "Unavailable"


class Folio(FPDF):
    def __init__(self, label, ref, status):
        super().__init__()
        self.set_auto_page_break(False)
        self.set_margins(16, 16, 16)
        self.label, self.ref, self.status = label, str(ref), status
        self.set_title(label + " | " + self.ref)
        self.set_author("LoanAdvisor Financial Services")
        self.alias_nb_pages()

    def box(self, x, y, w, h, color):
        self.set_fill_color(*color)
        self.rect(x, y, w, h, "F")

    def put(self, x, y, value, size=10, color=NAVY, bold=False, width=178, serif=False, right=False):
        value = clean(value).replace("\n", " ")
        self.set_font("Times" if serif else "Helvetica", "B" if bold else "", size)
        while self.get_string_width(value) > width and size > 7:
            size -= .5
            self.set_font_size(size)
        if self.get_string_width(value) > width:
            raise ValueError("Document label exceeds column width")
        self.set_text_color(*color)
        self.text(x - self.get_string_width(value) if right else x, y, value)

    def header(self):
        self.box(0, 0, 210, 28, NAVY)
        self.box(16, 8, 12, 12, MINT)
        self.put(18, 16, "LA", 13, NAVY, True)
        self.put(32, 14, "LoanAdvisor", 15, WHITE, True)
        self.put(32, 20, "F I N A N C I A L    S E R V I C E S", 6.5, MINT)
        self.put(194, 13, self.label.upper(), 9, WHITE, True, 92, right=True)
        self.put(194, 20, self.status.upper(), 8, MINT, True, 92, right=True)

    def footer(self):
        self.box(16, 275, 178, .35, LINE)
        self.put(16, 281, "PRIVATE    /    " + self.ref, 8, SLATE, width=140)
        self.set_xy(145, 277)
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(*TEAL)
        self.cell(49, 6, f"{self.page_no():02}   /   {{nb}}", align="R")

    def start(self, kicker, title):
        self.add_page()
        self.put(16, 42, kicker.upper(), 9, TEAL, True)
        self.put(16, 57, title, 26, NAVY, True, serif=True)
        self.box(16, 63, 12, 1, TEAL)
        self.box(28, 63, 166, .3, LINE)
        self.set_y(71)

    def strip(self, pairs):
        y = self.get_y()
        w = 178 / len(pairs)
        for i, (label, val) in enumerate(pairs):
            x = 16 + i*w
            self.box(x, y, w-.5, 24, BLUE)
            self.put(x+4, y+8, label.upper(), 7.5, MINT, True, w-7)
            self.put(x+4, y+18, val, 13, WHITE, True, w-7)
        self.set_y(y+32)

    def paragraph(self, body, size=11, shade=False):
        self.set_font("Helvetica", "", size)
        self.set_text_color(*BLUE)
        y = self.get_y()
        pad = 5 if shade else 0
        self.set_xy(16+pad, y+pad)
        args = (178-2*pad, size*.54, clean(body))
        h = self.multi_cell(*args, dry_run=True, output=MethodReturnValue.HEIGHT)
        if shade:
            self.box(16, y, 178, h+2*pad, SOFT)
            self.box(16, y, 1, h+2*pad, TEAL)
        self.multi_cell(*args, align="L")
        self.set_y(y+h+2*pad+6)

    def heading(self, title):
        self.put(16, self.get_y()+4, title.upper(), 8.5, TEAL, True)
        self.ln(9)

    def table(self, rows, step=10):
        for i, (key, value) in enumerate(rows):
            y = self.get_y()
            self.box(16, y, 178, step, PALE if i % 2 == 0 else WHITE)
            self.put(20, y+step*.64, key, 9, SLATE, width=107)
            self.put(190, y+step*.64, value, 10, BLUE, True, 61, right=True)
            self.ln(step)
        self.ln(6)

    def signature(self, signature, stamp, label):
        y = max(self.get_y(), 207)
        self.box(16, y, 178, 49, PALE)
        self.put(21, y+8, label, 9, TEAL, True)
        if signature:
            self.image(BytesIO(signature), x=21, y=y+11, w=72, h=27, keep_aspect_ratio=True)
        self.box(21, y+39, 75, .3, SLATE)
        self.put(21, y+45, "Drawn signature" if signature else "Awaiting separate consent", 8, SLATE)
        self.put(106, y+18, "RECORDED AT" if signature else "STATUS", 8, TEAL, True)
        self.put(106, y+26, stamp if signature else "Unsigned draft", 9, BLUE, True, 83)
        self.set_y(y+49)

    def check(self):
        if self.get_y() > 272:
            raise ValueError(f"Content exceeds printable area on page {self.page_no()}")


def related_sections(titles, first):
    return {
        2: ("Capacity and authority", "Execution record", "Signatures and verification"),
        3: ("Sanction and permitted use", "Application and addenda", "End-use evidence"),
        4: ("Key Facts Statement (KFS)", "Charge and tax schedule", "APR calculation and review"),
        5: ("Interest and annual cost", "Rate resets and repayment changes", "APR calculation and review"),
        6: ("Charge and tax schedule", "Key Facts Statement (KFS)", "Disbursement conditions"),
        7: ("Conditions before disbursement", "Drawdown and disbursement", "Application and addenda"),
        8: (titles[first-1], "Standing instruction", "Debit authorisation"),
        9: ("Capacity and authority", "Co-borrowers and guarantees", "Joint repayment undertaking"),
        10: ("Co-borrowers and guarantees", "Events of default and cure", "Guarantee and surety"),
        11: ("Security and document custody", "Collateral schedule 1", "Owner consent 1"),
        12: ("Custody record 1.1", "Security and document custody", "Loan closure and collateral release"),
        13: ("Inspection and insurance", "Charge and tax schedule", "Collateral and security details"),
        14: ("Payment allocation and prepayment", "Changes, disputes and closure", "Charge and tax schedule"),
        15: ("Events of default and cure", "Overdue and SMA illustration", "Partial payment and NPA upgrade"),
        16: ("Communications and disclosures", "Assignment and servicing", "Instructions for notices and records"),
        17: ("Complaints and servicing", "Changes, disputes and closure", "Instructions for notices and records"),
        18: ("Changes, disputes and closure", "Security and document custody", "Legal-heir provisions"),
        19: ("Original document custody", "Execution record", "Complaints and servicing"),
        20: ("Representations and reporting", "Execution record", "Signatures and verification"),
    }


def agreement_pdf(a, signature, files=(), counter=None):
    from app.services import pdf_client
    if pdf_client.enabled():
        return pdf_client.agreement_job(a, signature, files, counter)
    return render_local_agreement(a, signature, files, counter)


def render_local_agreement(a, signature, files=(), counter=None):
    if getattr(a, "agreement_version", None) in ("v4.2", "v4.3"):
        from app.services.agreement_compact import render
        return render(a, signature, files, counter)
    if getattr(a, "agreement_version", None) == "v4.1":
        from app.services.agreement_design import render
        return render(a, signature, files, counter)
    pages = [s.split("\n\n", 2) for s in a.agreement_summary.split("\f")]
    if len(pages) <= 24 or [p[0] for p in pages[:21]] != HEADINGS:
        raise ValueError("Incomplete agreement")
    p = Folio("Term loan agreement   /   v4.0", a.id, "Both parties signed" if counter else "Borrower signed" if signature else "Draft for review")
    for name, _, mime, data in files:
        p.embed_file(bytes=data, basename=name, mime_type=mime)
    titles = [part[0] for part in pages]
    kfs = titles.index("Key Facts Statement (KFS)") + 1
    first = next(i for i, t in enumerate(titles, 1) if t.startswith("Amortization"))
    facts = dict(line.split(": ", 1) for line in pages[kfs-1][1].splitlines() if ": " in line)
    links = related_sections(titles, first)
    for n, (title, body, review) in enumerate(pages, 1):
        group = "Agreement" if n <= 21 else "Instructions" if n <= 24 else "Term loan clauses" if n < kfs else "Annexures"
        p.start(f"{group}    /    {n:02}", title)
        if n == 1:
            p.strip([("Principal", cash(a.loan_amount)), ("Annual interest", f"{a.interest_rate:g}%"),
                     ("Tenure", f"{a.tenure_months} months"), ("Monthly EMI", cash(a.emi_amount))])
            p.paragraph(body, 10)
            p.heading("Loan agreement   /   Contents")
            y = p.get_y()
            for j, t in enumerate(HEADINGS):
                x, top = 16 + 91*(j//11), y+(j%11)*8.2
                p.box(x, top, 87, 8, PALE)
                p.put(x+2, top+5.4, f"{j+1:02}", 8, TEAL, True)
                p.put(x+10, top+5.4, t, 9, BLUE, width=76)
            p.set_y(y+95)
            p.paragraph(f"Instructions p. 22    /    Term clauses p. 25    /    KFS p. {kfs}    /    EMI table p. {first}\n"
                        "Read the entire packet before signing. Separate instruments require their own consent.", 9.5, True)
        elif title.startswith("Amortization"):
            for i, line in enumerate(body.splitlines()):
                y = p.get_y()
                p.box(16, y, 178, 9, BLUE if not i else PALE if i%2 else WHITE)
                for j, value in enumerate(line.split()):
                    p.put([34, 72, 111, 150, 191][j], y+6, value, 9,
                          WHITE if not i else NAVY, not i or j == 4, 17 if not j else 36, right=True)
                p.ln(9)
            p.ln(5)
            p.paragraph(review, 10, True)
        elif n == kfs:
            rows, notes = [], []
            for line in body.splitlines():
                if ": " in line:
                    rows.append(line.split(": ", 1))
                else:
                    notes.append(line)
            p.table(rows, 10)
            p.paragraph(" ".join(notes), 10)
            p.paragraph(review, 10, True)
        else:
            if n in (4, 5, 6, 7, 8):
                numbers = {4: [("Net proceeds", "Net disbursement (INR)"), ("Effective APR", "Effective APR")],
                           5: [("Effective APR", "Effective APR"), ("Interest (INR)", "Total interest (INR)")],
                           6: [("Fee (INR)", "Processing fee withheld (INR)"), ("Cost (INR)", "Total borrowing cost including fee (INR)")],
                           7: [("Gross (INR)", "Sanctioned principal (INR)"), ("Net (INR)", "Net disbursement (INR)")],
                           8: [("First EMI (INR)", "First instalment (INR)"), ("Final EMI (INR)", "Final instalment (INR)")]}
                p.strip([(label, facts[key]) for label, key in numbers[n]])
            p.heading("Terms" if n <= 21 else "Details")
            p.paragraph(body, 12 if n <= 21 else 10.5)
            p.heading("Review before signing" if n <= 21 else "Instructions")
            p.paragraph(review, 11 if n <= 21 else 10, True)
            if n == 21:
                y = max(177, p.get_y())
                for x, label, ink, stamp in (
                    (16, "BORROWER", signature, a.signed_at.isoformat() if signature else ""),
                    (106, "LENDER   /   " + (counter["officer"] if counter else "AUTHORISED OFFICER"),
                     counter["signature"] if counter else None, counter["stamp"] if counter else ""),
                ):
                    p.box(x, y, 88, 51, PALE)
                    p.put(x+4, y+8, label, 8, TEAL, True, 80)
                    if ink:
                        p.image(BytesIO(ink), x=x+4, y=y+10, w=78, h=25, keep_aspect_ratio=True)
                    p.box(x+4, y+37, 80, .3, SLATE)
                    p.put(x+4, y+45, stamp or "Signature pending", 8, BLUE, width=80)
                p.set_y(y+57)
                if counter:
                    p.heading("Borrower-signed original   /   SHA-256")
                    p.paragraph(counter["parent"], 9)
            elif n < 21 and p.get_y() < 215:
                p.set_y(max(180, p.get_y()+3))
                p.heading("References in this agreement")
                related = [(t, f"Page {titles.index(t)+1}") for t in links[n] if t in titles]
                if n in (3, 11, 12) and "Verified attachments 1" in titles:
                    related.append(("Attachment register", f"Page {titles.index('Verified attachments 1')+1}"))
                p.table(related, 9)
            elif title in ("Standing instruction", "Debit authorisation", "Demand promissory note", "Guarantee and surety"):
                p.paragraph("Reference form only. Check the separate signing record for the executed terms and officer review.", 9)
        p.check()
    return bytes(p.output())


def instrument_pdf(agreement, entry, signature):
    p = Folio("Independent instrument", agreement.id, "Signed copy   /   Review status in portal")
    p.start(f"Separate execution   /   Revision {entry['revision']}", entry["title"])
    p.paragraph(entry["name"], 12)
    p.table([("Capacity", entry["role"]),
             ("Application", str(agreement.application_id))])
    p.paragraph(entry["terms"], 10.5)
    p.paragraph("I have read and accept this instrument separately. Bank instructions require independent activation by the account bank.", 10, True)
    p.heading("Terms fingerprint   /   SHA-256")
    p.paragraph(entry["digest"], 9)
    p.signature(signature, entry["signed_at"], entry["role"].upper())
    p.check()
    return bytes(p.output())
