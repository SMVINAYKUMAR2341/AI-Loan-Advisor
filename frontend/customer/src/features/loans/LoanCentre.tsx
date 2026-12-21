import { ReportActions } from "../../../../shared/ReportActions";
import { useEffect, useState, type FormEvent } from "react";
import { Instruments } from "./Instruments";
import { SecurityCase } from "./Underwriting";
import { appointment, canVisit, dueLabel, stamp, type Dossier } from "../../../../shared/custody";
import { formValues } from "../../../../shared/underwriting";

const card =
  "space-y-3 rounded-xl border border-slate-700 bg-slate-900 p-4 text-sm text-slate-200 break-words";
const link = "text-teal-300 underline underline-offset-4";
const input = "block w-full rounded-lg bg-slate-950 p-2 border border-slate-600 mt-1";
const btn = "rounded-lg px-3 py-2 bg-teal-300 text-slate-950 font-semibold disabled:opacity-50";
const money = (x: unknown) => "₹" + Number(x).toLocaleString("en-IN");
function Values({ data }: { data: Record<string, unknown> }) {
  return (
    <dl className="grid grid-cols-1 sm:grid-cols-2 gap-3">
      {Object.entries(data).map(([k, v]) => (
        <div key={k} className="min-w-0">
          <dt className="text-slate-400 capitalize">{k.replace(/_/g, " ").replace("#", "")}</dt>
          <dd className="break-words">
            {v == null ? "Unavailable" : typeof v === "boolean" ? (v ? "Yes" : "No") : String(v)}
          </dd>
        </div>
      ))}
    </dl>
  );
}
type Requester = (path: string, init?: RequestInit) => Promise<Response>;
export function LoanCentre({ id, request, managed }: { id: string; request: Requester; managed: boolean }) {
  const [data, set] = useState<Dossier>();
  const [tab, choose] = useState(managed ? "Checks" : "Application");
  const [error, report] = useState("");
  const [busy, lock] = useState(false);
  const [preview, show] = useState<{ url: string; type: string }>();
  const path = "/my-loans/" + id;
  async function fetchOK(url: string, options?: RequestInit) {
    const res = await request(url, { cache: "no-store", ...options });
    if (!res.ok) throw Error((await res.json().catch(() => null))?.detail || "Unable to open record");
    return res;
  }
  async function refresh() {
    try {
      report("");
      set(await (await fetchOK(path)).json());
    } catch (e) {
      report((e as Error).message);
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
    <button type="button" className={link} onClick={() => open(url)}>
      {title}
    </button>
  );
  function actions(key: string) {
    const url = path + "/files/" + key;
    return (
      <div className="flex gap-4">
        <button className={link} onClick={() => open(url, true)}>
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
  const boxes = [
    ...(managed ? ["Checks"] : []),
    "Application",
    "Documents",
    ...(d?.custody_version ? ["Branch & custody"] : []),
    "Payments",
  ];
  return (
    <section className={card}>
      <div className="flex items-center justify-between">
        <h3 className="font-semibold text-lg">Loan records</h3>
        <button className={link} onClick={refresh}>
          Refresh records
        </button>
      </div>
      <ReportActions key={"ReportActions:" + id} reference={id}
        load={signal => request("/loan-application/" + encodeURIComponent(id) + "/report", { signal, cache: "no-store" })} />
      <nav aria-label="Loan records" className="flex flex-wrap gap-2">
        {boxes.map((x) => (
          <button
            aria-pressed={tab === x}
            key={x}
            className={tab === x ? btn : "rounded-lg px-3 py-2 bg-slate-800"}
            onClick={() => {
              choose(x);
              show(undefined);
              void refresh();
            }}
          >
            {x}
          </button>
        ))}
      </nav>
      {error && (
        <p role="alert" className="text-rose-300">
          {error}
        </p>
      )}
      {tab === "Checks" && <SecurityCase key={"SecurityCase:" + id} request={request} id={id} />}
      {!data && !error && <p>Loading your records…</p>}
      {tab === "Application" && data && (
        <>
          <h4 className="font-semibold">Submitted application</h4>
          {file(path + "/print/application", "Download application PDF")}
          <Values data={data.form} />
          {data.original && (
            <div className={card}>
              <h4>Original funding request</h4>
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
              <h4>Verified account record</h4>
              <Values data={data.bank} />
            </div>
          )}
          {d && (
            <p>
              Current participant, purpose and collateral information is under Checks. Private participant
              evidence is visible only to authorised reviewers.
            </p>
          )}
        </>
      )}
      {tab === "Documents" && data && (
        <>
          <h4>My uploads and issued copies</h4>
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
          {data.files.map((f) => (
            <article key={f.id} className={card}>
              <strong>{f.label}</strong>
              <p>
                {f.current ? "Current" : "Previous"} · Revision {f.revision} · {stamp(f.at)}
              </p>
              {actions(f.id)}
            </article>
          ))}
          {data.kyc.map((x) => (
            <article key={x.id} className={card}>
              <strong>{x.document_type}</strong>
              <p>
                {x.file_name} · {stamp(x.uploaded_at)}
              </p>
              <p>
                {x.verification_status} · {x.verification_notes}
              </p>
              {x.available ? actions(x.id) : <p>Restricted or unavailable copy. Contact your branch.</p>}
            </article>
          ))}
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
        <fieldset disabled={busy} className="space-y-4">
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
              Branch verification opens after preliminary approval. Your officer will list the originals to
              bring.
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
            <div className={card} key={v.id}>
              <strong>
                {v.purpose} · {v.status}
              </strong>
              <p>
                {stamp(v.when)} · {v.branch} · {v.address}
              </p>
              <p>{v.note}</p>
              {file(path + "/print/appointment?key=" + v.id, "Appointment letter")}
              {v.status === "Proposed" && v.proposer === "Officer" && (
                <form onSubmit={move("Confirm", v.id)}>
                  <button className={btn}>Confirm visit</button>
                </form>
              )}
            </div>
          ))}
          {canVisit(d) && (Object.keys(d.assets).length > 0 || (d.stage !== "CLOSED" && c.originals)) && (
            <form className={card} onSubmit={move(upcoming ? "Reschedule" : "Book", upcoming?.id)}>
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
                      <form onSubmit={move(x.returned ? "Acknowledge return" : "Accept receipt", key)}>
                        <label className="block mb-2">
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
          <details>
            <summary>Branch history</summary>
            {c.events.map((x, i) => (
              <p key={i}>
                {stamp(x.at)} · {x.action} {x.branch}
              </p>
            ))}
          </details>
        </fieldset>
      )}
      {data && tab === "Payments" && (
        <>
          {data.payouts.map((x, i) => (
            <Values key={i} data={x} />
          ))}
          {!data.repayments.length ? (
            <p>No instalments scheduled.</p>
          ) : (
            <>
              {data.repayments.map((r) => (
                <details className={card} key={r.emi_number}>
                  <summary>
                    EMI {r.emi_number} · {money(r.emi_amount)} · {r.due_date} · {r.payment_status}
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
