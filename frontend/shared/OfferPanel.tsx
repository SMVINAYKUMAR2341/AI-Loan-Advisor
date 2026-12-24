import { useEffect, useRef, useState } from "react";
import { API_BASE_URL } from "./api";

type Payment = { month: number; principal: number; interest: number; payment: number; balance: number };
type Quote = {
  amount: number; months: number; rate: number; emi: number; fee: number;
  net: number; total: number; interest: number; schedule: Payment[];
};
export type Offer = {
  version: number; status: "proposed" | "issued" | "accepted" | "declined";
  minimum: number; maximum: number; max_emi: number; tenures: number[];
  rate: number; fee_percent: number; sanction: [number, number];
  participants: string[]; collateral: string[]; selection?: Quote;
};
export type OfferPanelProps = {
  applicationId: string;
  mode: "admin" | "customer";
  token: string;
  onChanged?: (offer: Offer) => void;
};

const rupees = new Intl.NumberFormat("en-IN", { style: "currency", currency: "INR" }).format;
const grid = { display: "grid", gridTemplateColumns: "repeat(auto-fit,minmax(min(100%,155px),1fr))", gap: 12 };
const field = { display: "block", width: "100%", padding: 9, background: "#1f2937", color: "white", border: "1px solid #64748b", borderRadius: 10 };
const button = { padding: "9px 16px", borderRadius: 10, background: "#1d4ed8", color: "white" };

function Breakdown({ quote: q }: { quote: Quote }) {
  return <>
    <dl style={grid}>
      {Object.entries({ Amount: rupees(q.amount), Tenure: q.months + " months", "Monthly EMI": rupees(q.emi),
        "Processing fee": rupees(q.fee), "Net disbursement": rupees(q.net),
        "Total interest": rupees(q.interest), "Total repayment": rupees(q.total) }).map(([label, value]) =>
        <div key={label}><dt style={{ color: "#cbd5e1" }}>{label}</dt><dd><strong>{value}</strong></dd></div>)}
    </dl>
    <details>
      <summary style={{ cursor: "pointer" }}>Monthly repayment schedule</summary>
      <div style={{ overflow: "auto", maxHeight: 280 }}>
        <table style={{ width: "100%", textAlign: "right", borderSpacing: 10, borderCollapse: "separate" }}>
          <thead><tr><th>Month</th><th>Principal</th><th>Interest</th><th>Payment</th><th>Balance</th></tr></thead>
          <tbody>{q.schedule.map(r => <tr key={r.month}><td>{r.month}</td>
            <td>{rupees(r.principal)}</td><td>{rupees(r.interest)}</td>
            <td>{rupees(r.payment)}</td><td>{rupees(r.balance)}</td></tr>)}</tbody>
        </table>
      </div>
    </details>
  </>;
}

export function OfferPanel(props: OfferPanelProps) {
  return <Panel key={props.mode + props.applicationId} {...props} />;
}
export default OfferPanel;

function Panel({ applicationId, mode, token, onChanged }: OfferPanelProps) {
  const admin = mode === "admin";
  const id = encodeURIComponent(applicationId);
  const base = API_BASE_URL + "/api/v1/" + (admin ? "admin/applications/" + id + "/offer" : "offers/" + id);
  const active = useRef<AbortController | null>(null);
  const [offer, setOffer] = useState<Offer>();
  const [preview, setPreview] = useState<Quote>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(true);
  const [reload, setReload] = useState(0);
  const [saved, setSaved] = useState(false);

  async function request(action: "load" | "override" | "preview" | "accept" | "decline", body?: object) {
    if (active.current) return;
    const controller = new AbortController();
    active.current = controller;
    setBusy(true);
    setError("");
    setSaved(false);
    setPreview(undefined);
    let changed: Offer | undefined;
    try {
      if (!token || !applicationId) throw new Error("Select an application and sign in to view terms.");
      const path = admin ? "" : "/" + (action === "load" ? "ensure" : action);
      const res = await fetch(base + path, {
        method: admin && action === "load" ? "GET" : "POST",
        headers: { Authorization: "Bearer " + token, ...(body && { "Content-Type": "application/json" }) },
        signal: controller.signal, body: JSON.stringify(body), cache: "no-store",
      });
      const data = await res.json().catch(() => null);
      if (controller.signal.aborted) return;
      if (!res.ok) {
        const detail = data?.detail;
        // The API also uses 409 for correctable term validation errors.
        const editableTerms = (action === "preview" || action === "override") &&
          ["Check EMI limit and processing fee", "Selection outside approved limits", "Exceeds sanction"].includes(detail);
        if ([401, 403, 404].includes(res.status) || (res.status === 409 && !editableTerms)) {
          setOffer(undefined);
        }
        throw new Error(typeof detail === "string" ? detail : Array.isArray(detail)
          ? detail.map(e => e.loc?.slice(1).join(".") + " " + e.msg).join(". ")
          : "Offer request failed (" + res.status + "). Refresh and try again.");
      }
      if (action === "preview") {
        if (!Array.isArray(data?.schedule)) throw new Error("Incomplete preview. Please retry.");
        setPreview(data);
      } else {
        if (!data?.version || !data.tenures?.length) throw new Error("Unable to read offer. Refresh to check its status.");
        setOffer(data);
        if (action !== "load") {
          changed = data;
          setSaved(true);
        }
      }
    } catch (e) {
      if (!controller.signal.aborted) {
        if (action !== "preview" && e instanceof TypeError) setOffer(undefined);
        setError(e instanceof Error ? e.message : "Refresh to check your offer.");
      }
    } finally {
      if (!controller.signal.aborted) {
        active.current = null;
        setBusy(false);
      }
    }
    if (changed) onChanged?.(changed);
  }

  useEffect(() => {
    setOffer(undefined);
    void request("load");
    return () => {
      active.current?.abort();
      active.current = null;
    };
  }, [base, token, reload]);

  const o = offer;
  const editable = o && (admin ? ["issued", "accepted", "proposed"].includes(o.status) : o.status === "issued");
  return <section aria-label="Loan offer" aria-busy={busy} style={{ background: "#111827", color: "white", border: "1px solid #374151", borderRadius: 16, padding: 18, display: "grid", gridTemplateColumns: "minmax(0,1fr)", gap: 14, fontSize: 14 }}>
    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
      <strong>Final loan offer {o && "· v" + o.version + " · " + o.status}</strong>
      <button type="button" disabled={busy} onClick={() => setReload(n => n + 1)}>Refresh</button>
    </div>
    {busy && <p role="status">Checking offer…</p>}
    {error && <p role="alert" style={{ color: "#fca5a5" }}>{error}</p>}
    {saved && <p role="status">{admin ? "Revised terms issued." : "Offer " + o?.status + "."}</p>}
    {o && <>
      <div>
        <p>{rupees(o.minimum)} – {rupees(o.maximum)} · {o.rate}% annual interest · {o.fee_percent}% processing fee</p>
        <p>Maximum EMI {rupees(o.max_emi)} · {o.tenures.join(", ")} months</p>
        {!!o.participants.length && <p>Participants · {o.participants.join(", ")}</p>}
        {!!o.collateral.length && <p>Collateral · {o.collateral.join(", ")}</p>}
      </div>
      {o.selection && <Breakdown quote={o.selection} />}
      {editable && <fieldset key={o.version + "/" + reload} disabled={busy} style={{ minWidth: 0, opacity: busy ? .6 : 1 }}
        onChange={() => { setPreview(undefined); setSaved(false); setError(""); }}>
        {admin ? <>
          <p>Sanction limit · {rupees(o.sanction[0])} for up to {o.sanction[1]} months</p>
          <div style={grid}>
            {(["minimum", "maximum", "max_emi", "rate", "fee_percent"] as const).map((name, i) =>
              <label key={name}>{["Minimum ₹", "Maximum ₹", "Maximum EMI ₹", "Annual rate %", "Processing fee %"][i]}
                <input style={field} required name={name} type="number" defaultValue={o[name]}
                  min={i < 3 ? .01 : 0} step={i < 3 ? .01 : .0001}
                  max={[o.sanction[0], o.sanction[0], 1e12, 100, 99.9999][i]} />
              </label>)}
            <label>Months, comma separated<input style={field} required name="tenures" defaultValue={o.tenures.join(", ")} /></label>
          </div>
          <label>Reason for revision<textarea style={field} name="reason" required minLength={5} maxLength={500} /></label>
          <button type="button" style={button} onClick={event => {
            const fields = event.currentTarget.closest("fieldset")!;
            const values: Record<string, string> = {};
            for (const input of Array.from(fields.querySelectorAll("input, textarea")) as (HTMLInputElement | HTMLTextAreaElement)[]) {
              if (!input.reportValidity()) return;
              values[input.name] = input.value.trim();
            }
            const tenures = values.tenures.split(",").map(Number);
            if (tenures.length > 60 || new Set(tenures).size !== tenures.length ||
                tenures.some(n => !Number.isInteger(n) || n < 6 || n > Math.min(360, o.sanction[1])))
              return setError("Enter up to 60 distinct whole-month tenures within sanction, starting at 6 months.");
            if (+values.minimum > +values.maximum || values.reason.length < 5)
              return setError("Check the amount range and enter at least five characters for the reason.");
            if (window.confirm("Issue revised terms? The previous agreement will be archived. The borrower and all required participants must accept and sign again."))
              void request("override", { ...values, version: o.version, tenures });
          }}>Issue revised offer</button>
        </> : <>
          <div style={grid}>
            <label>Loan amount ₹<input style={field} required type="number" min={o.minimum} max={o.maximum} step=".01" defaultValue={o.maximum} /></label>
            <label>Tenure in months<select style={field} defaultValue={Math.max(...o.tenures)}>
              {o.tenures.map(n => <option key={n}>{n}</option>)}
            </select></label>
          </div>
          {preview && <Breakdown quote={preview} />}
          <div style={{ display: "flex", flexWrap: "wrap", gap: 10, marginTop: 12 }}>
            <button type="button" style={button} onClick={event => {
              const fields = event.currentTarget.closest("fieldset")!;
              const input = fields.querySelector("input")!;
              if (!input.reportValidity()) return;
              const months = Number(fields.querySelector("select")!.value);
              const selection = { version: o.version, amount: input.valueAsNumber, months };
              if (!preview || preview.amount !== selection.amount || preview.months !== months)
                return void request("preview", selection);
              if (window.confirm("Accept " + rupees(preview.amount) + " for " + months + " months at " + preview.rate + "%?"))
                void request("accept", selection);
            }}>{preview ? "Accept offer" : "Preview repayments"}</button>
            <button type="button" style={{ ...button, background: "#7f1d1d" }} onClick={() => {
              if (window.confirm("Decline this offer? This decision is final."))
                void request("decline", { version: o.version });
            }}>Decline offer</button>
          </div>
        </>}
      </fieldset>}
    </>}
  </section>;
}
