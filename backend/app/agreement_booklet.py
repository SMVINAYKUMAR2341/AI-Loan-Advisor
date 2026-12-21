"""Versioned borrower-facing terms. Persist the whole text at issuance."""
from io import BytesIO
from fpdf import FPDF


def booklet(name, application, purpose, security, amount, rate, months, emi, fee, total):
    name = " ".join(name.split())
    purpose = " ".join(purpose.split()) or "See sanction letter"
    pages = [
        ("Loan agreement", f"Application {application} | Version 2.0", "Read pages 1-20 before signing on page 21. Pages 22-24 explain the supporting documents and checks. Keep a copy with the sanction letter and repayment schedule."),
        ("Parties", f"Lender: LoanAdvisor Financial Services. Borrower: {name}.", "Check your name against your identification. Report any mismatch before signing. Each additional participant must act in their own capacity."),
        ("Purpose and sanction", f"Facility: {purpose}. Principal: INR {amount:,.2f}.", "Use the funds for the sanctioned purpose. Keep invoices or receipts where required. Seek written approval before changing the use of funds."),
        ("Key financial terms", f"Principal: INR {amount:,.2f}. Instalments: {months}. Estimated instalment total: INR {total:,.2f}.", "The instalment total excludes separately billed fees. Compare this summary with the Key Facts Statement (KFS) and resolve discrepancies before signing."),
        ("Interest and annual cost", f"Annual interest rate: {rate:g}%. The EMI estimate uses the annual rate divided by twelve on the reducing balance.", "Check the annual percentage rate (APR) in your KFS. It accounts for applicable costs beyond interest. Confirm any rate reset dates and their effect on payments."),
        ("Fees and taxes", f"Processing fee: INR {fee:,.2f} (2% of principal).", "Confirm when the fee is collected, applicable taxes and any third-party costs on the charge schedule. Obtain a receipt for each separate payment."),
        ("Disbursement", f"Sanctioned principal: INR {amount:,.2f}. Signing alone does not confirm that funds have been released.", "Complete pending identity, security and mandate checks. Confirm the recipient and reconcile the credited amount with any itemised deductions."),
        ("Monthly repayment", f"Pay INR {emi:,.2f} per month for {months} months, subject to final rounding. Instalments fall due on the same date each month.", "Check the first due date in the issued schedule. Each instalment includes interest and principal. Maintain sufficient funds and check that the payment posted."),
        ("Co-borrower", "A co-borrower must review and accept their own obligations separately.", "Marriage alone does not enrol a spouse. Confirm the selected role and obtain the participant's own acceptance before relying on their commitment."),
        ("Surety and guarantee", "A guarantee applies only where separately agreed. The borrower cannot sign for a guarantor through this page.", "The guarantor should check the covered debt, limit, duration, demand procedure and release conditions in the guarantee."),
        ("Security and participants", security, "Check asset references and ownership against the security documents. A participant's guarantee and a pledge of property are separate commitments."),
        ("Original document custody", "Where originals are requested, present them at the designated branch for verification.", "Obtain a dated inventory showing each original retained and the receiving officer. Keep the receipt and report any difference immediately."),
        ("Insurance", "Check the sanction terms for any insurance requirement on secured assets.", "Review the insured value, premium, policy period and beneficiary. This signature alone does not purchase a policy or authorise a premium debit."),
        ("Early repayment", "The quoted option allows prepayment after six EMIs without a penalty, subject to applicable mandatory protections.", "Request a dated payoff statement before transferring funds. For partial payments, obtain the revised instalment schedule."),
        ("Overdue payments", "The quoted late charge is 2% per month on the overdue amount. Default may affect credit reporting and lead to recovery action.", "Contact the lender promptly if a payment fails. Request an itemised arrears statement and check how any partial payment was applied."),
        ("Information and reporting", "The lender uses loan records to administer repayments, verify information and handle applicable credit reporting.", "Keep contact information current. Request correction of inaccurate account or bureau entries with payment evidence. Never share passwords or one-time codes."),
        ("Complaints and notices", "Send disputes to the servicing branch or the grievance contact listed in the KFS.", "Include the application reference, disputed transaction, dates and requested correction. Retain the complaint number and follow the stated escalation process."),
        ("Closure and release", "After full repayment or settlement, request a closure statement and confirmation of security release.", "Arrange collection of retained originals. Compare every item with the custody receipt and confirm removal of registered charges where applicable."),
        ("Authorised collection", "If the borrower cannot collect documents personally, contact the lender before sending a representative.", "For a deceased borrower, legal heirs should request the succession checklist and present the required identity and authority records. Retain the handover acknowledgement."),
        ("Borrower declarations", "I confirm that the information I supplied is accurate and that I will notify the lender of material changes affecting this facility.", "I have reviewed the repayment obligations and applicable security terms. I will request clarification of missing or inconsistent information before signing."),
        ("Signature and verification", f"Borrower: {name}. I accept the terms on pages 1-20 and acknowledge the instructions on pages 22-24.", "The signature below records borrower consent only. Verify the agreement ID and compare the downloaded file's SHA-256 with the lender's stored digest."),
        ("A / Signing instructions", "Individuals sign in their own name. Co-borrowers sign separately. For an entity, verify the signer's designation and authority, including any partner mandate or board resolution.", "For a self-help group, check the meeting resolution, member list, authorised representatives and inter-member agreement. Complete witness, date, place and seal fields where required. Never sign a blank form."),
        ("B / Repayment instructions", "Match the sanction letter, charge schedule and KFS. Check net proceeds, APR, third-party fees, due dates and the principal, interest and closing balance on each schedule row.", "For a standing instruction, confirm the account, debit limit, start date, frequency and end condition. Complete a separate debit authorisation if required. A failed debit can leave the instalment overdue. Check the outstanding balance before retrying."),
        ("C / Document checklist", "Collect the executed agreement, KFS, repayment table and applicable addenda. Where required, review the completed promissory note and delivery letter separately. Check security descriptions and retain original-document receipts.", "For group lending, reconcile member-wise borrowing with the credit plan and projected cash flow. For all loans, check grievance contacts and overdue classification examples. These instructions alone grant no debit, set-off or guarantee authority."),
    ]
    return chr(12).join("\n\n".join(page) for page in pages)


def render(agreement, signature):
    pages = agreement.agreement_summary.split(chr(12))
    version = getattr(agreement, "agreement_version", "v2.0")
    modern = version == "v3.0"
    if (modern and len(pages) <= 24) or (not modern and len(pages) != 24):
        raise ValueError("Incomplete agreement")
    pdf = FPDF()
    pdf.set_auto_page_break(False)
    for number, page in enumerate(pages, 1):
        pdf.add_page()
        pdf.set_fill_color(17, 43, 66)
        pdf.rect(0, 0, 210, 39, "F")
        pdf.set_text_color(255)
        pdf.set_font("Helvetica", "B", 12)
        pdf.text(20, 23, "LOANADVISOR     /     " + ("AGREEMENT" if number <= 21 else "TERMS & ANNEXURES" if modern else "INSTRUCTIONS"))
        pdf.set_font("Helvetica", "B", 10)
        pdf.text(151, 23, ("BORROWER SIGNED" if modern else "SIGNED") if signature else "DRAFT")
        pdf.set_text_color(17, 43, 66)
        title, terms, check = page.split("\n\n", 2)
        pdf.set_font("Helvetica", "B", 23)
        if pdf.get_string_width(title) > 169:
            pdf.set_font("Helvetica", "B", 17)
        pdf.text(20, 61, title)
        pdf.set_xy(20, 77)
        table = title.startswith("Amortization")
        dense = modern and (number > 21 or len(terms + check) > 500)
        for label, body in [("DETAILS", terms), ("REVIEW", check)]:
            pdf.set_x(20)
            pdf.set_text_color(0, 110, 103)
            pdf.set_font("Helvetica", "B", 10)
            pdf.cell(170, 10, label, new_x="LEFT", new_y="NEXT")
            pdf.set_text_color(33, 53, 73)
            grid = table and label == "DETAILS"
            pdf.set_font("Courier" if grid else "Helvetica", "", 10 if grid else 11 if dense else 13)
            pdf.multi_cell(170, 6 if dense else 8, body.encode("latin1", "backslashreplace").decode("latin1"))
            if pdf.get_y() > (193 if number == 21 else 261):
                raise ValueError(f"Agreement layout overflow on page {number}")
            pdf.ln(6 if dense else 10)
        if number == 21 and signature:
            pdf.image(BytesIO(signature), x=20, y=196, w=85, h=33, keep_aspect_ratio=True)
            pdf.set_font("Helvetica", "", 10)
            pdf.text(20, 240, f"Signed: {agreement.signed_at.isoformat()}")
        pdf.set_draw_color(170, 197, 204)
        pdf.line(20, 265, 190, 265)
        pdf.set_font("Helvetica", "", 10)
        pdf.text(20, 276, f"Agreement {agreement.id}   /   {version}")
        pdf.text(165, 276, f"{number:02} / {len(pages)}")
    return bytes(pdf.output())
