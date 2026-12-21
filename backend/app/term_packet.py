"""Build a frozen, page-addressable v3 review packet before consent."""
from app.agreement_booklet import booklet
from app.loan_finance import finance
from app.loan_security import security_pages
from app.loan_clauses import clauses

CONSENT = ("I accept the loan terms, financial schedule and applicable security provisions. "
           "I have reviewed the instructions and annexures. Each separate instrument requires "
           "its own execution. My signature does not sign for another party or authorise a debit.")


def forms(name, reference, purpose, amount, rate, emi, months):
    ref = f"Application {reference} | {name}"
    sign = "Place ______________  Date ____________  Signature ____________________"
    account = "Bank __________________ Branch ______________ IFSC ______________"
    holder = "Holder __________________ Account reference _____________________"
    return [
        ("Execution record", f"{ref}\nRecord the execution location, date and capacity. Check the sanction letter, KFS, security records and every agreed amendment before signing. Strike out unused fields and initial agreed changes. Retain a complete copy.\n\nLender representative ______________  Authority ref __________\n" + sign,
         "Witness if required: name __________________ address __________________\n" + sign + "\nInterpreter if required: language __________ name __________\nI explained the terms in that language and answered questions.\n" + sign),
        ("Demand promissory note", f"Separate instrument | Complete only where required\n{ref}\n\nOn demand, I promise to pay LoanAdvisor Financial Services INR {amount:,.2f} together with interest at {rate:g}% per annum under the identified facility, giving credit for all amounts already received against this debt.\nAmount in words ______________________________________________\n______________________________________________________________",
         "Confirm the payee, amount in words, date, applicable stamp requirements and interest basis before execution. Do not execute an incomplete note.\nMaker ______________________  Note number ______________\n" + sign),
        ("Note delivery and receipt", f"{ref}\nTo LoanAdvisor Financial Services\nI deliver the separately executed note for INR {amount:,.2f} in connection with this facility. Record the original in the custody register. Delivery creates no additional advance.\nNote number __________ dated __________ received at __________\nDelivered by _____________________\n" + sign,
         "Receiving officer ______________ Receipt reference ______________\n" + sign + "\nA waiver of presentment is not included. Review any proposed waiver independently before agreeing to it."),
        ("Standing instruction", f"{ref}\nTo the servicing branch | Recurring repayment request\n{account}\n{holder}\nI instruct the account bank to transfer the scheduled payment to the verified loan account on each monthly due date, subject to the limit below.\nLoan account _____________ Regular EMI INR {emi:,.2f}\nFirst date __________ Last date __________ Up to {months} payments\nMaximum per debit INR __________ Mandate ID __________",
         "Check the adjusted last instalment and the end date. Stop on closure. Obtain confirmation of activation, amendment or cancellation. Maintain an alternative payment method until activation.\nAccount holder: " + sign + "\nBranch acceptance ____________________ Date __________"),
        ("Debit authorisation", f"{ref}\nSeparate single debit request | Do not duplicate a scheduled debit.\n{account}\n{holder}\nI authorise one debit only for the purpose, payee and amount entered below.\nPurpose ________________________ Payee ______________________\nAmount INR ___________ Execution date __________ Expiry __________\nSupporting invoice / charge reference ________________________",
         "Verify the charge against the disclosed schedule. Cancel an unused request through the account bank and obtain confirmation. Retain the transaction reference.\nAccount holder: " + sign + "\nBank verification ______________ Transaction ref ______________"),
        ("Application and addenda", f"{ref}\nSanctioned purpose: {purpose}. Attach the accepted application and sanction letter. Match the approved amount, end use and beneficiary to the disbursement request.\nApplication version __________ Sanction ref __________ Date __________\nDisbursement recipient ______________ Verification ref __________\nEvidence of end use ___________________ Due date __________",
         "For each amendment, identify the document and clause, prior term, replacement, cost impact and effective date. Attach the revised KFS and schedule if affected. No blank amendment is authorised.\nClause __________ Change ___________________ Effective __________\nBorrower _____________________ Lender _____________________"),
        ("Complaints and servicing", f"{ref}\nObtain the lender's current contact details before execution.\nServicing office ______________________ Address __________________\nGrievance officer ____________________ Telephone ______________\nEmail _______________________ Escalation channel ______________\nKFS issue date __________ Valid through __________ Receipt __________",
         "Identify the disputed entry, attach supporting records and ask for a written response. Escalate unresolved cases through the published grievance procedure. Verify any recovery representative with the lender before making payment.\nTicket __________ Lodged __________ Response due __________\nOutcome __________________________ Follow-up ______________"),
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


def packet(name, application, purpose, security, amount, rate, months, emi, fee, case):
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
                           "Record the evidence reference and verification result. Keep the underlying files in the secure document record.\nReference ______________ Reviewed by ______________ Date __________"))
    extra = (clauses() + financial + supporting + security_pages(case)
             + forms(name, application, purpose, amount, rate, emi, months)
             + entity_pages(purpose, case))
    for title, body, review in extra:
        main.append("\n\n".join(" ".join(part.replace(chr(12), " ").splitlines()) if idx == 0 else
                                 "\n".join(line for line in part.replace(chr(12), " ").splitlines() if line.strip())
                                 for idx, part in enumerate((title, body, review))))
    return chr(12).join(main), total


def current_packet(name, application, purpose, security, amount, rate, months, emi, fee, case):
    """Freeze the same numbered headings for the portal and the version 4 PDF."""
    from app.services.loan_documents import HEADINGS

    text, total = packet(name, application, purpose, security, amount, rate, months, emi, fee, case)
    sections = text.split("\f")
    for i, title in enumerate(HEADINGS):
        sections[i] = title + "\n\n" + sections[i].split("\n\n", 1)[1]
    sections[0] = (f"{HEADINGS[0]}\n\nApplication {application} | Version 4.3\n\n"
                   "Read the entire packet before signing. Separate instruments require their own consent.")
    return "\f".join(sections), total
