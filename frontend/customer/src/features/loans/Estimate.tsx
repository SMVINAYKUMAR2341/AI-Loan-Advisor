import { PlannerNav } from "./PlannerNav";
import { FormEvent, useEffect, useState } from "react";
import { Wallet, ArrowRight, Printer, Calculator } from "lucide-react";
import { money, plan, purposes, type Purpose, type Scenario } from "./planning";
import "./estimate.css";

function Field({ name, label, initial = "", min = 0, max = 1e9, step = 1 }: {
  name: string; label: string; initial?: number | string; min?: number; max?: number; step?: number;
}) {
  return <label>{label}<input type="number" name={name} defaultValue={initial} required
    min={min} max={max} step={step} inputMode={step === 1 ? "numeric" : "decimal"}/></label>;
}

function Rows({ items }: {items: [string, string][]}) {
  return <dl>{items.map(([k,v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}</dl>;
}

function Result({ scenario: s, date, edit, finish }: { scenario: Scenario; date: string; edit: () => void; finish: () => void }) {
  const [report, setReport] = useState(false);
  const a = plan(s), b = a.budget;
  const [title, cost, funding, other] = purposes[s.purpose];
  const ratio = (v: number) => v.toFixed(2) + "%";
  return <>
    <div className="ep-top"><span>{title} · {date}</span><span>No application submitted</span></div>
    <h1>{report ? "Your planning report" : a.amount ? "Your payment estimate" : "Your costs are covered"}</h1>
    <div className="ep-grid">
      <article>
        <h2>{a.amount ? "Estimated monthly payment" : "Remaining funding needed"}</h2>
        <strong className="ep-big">{money(a.emi)}</strong>
        {a.amount ? <p>{s.months} payments at an assumed {s.rate}% per year.</p> :
          <p>Your contributions cover the planned expense. No borrowing is required for this scenario.</p>}
        <Rows items={[[cost, money(s.cost)], [funding, money(s.funding)], [other, money(s.other)],
          ["Amount to borrow", money(a.amount)]]}/>
        {s.delay > 0 && <><Rows items={[["Months before payments", String(s.delay)],
          ["Deferred interest", money(a.deferred)], ["Opening repayment balance", money(a.balance)]]}/>
          <p>Assumes the full amount is drawn upfront. Simple interest builds during the delay and is added once before repayment.</p></>}
        <Rows items={[["Total interest",money(a.interest)],["Total repayment",money(a.total)]]}/>
      </article>
      <article>
        <h2>{b ? "Your monthly budget" : "Payment-only estimate"}</h2>
        {b ? <>
          <Rows items={[[s.joint ? "Combined income" : "Take-home income",money(b.income)],
            ["Other debt after payoff",money(b.debt)],["Total monthly debt payments",money(b.obligations)],
            ["New EMI / income",ratio(b.emiShare)],["All debt payments / income (FOIR)",ratio(b.foir)],
            ["Living costs",money(s.living)],["Monthly balance",money(b.remaining)]]}/>
          <p>{b.remaining < 0 ? "These payments and costs exceed the income entered." : "The balance covers any spending or savings you haven’t included."}</p>
          {b.beforePayoff !== null && <p>Until the existing loans are paid off, the monthly balance would be {money(b.beforePayoff)}.</p>}
          {s.joint && <p>Both incomes and debts are included for planning only. No one has been added to a loan.</p>}
        </> : <p>Add a budget to see the share of income used by debt and test a drop in earnings.</p>}
        {!report && <button className="ep-main" onClick={()=>setReport(true)}>View full report <ArrowRight/></button>}
      </article>
    </div>
    {report && <article className="ep-extra">
      <h2>What could change?</h2>
      {a.amount > 0 && a.longer && <p>With {a.longer} monthly payments at the same rate, the EMI would be <b>{money(a.alternative)}</b>.
        Total repayment would be {money(a.alternativeTotal)}, a difference of {money(a.alternativeTotal-a.total)}.</p>}
      {b && <><p>Keeping debt payments and living costs unchanged, your monthly balance would be</p>
        <Rows items={[["After a 20% income drop", money(b.reduced)]]}/>
        {s.joint && <Rows items={[["With only your income",money(b.primaryOnly)],["With only the other income",money(b.secondOnly)]]}/>}</>}
      {!b && (!a.longer || !a.amount) && <p>Edit the plan to compare a different amount or term.</p>}
      <p>{purposes[s.purpose][4]}</p>
      <p>Equal monthly payments on a reducing balance. Totals use unrounded payments. Amounts are displayed to the nearest rupee.</p>
    </article>}
    <p className="ep-note">Based on your entries. Fees, taxes and insurance premiums excluded. This is a planning estimate, not a credit score, loan decision or lender offer.</p>
    <div className="ep-actions">
      {report && <button className="ep-main" onClick={()=>window.print()}><Printer/> Print / Save PDF</button>}
      <button onClick={edit}>Edit figures</button><button onClick={finish}>Finish and clear</button>
      <a href="/schemes" target="_blank" rel="noreferrer">Compare schemes in a new tab</a>
      <a href="/dashboard?section=apply">Apply separately <ArrowRight/></a>
    </div>
  </>;
}

export default function Estimate() {
  const [purpose, setPurpose] = useState<Purpose>("PERSONAL");
  const [budget, setBudget] = useState(false);
  const [joint, setJoint] = useState(false);
  const [error, setError] = useState("");
  const [snapshot, setSnapshot] = useState<{scenario: Scenario; date: string} | null>(null);
  const [done, setDone] = useState(false);
  const [,cost,funding,other,hint] = purposes[purpose];

  useEffect(()=>{
    window.scrollTo(0,0);
    document.getElementById("ep-main")?.focus({preventScroll:true});
  },[snapshot,done]);

  function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const n = (key: string) => Number(form.get(key) ?? 0);
    const scenario: Scenario = {
      purpose, cost:n("cost"), funding:n("funding"), other:n("other"), rate:n("rate"),
      months:n("months"), delay:n("delay"), income:budget ? n("income") : null,
      debt:n("debt"), living:n("living"), replaced:n("replaced"), joint:budget && joint,
      jointIncome:n("jointIncome"), jointDebt:n("jointDebt"),
    };
    try {
      plan(scenario);
      setSnapshot({scenario, date:new Date().toLocaleDateString("en-IN",{day:"numeric",month:"short",year:"numeric"})});
    } catch (e) { setError((e as Error).message); }
  }

  function finish() {
    setSnapshot(null); setPurpose("PERSONAL"); setJoint(false); setBudget(false); setError(""); setDone(true);
  }
  return <div className="estimate-page">
    <PlannerNav page="estimate"/>
    <main tabIndex={-1} id="ep-main">
      {done ? <article><h1>Plan cleared</h1><p>No application was sent. Any PDF you saved remains on your device.</p>
        <div className="ep-actions"><button className="ep-main" onClick={()=>setDone(false)}>New estimate</button><a href="/">Return home</a></div></article> :
      <>
        <form hidden={!!snapshot} autoComplete="off" onSubmit={calculate} onChange={()=>setError("")}>
          <h1>Private estimate</h1>
          <p>Estimate your monthly payment without a credit enquiry. Your figures stay on this page.</p>
          <div className="ep-grid">
            <article>
              <h2><Calculator/> Loan details</h2>
              <label>Purpose<select value={purpose} onChange={e=>setPurpose(e.target.value as Purpose)}>
                {Object.entries(purposes).map(([key,value])=><option key={key} value={key}>{value[0]}</option>)}
              </select></label>
              <div key={purpose}>
                <Field name="cost" label={cost+" (₹)"} min={1}/>
                <div className="ep-fields"><Field name="funding" label={funding+" (₹)"} initial={0}/><Field name="other" label={other+" (₹)"} initial={0}/></div>
              </div>
              <p>{hint}</p>
              <div className="ep-fields">
                <Field name="rate" label="Assumed annual rate (%)" initial={12} step={.01} max={100}/>
                <Field name="months" label="Repayment months" initial={36} min={1} max={360}/>
              </div>
              {purpose==="EDUCATION" && <Field name="delay" label="Months before repayment starts" initial={0} max={120}/>}
            </article>
            <article>
              <h2><Wallet/> Monthly budget</h2>
              <p>Optional. Compare the new payment with your income and existing commitments.</p>
              <label className="ep-check"><input type="checkbox" checked={budget} onChange={e=>{setBudget(e.target.checked);setJoint(false)}}/> Include my monthly budget</label>
              {budget && <>
                <Field name="income" label="Monthly take-home income (₹)" min={1}/>
                <Field name="debt" label="Existing monthly debt payments (₹)" initial={0}/>
                {purpose==="DEBTCONSOLIDATION" && <Field name="replaced" label="Monthly payments that will end (₹)" initial={0}/>}
                <Field name="living" label="Monthly living costs, excluding debt (₹)" initial={0}/>
                <label className="ep-check"><input type="checkbox" checked={joint} onChange={e=>setJoint(e.target.checked)}/> Compare a joint repayment plan</label>
                {joint && <><p>Use hypothetical figures. Marriage alone does not add a borrower. Count shared expenses and debts just once.</p>
                  <Field name="jointIncome" label="Other monthly income (₹)" min={1}/>
                  <Field name="jointDebt" label="Other monthly debt payments (₹)"/>
                </>}
              </>}
              {error && <p role="alert">{error}</p>}
              <div className="ep-actions"><button className="ep-main" type="submit">View estimate <ArrowRight/></button></div>
              <p>Print a report or finish without applying. Estimates use a fixed rate and exclude fees.</p>
            </article>
          </div>
        </form>
        {snapshot && <Result {...snapshot} edit={()=>setSnapshot(null)} finish={finish}/>}
      </>}
    </main>
  </div>;
}
