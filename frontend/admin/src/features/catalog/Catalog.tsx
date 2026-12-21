import { guardAction } from "../../../../shared/actionGate";
import { useRef as useActionRef } from "react";
import { regionGroups } from "../../../../shared/regions";
import { useState, type FormEvent } from "react";
import { ExternalLink, Plus, RefreshCw } from "lucide-react";
import { AdminLayout } from "@/components/layout/AdminLayout";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "@/components/ui/dialog";
import { useAdminFeed } from "@/hooks/use-admin-feed";
import { ApiError, apiFetch } from "@/services/api";

type Entry = {
  support_type?: "CSIS" | "PMVL" | null;
  id: string; kind: "scheme" | "bank"; category: string; title: string; purpose: string;
  benefit: string; description: string; source_url: string; state: string | null;
  max_income: number | null; max_amount: number | null; rate: number | null;
  valid_until: string; updated_at: string; version: number; editor_id: string | null;
  status: "PUBLISHED" | "DRAFT" | "SUSPENDED" | "EXPIRED";
};
type Claim = {
  id: string; entry_id: string; title: string; user_id: string; status: string;
  snapshot?: Omit<Entry,"editor_id"|"status">; note: string; updated_at: string; amount: number | null;
};
type Log = {action: string; target: string; actor_id: string; created_at: string; detail: string};
type Panel = {action:"Edit" | "Publish" | "Suspend"; item: Entry} | {action:"Create"} | {action:"Update claim"; claim:Claim};
const tabs = ["Schemes", "Bank products", "Claims", "Audit log"] as const;
const fields = "block w-full mt-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:outline-teal-400 [color-scheme:dark]";
const flex = "flex flex-wrap items-center gap-3";
const purposes = ["EDUCATION", "MEDICAL", "HOUSING", "BUSINESS", "AGRICULTURE", "OTHER"];
const openClaims = ["REQUESTED", "REVIEWING", "DOCUMENTS_REQUIRED"];
const amount = (n:number | null) => n == null ? "Unspecified" : "₹" + n.toLocaleString("en-IN");
const date = (s:string) => new Date(s).toLocaleString("en-IN");

function Tag({status}: {status:string}) {
  const tone = ["PUBLISHED","CREDITED"].includes(status) ? "text-teal-300 bg-teal-950" :
    ["EXPIRED","SUSPENDED","DECLINED"].includes(status) ? "text-rose-300 bg-rose-950" : "text-amber-300 bg-amber-950";
  return <span className={"inline-block rounded px-2 py-1 text-xs font-semibold " + tone}>{status.replace(/_/g," ")}</span>;
}

function Source({entry:e}: {entry:Pick<Entry,"source_url">}) {
  return /^https:\/\//i.test(e.source_url) ? <a className="inline-flex items-center gap-1 underline text-teal-300" href={e.source_url}
    target="_blank" rel="noopener noreferrer">Official source <ExternalLink size={13}/></a> : <span>Source needs review</span>;
}

function EntryForm({item:e,bank}: {item?:Entry; bank:boolean}) {
  const [kind, setKind] = useState<Entry["kind"]>(e?.kind ?? (bank ? "bank" : "scheme"));
  const [purpose, setPurpose] = useState(e?.purpose ?? "EDUCATION");
  return <>
    {e?.status === "PUBLISHED" && <p className="text-amber-200">Saving this draft immediately removes the published version from customer search until another reviewer publishes it.</p>}
    <div className="grid gap-4 sm:grid-cols-2">
      <label>Type<select name="kind" disabled={!!e} value={kind} onChange={ev=>setKind(ev.target.value as Entry["kind"])} className={fields}>
        <option value="scheme">Scheme</option><option value="bank">Bank product</option>
      </select></label>
      <label>Category<input className={fields} name="category" required defaultValue={e?.category} placeholder="e.g. Students"/></label>
      <label className="sm:col-span-2">Scheme or bank product name<input className={fields} name="title" required defaultValue={e?.title}/></label>
      <label className="sm:col-span-2">Benefit<input className={fields} name="benefit" required defaultValue={e?.benefit}/></label>
      <label className="sm:col-span-2">Conditions and required documents<textarea rows={4} className={fields} name="description" required defaultValue={e?.description}/></label>
      <label>Purpose<select name="purpose" value={purpose} onChange={ev=>setPurpose(ev.target.value)} className={fields}>{purposes.map(p=><option key={p}>{p}</option>)}</select></label>
      <label>State or union territory<select className={fields} name="state" defaultValue={e?.state ?? ""}>
          <option value="">All states and UTs</option>
          {e?.state && !regionGroups.some(g=>g.options.includes(e.state!)) && <option>{e.state}</option>}
          {regionGroups.map(group => <optgroup key={group.label} label={group.label}>
            {group.options.map(name => <option key={name}>{name}</option>)}
          </optgroup>)}</select></label>
      {kind==="scheme" && purpose==="EDUCATION" && <label className="sm:col-span-2">
        Student interest support
        <select className={fields} name="support_type" defaultValue={e?.support_type ?? ""}>
          <option value="">No special screening</option>
          <option value="CSIS">PM-USP CSIS</option>
          <option value="PMVL">PM-Vidyalaxmi</option>
        </select>
        <span className="text-slate-400">Select only the applicable programme for student screening. Never combine both subsidies.</span>
      </label>}
      <label>Max annual family income (₹)<input type="number" min="1" className={fields} name="max_income" defaultValue={e?.max_income ?? ""}/></label>
      <label>Max loan amount (₹)<input type="number" min="1" className={fields} name="max_amount" defaultValue={e?.max_amount ?? ""}/></label>
      <label>Annual borrower rate (%)<input type="number" min="0" max="100" step="0.01" className={fields} name="rate" defaultValue={e?.rate ?? ""}/></label>
      <label>Valid through<input type="date" className={fields} name="valid_until" required defaultValue={e?.valid_until}/></label>
      <p className="sm:col-span-2 text-slate-400">Leave unknown limits and rates blank. Keep subsidies, conditional benefits and historical prices out of the borrower rate field. Set a review date within 31 days for priced products.</p>
      <label className="sm:col-span-2">Official source URL (.in, .org or .com)<input type="url" pattern="https://.+" name="source_url" required className={fields} defaultValue={e?.source_url}/></label>
    </div>
  </>;
}

function ClaimForm({claim}: {claim:Claim}) {
  const [status, setStatus] = useState(claim.status === "REQUESTED" ? "REVIEWING" : claim.status);
  return <>
    <h3 className="font-semibold">{claim.title}</h3>
    <p className="break-all">Customer {claim.user_id}</p>
    <label>Status<select className={fields} name="status" value={status} onChange={event=>setStatus(event.target.value)}>
      <option value="REVIEWING">Reviewing</option><option value="DOCUMENTS_REQUIRED">Request documents</option>
      <option value="CREDITED">Record verified credit</option><option value="DECLINED">Decline claim</option>
    </select></label>
    <label>Note visible to customer<textarea className={fields} required name="note" maxLength={1000} rows={3} placeholder="Explain the outcome or next step"/></label>
    {status === "CREDITED" && <label>Verified credit amount (₹)<input className={fields} type="number" min="0.01" step="0.01" required name="amount"/></label>}
    {["CREDITED","DECLINED"].includes(status) && <label className="block text-amber-200"><input type="checkbox" required/> I verified the outcome. This closes the claim without transferring money.</label>}
  </>;
}

function Summary({item:e}: {item:Entry}) {
  return <div className="space-y-2 text-sm break-words">
    <h3 className="text-base font-semibold text-white">{e.title}</h3>
    <p>{e.benefit}</p><p className="whitespace-pre-wrap text-slate-400">{e.description}</p>
    <p>{e.category} · {e.purpose} · {e.state || "All states"} · {e.rate == null ? "Rate unspecified" : e.rate + "% p.a."}</p>
    {e.kind==="scheme" && e.purpose==="EDUCATION" && e.support_type && <p>Student screening · {e.support_type==="CSIS" ? "PM-USP CSIS" : "PM-Vidyalaxmi"} only. Do not combine subsidies.</p>}
    <p>Income ceiling {amount(e.max_income)} · Loan ceiling {amount(e.max_amount)}</p>
    <p>Valid through {e.valid_until} · Version {e.version} · <Source entry={e}/></p>
    <p className="text-xs text-slate-400">Last editor {e.editor_id || "Initial import"} · {date(e.updated_at)}</p>
  </div>;
}

type Revision = {action:string; created_at:string; actor_id:string|null; revision:Entry};
function History({item}: {item:Entry}) {
  const history = useAdminFeed("catalog-history-"+item.id, () =>
    apiFetch<Revision[]>("/admin/catalog/"+item.id+"/history"));
  return <>
    <DialogTitle>Rate and revision history</DialogTitle>
    <DialogDescription>{item.title} · Latest changes first. Past rates are for reference only.</DialogDescription>
    {history.error && <p role="alert">{history.error.message}</p>}
    {history.isLoading ? <p>Loading revisions…</p> : history.data?.length===0 && <p>No revisions recorded.</p>}
    {history.data?.map(({action, created_at, actor_id, revision}, index)=>
      <article className="border-t border-slate-700 pt-4 space-y-3" key={index}>
        <div className={flex}><Tag status={action}/> <span className="font-semibold">Version {revision.version}</span>
          <span>{date(created_at)}</span></div>
        <p className="text-xs text-slate-400 break-all">Recorded by {actor_id || "System"}</p>
        <Summary item={revision}/>
      </article>
    )}
  </>;
}

async function save(panel:Panel, data:FormData) {
  const val = (k:string) => String(data.get(k) ?? "").trim();
  const num = (k:string) => val(k) === "" ? null : Number(val(k));
  const send = (url:string, method:string, body:unknown) => apiFetch(url,{method,body:JSON.stringify(body)});
  if (panel.action === "Update claim") return send("/admin/claims/" + panel.claim.id, "PUT", {
    updated_at:panel.claim.updated_at, status:val("status"), note:val("note"), amount:num("amount"),
  });
  if (panel.action === "Create" || panel.action === "Edit") {
    const e = "item" in panel ? panel.item : undefined;
    return send(e ? "/admin/catalog/"+e.id : "/admin/catalog", e ? "PUT":"POST", {
      version:e?.version, kind:e?.kind ?? val("kind"), support_type:val("support_type") || null, title:val("title"), category:val("category"), benefit:val("benefit"),
      description:val("description"), source_url:val("source_url"), purpose:val("purpose"), state:val("state") || null,
      max_income:num("max_income"), max_amount:num("max_amount"), rate:num("rate"), valid_until:val("valid_until"),
    });
  }
  return send("/admin/catalog/"+panel.item.id+"/status","POST",{
    version:panel.item.version, status:panel.action === "Publish" ? "PUBLISHED" : "SUSPENDED",
  });
}

export default function Catalog() {
    const activeActions = useActionRef(new Set<string>()).current;
  const [tab, setTab] = useState<typeof tabs[number]>("Schemes");
  const [q,setQ] = useState("");
  const [filter,setFilter] = useState("");
  const [historical,setHistorical] = useState<Entry | null>(null);
  const [panel,setPanel] = useState<Panel | null>(null);
  const [error,setError] = useState("");
  const [saving,setSaving] = useState(false);
  const [notice,setNotice] = useState("");
  const catalog = tab === "Schemes" || tab === "Bank products";
  const bank = tab === "Bank products";
  const entries = useAdminFeed("catalog",()=>apiFetch<Entry[]>("/admin/catalog"),catalog);
  const claims = useAdminFeed("claims",()=>apiFetch<Claim[]>("/admin/claims"),tab==="Claims");
  const history = useAdminFeed("catalog-audit",()=>apiFetch<Log[]>("/admin/catalog/audit"),tab==="Audit log");
  const feed = catalog ? entries : tab==="Claims" ? claims : history;
  const matches = (r:object) => Object.values(r).join(" ").toLowerCase().includes(q.trim().toLowerCase());
  const items = (entries.data ?? []).filter(e=>e.kind===(bank?"bank":"scheme") && (!filter || e.status===filter) && matches(e));
  const requests = (claims.data ?? []).filter(c=>(!filter || c.status===filter) && matches(c));
  const logs = (history.data ?? []).filter(matches);
  const count = catalog ? items.length : tab==="Claims" ? requests.length : logs.length;
  const open = (p:Panel) => {setPanel(p); setError(""); setNotice("");};
  const submit = guardAction(activeActions, "submit", async (event:FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!panel || saving) return;
    setSaving(true);
    setError("");
    try {
      await save(panel,new FormData(event.currentTarget));
      setPanel(null);
      setNotice(["Edit","Create"].includes(panel.action) ? "Draft saved for a second reviewer." : "Change recorded.");
      await feed.refetch();
    } catch(err) {
      setError(err instanceof ApiError && err.status===422 && typeof err.body.detail !== "string" ? "Check the source URL, field lengths, limits and dates." :
        err instanceof Error ? err.message : "Save failed. Refresh before retrying.");
    } finally { setSaving(false); }
  });
  return <AdminLayout><section className="space-y-5 text-slate-200">
    <header className={flex}>
      <div className="flex-1 min-w-48">
        <h2 className="text-2xl font-semibold text-white">Schemes & banks</h2>
        <p className="text-sm text-slate-400">Only published, current entries appear in customer search.</p>
      </div>
      <Button variant="outline" disabled={feed.isFetching} onClick={()=>void feed.refetch()}><RefreshCw size={16}/>Refresh</Button>
      {catalog && <Button onClick={()=>open({action:"Create"})}><Plus size={16}/>New {bank?"bank product":"scheme"}</Button>}
    </header>
    <div className="flex gap-1 flex-wrap border-b border-slate-700">
      {tabs.map(t=><button key={t} aria-pressed={tab===t} onClick={()=>{setTab(t);setFilter("");setQ("");setNotice("");}}
        className={"px-3 py-3 text-sm font-medium " + (tab===t ? "border-b-2 border-teal-300 text-teal-300" : "text-slate-400 hover:text-white")}>{t}</button>)}
    </div>
    <div className={flex}>
      <input className={fields+" min-w-40 flex-1"} aria-label="Search records" type="search" placeholder={"Search "+tab.toLowerCase()} value={q} onChange={e=>setQ(e.target.value)}/>
      {tab!=="Audit log" && <select className={fields+" w-auto"} aria-label="Filter status" value={filter} onChange={e=>setFilter(e.target.value)}>
        <option value="">All statuses</option>
        {(catalog ? ["PUBLISHED","DRAFT","SUSPENDED","EXPIRED"] : [...openClaims,"CREDITED","DECLINED","WITHDRAWN"]).map(s=><option key={s} value={s}>{s.replace(/_/g," ")}</option>)}
      </select>}
      <span className="text-sm text-slate-400">{count} results</span>
    </div>
    {notice && <p role="status" className="text-teal-300">{notice}</p>}
    {feed.error && <p role="alert" className="text-rose-300">Refresh failed. Data may be outdated. {feed.error.message}</p>}
    {feed.isLoading ? <p>Loading records…</p> : !count && !feed.error && <p>No matching records.</p>}
    <div className="divide-y divide-slate-700 rounded-xl bg-gray-900/95">
      {catalog && items.map(item=><article key={item.id} className="p-5 space-y-4">
        <Tag status={item.status}/>
        <Summary item={item}/>
        <div className={flex}>
          <Button variant="outline" size="sm" onClick={()=>open({action:"Edit",item})}>Edit</Button>
          <Button variant="outline" size="sm" onClick={()=>setHistorical(item)}>Revision history</Button>
          {item.status==="DRAFT" && <Button size="sm" onClick={()=>open({action:"Publish",item})}>Review for publication</Button>}
          {item.status==="PUBLISHED" && <Button size="sm" variant="destructive" onClick={()=>open({action:"Suspend",item})}>Suspend</Button>}
        </div>
      </article>)}
      {tab==="Claims" && requests.map(claim=><article key={claim.id} className="p-5 space-y-3 text-sm break-words">
        <div className={flex}><Tag status={claim.status}/><strong>{claim.title}</strong><span>{date(claim.updated_at)}</span></div>
        <p>Customer {claim.user_id} · Claim {claim.id}</p>
        {claim.snapshot && <details>
          <summary className="cursor-pointer text-teal-300">Terms at request · Version {claim.snapshot.version}</summary>
          <p>{claim.snapshot.benefit}</p><p>{claim.snapshot.description}</p><Source entry={claim.snapshot}/>
        </details>}
        <p>{claim.note}</p>
        {claim.amount!=null && <p>Recorded credit {amount(claim.amount)}</p>}
        {openClaims.includes(claim.status) && <Button size="sm" onClick={()=>open({action:"Update claim",claim})}>Update claim</Button>}
      </article>)}
      {tab==="Audit log" && logs.map((log,i)=><article key={i} className="p-5 space-y-1 text-sm break-words">
        <p><strong className="text-teal-300">{log.action}</strong> · {date(log.created_at)}</p>
        <p>Record {log.target} · Actor {log.actor_id}</p>
        <p className="text-slate-400">{log.detail}</p>
      </article>)}
    </div>
    <Dialog open={!!historical} onOpenChange={v=>{if (!v) setHistorical(null);}}>
      {historical && <DialogContent className="dark max-w-2xl bg-slate-900 text-slate-100"><History item={historical}/></DialogContent>}
    </Dialog>
    <Dialog open={!!panel} onOpenChange={v=>{if (!v && !saving) setPanel(null);}}>
      {panel && <DialogContent className="dark max-w-2xl bg-slate-900 text-slate-100">
        <DialogTitle>{panel.action} {panel.action==="Update claim"?"":bank?"bank product":"scheme"}</DialogTitle>
        <DialogDescription>{panel.action==="Update claim"?"The customer can see the status and note.":"A different reviewer must verify each draft before publication."}</DialogDescription>
        <form className="grid gap-5 text-sm" onSubmit={submit}>
          {panel.action==="Update claim" ? <ClaimForm claim={panel.claim}/> :
            panel.action==="Edit" || panel.action==="Create" ? <EntryForm item={"item" in panel ? panel.item : undefined} bank={bank}/> :
            <><Summary item={panel.item}/><label><input type="checkbox" required/> {panel.action==="Publish"?"I checked the current source, eligibility rules, rate and expiry.":"Remove this listing from customer search."}</label></>}
          {error && <p role="alert" className="text-rose-300">{error}</p>}
          <div className={flex}>
            <Button disabled={saving} type="submit">{saving?"Saving…":["Create","Edit"].includes(panel.action)?"Save draft":panel.action}</Button>
            <Button variant="outline" disabled={saving} type="button" onClick={()=>setPanel(null)}>Cancel</Button>
          </div>
        </form>
      </DialogContent>}
    </Dialog>
  </section></AdminLayout>;
}

