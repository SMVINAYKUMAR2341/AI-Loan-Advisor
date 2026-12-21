import { SignaturePad } from "../kyc/SignaturePad";
import { Instruments } from "./Instruments";
import { useEffect, useState, type FormEvent } from "react";
import {
  assetFields,
  assetKeys,
  emptyIntake,
  formValues,
  roleName,
  type CaseData,
  type Intake,
  type Person,
  type Product,
} from "../../../../shared/underwriting";
type Requester = (path: string, init?: RequestInit) => Promise<Response>;
const card = "space-y-3 rounded-2xl border border-slate-700 bg-slate-900 p-5 text-sm text-slate-200";
const field = "mt-1 w-full rounded-lg border border-slate-600 bg-slate-950 p-2 text-white";
const button = "rounded-lg bg-teal-300 px-4 py-2 font-semibold text-slate-950 disabled:opacity-50";
const grid = "grid gap-3 sm:grid-cols-2";
async function call<T>(request: Requester, path: string, body?: unknown): Promise<T> {
  const res = await request(
    path,
    body ? { method: "POST", body: JSON.stringify(body) } : { cache: "no-store" },
  );
  const data = await res.json();
  if (!res.ok) throw Error(typeof data.detail === "string" ? data.detail : "Check all fields and try again.");
  return data;
}
function ParticipantSignature({ busy, terms, separate }: { busy: boolean; terms?: string; separate: boolean }) {
  const [signature, setSignature] = useState<string | null>(null);
  return (
    <div className={card}>

      <SignaturePad disabled={busy} onChange={setSignature} />
      <input type="hidden" name="signature" value={signature ?? ""} />
      {separate ? (
        <p>Your signature is stored separately with this undertaking.
          The existing agreement PDF stays unchanged. No new documents or signatures will be attached.</p>
      ) : <label className="block">
        <input type="checkbox" required name="share_agreement" />{" "}
        {terms || "I consent to include my name, income, debt, employment, masked identity numbers, identity and income documents and signature in the agreement shared with the borrower and lender."}
        {" "}They can download the attached documents.
      </label>}
    </div>
  );
}
function FileField({ label, name = "file" }: { label: string; name?: "file" | "extra_files" | "income_file" }) {
  return (
    <label className="block">
      {label} · PDF, JPEG or PNG up to 3 MB
      <input className={field} name={name} type="file" accept=".pdf,.jpg,.jpeg,.png" required={name === "file"} multiple={name === "extra_files"} />
    </label>
  );
}
export function PurposeFields({
  request,
  product,
  value,
  onChange,
}: {
  request: Requester;
  product: string;
  value: Intake;
  onChange: (v: Intake) => void;
}) {
  const [catalog, setCatalog] = useState<Record<string, Product>>({});
  const [error, setError] = useState("");
  useEffect(() => {
    call<Record<string, Product>>(request, "/underwriting/products")
      .then(setCatalog)
      .catch((e) => setError(e.message));
  }, [request]);
  const config = catalog[product];
  if (!config) return <p role="status">{error || "Loading requirements…"}</p>;
  const debts = value.debts;
  return (
    <div className={card}>
      <h4 className="font-semibold text-white">Funding details</h4>
      <div className={grid}>
        {config.fields.map((k) => (
          <label key={k}>
            {k.replace("#", "")}
            <input
              className={field}
              required
              type={k.startsWith("#") ? "number" : "text"}
              min="0"
              step="any"
              maxLength={300}
              value={value.details[k] || ""}
              onChange={(e) => onChange({ ...value, details: { ...value.details, [k]: e.target.value } })}
            />
          </label>
        ))}
      </div>
      {product === "DEBTCONSOLIDATION" && (
        <>
          {debts.map((debt, i) => (
            <div key={i} className={grid}>
              {(["lender", "balance", "emi"] as const).map((k) => (
                <label key={k}>
                  {k === "emi" ? "Monthly EMI" : k}
                  <input
                    className={field}
                    type={k === "lender" ? "text" : "number"}
                    required
                    min="1"
                    value={debt[k] || ""}
                    onChange={(e) =>
                      onChange({
                        ...value,
                        debts: debts.map((x, j) =>
                          j === i
                            ? { ...x, [k]: k === "lender" ? e.target.value : Number(e.target.value) }
                            : x,
                        ),
                      })
                    }
                  />
                </label>
              ))}
              <button
                type="button"
                onClick={() => onChange({ ...value, debts: debts.filter((_, j) => i !== j) })}
              >
                Remove debt
              </button>
            </div>
          ))}
          <button
            type="button"
            className={button}
            onClick={() => onChange({ ...value, debts: [...debts, { lender: "", balance: 0, emi: 0 }] })}
          >
            Add existing debt
          </button>
          <p>
            Outstanding ₹{debts.reduce((s, x) => s + x.balance, 0)} · Current EMIs ₹
            {debts.reduce((s, x) => s + x.emi, 0)}
          </p>
        </>
      )}
      <p>After submission, upload {config.document.toLowerCase()}.</p>
      <p>
        {config.collateral ? "Collateral required" : "Collateral optional"} ·{" "}
        {config.guarantor ? "Guarantor required" : "No mandatory guarantor"}
      </p>
      {!config.collateral && (
        <label>
          <input
            type="checkbox"
            checked={value.secured}
            onChange={(e) => onChange({ ...value, secured: e.target.checked })}
          />{" "}
          Offer collateral for this loan
        </label>
      )}
    </div>
  );
}
export function ParticipationChoice({
  married,
  value,
  onChange,
}: {
  married: boolean;
  value: Intake;
  onChange: (v: Intake) => void;
}) {
  return (
    <div className={card}>
      {married && (
        <label>
          Would you like to add your spouse?
          <select
            className={field}
            value={value.spouse ? "yes" : "no"}
            onChange={(e) =>
              onChange({
                ...value,
                spouse: e.target.value === "yes",
                role: e.target.value === "yes" ? "co-applicant" : "individual",
              })
            }
          >
            <option value="no">No</option>
            <option value="yes">Yes</option>
          </select>
        </label>
      )}
      <label className="block">
        {value.spouse ? "Spouse role" : "Borrowing arrangement"}
        <select
          className={field}
          value={value.role}
          onChange={(e) => onChange({ ...value, role: e.target.value })}
        >
          {!value.spouse && <option value="individual">Continue individually</option>}
          <option value="co-applicant">Co-applicant · joint repayment</option>
          <option value="guarantor">Guarantor / surety · separate guarantee</option>
        </select>
      </label>
      <p>
        Only a verified co-applicant’s income and debts enter the joint budget. Asset ownership is handled
        separately.
      </p>
    </div>
  );
}
type Invitation = Person & {
  otp: boolean;
  sharing_terms?: string;
  can_sign?: boolean;
  legacy_sign?: boolean;
  id: string;
  key: string;
  applicant: string;
  terms: string;
  stage: string;
  final: boolean;
  released: boolean;
  editable: boolean;
  version: number;
  review?: { status: string; note: string };
};
function canRespond(r: Invitation) {
  if (!r.final) return r.editable && !r.signed && r.stage !== "REJECTED";
  return r.can_sign === true && !r.released;
}

export function Invitations({ request }: { request: Requester }) {
  const [rows, setRows] = useState<Invitation[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const refresh = () =>
    call<Invitation[]>(request, "/participation")
      .then(setRows)
      .catch((e) => setError(e.message));
  useEffect(() => {
    void refresh();
  }, [request]);
  async function send(e: FormEvent<HTMLFormElement>, row: Invitation, action: string) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const body = await formValues(e.currentTarget);
      await call(request, "/participation/" + row.id, {
        ...body,
        version: row.version,
        key: row.key,
        action,
      });
      if (action === "Code") setError("Check your account email for a code valid for five minutes.");
      await refresh();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className={card}>
      <div className="flex justify-between">
        <h3 className="font-semibold">Participation requests</h3>
        <button onClick={refresh} className="text-teal-300">
          Refresh
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {!rows.length && <p>No invitations in this account.</p>}
      {rows.map((r) => (
        <article className={card} key={r.id + r.key + r.version}>
          <strong>
            {r.applicant} · {roleName(r.key, r)} · {r.id.slice(0, 8)}
          </strong>
          <p>{r.terms}</p>
          {r.key === "guarantor" && r.signed && !canRespond(r) && <Instruments id={r.id} request={request} />}
          <p>
            {r.signed && canRespond(r) ? "Please sign again to confirm agreement sharing before issuance." : r.released
              ? "Released"
              : r.signed
                ? "Signed"
                : r.review?.status ||
                  (r.accepted
                    ? "Awaiting review"
                    : "Invitation expires " + new Date(r.expires!).toLocaleDateString())}
          </p>
          {r.review?.status === "Corrections" && <p>{r.review.note}</p>}
          {r.otp && canRespond(r) && (
            <form onSubmit={(e) => send(e, r, "Code")}>
              <button className="text-teal-300" disabled={busy}>
                Email me a verification code
              </button>
            </form>
          )}
          {canRespond(r) && (
            <form className="space-y-3" onSubmit={(e) => send(e, r, r.final ? "Sign" : "Accept")}>
              {r.otp && (
                <label>
                  Verification code
                  <input name="code" inputMode="numeric" pattern="[0-9]{6}" required className={field} />
                </label>
              )}
              {!r.final && (
                <>
                  <label>
                    Relationship and address
                    <input className={field} name="note" required />
                  </label>
                  <div className={grid}>
                    <label>Employment (optional)
                      <input className={field} name="employment" maxLength={120} />
                    </label>
                    <label>Aadhaar · last four digits only (optional)
                      <input className={field} name="aadhaar_last4" autoComplete="off" inputMode="numeric" pattern="[0-9]{4}" maxLength={4} />
                    </label>
                    <label>PAN · last four characters only (optional)
                      <input className={field} name="pan_last4" autoComplete="off" pattern="[0-9]{3}[A-Za-z]" title="Three digits followed by a letter" maxLength={4} />
                    </label>
                  </div>
                  {!r.key.endsWith("-owner") && (
                    <div className={grid}>
                      <label>
                        Monthly income
                        <input className={field} type="number" name="income" required min="1" />
                      </label>
                      <label>
                        Monthly commitments
                        <input className={field} type="number" name="debt" required min="0" />
                      </label>
                    </div>
                  )}
                  <FileField
                    label={
                      r.key.endsWith("-owner")
                        ? "Identity and ownership evidence"
                        : "Identity and address evidence"
                    }
                  />
                  <FileField name="income_file" label="Income evidence (optional)" />
                  <p>Use masked documents where permitted. The borrower and lender will see the files as uploaded if you sign.</p>
                </>
              )}
              {r.final && <ParticipantSignature busy={busy} terms={r.sharing_terms} separate={r.legacy_sign === true} />}
              <label className="block">
                <input type="checkbox" name="consent" required />{" "}
                {r.final
                  ? "I sign the displayed terms for my role."
                  : "I accept this role for review and consent to verification."}
              </label>
              <label>
                Confirm account password
                <input
                  type="password"
                  autoComplete="current-password"
                  name="password"
                  className={field}
                  required
                />
              </label>
              <button disabled={busy} className={button}>
                {r.final ? (r.legacy_sign ? "Sign separately" : "Sign agreement") : r.accepted ? "Resubmit" : "Accept and submit"}
              </button>
            </form>
          )}
          {r.editable && (
            <form onSubmit={(e) => send(e, r, "Decline")}>
              <button disabled={busy} className="text-rose-300">
                {r.accepted ? "Withdraw consent" : "Decline invitation"}
              </button>
            </form>
          )}
        </article>
      ))}
    </section>
  );
}

export function SecurityCase({ id, request }: { id: string; request: Requester }) {
  const [d, set] = useState<CaseData>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [kind, setKind] = useState("");
  const [correction, edit] = useState<Intake>();
  const path = "/underwriting/" + id;
  const refresh = () =>
    call<CaseData>(request, path)
      .then(set)
      .catch((e) => setError(e.message));
  useEffect(() => {
    void refresh();
  }, [path, request]);
  function submit(action: string, key = "") {
    return async (e: FormEvent<HTMLFormElement>) => {
      e.preventDefault();
      if (busy) return;
      const form = e.currentTarget;
      setBusy(true);
      setError("");
      try {
        const body = await formValues(form);
        set(
          await call<CaseData>(request, path, {
            ...body,
            action,
            key,
            version: d!.version,
            intake: action === "Purpose" ? correction : undefined,
          }),
        );
        form.reset();
        if (action === "Asset") setKind("");
        edit(undefined);
      } catch (err) {
        setError((err as Error).message);
      } finally {
        setBusy(false);
      }
    };
  }
  if (!d) return <p>{error || "Loading checks…"}</p>;
  const assetKind = kind || (d.product === "VEHICLE" ? "Vehicle" : "Residential property");
  const upload = (key: string, label: string) => (
    <div className="space-y-2">
      <p>
        {d.reviews[key]?.status || (d.files[key] ? "Submitted" : "Awaiting evidence")} ·{" "}
        {d.reviews[key]?.note}
      </p>
      {d.editable && (
        <form className="space-y-2" onSubmit={submit("Upload", key)}>
          <FileField label={label} />
          {d.assets[key] && <FileField name="extra_files" label="Additional asset records (optional, up to 3)" />}
          <button className={button}>Submit evidence</button>
        </form>
      )}
    </div>
  );
  return (
    <fieldset className={card} disabled={busy}>
      <div className="flex justify-between">
        <h3 className="text-lg font-semibold">Application checks</h3>
        <button className="text-teal-300" onClick={refresh}>
          Refresh
        </button>
      </div>
      {error && (
        <p role="alert" className="text-rose-300">
          {error}
        </p>
      )}
      <p>{d.pending.length ? "Outstanding · " + d.pending.join(", ") : "Verification complete"}</p>
      <details open className={card}>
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
        {d.editable && (
          <button
            className="text-teal-300"
            onClick={() => edit({ ...emptyIntake, details: d.details, debts: d.debts, secured: d.secured })}
          >
            Correct purpose details
          </button>
        )}
        {correction && (
          <form onSubmit={submit("Purpose")}>
            <PurposeFields request={request} product={d.product} value={correction} onChange={edit} />
            <button className={button}>Save and restart review</button>
          </form>
        )}
        {upload("purpose", d.document)}
      </details>
      <h4 className="font-semibold">Participants and surety</h4>
      {d.stage === "KYC_VERIFIED" && Object.keys(d.roles).length > 0 && (
        <p>Before requesting the agreement, ask each participant to sign and confirm document sharing in Participation requests.</p>
      )}
      {Object.entries(d.roles).map(([key, p]) => (
        <div className={card} key={key}>
          <strong>{roleName(key, p)}</strong>
          <p>
            {p.signed
              ? "Signed"
              : p.accepted
                ? d.missing.includes(key + " verification")
                  ? "Under review"
                  : "Verified"
                : p.declined
                  ? "Declined"
                  : p.invited
                    ? "Invited until " + new Date(p.expires!).toLocaleDateString()
                    : "Invitation needed"}
          </p>
          {d.editable && !p.accepted && (
            <form onSubmit={submit("Invite", key)} className="space-y-2">
              <label>
                Registered mobile number
                <input className={field} name="mobile" type="tel" required />
              </label>
              <label className="block">
                <input type="checkbox" name="consent" required /> I have permission to invite this person.
              </label>
              <button className={button}>Send to their dashboard</button>
            </form>
          )}
          {d.editable && (
            <form onSubmit={submit("Cancel", key)}>
              <button className="text-rose-300">Cancel participation</button>
            </form>
          )}
        </div>
      ))}
      {d.editable && d.roles["co-applicant"] && (
        <form onSubmit={submit("Individual")}>
          <button className="text-amber-300">Remove co-applicant and restart individual review</button>
        </form>
      )}
      {d.editable && !d.roles.guarantor && (
        <form onSubmit={submit("Guarantor")}>
          <button className="text-teal-300">Add a guarantor</button>
        </form>
      )}
      <h4 className="font-semibold">Collateral · {d.secured ? "Required" : "Optional"}</h4>
      <p>
        Verified net value ₹{d.net} · LTV {d.ltv == null ? "pending" : d.ltv + "%"} · Limit {d.policy.max_ltv}
        %
      </p>
      {Object.entries(d.assets).map(([key, a]) => (
        <div className={card} key={key}>
          <strong>
            {a.kind} · {a.description}
          </strong>
          <p>
            {a.owner} · ₹{a.value} · Charges ₹{a.charges}
          </p>
          {assetKeys.map(k => a[k] && <p className="break-words" key={k}>{assetFields[k]} · {a[k]}</p>)}
          {d.files[key] && <p>Additional records submitted · {[1, 2, 3].filter(n => d.files[key + "-extra-" + n]).length}</p>}
          {upload(key, "Ownership and asset records")}
          {d.editable && (
            <form onSubmit={submit("Remove", key)}>
              <button className="text-rose-300">Remove asset and owner invitation</button>
            </form>
          )}
        </div>
      ))}
      {d.editable && (
        <details className={card}>
          <summary>Add collateral</summary>
          <form className="space-y-3" onSubmit={submit("Asset")}>
            <label>
              Asset type
              <select
                className={field}
                name="kind"
                value={assetKind}
                onChange={e => setKind(e.target.value)}
              >
                {[
                  "Residential property",
                  "Commercial property",
                  "Land",
                  "Vehicle",
                  "Gold",
                  "Silver",
                  "Fixed deposit",
                  "Other",
                ].map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            </label>
            <label>
              Owner
              <select className={field} name="owner">
                {["Self", "Joint", "Spouse", "Parent", "Third party"].map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            </label>
            <div className={grid} key={assetKind}>
              {assetKeys.map(k => {
                if ((k === "chassis" || k === "engine") && assetKind !== "Vehicle") return null;
                if (k === "address" && !["Residential property", "Commercial property", "Land", "Other"].includes(assetKind)) return null;
                if (k === "registration" && ["Gold", "Silver", "Fixed deposit"].includes(assetKind)) return null;
                return <label key={k}>{assetFields[k]} (optional)
                  <input className={field} name={k} maxLength={k === "address" ? 500 : k === "owner_name" ? 160 : 80}
                    defaultValue={k === "address" ? d.details["Property address"] : undefined} />
                </label>;
              })}
            </div>
            <label>
              Asset description
              <input
                className={field}
                name="note"
                required
                defaultValue={d.details["Property address"] || d.details["Make and model"]}
              />
            </label>
            <div className={grid}>
              <label>
                Estimated value
                <input
                  className={field}
                  name="value"
                  type="number"
                  min="1"
                  required
                  defaultValue={d.details["#Price"] || d.details["#On-road price"]}
                />
              </label>
              <label>
                Existing charges
                <input className={field} name="charges" type="number" min="0" required defaultValue="0" />
              </label>
            </div>
            <label className="block">
              <input
                type="checkbox"
                name="financed"
                defaultChecked={["HOME", "VEHICLE"].includes(d.product)}
              />{" "}
              This is the asset being purchased
            </label>
            <button className={button}>Save asset</button>
          </form>
        </details>
      )}
      {d.product === "VEHICLE" && ["DISBURSED", "REPAYING"].includes(d.stage) && (
        <form onSubmit={submit("Registration")}>
          <FileField label="Registration and insurance" />
          <button className={button}>Upload vehicle records</button>
        </form>
      )}
      {d.stage === "CLOSED" && (
        <p>
          {d.clearance ? "No dues confirmed " + d.clearance.at : "Awaiting no-dues confirmation"} ·{" "}
          {d.released ? "Released " + d.released.at : "Security release pending"}
        </p>
      )}
      {d.clearance && (
        <button
          type="button"
          className={button}
          onClick={async () => {
            try {
              const response = await request(path + "/no-dues");
              if (!response.ok) throw Error("Clearance unavailable");
              const link = document.createElement("a");
              link.href = URL.createObjectURL(await response.blob());
              link.download = "no-dues-" + id.slice(0, 8) + ".pdf";
              link.click();
              setTimeout(() => URL.revokeObjectURL(link.href), 10000);
            } catch (err) {
              setError((err as Error).message);
            }
          }}
        >
          Download no-dues certificate
        </button>
      )}
      <details>
        <summary>Activity history</summary>
        {d.history.map((h, i) => (
          <p key={i}>
            {new Date(h.at).toLocaleString()} · {h.action}
          </p>
        ))}
      </details>
    </fieldset>
  );
}
