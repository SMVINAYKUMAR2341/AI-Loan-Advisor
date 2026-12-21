"""Version 4.1 agreement. Section identifiers are independent of physical pages."""
from io import BytesIO

from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfdoc

from app.services.loan_documents import HEADINGS, related_sections
from app.services.report_layout import B, D, F, H, K, L, LOCK, P, R, T, Report, wrap
from app.services.report_math import rupees


class Agreement(Report):
    category = "TERM LOAN AGREEMENT    /    V4.1"
    cover_lines = ("Term", "Loan", "Agreement")
    closing = ("Your agreement", "and records", "Keep this document and its attachments confidential.")

    def embed(self, files):
        if not files:
            return
        names = []
        for name, _, mime, raw in sorted(files):
            stream = pdfdoc.PDFStream(pdfdoc.PDFDictionary({
                "Type": pdfdoc.PDFName("EmbeddedFile"),
                "Subtype": pdfdoc.PDFName(mime.replace("/", "#2F")),
                "Params": pdfdoc.PDFDictionary({"Size": len(raw)}),
            }), raw, filters=[])
            spec = pdfdoc.PDFDictionary({
                "Type": pdfdoc.PDFName("Filespec"), "F": pdfdoc.PDFString(name),
                "EF": pdfdoc.PDFDictionary({"F": self.c._doc.Reference(stream)}),
            })
            names.extend([pdfdoc.PDFString(name), self.c._doc.Reference(spec)])
        self.c._doc.Catalog.Names = pdfdoc.PDFDictionary({
            "EmbeddedFiles": pdfdoc.PDFDictionary({"Names": pdfdoc.PDFArray(names)})})

    def section(self, title, label, key):
        self.current = (title, "Continued")
        self.start()
        self.c.bookmarkPage(key)
        self.c.addOutlineEntry(title, key)
        self.text(L, 111, label.upper(), 11, "b", B)
        self.y = 124
        for line in wrap(title, R-L, 28, "b"):
            self.y += 33
            self.text(L, self.y, line, 28, "b", K)
        self.y += 23

    def page(self, title, subtitle):
        self.section(title, subtitle, f"continuation{self.count}")

    def contents(self):
        self.heading("Agreement sections")
        for i, title in enumerate(HEADINGS):
            x, y = L+258*(i//11), self.y+27*(i%11)
            self.text(x, y+15, f"{i+1:02}", 10, "b", B)
            self.text(x+22, y+15, title, 11, "m", K)
            self.line(x, y+23, x+242, y+23)
            self.c.linkRect("", f"s{i+1}", (x,H-y-23,x+242,H-y), relative=0, thickness=0)
        self.y += 311
        self.para("Instructions, term clauses, financial schedules and applicable annexures follow section 21.", 12)

    def signatures(self, a, signature, counter):
        self.ensure(225)
        y = self.y+12
        for x, role, ink, when in [
            (L, "Borrower", signature, a.signed_at.isoformat() if signature else ""),
            (L+258, "Lender", counter["signature"] if counter else None, counter["stamp"] if counter else ""),
        ]:
            self.rect(x,y,246,138,P)
            self.text(x+11,y+23,role,13,"b",B)
            if role=="Lender" and counter:
                self.text(x+235,y+23,counter["officer"],10,"s",T,"right")
            if ink:
                self.c.drawImage(ImageReader(BytesIO(ink)),x+12,H-y-100,222,68,
                                 mask="auto",preserveAspectRatio=True)
            self.line(x+11,y+104,x+235,y+104,T)
            self.text(x+11,y+124,when or "Signature pending",10,"m",K)
        self.y = y+146
        if counter:
            self.heading("Borrower-signed original   /   SHA-256")
            self.para(counter["parent"],10)

    def instalments(self, body):
        for i, row in enumerate(body.splitlines()):
            y = self.y
            self.rect(L,y,R-L,26,K if not i else P if i%2 else F)
            for j, value in enumerate(row.split()):
                self.text([L+50,L+159,L+270,L+380,R-7][j],y+17,value,11,
                          "s" if not i or j==4 else "r",F if not i else T,"right")
            self.y += 26
        self.y += 8

    def register(self, body):
        lines = body.splitlines()
        for i in range(0,len(lines),3):
            self.ensure(106)
            self.heading(lines[i].split("   /   ")[0])
            self.para(lines[i].split("   /   ")[-1]+"   /   "+lines[i+1],10)
            self.para(lines[i+2],10)


def render(a, signature, files, counter):
    sections = [s.split("\n\n",2) for s in a.agreement_summary.split("\f")]
    if [s[0] for s in sections[:21]] != HEADINGS or len(sections) <= 24:
        raise ValueError("Incomplete agreement")
    status = "Both parties signed" if counter else "Borrower signed" if signature else "Draft for review"
    created = getattr(a, "created_at", None)
    stamp = created.strftime("%d %b %Y") if created else "Version 4.1"
    with LOCK:
        p = Agreement(stamp)
        p.c.setTitle("Term Loan Agreement | "+str(a.id))
        p.embed(files)
        p.cover(rupees(a.loan_amount), f"{a.tenure_months} months", status, str(a.id))
        titles = [section[0] for section in sections]
        first = next(i for i,t in enumerate(titles,1) if t.startswith("Amortization"))
        links = related_sections(titles, first)
        facts = dict(line.split(": ",1) for line in sections[titles.index("Key Facts Statement (KFS)")][1].splitlines() if ": " in line)
        highlights = {
            4: (("Net proceeds", "Net disbursement (INR)"), ("Effective APR", "Effective APR")),
            5: (("Effective APR", "Effective APR"), ("Total interest", "Total interest (INR)")),
            6: (("Processing fee", "Processing fee withheld (INR)"), ("Total cost", "Total borrowing cost including fee (INR)")),
            7: (("Principal", "Sanctioned principal (INR)"), ("Net proceeds", "Net disbursement (INR)")),
            8: (("First EMI", "First instalment (INR)"), ("Final EMI", "Final instalment (INR)")),
        }
        annex = False
        for n,(title,body,review) in enumerate(sections,1):
            annex |= title == "Key Facts Statement (KFS)"
            group = "Section" if n<=21 else "Instructions" if n<=24 else "Annexure" if annex else "Term clauses"
            p.section(title, f"{group}    /    {n:02}      •      {status}", f"s{n}")
            if n==1:
                p.panel(("Principal",rupees(a.loan_amount)),("Term",f"{a.tenure_months} months"))
                p.para(body,11)
                p.para(review,12)
                p.contents()
                continue
            if n in highlights:
                pairs = [(label, rupees(facts[key]) if key.endswith("(INR)") else facts[key])
                         for label,key in highlights[n] if key in facts]
                if len(pairs)==2 and all(len(value)<=14 for _,value in pairs):
                    p.panel(*pairs)
            if title.startswith("Amortization"):
                p.instalments(body)
            elif title.startswith("Verified attachments"):
                p.register(body)
            elif title=="Key Facts Statement (KFS)":
                for line in body.splitlines():
                    if ": " in line:
                        p.row(*line.split(": ",1))
                    else:
                        p.para(line,12)
            else:
                p.heading("Agreement terms" if n<=21 else "Details")
                p.para(body,14 if n<=21 else 13)
            p.heading("Review before signing" if n<=21 else "Instructions")
            p.para(review,13)
            if n==21:
                p.signatures(a,signature,counter)
            elif title in ("Standing instruction","Debit authorisation","Demand promissory note","Guarantee and surety"):
                p.para("Reference form only. Check the separate signing record for execution and officer review.",11,B)
            elif n<=20 and p.y<600:
                p.y = max(450,p.y+18)
                p.heading("Related sections")
                related = [t for t in links[n] if t in titles]
                if n in (3,11,12,20) and files:
                    related.append("Verified attachments 1")
                for target in related:
                    index = titles.index(target)+1
                    p.ensure(32)
                    p.text(L,p.y+18,target,12,"m",K)
                    p.text(R,p.y+18,f"Open   /   {index:02}",11,"s",B,"right")
                    p.c.linkRect("",f"s{index}",(L,H-p.y-27,R,H-p.y),relative=0,thickness=0)
                    p.y += 32
                    p.line(L,p.y-4,R,p.y-4)
        p.cover(None,None,None,str(a.id),True)
        return p.finish()
