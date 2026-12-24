import { useEffect, useState, type FormEvent } from "react";
import { apiFetch } from "@/services/api";
import { assetFields, assetKeys, formValues, roleName } from "../../../../shared/underwriting";
import type { Case as CaseData } from "../../../../shared/custody";
import { CustodyDesk } from "./CustodyDesk";

const box = "space-y-3 rounded-xl border border-slate-700 bg-slate-900 p-4 text-sm text-slate-200";
const field = "w-full rounded-lg border border-slate-600 bg-slate-950 p-2";
const button = "rounded-lg bg-teal-300 px-3 py-2 font-semibold text-slate-950 disabled:opacity-50";

export function SecurityReview({ id }: { id: string }) {
  const path = "/admin/underwriting/" + id;
  const [d, set] = useState<CaseData>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const refresh = () =>
    apiFetch<CaseData>(path)
      .then(set)
      .catch((e) => setError(e.message));
  useEffect(() => {
    void refresh();
  }, [path]);
  async function download(key: string) {
    try {
      const { file } = await apiFetch<{ file: string }>(path + "/files/" + d!.files[key]);
      const bytes = Uint8Array.from(atob(file), (c) => c.charCodeAt(0));
      const url = URL.createObjectURL(new Blob([bytes], { type: "application/octet-stream" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = "evidence-" + key + (bytes[0] === 37 ? ".pdf" : bytes[0] === 137 ? ".png" : ".jpg");
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 10000);
    } catch (e) {
      setError((e as Error).message);
    }
  }
  function submit(action: string, key = "") {
    return async (e: FormEvent<HTMLFormElement>) => {
      e.preventDefault();
      if (busy) return;
      const form = e.currentTarget;
      setBusy(true);
      setError("");
      try {
        const values = await formValues(form);
        set(
          await apiFetch<CaseData>(path, {
            method: "POST",
            body: JSON.stringify({ ...values, version: d!.version, key, action }),
          }),
        );
        form.reset();
      } catch (e) {
        setError((e as Error).message);
      } finally {
        setBusy(false);
      }
    };
  }
  if (!d) return <p>{error || "Loading security review…"}</p>;
  function supportingFiles(key: string) {
    const suffixes = d!.roles[key] ? ["income"] : d!.assets[key] ? ["extra-1", "extra-2", "extra-3"] : [];
    return suffixes.filter(s => d!.files[key + "-" + s]);
  }
  function decision(action: string, label: string, key = "") {
    const asset = action === "Verified" && d!.assets[key];
    return (
      <form key={d!.version} className="space-y-2" onSubmit={submit(action, key)}>
        {action === "Verified" && supportingFiles(key).length > 0 && (
          <label className="block">
            <input type="checkbox" required /> I reviewed the primary document and all additional files in this group.
          </label>
        )}
        {asset && (
          <>
            <label>
              Verified market value (₹)
              <input type="number" name="value" min="1" required className={field} />
            </label>
            <label className="block">
              Valuation report (max 3 MB)
              <input type="file" name="file" accept=".pdf,.png,.jpg,.jpeg" required className={field} />
            </label>
            <label className="block">
              <input type="checkbox" name="ownership" required /> Ownership and existing charges checked
            </label>
            <label className="block">
              <input type="checkbox" name="legal" required /> Inspection and legal clearance complete
            </label>
          </>
        )}
        {action === "Release" && (
          <label className="block">
            <input type="checkbox" name="consent" required /> Guarantees discharged, liens released and
            documents returned where applicable
          </label>
        )}
        <input
          className={field}
          required
          minLength={5}
          name="note"
          aria-label={label + " reason"}
          placeholder="Reason or reference"
        />
        <button className={action === "Corrections" ? "text-amber-300" : button}>{label}</button>
      </form>
    );
  }
  function check(key: string) {
    const r = d!.reviews[key];
    return (
      <div className="space-y-3">
        <p>
          {r?.status || "Pending"} · {r?.note}
        </p>
        {d!.files[key] ? (
          <button className="text-teal-300" onClick={() => download(key)}>
            {d!.roles[key] ? "Download identity evidence" : "Download evidence"}
          </button>
        ) : (
          <p>Awaiting upload</p>
        )}
        {supportingFiles(key).map(s => (
          <button type="button" className="block text-teal-300" key={s} onClick={() => download(key + "-" + s)}>
            {s === "income" ? "Download income evidence" : "Download additional collateral record " + s.slice(-1)}
          </button>
        ))}
        {d!.files[key + "-valuation"] && (
          <button onClick={() => download(key + "-valuation")}>Download valuation</button>
        )}
        {(d!.editable || key === "registration") && d!.files[key] && (
          <>
            {decision("Verified", "Verify", key)}
            {decision("Corrections", "Request corrections", key)}
          </>
        )}
      </div>
    );
  }
  return (
    <fieldset className={box} disabled={busy}>
      <div className="flex justify-between">
        <h2 className="text-xl font-semibold">Underwriting review</h2>
        <button onClick={refresh} className="text-teal-300">
          Refresh
        </button>
      </div>
      {error && (
        <p role="alert" className="text-rose-300">
          {error}
        </p>
      )}
      <p>
        Policy {d.policy.version} · {d.stage} · Revision {d.version}
      </p>
      <p>
        Monthly income ₹{d.budget.monthly_income} · FOIR {d.budget.foir}% (limit {d.policy.max_foir}%) ·
        Remaining ₹{d.budget.remaining}
      </p>
      <p>
        Net collateral ₹{d.net} · LTV {d.ltv === null ? "pending" : d.ltv + "%"} (limit {d.policy.max_ltv}%)
      </p>
      <p className="text-amber-200">
        {d.pending.length ? "Outstanding · " + d.pending.join(", ") : "All checks complete"}
      </p>
      <details open className={box}>
        <summary>Purpose · {d.product}</summary>
        {Object.entries(d.details).map(([k, v]) => (
          <p key={k}>
            {k.replace("#", "")} · {v}
          </p>
        ))}
        {d.debts.map((x, i) => (
          <p key={i}>
            {x.lender} · ₹{x.balance} · EMI ₹{x.emi}
          </p>
        ))}
        <p>{d.document}</p>
        {check("purpose")}
      </details>
      {Object.entries(d.roles).map(([key, p]) => (
        <details key={key} className={box}>
          <summary>
            {roleName(key, p, d)} · {p.name || (p.declined ? "Declined" : p.invited ? "Invited" : "Pending")}
          </summary>
          {p.invited && <p>{p.guest ? "Guest · SMS verification" : "Registered account"} · {p.entry === "prefill" ? "Applicant-assisted" : "Self entry"}</p>}
          {p.sharing_declined && <p className="text-amber-300">Agreement sharing declined</p>}
          <p>{p.details}</p>
          {p.employment && <p className="break-words">Employment · {p.employment}</p>}
          {p.aadhaar_last4 && <p>Aadhaar · •••• •••• {p.aadhaar_last4.slice(-4)}</p>}
          {p.pan_last4 && <p>PAN · ••••••{p.pan_last4.slice(-4)}</p>}
          {p.signed && <p>{p.legacy_undertaking ? "Separate undertaking · issued PDF unchanged" :
            p.share_agreement ? "Agreement sharing consent recorded" : "No sharing consent recorded"}</p>}
          <p>
            Consent {p.accepted || "pending"} · Signature {p.signed || "pending"}
          </p>
          {p.income > 0 && (
            <p>
              Income ₹{p.income} · Commitments ₹{p.debt} · Available ₹{p.income - p.debt}
            </p>
          )}
          {check(key)}
        </details>
      ))}
      {Object.entries(d.assets).map(([key, a]) => (
        <details key={key} className={box}>
          <summary>
            {a.kind} · {a.description}
          </summary>
          <p>
            {a.owner} · Declared ₹{a.value} · Charges ₹{a.charges} · Verified ₹{d.reviews[key]?.value || 0}
          </p>
          {assetKeys.map(k => a[k] && <p key={k} className="break-words">{assetFields[k]} · {a[k]}</p>)}
          {check(key)}
        </details>
      ))}
      {d.files.registration && (
        <details className={box}>
          <summary>Vehicle registration</summary>
          {check("registration")}
        </details>
      )}
      <CustodyDesk id={id} d={d} set={set} download={download}/>
      {d.editable && (
        <p>
          {d.missing.length
            ? "Resolve checks before preliminary approval."
            : "Ready for preliminary decision. KYC and bank verification follow."}
        </p>
      )}
      {d.stage === "KYC_VERIFIED" && !d.final && decision("Final", "Give final approval")}
      {d.final && <p>Final approval recorded {d.final.at}</p>}
      {d.stage === "AGREEMENT_SIGNED" &&
        Object.keys(d.assets).length > 0 &&
        !d.lien &&
        decision("Lien", "Confirm security creation")}
      {d.stage === "CLOSED" && !d.clearance && decision("Clearance", "Confirm no dues")}
      {d.clearance && !d.released && decision("Release", "Record release")}
      {d.released && <p>Released {d.released.at}</p>}
      <details>
        <summary>Review history</summary>
        {d.history.map((h, i) => (
          <p key={i}>
            {new Date(h.at).toLocaleString()} · {h.action} · {h.actor}
          </p>
        ))}
      </details>
    </fieldset>
  );
}
