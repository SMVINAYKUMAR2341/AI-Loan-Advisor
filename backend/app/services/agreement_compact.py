"""30-page v4.2 packet. Keep the frozen terms independent of pagination."""
from functools import lru_cache
from io import BytesIO
from reportlab.lib.utils import ImageReader
from types import SimpleNamespace

from anyio import CapacityLimiter, to_thread

from app.services.agreement_design import Agreement
from app.services.loan_documents import HEADINGS
from app.services.report_layout import B, F, H, K, L, LOCK, P, R, T, wrap
from app.services.report_math import rupees


# ReportLab shares its font registry. Queue locally before taking a worker slot.
_render_limit = CapacityLimiter(1)


async def render_async(agreement, signature, files, counter=None):
    from app.services import pdf_client
    if pdf_client.enabled():
        return await to_thread.run_sync(pdf_client.agreement_job, agreement, signature, files, counter)
    snapshot = SimpleNamespace(**{key: getattr(agreement, key) for key in (
        "agreement_version", "created_at", "signed_at", "id", "loan_amount", "tenure_months", "agreement_summary")})
    return await to_thread.run_sync(render, snapshot, signature, files, counter, limiter=_render_limit)


def partition(weights, pages):
    """Minimise the tallest page without splitting or reordering forms."""
    @lru_cache(None)
    def best(i, remaining):
        if remaining == 1:
            return sum(weights[i:]), (len(weights),)
        return min((max(sum(weights[i:j]), height), (j,) + ends)
                   for j in range(i+1, len(weights)-remaining+2)
                   for height, ends in [best(j, remaining-1)])
    return best(0, pages)


class Compact(Agreement):
    category = "TERM LOAN AGREEMENT    /    V4.2"

    def mark(self, n, title):
        self.c.bookmarkPage(f"s{n}")
        self.c.addOutlineEntry(title, f"s{n}")

    def blocks(self, items, pages, label, reserve=0):
        # Each measured line is also the exact string drawn below.
        sizes = (13, 12, 11, 10.5, 10, 9.5)
        if label == "Term clauses":
            sizes = sizes[2:]
        elif label == "Annexure":
            sizes = sizes[3:]
        for size in sizes:
            cards = []
            for n, (title, body, review) in items:
                if title in ("Standing instruction","Debit authorisation","Demand promissory note"):
                    review += " Reference only. Check the separate signing record for execution and officer review."
                lines = []
                for value, pt, style, color in [(title, size+4, "b", K), (body, size, "r", T),
                                                 (review, size, "m", B)]:
                    for line in wrap(value, R-L, pt, style):
                        lines.append((line, pt, style, color))
                height = sum(pt*1.32 for _,pt,_,_ in lines)+44
                cards.append((n, title, lines, height))
            tallest, ends = partition([card[-1] for card in cards], pages)
            if tallest+reserve <= 662:
                break
        else:
            # Extremely long disclosures stay in the same PDF as an exact text enclosure.
            name = f"agreement-{items[0][0]:02}-{items[-1][0]:02}.txt"
            text = "\n\n".join("\n\n".join(parts) for _,parts in items)
            self.extra.append((name, label, "text/plain", text.encode("utf-8")))
            concise = [(n, (title, body if len(body)<500 else "Full text in " + name,
                            "Read the complete terms and instructions in " + name + " before signing."))
                       for n, (title,body,_) in items]
            if len(items) > 3*pages:
                concise = concise[:2*pages] + [(items[-1][0], ("Additional annexures", name,
                            "Read all remaining annexures in this attachment before signing."))]
            if any(f[0] == name for f in self.extra[:-1]):
                raise ValueError("Agreement summary exceeds layout limits")
            return self.blocks(concise, pages, label, reserve)

        start = 0
        for end in ends:
            self.start()
            group = cards[start:end]
            gap = max(0, (662-reserve-sum(c[-1] for c in group))/len(group))
            self.y = 99
            for n, title, lines, height in group:
                self.mark(n, title)
                top = self.y
                self.text(L,top+10,f"{label.upper()}    /    {n:02}",10,"b",B)
                self.text(R,top+10,self.status,10,"s",T,"right")
                self.line(L,top+18,R,top+18)
                self.y += 22
                previous = None
                for line, pt, style, color in lines:
                    if style != previous:
                        self.y += 5
                    self.y += pt*1.32
                    self.text(L,self.y,line,pt,style,color)
                    previous = style
                self.y = top + height + gap
            start = end

    def participant_marks(self, marks):
        for i,(label, stamp, _, ink) in enumerate(marks):
            x = L + i*170
            self.rect(x, self.y, 164, 102, P)
            self.text(x+7,self.y+16,label,10,"s",B)
            self.c.drawImage(ImageReader(BytesIO(ink)),x+7,H-self.y-78,150,58,
                             preserveAspectRatio=True,mask="auto")
            self.text(x+7,self.y+93,stamp[:19].replace("T"," ")+" UTC",9,"m",K)

    def gallery(self, files):
        from app.kyc.content import PDF_LOCK, check_page
        import pypdfium2 as pdfium
        from PIL import Image, ImageOps
        self.section("Document previews", "Borrower copies", "uploads")
        self.para("First-page previews of up to nine uploads. Open Attachments for all originals.", 10)
        cols = 2 if len(files) <= 6 else 3
        width = (R-L)/cols
        height = 550 / max(2, min(3,(len(files)+cols-1)//cols))
        for i,(name,label,mime,raw) in enumerate(files[:9]):
            x, y = L + i%cols*width, 210 + i//cols*height
            self.text(x,y,wrap(label.replace("_"," "),width-6,9,"b")[0],9,"b",K)
            try:
                if mime == "application/pdf":
                    with PDF_LOCK, pdfium.PdfDocument(raw) as pdf:
                        size = pdf.get_page_size(0)
                        check_page(*size)
                        page = pdf[0]
                        bitmap = page.render(scale=900/max(size))
                        try:
                            image = bitmap.to_pil().copy()
                        finally:
                            bitmap.close()
                            page.close()
                else:
                    with Image.open(BytesIO(raw), formats=["PNG","JPEG"]) as src:
                        if src.width * src.height > 20_000_000:
                            raise ValueError
                        src.thumbnail((900,900))
                        image = ImageOps.exif_transpose(src)
                self.c.drawImage(ImageReader(image),x,H-y-height+18,width-10,height-28,
                                 preserveAspectRatio=True,mask="auto")
            except (ValueError, OSError, pdfium.PdfiumError):
                self.text(x,y+24,"Open original attachment",9,"m",T)

    def annexures(self, items, pages=6):
        # Keep participant and asset data in view first. Large schedules and
        # registers remain searchable in full in the embedded annexure.
        if len(items) <= 16:
            return self.blocks(items,pages,"Annexure")
        filename = "complete-annexures.txt"
        full = "\n\n".join(f"{n:02}   " + "\n\n".join(parts) for n,parts in items)
        self.extra.append((filename,"All annexures","text/plain",full.encode("utf-8")))
        captions = ("Borrower profile", "Application details", "Guarantee and surety", "Joint repayment", "Collateral schedule",
                    "Custody record", "Metal assay", "Owner", "Asset owner", "Security provider")
        focus = [x for x in items if x[1][0].startswith(captions)]
        remaining = [x for x in items if x not in focus]
        selected = sorted((focus+remaining)[:11])
        names = [line.split("   /   ")[0] for _, (title,body,_) in items
                 if title.startswith("Verified attachments") for line in body.splitlines()[::3]
                 if not line.startswith("Signature / ")]
        listing = "\n".join(names[:9])
        if len(names)>9:
            listing += f"\nPlus {len(names)-9} more files in the register."
        # Use a fresh bookmark for the index, independent of the frozen numbers.
        n = items[-1][0]+1
        selected.append((n, ("Annexure index",
            f"All {len(items)} annexures, including the verified attachment register and reference forms, "
            f"are in {filename}. Open Attachments to review the complete record.\n{listing}",
            "Read the complete annexures and verify each attached document before signing.")))
        self.blocks(selected,pages,"Annexure")

    def schedule(self, schedules):
        self.section("Amortization (INR)", "Repayment schedule", f"s{schedules[0][0]}")
        rows = []
        for _, (_,body,review) in schedules:
            header, *payments = body.splitlines()
            rows.extend(payments)
        if len(rows) > 40:
            name = "full-repayment-schedule.txt"
            self.extra.append((name, "Monthly instalments", "text/plain",
                               "\n".join([header,*rows,review]).encode("utf-8")))
            self.para(f"First and last 18 instalments shown. Review all {len(rows)} payments in {name}.",11,B)
            rows = rows[:18] + rows[-18:]
        for i,row in enumerate([header,*rows]):
            y = self.y
            self.rect(L,y,R-L,13,K if i==0 else P if i%2 else F)
            for j,value in enumerate(row.split()):
                self.text([L+47,L+159,L+270,L+380,R-7][j],y+10,value,10,
                          "s" if not i or j==4 else "r",F if not i else T,"right")
            self.y += 13
        self.y += 9
        self.para(review,11)


def render(a, signature, files, counter):
    sections = [s.split("\n\n",2) for s in a.agreement_summary.split("\f")]
    if [s[0] for s in sections[:21]] != HEADINGS:
        raise ValueError("Incomplete agreement")
    items = list(enumerate(sections,1))
    kfs = next(i for i,s in enumerate(sections) if s[0]=="Key Facts Statement (KFS)")
    schedules = [x for x in items[kfs+1:] if x[1][0].startswith("Amortization")]
    annexes = items[kfs+1+len(schedules):]
    created = getattr(a,"created_at",None)
    with LOCK:
        p = Compact(created.strftime("%d %b %Y") if created else "Version 4.2")
        if a.agreement_version == "v4.3":
            p.category = "TERM LOAN AGREEMENT    /    V4.3"
            if not created:
                p.stamp = "Version 4.3"
        marks = [x for x in files if x[2]=="inline/signature"]
        if len(marks)>12:
            raise ValueError("Too many participants")
        p.extra = []
        p.status = "Both parties signed" if counter else "Borrower signed" if signature else "Draft for review"
        p.c.setTitle("Term Loan Agreement | "+str(a.id))
        amount, term = rupees(a.loan_amount), f"{a.tenure_months} months"
        p.cover(amount,term,p.status,str(a.id))
        title,body,review = sections[0]
        p.section(title,"Section    /    01","s1")
        p.panel(("Principal",amount),("Term",term))
        p.para(body,11)
        p.para(review,12)
        p.contents()
        for i in range(1,19,2):
            offset = (i-9)//2 * 3
            row = marks[offset:offset+3] if offset >= 0 else []
            p.blocks(items[i:i+2],1,"Section",110 if row else 0)
            p.participant_marks(row)
        p.blocks(items[19:21],1,"Section",250)
        p.signatures(a,signature,counter)
        p.blocks(items[21:24],1,"Instructions")
        p.blocks(items[24:kfs],8,"Term clauses")
        title,body,review = sections[kfs]
        p.section(title,"Financial annexure",f"s{kfs+1}")
        for line in body.splitlines():
            if ": " in line:
                p.row(*line.split(": ",1))
            else:
                p.para(line,12)
        p.para(review,11)
        p.schedule(schedules)
        previews = [f for f in files if f[2] in ("image/png","image/jpeg","application/pdf")]
        previews.sort(key=lambda f: ("PAN" not in f[0], not f[0].startswith("KYC-")))
        annexes.sort(key=lambda item: item[1][0] not in ("Borrower profile","Application details"))
        p.annexures(annexes, 5 if previews else 6)
        if previews:
            p.gallery(previews)
        p.embed([x for x in files if x[2]!="inline/signature"] + p.extra)
        p.cover(None,None,None,str(a.id),True)
        if p.count != 30:
            raise ValueError("Invalid agreement pagination")
        return p.finish()
