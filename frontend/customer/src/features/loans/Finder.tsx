import { guardAction } from "../../../../shared/actionGate";
import { useRef as useActionRef } from "react";
import { regionGroups, matchesRegion } from "../../../../shared/regions";
import { PlannerNav } from "./PlannerNav";
import { Landmark, ScrollText } from "lucide-react";
import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ExternalLink, Printer } from "lucide-react";
import { API_BASE_URL } from "@/services/api";
import { interestSupport, screening, validSource, type Entry } from "./catalogue";
import { money, payment } from "./planning";
import "./estimate.css";
import "./finder.css";

type Claim = { id:string; entry_id:string; title:string; status:string; note:string; updated_at:string; amount:number|null };
const purposes = { EDUCATION:"Education", MEDICAL:"Medical", HOUSING:"Housing", BUSINESS:"Business & work", AGRICULTURE:"Agriculture", OTHER:"Other" };
const token = () => localStorage.getItem("access_token") || sessionStorage.getItem("access_token");
const refresh = { retry:false, gcTime:0, refetchInterval:15000, refetchOnWindowFocus:"always" as const };
const today = () => new Date().toLocaleDateString('sv-SE',{timeZone:"Asia/Kolkata"});

async function read<T>(path:string, signal:AbortSignal, session?:string):Promise<T> {
  const response = await fetch(API_BASE_URL+path, {signal,cache:"no-store",headers:session?{Authorization:"Bearer "+session}:{}});
  if (!response.ok) throw new Error(String(response.status));
  return response.json();
}

export default function Finder() {
    const activeActions = useActionRef(new Set<string>()).current;
  const [session] = useState(token);
  const [search,setSearch] = useState("");
  const [purpose,setPurpose] = useState("");
  const [region,setRegion] = useState("");
  const [income,setIncome] = useState("");
  const [amount,setAmount] = useState("");
  const [months,setMonths] = useState("36");
  const [kind,setKind] = useState("");
  const [rates,setRates] = useState<Record<string,string>>({});
  const [picked,setPicked] = useState<string[]>([]);
  const [consent,setConsent] = useState("");
  const [busy,setBusy] = useState(false);
  const [notice,setNotice] = useState("");
  const catalog = useQuery({...refresh, queryKey:["catalog"],queryFn:({signal})=>read<Entry[]>("/catalog",signal)});
  const claims = useQuery({...refresh, enabled:!!session, queryKey:["own-claims"],queryFn:({signal})=>read<Claim[]>("/claims",signal,session!)});
  useEffect(()=>{
    const check=()=>{if(session!==token()) window.location.reload()};
    window.addEventListener("storage",check);
    window.addEventListener("pageshow",check);
    return ()=>{window.removeEventListener("storage",check);window.removeEventListener("pageshow",check)};
  },[session]);
  const [student,setStudent] = useState({technical:"",merit:"",aid:"",annual:"",delay:""});
  const profile={income,region,amount,...student};
  const date=today();
  const rows = (catalog.isError ? [] : catalog.data ?? []).filter(r=>r.valid_until.slice(0,10)>=date);
  const valid = (!income || (+income>=0 && +income<=1e9)) && (!amount || (+amount>0 && +amount<=1e9))
    && +months>=1 && +months<=360 && Number.isInteger(+months);
  const key = (r:Entry)=>r.id+"-"+r.version;
  const chosen = rows.filter(r=>picked.includes(key(r)));
  const matches = rows.filter(r=>matchesRegion(r.state,region) && (!kind || kind===r.kind) && (!purpose || purpose===r.purpose)
    && [r.title,r.category,r.benefit,r.description].join(" ").toLowerCase().includes(search.trim().toLowerCase()))
    .map(r=>({r,...screening(r,profile)})).sort((a,b)=>a.rank-b.rank||(region ? Number(!!b.r.state)-Number(!!a.r.state) : 0)||a.r.title.localeCompare(b.r.title));
  const track = guardAction(activeActions, "track", async (entry?:Entry, id?:string) => {
    if (busy || !session || session!==token() || (entry && consent!==key(entry))) return;
    setNotice(""); setBusy(true);
    try {
      const response=await fetch(API_BASE_URL+"/claims"+(id?"/"+encodeURIComponent(id):""),{
        method:id?"DELETE":"POST",headers:{Authorization:"Bearer "+session,"Content-Type":"application/json"},
        body:entry?JSON.stringify({entry_id:entry.id, version:entry.version, consent:true}):undefined
      });
      setConsent("");
      await Promise.all([catalog.refetch(),claims.refetch()]);
      setNotice(response.ok ? (id?"Tracking request withdrawn.":"Tracking requested. Check My tracking for updates.") :
        "Request failed. Check your sign-in and the latest scheme and tracking status.");
    } catch {setNotice("Unable to confirm the request. Refresh before trying again.");}
    finally {setBusy(false);}
  });
  return <div className="estimate-page finder">
    <PlannerNav page="schemes"/>
    <main>
      <h1>Find schemes</h1>
      <p>Compare loans, grants and interest support. Your filters stay private. Only tracking requests are saved.</p>
      <article className="filters ui-only">
        <label>Search<input type="search" value={search} placeholder="Bank or scheme" onChange={e=>setSearch(e.target.value)}/></label>
        <label>Purpose<select value={purpose} onChange={e=>setPurpose(e.target.value)}><option value="">All purposes</option>
          {Object.entries(purposes).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label>
        <label>State or union territory<select value={region} onChange={e=>setRegion(e.target.value)}><option value="">All states and UTs</option>
          {regionGroups.map(group => <optgroup key={group.label} label={group.label}>
            {group.options.map(name => <option key={name}>{name}</option>)}
          </optgroup>)}</select></label>
        <label>Annual family income (₹)<input type="number" min={0} placeholder="Optional" value={income} onChange={e=>setIncome(e.target.value)}/></label>
        <label>Amount needed (₹)<input type="number" min={1} placeholder="Optional" value={amount} onChange={e=>setAmount(e.target.value)}/></label>
        <label>Repayment months<input type="number" min={1} max={360} value={months} onChange={e=>setMonths(e.target.value)}/></label>
      </article>
      <details className="ui-only ep-student" open={purpose==="EDUCATION"}>
        <summary className="cursor-pointer font-semibold">Student interest support</summary>
        <p>For CSIS or PM-Vidyalaxmi, enter your family income and loan amount above, then select Compare on the scheme. Confirm your campus on the official list. Estimates assume the entire loan is drawn on day one.</p>
        <a className="ep-link" href="https://pmvidyalaxmi.co.in/" target="_blank" rel="noreferrer">Check eligible institutions <ExternalLink/></a>
        <div className="filters">
          {([["technical","Technical or professional course in India?"],["merit","Merit admission at a listed institution?"],["aid","Other scholarships or subsidies?"]] as const).map(([k,label])=>
            <label key={k}>{label}<select value={student[k]} onChange={e=>setStudent({...student,[k]:e.target.value})}>
              <option value="">Unsure</option><option value="yes">Yes</option><option value="no">No</option></select></label>)}
          <label>Loan rate before support (%)<input type="number" min={0.01} step={0.01} max={100} value={student.annual} onChange={e=>setStudent({...student,annual:e.target.value})}/></label>
          <label>Moratorium months (1–120)<input type="number" min={1} max={120} value={student.delay} onChange={e=>setStudent({...student,delay:e.target.value})}/></label>
        </div>
      </details>
      <div className="ep-actions ep-tabs">
        {["","scheme","bank"].map((k,i)=><button key={k} aria-pressed={kind===k} onClick={()=>setKind(k)}>{["All options","Schemes","Banks"][i]}</button>)}
        <button onClick={()=>{setKind("");setAmount("");setIncome("");setPurpose("");setRegion("");setSearch("");setMonths("36");setConsent("");setPicked([]);setRates({});setStudent({technical:"",merit:"",aid:"",annual:"",delay:""})}}>Reset</button>
        {session && <a href="#tracking">My tracking ({claims.data?.length??0})</a>}
      </div>
      {!valid && <p role="alert">Check your figures. Use a positive amount, nonnegative income, figures up to ₹100 crore and 1–360 whole months.</p>}
      {chosen.length>0 && valid && <article className="compare" id="comparison">
        <h2>Compare {chosen.length} selected options</h2>
        <p>{amount?money(+amount)+" over "+months+" months. ":"Enter an amount for payment estimates. "}EMIs assume a constant annual rate and immediate monthly repayment. Fees, deferred interest and unconfirmed subsidies are excluded. Confirm the APR, fees and total cost with each lender.</p>
        {chosen.map(r=>{
          const support=interestSupport(r,profile,student.annual,student.delay);
          const manual=rates[key(r)] || "";
          const annual=manual ? +manual : r.rate;
          const emi=amount && annual!=null && annual>=0 && annual<=100 && (!r.max_amount || +amount<=r.max_amount) ? payment(+amount,annual,+months):null;
          return <div className="claim" key={key(r)}><strong>{r.title}</strong>
            <p>{r.benefit}</p>
            {r.kind==="bank" && <label className="ui-only">Your quoted annual rate (%) · optional<input type="number" step="0.01" min={0} max={100} value={manual}
              onChange={e=>setRates({...rates,[key(r)]:e.target.value})} placeholder="Use the provider’s current quote"/></label>}
            {r.support_type ? support ? <>
              <p>Simple interest over {student.delay} months at {student.annual}% on {money(+amount)}. Support modelled on up to ₹10 lakh. Compare these alternatives independently. Do not add subsidies together.</p>
              <dl><div><dt>Without support</dt><dd>{money(support.before)}</dd></div>
              <div><dt>Possible subsidy</dt><dd>{money(support.benefit)}</dd></div>
              <div><dt>Interest after support</dt><dd>{money(support.after)}</dd></div></dl>
              <p>Principal and later interest still apply. Check selection, eligible disbursements and claim deadlines with the provider.</p>
            </> : <p>Check student criteria, other aid, annual income, amount, positive rate and moratorium above before estimating support. Existing aid requires provider confirmation.</p>
            : emi!==null?<dl><div><dt>{manual?"Rate you entered":"Annual rate"}</dt><dd>{annual}%</dd></div><div><dt>Monthly EMI</dt><dd>{money(emi)}</dd></div>
              <div><dt>Total repayment</dt><dd>{money(emi * +months)}</dd></div><div><dt>Interest</dt><dd>{money(emi * +months - +amount)}</dd></div></dl>:
              <p>{annual!=null && (annual<0||annual>100)?"Enter a rate from 0 to 100%.":annual==null?"No comparable borrower rate. Check the provider’s terms.":"Check the loan amount before comparing costs."}</p>}
            <p>{screening(r,profile).status} · {r.description}</p>
            {validSource(r.source_url)&&<a className="ep-link" href={r.source_url} target="_blank" rel="noreferrer">Source · {new URL(r.source_url).hostname}</a>}
            <button onClick={()=>setPicked(picked.filter(k=>k!==key(r)))}>Remove</button></div>
        })}
        <div className="ep-actions"><button className="ep-main" onClick={()=>window.print()}><Printer/>Print / Save PDF</button></div>
      </article>}
      <div className="ui-only">
        {catalog.isLoading?<p>Checking available options…</p>:catalog.isError?<p role="alert">Catalogue unavailable. <button onClick={()=>catalog.refetch()}>Retry</button></p>:
        valid && <><h2 className="ep-extra" aria-live="polite">{matches.length} options</h2>
        <p>{region && (matches.some(({r})=>r.state) ? `Showing ${region} and general listings. ` : `No specific listings for ${region} match these filters. `)}{matches.length ? "Select up to three to compare. Confirm eligibility with the provider." : "Try adjusting your filters."}</p>
        {purpose==="EDUCATION" && <p>Confirm the campus, admission route, course, family income, other aid and subsidy claim window. Moratorium support may end before repayment begins.</p>}
        {purpose==="MEDICAL" && <p>Confirm insurance and hospital assistance before borrowing the remaining amount.</p>}</>}
        {notice && <p role="status">{notice}</p>}
        {chosen.length>0 && valid && <a href="#comparison" className="jump-compare">Compare selected ({chosen.length}) ↑</a>}
        <div className="ep-grid">{valid && matches.map(({r,status})=>{
          const selected=picked.includes(key(r));
          const tracked=claims.data?.some(c=>c.entry_id===r.id && !["WITHDRAWN","DECLINED"].includes(c.status));
          return <article key={key(r)}>
            <div className="ep-category"><span>{r.kind==="bank"?<Landmark/>:<ScrollText/>}{r.category}</span><small>{r.state||"General listing"}</small></div>
            <h2>{r.title}</h2><strong>{r.benefit}</strong><p>{r.description}</p>
            <dl>
              {r.max_income!=null && <div><dt>Annual family limit</dt><dd>{money(r.max_income)}</dd></div>}
              {r.max_amount!=null && <div><dt>Listed amount limit</dt><dd>{money(r.max_amount)}</dd></div>}
              {r.rate!=null && <div><dt>Annual reference rate</dt><dd>{r.rate}%</dd></div>}
              <div><dt>Screening</dt><dd>{status}</dd></div>
            </dl>
            <small>Listing valid through {r.valid_until.slice(0,10)} · v{r.version}</small>
            <div className="ep-actions">
              <button aria-pressed={selected} disabled={!selected&&chosen.length>=3} onClick={()=>setPicked([...chosen.filter(x=>x.id!==r.id),...(selected?[]:[r])].map(key))}>{selected?"Selected":"Compare"}</button>
              {validSource(r.source_url)&&<a href={r.source_url} target="_blank" rel="noreferrer">Official source <ExternalLink/></a>}
              {r.kind==="scheme" && (!session?<a href="/login?next=schemes">Sign in to track</a>:tracked?<a href="#tracking">View tracking</a>:
              <button disabled={busy||!claims.isSuccess} onClick={()=>setConsent(consent===key(r)?"":key(r))}>{consent===key(r)?"Cancel":"Track scheme"}</button>)}
            </div>
            {consent===key(r)&&!tracked&&<div className="claim"><p>I agree to save this scheme choice to my account for staff follow-up. No external claim will be filed. I can withdraw the request in My tracking.</p>
              <button disabled={busy} className="ep-main" onClick={()=>track(r)}>Agree and request tracking</button>
              {notice && <p>{notice}</p>}</div>}
          </article>
        })}</div>
        {session && <article className="ep-extra" id="tracking"><h2>My tracking</h2>
          <p>Internal follow-up only. Check actual filing, approval and credits with the provider.</p>
          {claims.isError?<a href="/login?next=schemes">Unable to load tracking. Sign in again.</a>:claims.isLoading?<p>Loading…</p>:
            claims.data?.length ? claims.data.map(c=><div key={c.id} className="claim">
              <strong>{c.title} · {c.status.replace(/_/g," ")}</strong>
              <p>{c.note} {c.amount!=null && money(c.amount)} · {new Date(c.updated_at).toLocaleString("en-IN")}</p>
              {!["WITHDRAWN","CREDITED","DECLINED"].includes(c.status)&&<button disabled={busy} onClick={()=>track(undefined,c.id)}>Withdraw tracking</button>}
            </div>):<p>No tracking requests yet.</p>}
          {notice && <p>{notice}</p>}
        </article>}
      </div>
    </main>
  </div>;
}
