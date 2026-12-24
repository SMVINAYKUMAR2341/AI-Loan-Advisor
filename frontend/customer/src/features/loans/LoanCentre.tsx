import { ApplicationEditor } from "./ApplicationEditor";
import { FileText, FolderOpen, Landmark, CalendarDays, Download, Eye, ChevronDown } from "lucide-react";
import { ReportActions } from "../../../../shared/ReportActions";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { Instruments } from "./Instruments";

import { appointment, canVisit, dueLabel, stamp, type Dossier } from "../../../../shared/custody";
import { formValues } from "../../../../shared/underwriting";

const card =
  "space-y-3 rounded-xl border border-slate-700 bg-slate-900 p-4 text-sm text-slate-200 break-words";
const heading = "flex items-center gap-2 text-lg font-semibold text-white [&>svg]:text-teal-300";
const row = "flex flex-col gap-4 rounded-xl border border-slate-700 bg-slate-950/30 p-4 md:flex-row md:items-center md:justify-between";
const action = "inline-flex items-center justify-center gap-2 rounded-lg border border-slate-600 px-3 py-2 font-medium text-teal-200 hover:bg-slate-800 focus-visible:ring-2 focus-visible:ring-teal-300";
const link = "text-teal-300 underline underline-offset-4";
const input = "block w-full rounded-lg bg-slate-950 p-2 border border-slate-600 mt-1";
const btn = "rounded-lg px-3 py-2 bg-teal-300 text-slate-950 font-semibold disabled:opacity-50";
const money = (x: unknown) => "₹" + Number(x).toLocaleString("en-IN");
const disclosure = "flex cursor-pointer list-none items-center justify-between gap-3 font-semibold [&::-webkit-details-marker]:hidden";
const chevron = <ChevronDown aria-hidden size={16} className="shrink-0 text-teal-300 transition-transform group-open:rotate-180"/>;

function documentName(label: string) {
  if (!/^[A-Z0-9_ -]+$/i.test(label) || (!label.includes("_") && label !== label.toUpperCase())) return label;
  return label.split(/[_ ]+/).map((word, index) => {
    if (/^(PAN|KYC|ITR|GST|NOC|EMI|ID|RC)$/i.test(word)) return word.toUpperCase();
    if (index === 0 || /^aadhaar$/i.test(word)) return word.charAt(0).toUpperCase() + word.slice(1).toLowerCase();
    return word.toLowerCase();
  }).join(" ");
}

function Values({ data }: { data: Record<string, unknown> }) {
  return (
    <dl className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
      {Object.entries(data).map(([k, v]) => (
        <div key={k} className="min-w-0 rounded-xl bg-slate-800/70 p-3">
          <dt className="text-slate-400 capitalize">{k.replace(/_/g, " ").replace("#", "")}</dt>
          <dd className="mt-1 break-words font-semibold text-white tabular-nums">
            {v == null ? "Unavailable" : typeof v === "boolean" ? (v ? "Yes" : "No") : String(v)}
          </dd>
        </div>
      ))}
    </dl>
  );
}
type Requester = (path: string, init?: RequestInit) => Promise<Response>;
type LoanCentreProps = {
  id: string; request: Requester; initialTab?: string; draft?: boolean; submitDraft?: () => Promise<void>;
};

export function LoanCentre(props: LoanCentreProps) {
  return <LoanRecords key={props.id} {...props}/>;
}

function LoanRecords({ id, request, initialTab = "Application", draft = false, submitDraft }: LoanCentreProps) {
  const [data, set] = useState<Dossier>();
  const showDraft = draft || !!submitDraft;
  const [selected, choose] = useState(showDraft ? "Documents" : initialTab);
  const [prepared, setPrepared] = useState(false);
  const [reviewed, acknowledge] = useState(false);
  const [error, report] = useState("");
  const [busy, lock] = useState(false);
  const [preview, show] = useState<{ url: string; type: string }>();
  const path = "/my-loans/" + id;
  async function fetchOK(url: string, options?: RequestInit) {
    const res = await request(url, { cache: "no-store", ...options });
    if (!res.ok) throw Error((await res.json().catch(() => null))?.detail || "Unable to open record");
    return res;
  }
  const latest = useRef(0);
  async function refresh() {
    const generation = ++latest.current;
    try {
      report("");
      const record = await (await fetchOK(path)).json();
      if (generation === latest.current) set(record);
    } catch (e) {
      if (generation === latest.current) report((e as Error).message);
    }
  }
  useEffect(() => {
    void refresh();
  }, [path]);
  useEffect(
    () => () => {
      if (preview) URL.revokeObjectURL(preview.url);
    },
    [preview],
  );
  async function open(url: string, view = false) {
    try {
      const res = await fetchOK(url);
      const blob = await res.blob();
      const uri = URL.createObjectURL(blob);
      if (view) {
        show({ url: uri, type: blob.type });
        return;
      }
      const a = document.createElement("a");
      a.download =
        res.headers.get("content-disposition")?.match(/filename="?([^";]+)/i)?.[1] ||
        "loan-" +
          id.slice(0, 8) +
          (blob.type === "application/pdf" ? ".pdf" : blob.type === "image/png" ? ".png" : ".jpg");
      a.href = uri;
      a.click();
      setTimeout(() => URL.revokeObjectURL(uri), 30000);
    } catch (e) {
      report((e as Error).message);
    }
  }
  const file = (url: string, title: string) => (
    <button type="button" className={action} onClick={() => open(url)}>
      <Download size={16}/>
      {title}
    </button>
  );
  function actions(key: string) {
    const url = path + "/files/" + key;
    return (
      <div className="flex flex-wrap gap-2 md:shrink-0">
        <button className={action} onClick={() => open(url, true)}>
          <Eye size={16}/>
          Preview
        </button>
        {file(url, "Download")}
      </div>
    );
  }
  const d = data?.case;
  const c = d?.custody;
  const upcoming = d && appointment(d);
  function move(action: string, key = "") {
    return async (e: FormEvent<HTMLFormElement>) => {
      e.preventDefault();
      if (busy) return;
      lock(true);
      report("");
      try {
        const values = await formValues(e.currentTarget);
        if (values.when) values.when += ":00+05:30";
        await fetchOK("/custody/" + id, {
          method: "POST",
          body: JSON.stringify({ ...values, action, key, version: d?.version }),
        });
        await refresh();
      } catch (err) {
        report((err as Error).message);
      } finally {
        lock(false);
      }
    };
  }
  const disbursed = data?.payouts.some(x => x.status === "COMPLETED") ||
    (d && ["DISBURSED", "REPAYING", "CLOSED"].includes(d.stage));
  const branchRelevant = d?.custody_version && c && (
    d.released || d.tracking.length || c.visits.length || c.events.length ||
    c.payments?.length || Object.keys(c.originals ?? {}).length || Object.keys(c.items).length
  );
  const boxes = [
    "Application",
    "Documents",
    ...(branchRelevant ? ["Branch & custody"] : []),
    ...(disbursed ? ["Payments"] : []),
  ];
  const tab = boxes.includes(selected) ? selected : "Application";
  const previous = data?.files.filter(f => !f.current).sort((a, b) => b.revision - a.revision) ?? [];
  const upload = (f: Dossier["files"][number]) => (
    <article key={f.id} className={row}>
      <div className="min-w-0 space-y-1">
        <strong className="text-base text-white">{documentName(f.label)}</strong>
        <p className="text-slate-400">
          {f.current && <span className="text-teal-300">Current · </span>}
          Revision {f.revision} · {stamp(f.at)}
        </p>
      </div>
      {actions(f.id)}
    </article>
  );
  return (
    <section id="application-records" className="scroll-mt-28 sm:scroll-mt-20 space-y-4 rounded-2xl border border-slate-700 bg-slate-900 p-3 sm:p-5 text-sm text-slate-200 [overflow-wrap:anywhere]">
      {showDraft ? <>
        <h3 className={heading}><FileText size={20}/>Draft loan agreement</h3>
        <p>Unsigned draft for review. The bank will confirm the final terms after verification. You can sign the verified agreement after approval.</p>
        {d && <>
          <Values data={{loan_purpose:d.product, principal:money(d.amount), term:d.months+" months",
            annual_interest:d.rate+"%", estimated_monthly_EMI:money(d.emi),
            security:d.secured || Object.keys(d.assets).length ? "Secured" : "Unsecured"}}/>
          <h4 className={heading}>Purpose and repayment</h4>
          <Values data={d.details}/>
          <p>Repayments are due monthly under the final repayment schedule. Review fees, payment dates and any security obligations in the issued agreement before signing.</p>
          {data?.bank && <Values data={data.bank}/>}
          {Object.entries(d.roles).map(([role,person]) => <p key={role} className="capitalize">{role.endsWith("-owner") ? "Asset owner" : role} · {person.relationship || (person.spouse ? "Spouse" : "")} {person.accepted ? "Consent received" : "Consent required"}</p>)}
          {Object.entries(d.assets).map(([key,a]) => <Values key={key} data={{asset:a.kind,description:a.description,owner:a.owner,estimated_value:money(a.value),outstanding:money(a.charges)}}/>)}
        </>}
      </> : <>
      <div className="flex items-center justify-between">
        <h3 className="font-semibold text-lg">Loan records</h3>
      </div>
      <ReportActions key={"ReportActions:" + id} reference={id}
        load={signal => request("/loan-application/" + encodeURIComponent(id) + "/report", { signal, cache: "no-store" })}
        qrLoad={() => request("/loan-application/" + encodeURIComponent(id) + "/report-qr", { cache: "no-store" })} />
      <nav aria-label="Loan records" className="flex flex-wrap gap-1 rounded-xl border border-slate-700 bg-slate-950/60 p-1.5">
        {boxes.map((x) => (
          <button
            aria-pressed={tab === x}
            key={x}
            className={"flex flex-auto basis-[42%] sm:basis-0 items-center justify-center gap-2 rounded-lg px-2 py-3 text-xs font-semibold transition " +
              (tab === x ? "bg-teal-300 text-slate-950" : "text-slate-200 hover:bg-slate-800")}
            onClick={() => {
              choose(x);
              show(undefined);
              void refresh();
            }}
          >
            {x === "Application" ? <FileText size={16}/> : x === "Documents" ? <FolderOpen size={16}/> :
              x === "Payments" ? <CalendarDays size={16}/> : <Landmark size={16}/>}
            {x}
          </button>
        ))}
      </nav>
      </>}
      {error && (
        <p role="alert" className="text-rose-300">
          {error}
          <button type="button" className={action} disabled={busy} onClick={() => void refresh()}>Retry loading records</button>
        </p>
      )}

      {!data && !error && <p>Loading your records…</p>}
      {tab === "Application" && data && (
        <>
          {!showDraft && d && <ApplicationEditor key={id} id={id} request={request} refresh={refresh}/>}
          <h4 className={heading}><FileText size={20}/>Submitted application</h4>
          <Values data={data.form} />
          {data.original && (
            <div className={card}>
              <h4 className="text-base font-semibold text-white">Original funding request</h4>
              <Values data={data.original.details} />
              <Values
                data={{
                  role: data.original.role,
                  spouse_invited_at_submission: data.original.spouse,
                  optional_security: data.original.secured,
                }}
              />
              {data.original.debts.map((debt, i) => (
                <Values key={i} data={debt} />
              ))}
            </div>
          )}
          {data.bank && (
            <div className={card}>
              <h4 className="text-base font-semibold text-white">Bank account details</h4>
              <Values data={data.bank} />
            </div>
          )}
          {d && (
            <p>
              Review your application details in the tabs above. Private participant
              evidence is visible only to authorised reviewers.
            </p>
          )}
        </>
      )}
      {tab === "Documents" && data && (
        <>
          <h4 className={heading}><FolderOpen size={20}/>{showDraft ? "Uploaded documents" : "My uploads and issued copies"}</h4>
          {preview && (
            <div className={card}>
              <button className={link} onClick={() => show(undefined)}>
                Close preview
              </button>
              {preview.type === "application/pdf" ? (
                <iframe className="w-full h-96 bg-white" title="Document preview" src={preview.url} />
              ) : (
                <img src={preview.url} className="max-w-full" alt="Uploaded document" />
              )}
            </div>
          )}
          {!data.files.length && !data.kyc.length && <p>No uploaded files on record.</p>}
          {data.files.filter(f => f.current).map(upload)}
          {data.kyc.length > 0 && <h5 className="font-semibold text-slate-300">KYC documents</h5>}
          {data.kyc.map((x) => (
            <article key={x.id} className={row}>
              <div className="min-w-0 space-y-1 text-slate-400 [&>strong]:text-base [&>strong]:text-white">
              <strong>{documentName(x.document_type)}</strong>
              <p>
                {x.file_name} · {stamp(x.uploaded_at)}
              </p>
              <p>
                {x.verification_status} · {x.verification_notes}
              </p>
              </div>
              {x.available ? actions(x.id) : <p>Restricted or unavailable copy. Contact your branch.</p>}
            </article>
          ))}
          {showDraft && !data.agreement && <section className="space-y-3 rounded-xl border border-teal-500/40 bg-slate-950/50 p-4">
            <h4 className={heading}><FileText size={20}/>Loan agreement · 30 pages</h4>
            <p>Review your details, repayment schedule and document previews. Open the downloaded PDF’s Attachments panel for the original files.</p>
            <ReportActions agreement onPrepared={() => setPrepared(true)} reference={"DRAFT_" + id}
              load={signal => request(path + "/agreement-draft", { signal, cache: "no-store" })}/>
            <p className="text-teal-200">Customer signature · Section 21</p>
            <p>This draft is unsigned. After approval, open the verified agreement here to draw your signature. Submitting for review does not sign the agreement.</p>
          </section>}
          {prepared && submitDraft && d && !error && !data.agreement && <>
            <label className="flex items-start gap-3"><input type="checkbox" checked={reviewed} onChange={e=>acknowledge(e.target.checked)}/>I have reviewed the draft and my uploaded documents.</label>
            <button className={btn+" w-full"} disabled={!reviewed || busy} onClick={async () => {
              lock(true);
              try { await submitDraft(); } finally { lock(false); }
            }}>{busy ? "Submitting…" : "Submit for review"}</button>
          </>}
          {!showDraft && previous.length > 0 && (
            <details className={card + " group"}>
              <summary className={disclosure}>Previous versions ({previous.length}){chevron}</summary>
              {previous.map(upload)}
            </details>
          )}
          {data.agreement && (
            <div className={card}>
              <Values data={data.agreement} />
              <Instruments key={"Instruments:" + id} id={id} request={request} />
              <ReportActions agreement key={"ReportActions-agreement:" + id} reference={id}
              load={signal => request("/kyc/" + encodeURIComponent(id) + "/agreement/download", { signal, cache: "no-store" })} />
            </div>
          )}
          {d?.clearance && file("/underwriting/" + id + "/no-dues", "No-dues certificate")}
          {d?.released && file(path + "/print/release", "Security release record")}
        </>
      )}
      {tab === "Branch & custody" && data && d && c && (
        <fieldset disabled={busy} className="min-w-0 space-y-4">
          <h4 className={heading}><Landmark size={20}/>Branch visits and document custody</h4>
          {d.tracking.map((x) => (
            <div key={x.key} className={card}>
              <strong>
                {x.kind} · {dueLabel(x)}
              </strong>
              <p>
                {x.scope} · Repaid {x.start} ·{" "}
                {x.metal ? "Same-day return target. Latest working-day deadline" : "Deadline"} {x.due}
              </p>
              {x.late > 0 && (
                <p className="text-amber-300">
                  {x.late} days late ·{" "}
                  {c.delays[x.key]?.reason || "Contact the branch for a delay explanation."}
                </p>
              )}
              {x.estimate != null && x.late > 0 && (
                <p>Indicative delay compensation {money(x.estimate)} · subject to review</p>
              )}
            </div>
          ))}
          {!d.released && d.editable && !c.originals && (
            <p>
              Visit a branch only if the bank requests it. Any required originals will be listed here.
            </p>
          )}
          {d.released && <p>Release completed {stamp(d.released.at)}</p>}
          {c.payments?.map((x) => (
            <p key={x.at}>
              Recorded compensation {money(x.amount)} · {x.reference} · {stamp(x.at)}
            </p>
          ))}
          {Object.entries(c.originals || {}).map(([label, x]) => (
            <div className={card} key={label}>
              <strong>{label}</strong>
              <p>{x.instructions}</p>
              {x.checked
                ? "Original checked and returned · " + stamp(x.checked) + " · " + x.branch
                : "Bring the original for inspection"}
            </div>
          ))}
          {c.visits.map((v) => (
            <div className={row} key={v.id}>
              <div className="min-w-0 space-y-1">
              <strong>
                {v.purpose} · {v.status}
              </strong>
              <p>
                {stamp(v.when)} · {v.branch} · {v.address}
              </p>
              <p>{v.note}</p>
              </div>
              <div className="flex flex-wrap items-center gap-2">
              {file(path + "/print/appointment?key=" + v.id, "Appointment letter")}
              {v.status === "Proposed" && v.proposer === "Officer" && (
                <form onSubmit={move("Confirm", v.id)}>
                  <button className={btn}>Confirm visit</button>
                </form>
              )}
              </div>
            </div>
          ))}
          {canVisit(d) && (d.stage === "CLOSED" || upcoming || Object.values(c.originals ?? {}).some(x => !x.checked) || Object.values(c.items).some(x => !x.received)) && (
            <form className={row} onSubmit={move(upcoming ? "Reschedule" : "Book", upcoming?.id)}>
              <div className="min-w-0 flex-1 space-y-3">
              <strong>
                {upcoming
                  ? "Reschedule visit"
                  : d.stage === "CLOSED"
                    ? "Choose a collection office"
                    : "Book a verification visit"}
              </strong>
              <label className="block">
                Branch
                <select required name="branch" className={input}>
                  <option value="">Choose office</option>
                  {data.branches
                    .filter(
                      (b) =>
                        d.stage !== "CLOSED" ||
                        b.code === c.service ||
                        Object.values(c.items).some((i) => i.branch === b.code),
                    )
                    .map((b) => (
                      <option key={b.code} value={b.code}>
                        {b.code} · {b.address}
                        {b.vault ? " · Metal service" : ""}
                      </option>
                    ))}
                </select>
              </label>
              <label className="block">
                Date and time (IST)
                <input className={input} type="datetime-local" name="when" required />
              </label>
              <input
                className={input}
                name="note"
                aria-label="Appointment note"
                placeholder="Optional note to the branch"
              />
              </div>
              <button className={btn}>{upcoming ? "Request new time" : "Request appointment"}</button>
            </form>
          )}
          {Object.entries(d.assets).map(([k, a]) => (
            <article className={card} key={k}>
              <strong>
                {a.kind} · {a.description}
              </strong>
              {c.inspections[k] && (
                <p>
                  Inspected {stamp(c.inspections[k].at)} · {c.inspections[k].findings}
                </p>
              )}
              {c.inspections[k]?.gross && (
                <p>
                  Gross {c.inspections[k].gross} g · Net {c.inspections[k].net} g · {c.inspections[k].carats}{" "}
                  carats · {money(c.inspections[k].value)}. See Documents for your assay certificate.
                </p>
              )}
              {c.charges[k] && (
                <p>
                  {c.charges[k].registry} · {c.charges[k].reference} ·{" "}
                  {c.charges[k].removed ? "Removed " + stamp(c.charges[k].removed) : "Active"}
                </p>
              )}
              {Object.entries(c.items)
                .filter(([, x]) => x.asset === k)
                .map(([key, x]) => (
                  <div key={key} className={card}>
                    <strong>{x.label}</strong>
                    <p>{x.instructions}</p>
                    {!x.received ? (
                      <p>Bring this original to verification.</p>
                    ) : (
                      <>
                        <p>
                          {x.retained
                            ? x.ack
                              ? "Return confirmed"
                              : x.returned
                                ? "Handed over"
                                : "In bank custody"
                            : "Checked and returned at visit"}{" "}
                          · {x.branch} · {x.pages} pages / pieces
                        </p>
                        <p>
                          {x.condition} · {stamp(x.received)}
                        </p>
                        {file(path + "/print/receipt?key=" + key, "Download custody receipt")}
                      </>
                    )}
                    {x.problem && (
                      <p>
                        Incident · {x.problem} · {x.remedy || "Under review"}
                      </p>
                    )}
                    {x.handover && (
                      <p>
                        {x.handover} · {stamp(x.returned)}
                      </p>
                    )}
                    {x.heir && <p>Legal-heir receipt · {stamp(x.ack)}</p>}
                    {!x.heir && x.retained && (!x.accepted || (x.returned && !x.ack)) && (
                      <form className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between [&>button]:shrink-0" onSubmit={move(x.returned ? "Acknowledge return" : "Accept receipt", key)}>
                        <label className="block">
                          <input type="checkbox" required name="confirm" />{" "}
                          {x.returned
                            ? "I received and checked the returned item against its record."
                            : "I received the custody receipt and any applicable assay certificate."}
                        </label>
                        <button className={btn}>{x.returned ? "Confirm return" : "Accept receipt"}</button>
                      </form>
                    )}
                  </div>
                ))}
            </article>
          ))}
        </fieldset>
      )}
      {data && tab === "Payments" && (
        <>
          <h4 className={heading}><CalendarDays size={20}/>Payments and instalments</h4>
          {data.payouts.length > 0 && <h5 className="font-semibold">Disbursements</h5>}
          {data.payouts.map((x, i) => (
            <Values key={i} data={x} />
          ))}
          {!data.repayments.length ? (
            <p className="rounded-xl border border-dashed border-slate-600 p-6 text-center text-slate-300">No instalments scheduled yet.</p>
          ) : (
            <>
              <h5 className="font-semibold">Repayment schedule · {data.repayments.length} instalments</h5>
              {data.repayments.map((r) => (
                <details className="group rounded-xl border border-slate-700 bg-slate-950/30 p-4 open:space-y-4" key={r.emi_number}>
                  <summary className={disclosure}>
                    <span className="grid min-w-0 flex-1 gap-1 sm:grid-cols-3 sm:items-center">
                      <strong className="text-white">EMI {r.emi_number}</strong>
                      <span className="text-slate-300">Due {r.due_date}</span>
                      <strong className="text-base tabular-nums text-white sm:text-right">{money(r.emi_amount)}</strong>
                    </span>
                    <span className="rounded-full bg-slate-800 px-3 py-1 text-xs font-medium text-slate-200">{r.payment_status}</span>
                    {chevron}
                  </summary>
                  <Values data={r} />
                </details>
              ))}
            </>
          )}
        </>
      )}
    </section>
  );
}
