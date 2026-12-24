import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { apiFetch } from "@/services/api";
import { formValues } from "../../../../shared/underwriting";
import {
  canVisit,
  appointment,
  stamp,
  metal,
  dueLabel,
  type Branch,
  type Case,
  type Visit,
  type Deadline,
} from "../../../../shared/custody";

const card =
  "rounded-xl border border-slate-700 p-4 bg-slate-900 space-y-3 text-sm text-slate-200 break-words";
const input = "block w-full p-2 mt-1 rounded-lg border border-slate-600 bg-slate-950";
const btn = "rounded-lg px-3 py-2 bg-teal-300 text-slate-950 font-semibold disabled:opacity-50";
type Queue = {
  branches: Branch[];
  entries: { id: string; stage: string; visit?: Visit; tracking: Deadline[]; incidents: number }[];
};
function BranchSelect({ sites }: { sites: Branch[] }) {
  return (
    <label className="block">
      Branch
      <select name="branch" className={input} required>
        <option value="">Choose branch</option>
        {sites
          .filter((b) => b.active)
          .map((b) => (
            <option key={b.code} value={b.code}>
              {b.code} · {b.address}
              {b.vault ? " · Vault" : ""}
            </option>
          ))}
      </select>
    </label>
  );
}
export function WorkQueue() {
  const [q, set] = useState<Queue>();
  const [error, report] = useState("");
  const [edit, select] = useState<Branch>();
  const refresh = () =>
    apiFetch<Queue>("/admin/custody")
      .then(set)
      .catch((e) => report(e.message));
  useEffect(() => {
    void refresh();
  }, []);
  async function save(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    report("");
    const form = e.currentTarget;
    try {
      const v = await formValues(form);
      await apiFetch("/admin/custody/branches", {
        method: "PUT",
        body: JSON.stringify({
          ...v,
          active: !!v.active,
          vault: !!v.vault,
          holidays: String(v.holidays)
            .split(",")
            .map((x) => x.trim())
            .filter(Boolean),
        }),
      });
      form.reset();
      select(undefined);
      await refresh();
    } catch (e) {
      report((e as Error).message);
    }
  }
  return (
    <details className={card}>
      <summary className="font-semibold cursor-pointer">
        Branch appointments and custody · {q?.entries.length || 0} open ·{" "}
        {q?.entries.filter((x) => x.tracking.some((t) => !t.completed && t.late)).length || 0} overdue
      </summary>
      <button className={btn} onClick={refresh}>
        Refresh queue
      </button>
      {error && <p role="alert">{error}</p>}
      <details className={card}>
        <summary>Manage branches and holiday calendars</summary>
        {q?.branches.map((b) => (
          <button key={b.code} onClick={() => select(b)} className="text-teal-300 mr-4">
            {b.code} · {b.active ? "Edit" : "Inactive"}
          </button>
        ))}
        <form className="space-y-3" onSubmit={save} key={edit?.code || "new"}>
          <label>
            Branch code
            <input
              className={input}
              required
              name="code"
              pattern="[A-Z0-9_\-]{2,20}"
              readOnly={!!edit}
              defaultValue={edit?.code}
            />
          </label>
          <label>
            Office name and full address
            <input className={input} required name="address" defaultValue={edit?.address} />
          </label>
          <label>
            Extra non-working dates (YYYY-MM-DD, comma separated)
            <input className={input} name="holidays" defaultValue={edit?.holidays.join(", ")} />
          </label>
          <label className="block">
            <input name="active" type="checkbox" defaultChecked={edit?.active ?? true} /> Accept appointments
          </label>
          <label className="block">
            <input name="vault" type="checkbox" defaultChecked={edit?.vault} /> Employee-operated branch with
            approved metal vault
          </label>
          <button className={btn}>Save branch</button>{" "}
          {edit && (
            <button type="button" onClick={() => select(undefined)}>
              New branch
            </button>
          )}
        </form>
      </details>
      {q?.entries.map((x) => (
        <Link
          to={"/loans/" + x.id}
          key={x.id}
          className="block rounded-lg p-3 bg-slate-800 hover:bg-slate-700"
        >
          <strong className="text-teal-300">
            {x.id.slice(0, 8).toUpperCase()} · {x.stage}
          </strong>{" "}
          {x.incidents > 0 && "Incident review required"}
          {x.visit && (
            <p>
              {x.visit.branch} · {stamp(x.visit.when)} · {x.visit.status}
            </p>
          )}
          {x.tracking.map((t) => (
            <p key={t.key} className={!t.completed && t.days <= 3 ? "text-amber-300" : ""}>
              {t.kind} · {dueLabel(t)} {t.unclaimed ? " · Unclaimed" : ""}
            </p>
          ))}
        </Link>
      ))}
    </details>
  );
}
export function CustodyDesk({
  id,
  d,
  set,
  download,
}: {
  id: string;
  d: Case;
  set: (x: Case) => void;
  download: (key: string) => void;
}) {
  const [sites, branches] = useState<Branch[]>([]);
  const [busy, lock] = useState(false);
  const [error, report] = useState("");
  useEffect(() => {
    apiFetch<Branch[]>("/admin/custody/branches")
      .then(branches)
      .catch((e) => report(e.message));
  }, []);
  if (!d.custody_version) return null;
  const c = d.custody;
  const upcoming = appointment(d);
  const closed = d.stage === "CLOSED";
  const pre = canVisit(d) && !closed && !d.editable;
  const assets = Object.entries(d.assets);
  async function send(e: FormEvent<HTMLFormElement>, action: string, key: string) {
    e.preventDefault();
    if (busy) return;
    const form = e.currentTarget;
    lock(true);
    report("");
    try {
      const values = await formValues(form);
      if (values.when) values.when += ":00+05:30";
      const next = await apiFetch<Case>("/admin/custody/" + id, {
        method: "POST",
        body: JSON.stringify({ ...values, action, key, version: d.version }),
      });
      form.reset();
      set(next);
    } catch (err) {
      report((err as Error).message);
    } finally {
      lock(false);
    }
  }
  function task(action: string, key: string, title: string, children?: ReactNode, attest?: string) {
    return (
      <details className={card}>
        <summary className="cursor-pointer text-teal-200">{title}</summary>
        <form className="space-y-3" onSubmit={(e) => send(e, action, key)}>
          {children}
          <label className="block">
            Reference or findings (customer-visible)
            <textarea className={input} name="note" maxLength={500} required />
          </label>
          {attest && (
            <label className="block">
              <input type="checkbox" name="confirm" required /> {attest}
            </label>
          )}
          <button className={btn}>{title}</button>
        </form>
      </details>
    );
  }
  const file = (
    <label className="block">
      Borrower copy · PDF or image, 3 MB
      <input name="file" className={input} type="file" accept=".pdf,.png,.jpg,.jpeg" required />
    </label>
  );
  const storage = (
    <label className="block">
      Private storage reference
      <input className={input} name="storage" />
    </label>
  );
  return (
    <fieldset className={card} disabled={busy}>
      <h3 className="font-semibold text-lg">Branch verification and return</h3>
      {error && (
        <p className="text-rose-300" role="alert">
          {error}
        </p>
      )}
      {d.editable && <p>Physical checks open after preliminary approval. Configure branches in Loans.</p>}
      {d.tracking.map((t) => (
        <div key={t.key} className={card}>
          <strong className={t.late ? "text-amber-300" : ""}>
            {t.kind} · {dueLabel(t)}
          </strong>
          <p>
            {t.scope} · Full repayment {t.start} · {t.metal ? "Target same day, latest" : "Deadline"} {t.due}
          </p>
          {t.extension && (
            <p>Review replacement costs and document extension separately from charge removal.</p>
          )}
          {t.unclaimed && <p>Unclaimed · escalate for tracing and committee review</p>}
          {t.estimate != null && <p>Indicative compensation ₹{t.estimate} · verify before payment</p>}
          {c.delays[t.key] && <p>{c.delays[t.key].reason}</p>}
          {c.payments
            ?.filter((x) => x.key === t.key)
            .map((x) => (
              <p key={x.at}>
                Compensation recorded ₹{x.amount} · {x.reference}
              </p>
            ))}
          {!d.released &&
            task(
              "Compensation",
              t.key,
              "Record compensation",
              <label>
                Paid amount (whole rupees)
                <input className={input} name="label" type="number" min="1" required />
              </label>,
              "Payment confirmed externally against this reference",
            )}
          {!d.released &&
            task(
              "Delay",
              t.key,
              "Communicate delay or reminder",
              <label>
                <input type="checkbox" name="bank_delay" /> Delay attributable to bank
              </label>,
            )}
        </div>
      ))}
      {pre && <p className={card}>Review uploaded documents online. Request originals or propose a visit only when needed. Outstanding requests must be completed before final approval. Pledged gold and silver still require physical custody.</p>}
      {Object.entries(c.originals || {}).map(([label, x]) => (
        <div key={label} className={card}>
          <strong>{label}</strong>
          <p>{x.instructions}</p>
          {x.checked
            ? "Checked and returned · " + stamp(x.checked)
            : task(
                "Check original",
                "",
                "Verify and return " + label,
                <input type="hidden" name="label" value={label} />,
                "I inspected the original and returned it immediately",
              )}
        </div>
      ))}
      {c.visits.map((v) => (
        <div key={v.id} className={card}>
          <strong>
            {v.purpose} · {v.status}
          </strong>
          <p>
            {v.branch} · {stamp(v.when)} · {v.note}
          </p>
          {v.status === "Proposed" &&
            v.proposer === "Borrower" &&
            task("Confirm", v.id, "Confirm appointment")}
          {closed &&
            v.status === "Proposed" &&
            v.proposer === "Officer" &&
            task(
              "Heir appointment",
              v.id,
              "Confirm legal-heir appointment",
              <label>
                Private authority and appointment evidence
                <input type="file" required name="file" />
              </label>,
              "Succession documents, identity and appointment request verified under bank policy",
            )}
          {v.heir && (
            <button type="button" onClick={() => download(v.id + "-authority")}>
              Review heir authority
            </button>
          )}
          {v.status === "Confirmed" &&
            task("Visit", v.id, "Record attendance", null, "Identity and physical presence verified")}
        </div>
      ))}
      {canVisit(d) &&
        (assets.length > 0 || (!!c.originals && !closed)) &&
        task(
          upcoming ? "Reschedule" : "Book",
          upcoming?.id || "",
          upcoming ? "Propose another time" : "Schedule branch visit",
          <>
            <BranchSelect sites={sites} />
            <label>
              Date and time (IST)
              <input className={input} type="datetime-local" required name="when" />
            </label>
          </>,
        )}
      {!d.editable &&
        !d.released &&
        (closed || !["DISBURSED", "REPAYING", "REJECTED"].includes(d.stage)) &&
        task(
          "Issue",
          "",
          "Issue borrower document",
          <>
            <select name="label" className={input}>
              {(closed
                ? ["Charge release"]
                : ["Sanction letter", "Key facts statement", "Guarantee agreement", "Security agreement"]
              ).map((v) => (
                <option key={v}>{v}</option>
              ))}
            </select>
            <p>
              Include return timeline and location in the sanction letter. Include applicable charges in the
              key facts statement.
            </p>
            <label>
              <input name="confirm" type="checkbox" /> Sanction letter includes collection locations and
              applicable return deadlines
            </label>
            {file}
          </>,
        )}
      {Object.entries(c.issued).map(([k, x]) => (
        <p key={k}>
          {x.label} · {x.reference} · {stamp(x.at)}
        </p>
      ))}
      {assets.map(([k, a]) => (
        <article key={k} className={card}>
          <strong>
            {a.kind} · {a.description}
          </strong>
          {pre && a.kind !== "Fixed deposit" && (
            <>
              {task(
                "Request",
                k,
                "Request original or pledged item",
                <label>
                  Item name and identifying reference
                  <input name="label" required className={input} />
                </label>,
              )}
              {!c.inspections[k] &&
                task(
                  "Inspect",
                  k,
                  "Record inspection",
                  metal(a.kind) ? (
                    <>
                      <label>
                        Gross grams
                        <input className={input} type="number" step="any" name="gross" required />
                      </label>
                      <label>
                        Net grams
                        <input className={input} type="number" step="any" name="net" required />
                      </label>
                      <label>
                        Purity in carats
                        <input className={input} type="number" step="any" name="carats" required />
                      </label>
                      <p>Attach signed assay certificate with image, weight deductions, defects and value.</p>
                      {file}
                    </>
                  ) : <label>Verified inspection report for the agreement (optional)
                    <input type="file" name="file" accept=".pdf,.png,.jpg,.jpeg" className={input} />
                  </label>,
                  metal(a.kind)
                    ? "Employee assayed in borrower’s presence, explained deductions and checked certificate"
                    : "Inspection completed, ownership and legal reports checked",
                )}
            </>
          )}
          {c.inspections[k] && (
            <p>
              Inspection · {c.inspections[k].findings} · {stamp(c.inspections[k].at)}
            </p>
          )}
          {Object.entries(c.items)
            .filter(([, x]) => x.asset === k)
            .map(([key, x]) => (
              <section className={card} key={key}>
                <strong>{x.label}</strong>
                <p>{x.instructions}</p>
                {!x.received &&
                  pre &&
                  task(
                    "Receive",
                    key,
                    "Verify original",
                    <>
                      <label>
                        Pages or pieces
                        <input
                          className={input}
                          type="number"
                          name="pages"
                          min="1"
                          required
                          defaultValue="1"
                        />
                      </label>
                      <label>
                        <input name="retain" type="checkbox" defaultChecked={metal(a.kind)} /> Retain in
                        custody (unchecked means returned immediately)
                      </label>
                      {storage}
                      <label>Verified signed receipt for the agreement (optional)
                        <input type="file" name="file" accept=".pdf,.png,.jpg,.jpeg" className={input} />
                      </label>
                      <p>Record condition and discrepancies below.</p>
                    </>,
                    "Original physically examined and disposition recorded",
                  )}
                {x.received && (
                  <p>
                    {x.retained ? "Retained" : "Checked only"} · {x.receipt} · {x.pages} pages/pieces ·{" "}
                    {x.condition} · {x.branch} · {x.storage}
                  </p>
                )}
                {x.retained && <p>Receipt accepted · {stamp(x.accepted)}</p>}
                {x.retained && !x.returned && (
                  <>
                    {task(
                      "Transfer",
                      key,
                      "Record transfer",
                      <>
                        <BranchSelect sites={sites} />
                        {storage}
                        {metal(a.kind) && (
                          <select name="label" className={input}>
                            <option>Branch closure</option>
                            <option>Branch relocation</option>
                            <option>Approved exception</option>
                          </select>
                        )}
                      </>,
                      "Authorised movement and receiving officer confirmed",
                    )}
                    {task(
                      "Audit",
                      key,
                      "Record custody audit",
                      null,
                      "Inventory checked against original receipt",
                    )}
                    {x.incident_open
                      ? task(
                          "Remedy",
                          key,
                          "Record remediation",
                          null,
                          "Replacement or compensation completed at bank cost",
                        )
                      : task(
                          "Incident",
                          key,
                          "Report loss or damage",
                          null,
                          "Escalate for replacement or compensation",
                        )}
                    {closed &&
                      task(
                        "Return",
                        key,
                        "Record handover",
                        c.visits.some((v) => v.heir && v.status === "Attended") ? (
                          <label>
                            Signed legal-heir receipt
                            <input type="file" name="file" />
                          </label>
                        ) : null,
                        "Recipient authority verified and originals or pledged items checked against certificate in their presence",
                      )}
                  </>
                )}
                {x.problem && (
                  <p>
                    Incident · {x.problem} · {x.remedy || "Unresolved"}
                  </p>
                )}
                {x.heir && (
                  <button type="button" onClick={() => download(key + "-handover")}>
                    Review signed heir receipt
                  </button>
                )}
                {x.heir &&
                  !x.ack &&
                  task(
                    "Verify heir",
                    key,
                    "Verify heir handover",
                    null,
                    "I independently verified the authority and signed receipt",
                  )}
                {x.returned && (
                  <p>
                    Delivered {stamp(x.returned)} · Customer confirmed {stamp(x.ack)}
                  </p>
                )}
              </section>
            ))}
          {d.stage === "AGREEMENT_SIGNED" &&
            !c.charges[k] &&
            task(
              "Register",
              k,
              "Record security reference",
              <label>
                Registry or security mechanism
                <input name="label" required className={input} />
              </label>,
            )}
          {c.charges[k] && (
            <p>
              {c.charges[k].registry} · {c.charges[k].reference} ·{" "}
              {c.charges[k].removed ? "Removed " + stamp(c.charges[k].removed) : "Active"}
            </p>
          )}
          {closed &&
            c.charges[k] &&
            !c.charges[k].removed &&
            task(
              "Satisfy",
              k,
              "Record charge removal",
              null,
              "Satisfaction or release confirmed with the registry or custodian",
            )}
        </article>
      ))}
      <details>
        <summary>Custody audit trail</summary>
        {c.events.map((x, i) => (
          <p key={i}>
            {stamp(x.at)} · {x.action} · {x.branch} · {x.note} · {x.actor}
          </p>
        ))}
      </details>
    </fieldset>
  );
}
