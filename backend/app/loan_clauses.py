"""Supplementary term loan pages. Each review prompt accompanies its clause."""


def clauses() -> list[tuple[str, str, str]]:
    return [
        (
            "Definitions and interpretation",
            "The lender and borrower are the parties identified in the signed agreement. "
            "The facility is the term loan described in the accepted sanction. The limit is "
            "the maximum approved principal. A drawdown is an actual release of funds, "
            "whether in one payment or successive tranches. Outstanding principal is the "
            "amount drawn less principal credited back. Dues are amounts payable under "
            "the agreed terms on or before the relevant date. Arrears are unpaid past dues.",
            "Read the sanction, Key Facts Statement (KFS), repayment schedule and applicable "
            "signed annexures together. Resolve discrepancies in writing before signing.",
        ),
        (
            "Capacity and authority",
            "Each signer must identify the capacity in which they act. An entity or group "
            "must supply its governing documents and authorisation covering the amount, "
            "purpose, representatives and signing rules. Record any joint signature "
            "requirement. A group should retain its member resolution, internal agreement "
            "and allocation record where applicable. Notify the lender of revoked authority "
            "before any further request. Representation alone creates no personal guarantee.",
            "Check the names and authority against the resolution. Never sign blank forms. "
            "Complete the witness and execution details required for each instrument.",
        ),
        (
            "Sanction and permitted use",
            "The lender agrees to lend and the borrower agrees to repay on the accepted "
            "terms, subject to the stated release conditions. Use each advance only for "
            "the approved purpose. Keep invoices, receipts and utilisation records. Obtain "
            "written approval before changing the purpose or supplier where required. "
            "Do not divert funds to unrelated parties, prohibited activities or speculative "
            "transactions outside the sanction.",
            "Match the purpose, limit, own contribution and drawdown period to the sanction. "
            "An undrawn balance is neither a payment received nor a revolving credit line.",
        ),
        (
            "Conditions before disbursement",
            "Before the first release, verify identity, signing authority, accepted loan "
            "terms, payout instructions and any required borrower contribution. For a "
            "secured loan, complete the specified title, valuation, insurance and security "
            "checks. Obtain any required guarantee separately. Before each later tranche, "
            "check the remaining limit, milestone evidence and continuing validity of the "
            "representations relevant to that release.",
            "Record outstanding conditions and explain any hold to the borrower. A waiver "
            "for one drawdown applies only to the condition and release identified in writing.",
        ),
        (
            "Drawdown and disbursement",
            "The borrower should specify the requested sum, date, beneficiary and supporting "
            "invoice or milestone. Verify changes of account independently. Release funds "
            "to the verified borrower account or, where permitted and authorised, directly "
            "to the end beneficiary. Record each value date, amount, transaction reference "
            "and remaining commitment. Reconcile failed or reversed transfers before retrying.",
            "Check the amount credited against the disbursement advice. Report a supplier "
            "dispute promptly. A complaint alone does not amend the repayment schedule.",
        ),
        (
            "Interest and annual cost",
            "Calculate ordinary interest on principal actually disbursed and outstanding "
            "for the period of use, using the agreed rate and day-count basis. Apply each "
            "tranche from its actual release. The annual percentage rate (APR) expresses "
            "the annualised cost using the disclosed cash flows and applicable charges. "
            "It is not a second interest rate applied to the account.",
            "Compare the KFS net proceeds, instalments and total repayment. These clauses "
            "add no fee, penalty, tax rate or reimbursement obligation.",
        ),
        (
            "Rate resets and repayment changes",
            "For a floating rate, identify the published benchmark, agreed spread, reset "
            "frequency and effective date. Explain any change in the instalment, remaining "
            "term and total interest. Give the borrower the available choices under the "
            "product and applicable rules and record the selection. Issue a revised schedule "
            "showing when the change starts. A fixed rate follows its agreed fixed period.",
            "Check the next due date after a reset. A moratorium defers only the payments "
            "specified in its terms. Check how interest during that period is treated.",
        ),
        (
            "Repayment and debit instructions",
            "Pay each instalment by its scheduled date. The schedule separates principal "
            "and interest and shows the closing balance. A standing instruction or NACH "
            "mandate requires separate authority from the account holder specifying the "
            "account, amount or ceiling, frequency and validity. Keep funds available and "
            "check the debit result. A failed debit leaves the unpaid balance due.",
            "Before paying manually, check for a pending retry. Use a verified payment "
            "channel and retain the reference. Cancelling a mandate does not cancel the loan.",
        ),
        (
            "Payment allocation and prepayment",
            "Credit cleared payments under the applicable allocation terms and show the "
            "split between principal, interest and other agreed dues. Identify the oldest "
            "unpaid instalment after posting. For a part prepayment, confirm the effective "
            "date and resulting change in term or instalment. For full repayment, obtain "
            "a dated settlement figure and reconcile any payment in transit.",
            "Request a corrected statement for duplicate or missing credits. A partial "
            "payment may leave the original overdue date unchanged.",
        ),
        (
            "Representations and reporting",
            "The borrower confirms that material information on identity, income, debts, "
            "ownership, litigation and existing security is accurate and complete. Correct "
            "errors promptly. An enterprise must maintain relevant licences and accounts, "
            "provide agreed financial statements and report material changes in control, "
            "constitution, insolvency proceedings or business operations affecting repayment.",
            "Disclose relevant conflicts and related-party interests. Obtain any consent "
            "required by the sanction before restructuring or disposing of secured assets.",
        ),
        (
            "Security and document custody",
            "Only the assets covered by applicable security instruments secure the stated "
            "obligations. Identify each owner, asset, prior charge and registration. "
            "Distinguish copies uploaded, originals inspected and returned, and originals "
            "retained. For each retained item record the description, reference, date, "
            "receiving office and acknowledgement. Resolve missing items before marking "
            "the inventory complete.",
            "Keep the signed receipt. A document upload alone does not evidence physical "
            "delivery or create a mortgage. Confirm any separate registration steps.",
        ),
        (
            "Inspection and insurance",
            "Preserve the secured property and permit reasonable, authorised inspection "
            "of the asset and relevant records. Report material damage, seizure, loss or "
            "competing claims. Do not transfer or further charge the asset in breach of "
            "the security terms. Where insurance is required, maintain the stipulated cover, "
            "provide renewal evidence and notify the insurer and lender of a covered loss.",
            "Verify the insured asset, policy period and beneficiary. Account for claim "
            "proceeds under the policy and security terms before calculating any shortfall.",
        ),
        (
            "Co-borrowers and guarantees",
            "A co-borrower assumes the repayment obligations stated in the signed loan "
            "documents. A surety answers for the debt within the scope of the guarantee. "
            "Identify the principal debtor, covered facility, liability limit if any, "
            "duration, demand procedure and release terms. Marriage or nomination alone "
            "does not make a spouse a surety. A third-party asset owner may provide "
            "security without assuming a separate personal guarantee.",
            "Obtain each applicable signature independently. Verify any promissory note "
            "and delivery letter against the same debt and retain executed copies.",
        ),
        (
            "Lien, set-off and representation",
            "A lien may permit retention of property. Set-off applies an eligible credit "
            "balance against an amount due. Exercise either only to the extent authorised "
            "by law and applicable instruments. Verify ownership, capacity, restrictions "
            "and required notice. Record the account, amount, date and residual debt. "
            "This page grants no general lien, debit mandate or power of attorney.",
            "Check any separate authority for its specific acts, limits and expiry. Do "
            "not infer access to a spouse's account from the borrower's signature.",
        ),
        (
            "Communications and disclosures",
            "Maintain current service addresses and verified contact details. Send notices "
            "by the applicable agreed or legally required method and retain delivery records. "
            "Verify suspicious electronic requests independently. Share relevant account "
            "data with authorised service providers, credit information companies and "
            "authorities only for permitted purposes and with appropriate safeguards.",
            "Report unauthorised instructions promptly. For a reporting error, identify "
            "the disputed entry and supply supporting payment records through the grievance channel.",
        ),
        (
            "Assignment and servicing",
            "A permitted transfer of the debt must preserve applicable borrower protections. "
            "Communicate any change of servicer, collection authority or payment destination "
            "through verified channels. Reconcile the transferred balance, payments in "
            "transit and security records. A servicing agent acts within its appointment "
            "and must identify the lender it represents.",
            "Verify a transfer notice directly with the lender before redirecting payment. "
            "Keep earlier receipts and compare the opening statement with the previous balance.",
        ),
        (
            "Events of default and cure",
            "Potential defaults include missed dues, material misrepresentation, diversion "
            "of proceeds, an unauthorised disposal of security or a material breach of an "
            "agreed undertaking. Assess insolvency, attachment or loss of security under "
            "the applicable contract and law. Identify the breach, supporting facts, amount "
            "due and any available remedy and cure period in the required notice.",
            "Respond with payment evidence or a corrective proposal. A request for relief "
            "alone does not suspend dues. Obtain any revised arrangement in writing.",
        ),
        (
            "Recall and recovery",
            "Following an established default, the lender may suspend further drawings, "
            "recall sums or invoke security or guarantees only as permitted by the executed "
            "terms and law. Observe applicable notice and cure periods. Provide a breakdown "
            "of the demand. Authorised recovery agents must protect confidentiality and "
            "avoid intimidation, harassment and public disclosure of the debt.",
            "Verify agent identity and authority. Obtain a receipt for every collection. "
            "Report misconduct to the lender's grievance officer with dates and references.",
        ),
        (
            "Enforcement and sale proceeds",
            "Use only the lawful enforcement route available for the particular security. "
            "Observe required possession, inventory, valuation, sale notice and redemption "
            "procedures. Account for the sale price and every permitted deduction. Credit "
            "net proceeds to the secured dues and return any surplus to the entitled party "
            "subject to lawful priorities. Pursue a deficiency only against liable parties.",
            "Request the final reconciliation. An overdue classification alone grants no "
            "authority to seize an asset or bypass notice requirements.",
        ),
        (
            "Changes, disputes and closure",
            "Record amendments and waivers with their scope and effective date. A delay in "
            "enforcement does not by itself revise the schedule. Preserve valid provisions "
            "where a term is severable. Use the agreed grievance process and competent "
            "forum under applicable law. Arbitration depends on a valid applicable agreement. "
            "Preserve statutory remedies.",
            "After settlement reconcile all credits, issue closure evidence, stop future "
            "collections and complete applicable charge releases. Return originals against "
            "the inventory to the verified owner or lawful successor and record receipt.",
        ),
        # RBI commercial bank IRAC circular, sections 2, 4 and 8.
        # https://www.rbi.org.in/Scripts/BS_ViewMasterCirculars.aspx?id=12822
        (
            "Overdue and SMA illustration",
            "For an ordinary bank term loan under the RBI 90-day framework, unpaid dues "
            "are flagged at day-end on the due date. SMA means Special Mention Account. "
            "SMA-0 covers up to 30 days overdue, SMA-1 over 30 through 60 and SMA-2 over "
            "60 through 90. Principal or interest overdue for more than 90 days leads to "
            "non-performing asset (NPA) classification under this rule.",
            "Example with continuous non-payment at each day-end in 2022 - 31 March due "
            "and SMA-0, 30 April SMA-1, 30 May SMA-2, 29 June NPA. These are classification "
            "dates, not grace periods. Crop-season loans and revolving facilities can follow different tests.",
        ),
        (
            "Partial payment and NPA upgrade",
            "Assume Rs 10,000 due on 31 March and no earlier arrears. If Rs 4,000 is "
            "credited to that instalment on 10 April, Rs 6,000 remains overdue from "
            "31 March. If another Rs 10,000 falls due on 30 April and Rs 6,000 clears "
            "the oldest dues first that day, the remaining Rs 10,000 dates from 30 April. "
            "This example assumes no other entries.",
            "Under the ordinary RBI bank rule, upgrading an NPA to standard requires "
            "clearing all principal and interest arrears across the borrower's facilities "
            "with that bank. Special cases such as restructuring may require further conditions.",
        ),
    ]
