import { payment } from "@/features/loans/planning";
import { useEffect, useState } from "react";
import { ArrowUp, ArrowUpRight, Menu, MessageCircle, Plus, X } from "lucide-react";
import { getSiteConfig, getSiteStats, type SiteConfig, type SiteStats } from "@/services/api";
import BankJourney from "@/features/landing/BankJourney";
import "@fontsource-variable/dm-sans";
import "@fontsource/instrument-serif/latin-400.css";
import "@fontsource/instrument-serif/latin-400-italic.css";
import "@/features/landing/landing.css";

function Brand() {
  return <a href="#top" aria-label="LoanAdvisor home" className="la-brand">
    <svg viewBox="0 0 42 42" fill="currentColor" aria-hidden="true">
      <path d="M21 1 41 11v3L21 5 1 14v-3zm0 7 15 7H6zM5 18h5v15H5zm9 0h5v15h-5zm9 0h5v15h-5zm9 0h5v15h-5zM4 35h34v2H4zm-3 4h40v2H1z"/>
    </svg>LoanAdvisor
  </a>;
}

const steps = [
  ["Tell us about your loan", "Choose an amount and repayment period. Enter your income, existing payments and credit information so we can assess eligibility."],
  ["Review the decision", "Check your dashboard for your decision, the factors behind it and any requests from a loan officer."],
  ["Verify your details", "If approved, upload the requested documents, verify your bank account and review the terms before signing."],
  ["Track your repayments", "Once the funds are disbursed, check upcoming instalments, make payments and follow the remaining balance from your dashboard."],
];
const officer = [
  ["Find the application", "Use the application reference to look up the borrower’s details and the model’s assessment."],
  ["Record the review", "Review the application, explain the decision and request any missing documents."],
  ["Verify documents", "Check the submitted files, account verification and signed agreement before releasing funds."],
  ["Monitor the loan", "Record the disbursement and follow payment status and overdue instalments in the admin dashboard."],
];
const faqs = [
  ["Can I get a report without applying?", "Yes. Choose Private estimate, enter your figures and open the full report. You can save a PDF without signing in or submitting an application."],
  ["How is eligibility assessed?", "The assessment uses information such as income, existing debt, credit history and loan amount. A model estimates risk and lending rules are applied. Some applications require manual review."],
  ["What documents will I need?", "Your dashboard lists the required identity, address and financial documents for your application. You can see which files are verified and which need another upload."],
  ["Where do I find my application status?", "Sign in and open My Loans to see the latest decision, outstanding steps and repayment schedule."],
];
const money = (v:number) => "₹" + Math.round(v).toLocaleString("en-IN");
function Planner({config}:{config:SiteConfig | null}) {
  const [values, setValues] = useState([500000,12,36]);
  const [amount,rate,months] = values;
  const emi = payment(amount,rate,months);
  function range(i:number, name:string, min:number, max:number, step:number, display:string) {
    return <label className="la-range"><span>{name}<strong>{display}</strong></span>
      <input type="range" min={min} max={max} value={values[i]} step={step} aria-valuetext={display}
        style={{backgroundSize: ((values[i]-min)/(max-min)*100) + "% 3px"}}
        onChange={e => setValues(values.map((v,j) => j===i ? Number(e.target.value) : v))} />
    </label>;
  }
  return <section id="calculator" className="la-section la-planner">
    <div className="la-caption">Loan calculator</div>
    <h2>Plan your <em>payments.</em></h2>
    <div className="la-grid">
      <div>
          {range(0,"Loan amount",10000,5000000,10000,money(amount))}
          {range(1,"Annual interest rate",1,30,.05,rate+"%")}
          {range(2,"Repayment period",6,360,6,months+" months")}
      </div>
      <div className="la-estimate">
        <div className="la-caption">Estimated monthly EMI</div>
        <output>{money(emi)}</output>
          <p>Total interest <b>{money(emi*months-amount)}</b></p>
          <p>Total repayment <b>{money(emi*months)}</b></p>
          <small>Illustration only, excluding fees. {config && <>Published rates range from {config.rate_range.min}% to {config.rate_range.max}% per year. Processing fee: {config.processing_fee_percent}%.</>}</small>
        <a href="/estimate" className="la-primary">Plan my budget <ArrowUpRight/></a>
      </div>
    </div>
  </section>;
}
export default function Index() {
  const [menu,setMenu] = useState(false);
  const [solid,setSolid] = useState(false);
  const [admin,setAdmin] = useState(false);
  const [config,setConfig] = useState<SiteConfig|null>(null);
  const [stats,setStats] = useState<SiteStats|null>(null);
  useEffect(()=>{
    getSiteConfig().then(setConfig);
    getSiteStats().then(setStats);
    const scroll = () => setSolid(window.scrollY > 40);
    scroll();
    window.addEventListener("scroll",scroll);
    return () => window.removeEventListener("scroll",scroll);
  },[]);
  return <div id="top" className="la" onKeyDown={e=>{if(e.key==="Escape") setMenu(false)}}>
    <header className={"la-header"+(solid||menu?" solid":"")} onClick={e=>{if((e.target as HTMLElement).closest("a")) setMenu(false)}}>
      <Brand/>
      <nav className={menu?"open":""} id="la-nav">
        <a href="#how-it-works">How it works</a>
        <a href="/estimate">Private estimate</a>
        <a href="/schemes">Find schemes</a>
        <a href="#faq">FAQs</a>
        <button onClick={()=>{setMenu(false); window.dispatchEvent(new Event("loan:chat"))}}><MessageCircle/> Ask advisor</button>
      </nav>
      <a href="/login" className="la-login">Sign in <ArrowUpRight/></a>
      <button className="la-toggle" aria-label={menu?"Close navigation":"Open navigation"} aria-controls="la-nav" aria-expanded={menu} onClick={()=>setMenu(!menu)}>{menu?<X/>:<Menu/>}</button>
    </header>
    <main>
      <BankJourney/>
      <section className="la-section la-grid la-process" id="how-it-works">
        <div><div className="la-caption">How it works</div>
          <h2>From application<br/>to <em>repayment.</em></h2>
          <div className="la-tabs"><button aria-pressed={!admin} onClick={()=>setAdmin(false)}>Borrower</button><button aria-pressed={admin} onClick={()=>setAdmin(true)}>Loan officer</button></div>
        </div>
        <ol>{(admin?officer:steps).map(([title,desc],i)=><li key={title}><span>0{i+1}</span><div><h3>{title}</h3><p>{desc}</p></div></li>)}</ol>
      </section>
      <Planner config={config}/>
      <section className="la-section la-grid" id="faq">
        <div><div className="la-caption">FAQs</div><h2>Common<br/><em>questions.</em></h2>
          <button className="la-text" onClick={()=>window.dispatchEvent(new Event("loan:chat"))}><MessageCircle/> Ask the advisor</button>
        </div>
        <div>{faqs.map(([q,a])=><details key={q}><summary>{q}<Plus/></summary><p>{a}</p></details>)}</div>
      </section>
      <section id="why-choose-us" className="la-section la-last">
        <div className="la-caption">LoanAdvisor</div>
        <h2>Ready to <em>begin?</em></h2>
        <a className="la-primary" href="/signup">Create an account <ArrowUpRight/></a>
        {stats && <small>{stats.applications_processed.toLocaleString("en-IN")} applications processed · {money(stats.amount_disbursed)} disbursed</small>}
      </section>
    </main>
    <footer><Brand/><span>© {new Date().getFullYear()} LoanAdvisor</span><a className="la-text" href="#top">Back to top <ArrowUp/></a></footer>
  </div>;
}

