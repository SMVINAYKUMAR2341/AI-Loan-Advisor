"""Build a frozen, page-addressable v3 review packet before consent."""
from app.agreement_booklet import booklet
from app.loan_finance import finance
from app.loan_security import security_pages
from app.loan_clauses import clauses

CONSENT = ("I accept the loan terms, financial schedule and applicable security provisions. "
           "I have reviewed the instructions and annexures. Each separate instrument requires "
           "its own execution. My signature does not sign for another party or authorise a debit.")


def amount_words(amount):
    from app.disbursement import money
    small = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
    tens = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
    def spell(n):
        if n < 20:
            return small[n]
        if n < 100:
            return tens[n//10] + (" " + small[n%10] if n%10 else "")
        for unit, label in ((10000000, "crore"), (100000, "lakh"), (1000, "thousand"), (100, "hundred")):
            if n >= unit:
                q, r = divmod(n, unit)
                return spell(q) + " " + label + (" " + spell(r) if r else "")
    rupees, paise = divmod(int(money(amount)*100), 100)
    return (spell(rupees) + (" rupee" if rupees == 1 else " rupees") +
            ((" and " + spell(paise) + (" paisa" if paise == 1 else " paise")) if paise else "") +
            " only").capitalize()


def forms(name, reference, purpose, amount, rate, emi, months, bank=None):
    ref = f"Application {reference} | {name}"
    lender = "LoanAdvisor Financial Services"
    account = "Account details not supplied."
    if bank:
        def field(value):
            return " ".join((value or "Unavailable").split())
        account = (f"Bank: {field(bank.bank_name)} | IFSC: {field(bank.ifsc_code)}\
"
                   f"Holder: {field(bank.account_holder_name)} | {field(bank.account_type)} | "
                   f"Account: {field(bank.account_number_masked)}")
    return [
        ("Execution record", f"{ref}\
Borrower: {name}\
Lender: {lender}\
See section 21 for the signatures and signing times. Check the sanction letter, KFS, security records and amendments before signing.",
         "Record the authorised representative, place and any required witness or interpreter at execution. Retain a complete copy."),
        ("Demand promissory note", f"{ref}\
Maker: {name}\
On demand, I promise to pay {lender} INR {amount:,.2f} together with interest at {rate:g}% per annum under this facility, giving credit for all amounts already received.\
Amount in words: {amount_words(amount)}.",
         "Confirm the note number, date, payee and stamp requirements at separate execution. Do not execute an incomplete note."),
        ("Note delivery and receipt", f"{ref}\
To {lender}\
Maker: {name} | Note amount: INR {amount:,.2f}\
Delivery of the separately executed note creates no additional advance.",
         "The receiving officer records the actual delivery location, date, note number and receipt when the original is received. No waiver of presentment is included."),
        ("Standing instruction", f"{ref}\
{account}\
Regular EMI: INR {emi:,.2f} | Term: {months} months\
Pay {lender} on monthly due dates under the separate mandate. Exclude instalments covered by a single debit.",
         "Check the final instalment, debit limit and dates in the issued schedule and mandate. Confirm activation with the bank. Stop on closure or confirmed cancellation."),
        ("Debit authorisation", f"{ref}\
{account}\
Payee: {lender}\
Purpose: First instalment only, if separately authorised. Scheduled one month after payout. No repeat debit.",
         "Confirm the exact first instalment amount and expiry in the separate mandate. The authority ends after the due date or earlier settlement. Retain the bank transaction reference."),
        ("Application and addenda", f"{ref}\
Loan purpose: {purpose} | Requested principal: INR {amount:,.2f}\
Borrower: {name} | Lender: {lender}\
Match the sanction letter, end-use evidence and beneficiary to the payout request.",
         "For any amendment, record the clause, prior term, replacement, cost impact and effective date. Attach the revised KFS and schedule if affected. No blank amendment is authorised."),
        ("Complaints and servicing", f"{ref}\
Lender: {lender}\
Use Support in the customer portal to raise a service request. Confirm the servicing office and grievance contact with the lender before execution.",
         "Identify the disputed entry, attach supporting records and retain the ticket number and response. Escalate unresolved cases through the published grievance procedure."),
    ]


def entity_pages(purpose, case):
    key = purpose.lower()
    if key == "venture":
        key += " " + str(((case or {}).get("details") or {}).get("Business type", "")).lower()
    if not any(token in key for token in ("venture", "business", "enterprise", "msme", "shg", "self help", "self-help")):
        return []
    pages = [
        ("Business borrowing authority", "For entities only. Verify the constitution, ownership, permitted borrowing limit and signing mandate. Sole proprietors sign in their own capacity with their trading name. For a partnership check the deed and required partners. For a company obtain the certified resolution.\nEntity ______________ Registration ____________ Place ____________\nResolution date __________ Authority limit INR __________",
         "Authorised persons _______________________ Capacity ______________\nSpecimen signature ____________________ Seal where applicable ______\nCertifying officer _____________________ Date __________\nAttach financial statements, end-use invoices, required licences and the agreed reporting calendar. Report material ownership or control changes.")
    ]
    pages.append((
        "Enterprise reporting and controls",
        "Reconcile the project budget with invoices, contributions and sanctioned use. Maintain accounts and provide agreed statements, tax records and stock reports. Identify beneficial owners and related-party transactions. Report material litigation, insolvency, changes of control or loss of licences. Check restrictions on diversion of funds, further borrowing and competing security before acting.",
        "Where rental receipts secure the facility, attach the lease, tenant acknowledgement, assignment terms and collection account. Reconcile deposits against rent due and report vacancies or termination. This checklist grants no collection authority.",
    ))
    if any(token in key for token in ("shg", "self help", "self-help")):
        pages.extend([
            ("Group resolution", "Group name __________ Address __________ Meeting date __________\nMembers present __________ Quorum __________ Minutes ref __________\nWe resolve to seek INR __________ for __________ and appoint the following representatives to complete the approved documents.\nRepresentatives _____________________ Authority limits __________",
             "Attach attendance, member signatures, savings history and the certified minutes.\nChair __________ Secretary __________ Treasurer __________ Date __________"),
            ("Member agreement and register", "Members agree to maintain a savings and advance register, record allocation decisions in the minutes and reconcile collections with the group account. Specify contribution, due date, authority to operate accounts, withdrawal rules and dispute procedure before execution.\nContribution __________ Frequency __________ Account mandate __________",
             "Repeat per member. Name __________ Member ID __________ Role __________\nAllocation INR __________ Repayment share __________ Liability limit __________\nMember signature __________ Date __________ Witnesses __________ / __________"),
            ("Member credit plan", "Repeat for each member in allocation order.\nMember __________ Investment __________ Project cost INR __________\nSavings __________ Other funds __________ Requested loan __________\nAnnual income __________ Expenses __________ Existing debt service __________\nNew annual repayments __________ Net surplus __________",
             "Calculate surplus after expenses and both repayment amounts. Reconcile total allocations with the facility and record the rotation plan.\nReviewed by __________ Member __________ Date __________"),
        ])
    return pages


def packet(name, application, purpose, security, amount, rate, months, emi, fee, case, bank=None):
    name = " ".join(name.split())
    purpose = " ".join(purpose.split()) or "See sanction letter"
    financial, total = finance(amount, rate, months, emi, fee)
    main = booklet(name, application, purpose, security, amount, rate, months, emi, fee, total).split(chr(12))
    main[0] = main[0].replace("Version 2.0", "Version 3.0").replace("Pages 22-24", "The following term clauses and annexures")
    main[3] = main[3].replace("Estimated instalment total", "Scheduled instalment total")
    main[5] = main[5].replace("Confirm when the fee is collected,", "The fee is deducted at payout. Check")
    main[20] = "Signature and verification\n\nBorrower: " + name + ". " + CONSENT + "\n\nCheck the agreement ID and file digest. Separate forms remain unsigned until individually executed."
    from app.services.security_policy import PRODUCTS

    supporting = [
        ("Charge and tax schedule",
         f"Processing at payout: INR {fee:,.2f}, deducted once.\nLate charge quoted in section 15: 2% per month on the overdue amount.\nPrepayment: see section 14 and mandatory protections.\nNo additional amounts for taxes, insurance, valuation, registration, document retrieval, legal services or payment returns are included in this projection.",
         "Before acceptance, reconcile lender and third-party amounts against receipts. Record any applicable tax basis, rate, frequency and payee in an updated disclosure. Recalculate the APR for applicable costs before execution. A blank item does not authorise a charge."),
        ("APR calculation and review",
         f"Initial inflow: INR {amount - fee:,.2f}. Each subsequent monthly outflow equals the EMI in the schedule, including the adjusted final amount. Find the monthly rate r for which the sum of each payment divided by (1 + r) raised to its month number equals the initial inflow. Effective APR = 100 x ((1 + r)^12 - 1).",
         "The projection assumes one payout, no deferred instalments and equal monthly periods. Check any sanctioned moratorium, staged drawdown or floating-rate variation against a revised schedule before signing. Contingent charges are excluded."),
        ("Instructions for notices and records",
         "Use the registered address and verified communication channels. Confirm any change of email, mobile number or bank account independently. Check instructions sent by a representative against current authority. Report compromised credentials, failed deliveries and disputed electronic instructions immediately.",
         "Keep the sanction, KFS, amendments and statements with proof of delivery. Confirm governing law and dispute forum in the sanction documents. Do not infer a waiver from a delayed demand. Obtain written confirmation of changes, consents or waivers."),
    ]
    if purpose.upper() in PRODUCTS:
        proof = PRODUCTS[purpose.upper()][1]
        supporting.append(("End-use evidence", f"Purpose: {purpose}. Supporting evidence: {proof}. Confirm the amounts, dates and recipient against the approved request.",
                           "Record the evidence reference and verification result. Keep the underlying files in the secure document record.\nCheck the document reference and review status in the application record."))
    extra = (clauses() + financial + supporting + security_pages(case)
             + forms(name, application, purpose, amount, rate, emi, months, bank)
             + entity_pages(purpose, case))
    for title, body, review in extra:
        main.append("\n\n".join(" ".join(part.replace(chr(12), " ").splitlines()) if idx == 0 else
                                 "\n".join(line for line in part.replace(chr(12), " ").splitlines() if line.strip())
                                 for idx, part in enumerate((title, body, review))))
    return chr(12).join(main), total


def current_packet(name, application, purpose, security, amount, rate, months, emi, fee, case, bank=None):
    """Freeze the same numbered headings for the portal and the version 4 PDF."""
    from app.services.loan_documents import HEADINGS

    text, total = packet(name, application, purpose, security, amount, rate, months, emi, fee, case, bank)
    sections = text.split("\f")
    for i, title in enumerate(HEADINGS):
        sections[i] = title + "\n\n" + sections[i].split("\n\n", 1)[1]
    sections[0] = (f"{HEADINGS[0]}\n\nApplication {application} | Version 4.3\n\n"
                   "Read the entire packet before signing. Separate instruments require their own consent.")
    return "\f".join(sections), total
