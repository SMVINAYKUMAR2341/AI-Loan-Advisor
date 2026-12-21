"""Loan Advisor PDF entry point. All financial projections use payout rounding."""
from datetime import datetime, timezone
from uuid import uuid4

from app.services.report_layout import Report, wrap, LOCK, NA, L, R, B, K, T, P, G, A, N, LIGHT
from app.services.report_math import schedule, number, rupees
from app.services.report_charts import stack, donut, balance, radar, gauge


def percent(v):
    return f"{v:.2f}%" if v is not None else NA


def assessment(p,d):
    score = d.get("credit_score") or {}
    p.page("Approval and credit","The recorded decision and the model estimate have different roles.")
    gauge(p,"Approval score",None if d.get("rules_only") else d.get("approval_probability"),0,100,
          "Status: "+p.status+". This is the estimated likelihood of approval at assessment.")
    gauge(p,"Credit score",score.get("score"),300,900,
          str(score.get("rating") or NA)+". "+str(score.get("source") or "Estimated profile, not a verified bureau score."))
    p.para("Higher credit scores generally indicate a stronger profile. A missing gauge value means no supported score is available.")
    p.para(d.get("decision_reason") or "Refer to the application timeline for the latest decision and review notes.")

    p.page("AI underwriting","Contributions from the saved assessment, grouped by direction.")
    factors=[f for f in d.get("explanations") or [] if isinstance(f,dict)]
    weights=[abs(number(f.get("shap_value")) or 0) for f in factors]
    total=sum(weights)
    positive=sum(f.get("impact")=="positive" for f in factors)
    negative=sum(f.get("impact")=="negative" for f in factors)
    p.panel(("Positive influences",positive),("Areas of concern",negative))
    p.heading("Weighted factor distribution")
    p.para(f"{len(factors)} reported factors. Bar lengths show shares of absolute model impact, not changes in approval probability." if factors else "Individual model contributions are not available for this assessment.",12)
    for f,w in zip(factors,weights):
        label=str(f.get("factor") or NA).replace("_"," ")
        direction=str(f.get("impact") or "Unspecified")
        color={"positive":G,"negative":N}.get(direction,A)
        lines=wrap(label,315,13,"s")
        p.ensure(58+len(lines)*18)
        p.y+=15
        p.text(R,p.y,direction.title()+"   /   "+(f"{w/total:.1%}" if total and number(f.get("shap_value")) is not None else NA),11,"s",color,"right")
        for line in lines:
            p.text(L,p.y,line,13,"s",K)
            p.y+=18
        p.rect(L,p.y-7,R-L,7,P)
        if total:
            p.rect(L,p.y-7,(R-L)*float(w/total),7,B)
        p.y+=7
        if f.get("description"):
            p.para(f["description"],12)
        p.y+=8

    p.page("Risk assessment","Higher values indicate stronger financial health and lower risk.")
    radar(p,d.get("risk") or {},d.get("risk_basis") or {})


def repayments(p,rows,amount,interest,total):
    p.page("Repayment costs","Principal and interest over the projected term, excluding separate fees.")
    if rows:
        donut(p,amount,total)
    else:
        p.para("A repayment projection is not available without complete loan terms.")
    p.page("Where payments go","Each year starts on the anniversary of disbursement.")
    if not rows:
        p.para("Annual principal and interest are not available.")
    for i in range(0,len(rows),12):
        group=rows[i:i+12]
        cap=sum(r.principal for r in group)
        charge=sum(r.interest for r in group)
        paid=cap+charge
        p.ensure(101)
        y=p.y+21
        p.text(L,y,f"Year {i//12+1}   /   {len(group)} months",14,"b",K)
        p.text(R,y,rupees(paid),14,"s",K,"right")
        stack(p,y+13,[cap,charge],22)
        for j,(label,v) in enumerate([("Principal",cap),("Interest",charge)]):
            p.text(R if j else L,y+56,f"{label}   {rupees(v)}   /   {v/paid:.1%}",11,"s",T,"right" if j else "left")
        p.y+=100
    if rows:
        p.heading("Why the split changes")
        p.para("Interest is calculated on the opening principal each month. As the balance falls, more of each payment goes towards principal." if interest else "With no interest, each payment reduces the principal directly.")
    p.page("Outstanding balance","Projected principal after each payment, assuming payments arrive on time.")
    if rows:
        balance(p,amount,rows)
    else:
        p.para("Monthly outstanding balances are not available.")


def notes(p,items):
    for i,(title,value) in enumerate(items,1):
        p.ensure(75)
        p.heading(f"{i:02}    {title}")
        p.para(value or NA,12)


def generate_loan_report_pdf(application,analysis_result):
    a,d=application,analysis_result
    get=lambda key:getattr(a,key,None)
    amount=number(get("loan_amount"))
    rate=number((d.get("interest_rate") or {}).get("annual"))
    months=get("loan_duration")
    rows=schedule(amount,rate,months)
    emi=rows[0].emi if rows else None
    total=sum(r.emi for r in rows) if rows else None
    interest=sum(r.interest for r in rows) if rows else None
    income=number(get("monthly_income"))
    debt=number(d.get("debt"))
    ratio=emi*100/income if income and income>0 and emi is not None else None
    dti=(emi+debt)*100/income if ratio is not None and debt is not None else None
    remaining=income-debt-emi if dti is not None else None
    status=str(d.get("decision") or "Pending").replace("_"," ").title()
    name=get("full_name") or NA
    from app.services.affordability import canonical_purpose
    raw = get("loan_purpose") or d.get("loan_purpose")
    try:
        key = canonical_purpose(str(raw or "").strip().removesuffix(" Loan"))
        product = {"HOMEIMPROVEMENT": "Home Improvement", "DEBTCONSOLIDATION": "Debt Consolidation",
                   "VENTURE": "Business"}.get(key, key.title())
    except ValueError:
        product = ""
    purpose = product or raw or NA
    now=datetime.now(timezone.utc)
    ref=str(uuid4())
    term=f"{months} months" if months else NA
    with LOCK:
        p=Report(now.strftime("%d %b %Y"))
        if product:
            p.cover_lines = (product + " Loan", "Assessment", "Report")
            p.c.setTitle(" ".join(p.cover_lines))
        p.status,p.months=status,len(rows)
        p.cover(rupees(amount),term,name,ref)
        p.page("Executive summary",f"Recorded application status: {status}")
        p.panel(("Monthly EMI",rupees(emi)),("Annual rate",percent(rate)))
        p.heading("Loan terms and affordability")
        for k,v in [("Requested amount",rupees(amount)),("Term",term),("Total interest",rupees(interest)),
                    ("Total repayment",rupees(total)),("EMI share of income",percent(ratio)),
                    ("Debt-to-income with EMI",percent(dti)),("Final instalment",rupees(rows[-1].emi) if rows else NA)]:
            p.row(k,v)
        p.heading("Assessment summary")
        p.para(d.get("decision_reason") or "The decision shown above is the recorded application status. Check your application timeline for updates.")
        p.para("Payments assume a constant annual rate and monthly instalments. Fees and taxes are excluded. The final payment clears the remaining balance.",12)

        p.page("Borrower profile","Account information and application record. Contact details are masked.")
        mobile=str(get("mobile_number") or "")
        email=str(get("email") or "")
        kyc=get("kyc_verified")
        dob=get("date_of_birth")
        p.heading("Account details")
        for k,v in [("Account holder",name),("Customer ID",get("customer_id")),("Application ID",str(get("id") or NA)),
                    ("Date of birth",("•• / •• / "+str(dob)[:4]) if dob else NA),("Age",get("age")),
                    ("Gender",get("gender")),("Mobile","••••••"+mobile[-4:] if len(mobile)>4 else NA),
                    ("Email",email[:1]+"•••@•••" if "@" in email else NA),("Address",get("address"))]:
            p.row(k,v)
        p.heading("Employment and loan")
        for k,v in [("Employment",get("employment_status")),("Monthly income",rupees(income)),("Purpose",purpose),
                    ("Applied on",str(d.get("created_at") or NA)[:10] if d.get("created_at") else NA),
                    ("KYC status",NA if kyc is None else "Verified" if kyc else "Unverified"),
                    ("Validity","Snapshot at generation")]:
            p.row(k,v)
        assessment(p,d)

        p.page("Monthly budget","Primary applicant income and monthly commitments.")
        p.heading("Balance before living expenses")
        p.y+=40
        p.text(L,p.y,rupees(remaining),28,"b",B if remaining is None or remaining>=0 else N)
        p.y+=22
        if remaining is not None:
            stack(p,p.y,[emi,debt,max(remaining,0)],39)
            p.y+=54
            p.para("Blue: proposed EMI     /     Light blue: existing debt     /     Grey: balance" if remaining>=0 else "Payments exceed income. The bar compares the two commitments.",11)
        p.heading("Monthly cash flow")
        for k,v in [("Income",rupees(income)),("Existing obligations",rupees(debt)),("Proposed EMI",rupees(emi)),
                    ("EMI-to-income ratio",percent(ratio)),("Debt-to-income ratio",percent(dti))]:
            p.row(k,v)
        p.heading("Budget check")
        p.para("Compare the remaining amount with essential spending and savings. Living costs are not deducted in this projection.")
        repayments(p,rows,amount,interest,total)

        p.page("Loan conditions","Check the signed agreement and Key Facts Statement for binding terms.")
        terms=d.get("terms") or {}
        if terms:
            for key,value in terms.items():
                p.row(key,value)
        else:
            p.para("No lender terms are available for this application.")
        p.heading("Items to confirm")
        p.para("Review prepayment, foreclosure, processing fees, late charges, documentation costs, cancellation and insurance. An undisclosed amount should not be assumed to be zero.")
        p.page("Disclosures and privacy","Confidential assessment record")
        p.heading("Document details")
        p.row("Report ID",ref)
        p.row("Generated",now.strftime("%d %b %Y  %H:%M:%S UTC"))
        p.row("Report version","2.0")
        p.heading("Privacy and consent")
        p.para("Keep this report private. Share it only with authorised recipients. Generating this report does not record consent to a loan or debit mandate.")
        p.heading("Verification and disclosures")
        p.para("Compare the application ID and figures with the record in My Loans. This assessment is not a sanction letter, credit bureau report or statement of regulatory approval.")
        p.heading("Grievance redressal")
        p.para(d.get("contact") or "Use the support section of your account to request corrections. Quote the report ID and identify the disputed entry.")
        p.page("Next steps","Application status: "+status)
        step=("Review the sanction, outstanding signatures and disbursement conditions." if status=="Approved" else
              "Check the decision reasons and request correction of any inaccurate details." if status=="Rejected" else
              "Check your payment schedule and keep receipts for every payment." if status in ("Disbursed","Repaying") else
              "Monitor the application timeline and respond to any outstanding requests.")
        notes(p,[("Decision",step),("Affordability","Monthly commitments exceed the recorded income. Review the requested amount and term." if remaining is not None and remaining<0 else
                "Check income and debt details before relying on the payment estimate." if remaining is None else
                f"Allow for {rupees(remaining)} per month before living expenses after loan payments."),
                ("Documents",f"Review the {product or 'loan'} application checklist in My Loans. Supply only requested identity, income, purpose and security evidence."),
                ("Payment schedule",f"Compare {term} of payments with the agreed schedule and confirm the first due date." if rows else "Confirm the principal, interest rate and repayment period."),
                ("Fees and early repayment","Compare the total cost, fees, insurance and early repayment rules with your offer before signing.")])
        p.cover(None,None,None,ref,True)
        return p.finish()
