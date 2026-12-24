import { ChevronDown, UploadCloud, FileCheck2, Users, UserRound, Send, X } from "lucide-react";
import { SignaturePad } from "../kyc/SignaturePad";
import { ParticipantMobile } from "./ParticipantMobile";
import { Instruments } from "./Instruments";
import { useEffect, useRef, useState, type FormEvent } from "react";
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
const categoryOptions: Record<string, string[]> = {
  PERSONAL: ["Household expenses", "Travel", "Medical expenses", "Debt repayment", "Major purchase", "Other"],
  MEDICAL: ["Treatment", "Medicines", "Hospital expenses", "Dental care", "Other"],
  EDUCATION: ["Tuition fees", "Course fees", "Books and equipment", "Living expenses", "Other"],
  VENTURE: ["Equipment", "Inventory", "Working capital", "Premises", "Marketing", "Other"],
  HOMEIMPROVEMENT: ["Renovation", "Repairs", "Furniture", "Appliances", "Other"],
  DEBTCONSOLIDATION: ["Credit cards", "Personal loans", "Medical debt", "Other"],
  HOME: ["Home purchase", "Down payment", "Registration and fees", "Other"],
  VEHICLE: ["New vehicle", "Used vehicle", "Down payment", "Repairs", "Other"],
  WEDDING: ["Venue and catering", "Clothing and jewellery", "Travel", "Other"],
};
function exampleFor(label: string, numeric: boolean) {
  if (numeric) {
    const key = label.toLowerCase();
    if (key.includes("income")) return "e.g. 50000";
    if (key.includes("rate")) return "e.g. 10.5";
    if (key.includes("month") || key.includes("period")) return "e.g. 36";
    return "e.g. 500000";
  }
  const key = label.toLowerCase();
  if (key.includes("cost") || key.includes("budget")) return "e.g. 500000";
  if (key.includes("saving") || key.includes("contribution") || key.includes("funding")) return "e.g. 100000";
  if (key.includes("course") || key.includes("purpose")) return "e.g. Course fees and living costs";
  if (key.includes("expense") || key.includes("category")) return "e.g. Household expenses";
  return "e.g. Enter details";
}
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
  const input = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  useEffect(() => {
    const form = input.current?.form;
    const clear = () => setFiles([]);
    form?.addEventListener("reset", clear);
    return () => form?.removeEventListener("reset", clear);
  }, []);
  const multiple = name === "extra_files";
  return (
    <div className="min-w-0 space-y-2">
      <label className="block cursor-pointer space-y-2">
        <span className="font-semibold text-slate-100">{label}</span>
        <span className="relative flex flex-wrap items-center gap-3 rounded-xl border border-dashed border-slate-600 bg-slate-900 p-4 transition hover:border-teal-400 focus-within:ring-2 focus-within:ring-teal-300">
          <input ref={input} className="absolute inset-0 h-full w-full cursor-pointer opacity-0" name={name} type="file"
            aria-label={label} accept=".pdf,.jpg,.jpeg,.png" required={name === "file"} multiple={multiple}
            onChange={e => setFiles(Array.from(e.currentTarget.files || []))} />
          <span className="rounded-xl bg-teal-400/10 p-2 text-teal-300">
            {files.length ? <FileCheck2 size={22}/> : <UploadCloud size={22}/>}
          </span>
          <span className="min-w-0 flex-1 basis-40">
            <span className="block font-medium text-white">{files.length ? (files.length === 1 ? "File selected" : "Files selected") : "Select from your device"}</span>
            <span className="text-xs text-slate-400">PDF, JPEG or PNG · Up to 3 MB{multiple ? " each" : ""}</span>
          </span>
          <span className="rounded-lg border border-slate-600 px-3 py-2 font-medium text-teal-200">{files.length ? "Replace" : "Browse"}</span>
        </span>
      </label>
      <div aria-live="polite">
        {files.length > 0 && <div className="flex items-center gap-2 rounded-lg bg-slate-800 px-3 py-2">
          <div className="min-w-0 flex-1 space-y-1">
            {files.map((file,i) => <p key={i} className="break-all text-slate-100">{file.name} <span className="text-xs text-slate-400">{Math.ceil(file.size / 1024).toLocaleString()} KB</span></p>)}
          </div>
          <button type="button" aria-label="Clear selected files" className="rounded-lg p-2 hover:bg-slate-700" onClick={() => {
            if (input.current) input.current.value = "";
            setFiles([]);
            input.current?.focus();
          }}><X size={18}/></button>
        </div>}
      </div>
    </div>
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
  const visibleFields = config.fields;
  return (
    <div className={card}>
      <h4 className="font-semibold text-white">Funding details</h4>
      <div className={grid}>
        {visibleFields.map((k) => {
          const label = k.replace("#", "");
          const isCategory = /category|expense/i.test(label);
          const options = categoryOptions[product] || categoryOptions.PERSONAL;
          return <label key={k}>
            {label}
            {isCategory ? <>
              <select className={field} value={value.details[k]?.startsWith("Other:") ? "Other" : (value.details[k] || "")} required
                onChange={(e) => onChange({ ...value, details: { ...value.details, [k]: e.target.value } })}>
                <option value="">Select a category</option>
                {options.map((option) => <option key={option} value={option}>{option}</option>)}
              </select>
              {(value.details[k] === "Other" || value.details[k]?.startsWith("Other:")) && <input className={field} required placeholder="Specify the expense category"
                value={value.details[k]?.replace(/^Other:\s*/, "") === "Other" ? "" : value.details[k]?.replace(/^Other:\s*/, "") || ""}
                onChange={(e) => onChange({ ...value, details: { ...value.details, [k]: e.target.value ? "Other: " + e.target.value : "Other" } })} />}
            </> : <input
              className={field}
              required
              type={k.startsWith("#") ? "number" : "text"}
              min="0"
              step="any"
              maxLength={300}
              placeholder={exampleFor(k.replace("#", ""), k.startsWith("#"))}
              aria-label={k.replace("#", "")}
              onWheel={(e) => {
                if (k.startsWith("#")) e.currentTarget.blur();
              }}
              value={value.details[k] || ""}
              onChange={(e) => onChange({ ...value, details: { ...value.details, [k]: e.target.value } })}
            />}
          </label>;
        })}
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
function ParticipantFields({slot, person, showName}: {slot: string; person?: Partial<Person>; showName: boolean}) {
  return <div className="space-y-3">
    {showName && <label className="block">Full name as on identity document<input className={field} name="name" maxLength={160} required defaultValue={person?.name}/></label>}
                  <label>
                    Relationship and address
                    <input className={field} name="note" defaultValue={person?.note ?? person?.details} required />
                  </label>
                  <div className={grid}>
                    <label>Employment (optional)
                      <input className={field} name="employment" defaultValue={person?.employment} maxLength={120} />
                    </label>
                    <label>Aadhaar · last four digits only (optional)
                      <input className={field} name="aadhaar_last4" defaultValue={person?.aadhaar_last4} autoComplete="off" inputMode="numeric" pattern="[0-9]{4}" maxLength={4} />
                    </label>
                    <label>PAN · last four characters only (optional)
                      <input className={field} name="pan_last4" defaultValue={person?.pan_last4} autoComplete="off" pattern="[0-9]{3}[A-Za-z]" title="Three digits followed by a letter" maxLength={4} />
                    </label>
                  </div>
                  {!slot.endsWith("-owner") && (
                    <div className={grid}>
                      <label>
                        Monthly income
                        <input className={field} type="number" name="income" defaultValue={person?.income} required min="1" />
                      </label>
                      <label>
                        Monthly commitments
                        <input className={field} type="number" name="debt" defaultValue={person?.debt} required min="0" />
                      </label>
                    </div>
                  )}
  </div>;
}

function InviteFields({slot, person, married, sms}: {slot:string; person:Person; married:boolean; sms:boolean}) {
  const [mode, setMode] = useState(sms ? "self" : "account");
  const [mobile, setMobile] = useState("");
  return <>
    <div className={grid}>
      <label>Invitation method
        <select className={field} value={mode} onChange={e=>setMode(e.target.value)}>
          <option disabled={!sms} value="self">SMS · participant enters details</option>
          <option disabled={!sms} value="prefill">SMS · I help enter details</option>
          <option value="account">Existing account · participation inbox</option>
        </select>
      </label>
      <ParticipantMobile label={mode === "account" ? "Registered mobile number" : "Participant mobile number"}
        value={mobile} onChange={setMobile}/>
    </div>
    {!sms && <p className="text-sm text-amber-200">SMS invitations are unavailable. A registered participant can open the invitation in their account.</p>}
    {mode !== "account" && <input type="hidden" name="entry" value={mode}/>}
      <label className="block">Relationship to you
        <select className={field} name="relationship" required defaultValue={person.spouse ? "Spouse" : ""}>
          {!person.spouse && <option value="">Choose relationship</option>}
          {(person.spouse ? ["Spouse"] : [...(married ? ["Spouse"] : []), "Friend","Parent","Sibling","Child","Other"]).map(v=><option key={v}>{v}</option>)}
        </select>
      </label>
    {mode !== "account" && <>
      {mode === "prefill" && <ParticipantFields slot={slot} showName/>}
      <p>They’ll receive an SMS link valid for 7 days. They open it and request a 6-digit code to verify their phone before reviewing details or signing.</p>
    </>}
  </>;
}

export type Invitation = Person & {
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

export function Invitations({ request, guest }: { request: Requester; guest?: {session:string; invitation:Invitation; done:(action:string)=>void} }) {
  const [rows, setRows] = useState<Invitation[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const refresh = () => guest ? setRows([guest.invitation]) :
    call<Invitation[]>(request, "/participation")
      .then(setRows)
      .catch((e) => setError(e.message));
  useEffect(() => {
    void refresh();
  }, [request, guest]);
  async function send(e: FormEvent<HTMLFormElement>, row: Invitation, action: string) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const body = await formValues(e.currentTarget);
      if (guest) {
        await call(request, "/guest/respond", {...body, session:guest.session, version:row.version, key:row.key, action});
        guest.done(action);
        return;
      }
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
      </div>
      {error && <p role="alert">{error}</p>}
      {!rows.length && <p>No invitations in this account.</p>}
      {rows.map((r) => (
        <article className={card} key={r.id + r.key + r.version}>
          <strong>
            {r.applicant} · {roleName(r.key, r)} · {r.id.slice(0, 8)}
          </strong>
          <p className="whitespace-pre-line">{r.terms}</p>
          {r.final && <div className="rounded-xl bg-slate-800 p-4">
            <strong>Review before signing</strong>
            <p>{[r.name,r.details,r.employment].filter(Boolean).join(" · ")}</p>
            {!r.key.endsWith("-owner") && <p>Monthly income ₹{r.income} · Commitments ₹{r.debt}</p>}
            <p>{r.aadhaar_last4 && "Aadhaar ending " + r.aadhaar_last4} {r.pan_last4 && "PAN ending " + r.pan_last4}</p>
            {r.sharing_terms && !canRespond(r) && <p>{r.sharing_terms}</p>}
          </div>}
          {!guest && r.key === "guarantor" && r.signed && !canRespond(r) && <Instruments id={r.id} request={request} />}
          <p>
            {r.sharing_declined ? "Agreement sharing declined" : r.signed && canRespond(r) ? "Please sign again to confirm agreement sharing before issuance." : r.released
              ? "Released"
              : r.signed
                ? "Signed"
                : r.review?.status ||
                  (r.accepted
                    ? "Awaiting review"
                    : "Invitation expires " + new Date(r.expires!).toLocaleDateString())}
          </p>
          {r.review?.status === "Corrections" && <p>{r.review.note}</p>}
          {!guest && r.otp && canRespond(r) && (
            <form onSubmit={(e) => send(e, r, "Code")}>
              <button className="text-teal-300" disabled={busy}>
                Email me a verification code
              </button>
            </form>
          )}
          {canRespond(r) && (
            <form className="space-y-3" onSubmit={(e) => send(e, r, r.final ? "Sign" : "Accept")}>
              {!guest && r.otp && (
                <label>
                  Verification code
                  <input name="code" inputMode="numeric" pattern="[0-9]{6}" required className={field} />
                </label>
              )}
              {!r.final && (
                <>
                  {r.entry === "prefill" && <p>Check the applicant’s entries and correct anything inaccurate before accepting.</p>}
                  <ParticipantFields slot={r.key} person={r} showName={!!guest}/>
                  <FileField
                    label={
                      r.key.endsWith("-owner")
                        ? "Identity and ownership evidence"
                        : "Identity and address evidence"
                    }
                  />
                  <FileField name="income_file" label="Income evidence (optional)" />
                  {r.sharing_terms && <p>At signing, you will separately decide whether to share your information. {r.sharing_terms}</p>}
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
              {!guest && <label>
                Confirm account password
                <input
                  type="password"
                  autoComplete="current-password"
                  name="password"
                  className={field}
                  required
                />
              </label>}
              <button disabled={busy} className={button}>
                {r.final ? (r.legacy_sign ? "Sign separately" : "Sign agreement") : r.accepted ? "Resubmit" : "Accept and submit"}
              </button>
            </form>
          )}
          {r.final && canRespond(r) && !r.legacy_sign && <form onSubmit={e=>send(e,r,"DeclineSharing")}>
            <button disabled={busy} className="text-rose-300">Decline agreement sharing</button>
          </form>}
          {!r.final && r.editable && (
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

function SavedEvidence({ id, file, label, request }: {
  id: string; file: string; label: string; request: Requester;
}) {
  const [preview, setPreview] = useState<{url: string; pdf: boolean}>();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<AbortController>();
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => () => {
    if (preview) URL.revokeObjectURL(preview.url);
  }, [preview]);
  async function open(download: boolean) {
    if (loading) return;
    setLoading(true);
    setError("");
    const controller = new AbortController();
    pending.current = controller;
    try {
      const response = await request("/my-loans/" + encodeURIComponent(id) + "/files/" + encodeURIComponent(file),
        { cache: "no-store", signal: controller.signal });
      if (!response.ok) throw Error();
      const blob = await response.blob();
      if (controller.signal.aborted) return;
      const ext = {"application/pdf":"pdf", "image/jpeg":"jpg", "image/png":"png"}[blob.type];
      if (!ext || !blob.size) throw Error();
      const url = URL.createObjectURL(blob);
      if (download) {
        const a = document.createElement("a");
        a.href = url;
        a.download = label.replace(/[^a-z0-9 -]/gi, "") + "-" + file.slice(0,8) + "." + ext;
        a.click();
        setTimeout(() => URL.revokeObjectURL(url), 30000);
      } else setPreview({url, pdf: ext === "pdf"});
    } catch {
      if (!controller.signal.aborted) setError("Could not open this document. Refresh and try again.");
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }
  return <div className="rounded-xl border border-teal-500/30 bg-teal-500/5 p-4">
    <div className="flex flex-wrap items-center gap-3">
      <FileCheck2 className="text-teal-300" size={22}/>
      <div className="min-w-0 flex-1 basis-40">
        <strong className="text-white">{label}</strong>
        <p className="text-xs text-slate-300">Saved document · {file.slice(0,8).toUpperCase()}</p>
      </div>
      <button type="button" disabled={loading} className={button} onClick={() => preview ? setPreview(undefined) : open(false)}>
        {preview ? "Close preview" : "Preview"}
      </button>
      <button type="button" disabled={loading} className="rounded-lg border border-slate-600 px-3 py-2 text-teal-200" onClick={() => open(true)}>Download</button>
    </div>
    {loading && <p role="status">Opening document…</p>}
    {error && <p role="alert" className="mt-2 text-rose-300">{error}</p>}
    {preview && (preview.pdf ? <iframe className="mt-4 h-96 w-full rounded-lg bg-white" src={preview.url} title={label}/> :
      <img src={preview.url} className="mx-auto mt-4 max-h-96 max-w-full rounded-lg" alt={label}/>)}
  </div>;
}

export const evidenceSections = ["Purpose documents", "Participants & surety", "Collateral"] as const;
export type EvidenceSection = typeof evidenceSections[number];

function ResendLink({expires}: {expires?: string}) {
  const readyAt = Date.parse(expires || "") - 7 * 86400000 + 60000;
  const [now, setNow] = useState(Date.now);
  const waiting = readyAt > now;
  useEffect(() => {
    if (!waiting) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [waiting]);
  return <div className="space-y-1">
    <button className="font-medium text-teal-300 disabled:text-slate-400" disabled={waiting}>
      {waiting ? `Resend available in ${Math.ceil((readyAt - now) / 1000)}s` : "Resend SMS link"}
    </button>
    <p className="text-xs text-slate-400">A new link goes to the same mobile number and replaces the previous link.</p>
  </div>;
}

import { stamp, canVisit, type Case as SecurityData } from "../../../../shared/custody";

export function SecurityCase({ id, request, section, onSaved, onSecurity, onBranch }: {
  onSecurity?: (secured:boolean) => void;
  onBranch?: () => void;
  id: string; request: Requester; section?: EvidenceSection; onSaved?: () => void;
}) {
  const [d, set] = useState<SecurityData>();
  const secured = !!d && (d.secured || d.policy.collateral || Object.keys(d.assets).length > 0);
  useEffect(() => { if (d) onSecurity?.(secured); }, [id, !!d, secured]);
  const rupees = (value:number) => "₹" + value.toLocaleString("en-IN");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [kind, setKind] = useState("");
  const [correction, edit] = useState<Intake>();
  const path = "/underwriting/" + id;
  const [notice, setNotice] = useState("");
  const [confirmRole, setConfirmRole] = useState("");
  const readVersion = useRef(0);
  const [resent, setResent] = useState("");
  const busyRef = useRef(false);
  const confirmRef = useRef("");
  confirmRef.current = confirmRole;
  const refresh = async (quiet = false) => {
    const version = ++readVersion.current;
    if (!quiet) setError("");
    try {
      const data = await call<SecurityData>(request, path);
      if (version === readVersion.current) set(old => quiet && old && old.version === data.version && old.stage === data.stage ? old : data);
    } catch (err) {
      if (!quiet && version === readVersion.current) setError((err as Error).message);
    }
  };
  useEffect(() => {
    void refresh();
    const sync = () => {
      if (!document.hidden && !busyRef.current && !confirmRef.current) void refresh(true);
    };
    window.addEventListener("focus", sync);
    const timer = window.setInterval(sync, 30000);
    return () => {
      ++readVersion.current;
      window.removeEventListener("focus", sync);
      window.clearInterval(timer);
    };
  }, [path, request]);
  function submit(action: string, key = "") {
    return async (e: FormEvent<HTMLFormElement>) => {
      e.preventDefault();
      if (busy) return;
      const form = e.currentTarget;
      busyRef.current = true;
      ++readVersion.current;
      setNotice("");
      setResent("");
      setBusy(true);
      setError("");
      try {
        const body = await formValues(form);
        set(
          await call<SecurityData>(request, path, {
            ...body,
            guest: action === "Invite" && body.entry ? true : undefined,
            action,
            key,
            version: d!.version,
            intake: action === "Purpose" ? correction : undefined,
          }),
        );
        form.reset();
        if (action === "Resend" || (action === "Invite" && body.entry)) setResent(id + ":" + key);
        setConfirmRole("");
        if (action === "Individual") setNotice("Co-applicant removed. Your application will be assessed individually.");
        if (action === "Cancel") setNotice(key === "guarantor" && !d!.policy.guarantor
          ? "Guarantor removed." : "Invitation cancelled. This role is still required.");
        onSaved?.();
        if (action === "Asset") setKind("");
        edit(undefined);
      } catch (err) {
        setError((err as Error).message);
      } finally {
        busyRef.current = false;
        setBusy(false);
      }
    };
  }
  if (!d) return <p>{error || "Loading checks…"}</p>;
  const assetKind = kind || (d.product === "VEHICLE" ? "Vehicle" : "Residential property");
  const upload = (key: string, label: string) => (
    <div className="space-y-3 border-t border-slate-700 pt-4">
      <p className="flex flex-wrap items-center gap-2">
        <span className="rounded-full bg-slate-800 px-3 py-1 text-xs font-medium text-slate-200">
          {d.reviews[key]?.status || (d.files[key] ? "Submitted" : "Awaiting evidence")}
        </span>
        {d.reviews[key]?.note && <span>{d.reviews[key].note}</span>}
      </p>
      {d.files[key] && <>
        <SavedEvidence key={d.files[key]} id={id} file={d.files[key]} label={label} request={request}/>
        {Object.entries(d.files).filter(([slot]) => slot.startsWith(key + "-extra-")).map(([slot,file]) =>
          <SavedEvidence key={file} id={id} file={file} label={"Additional asset record " + slot.split("-").pop()} request={request}/>)}
        <p className="text-xs text-slate-400">Earlier versions are in Records → Documents.</p>
      </>}
      {d.editable && <details key={d.files[key] || "new"} open={!d.files[key]} className="group/upload space-y-3">
        <summary className={d.files[key] ? "flex cursor-pointer list-none items-center gap-2 font-medium text-teal-300 [&::-webkit-details-marker]:hidden" : "hidden"}>
          <ChevronDown className="group-open/upload:rotate-180" size={16}/>
          {d.assets[key] ? "Replace asset documents" : "Replace document"}
        </summary>
        {d.files[key] && d.assets[key] && <p>Include all supporting files you want in the new version.</p>}
        <form className="flex flex-col gap-4 md:flex-row md:items-center" onSubmit={submit("Upload", key)}>
          <div className="min-w-0 space-y-3 md:flex-1">
            <FileField label={label} />
            {d.assets[key] && <FileField name="extra_files" label="Additional asset records (optional, up to 3)" />}
          </div>
          <button className={button + " flex shrink-0 items-center justify-center gap-2 py-3 hover:bg-teal-200"}><UploadCloud size={17}/>Submit evidence</button>
        </form>
      </details>}
    </div>
  );
  return (
    <fieldset className="min-w-0 space-y-4 text-slate-200" disabled={busy}>
      <div className="flex justify-between">
        {!section && <h3 className="text-lg font-semibold">Application checks</h3>}
      </div>
      {error && (
        <p role="alert" className="text-rose-300">
          {error}
        </p>
      )}
      {!section && <div className={d.pending.length ? "rounded-xl bg-amber-400/10 p-3 text-amber-200" : "rounded-xl bg-teal-400/10 p-3 text-teal-200"}>
        <strong>{d.pending.length ? "Outstanding checks" : "No outstanding checks listed"}</strong>
        {d.pending.length > 0 && <p className="mt-1">{d.pending.join(" · ")}</p>}
      </div>}
      <div hidden={!!section && section !== evidenceSections[0]}>
      <details open className="group/purpose space-y-4 rounded-2xl border border-slate-700 bg-slate-950/30 p-3 sm:p-5">
        <summary className="flex list-none items-center gap-2 cursor-pointer font-semibold text-base text-white [&::-webkit-details-marker]:hidden"><ChevronDown className="group-open/purpose:rotate-180" size={18}/>Purpose · {d.product}</summary>
        <dl className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {Object.entries(d.details).map(([k, v]) => {
            const label = k.replace("#", "");
            const currency = /^(Budget|Savings|Other contributions|Price|On-road price)$/i.test(label) && /^\d+(\.\d+)?$/.test(String(v));
            return <div key={k} className="min-w-0 rounded-xl bg-slate-800 p-3">
              <dt className="text-sm text-slate-300">{label}</dt>
              <dd className="mt-1 text-base font-semibold tabular-nums text-white">{currency ? "₹" + Number(v).toLocaleString("en-IN") : v}</dd>
            </div>;
          })}
        </dl>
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
      </div>
      <div hidden={!!section && section !== evidenceSections[1]} className="space-y-4">
      <h4 className="flex items-center gap-2 border-t border-slate-700 pt-5 text-lg font-semibold text-white"><Users size={20} className="text-teal-300"/>Participants and surety</h4>
      {d.stage === "KYC_VERIFIED" && Object.keys(d.roles).length > 0 && (
        <p>Before requesting the agreement, ask each participant to sign and confirm document sharing using their SMS link or account inbox.</p>
      )}
      {Object.entries(d.roles).map(([key, p]) => (
        <div className={card} key={key}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <strong className="flex items-center gap-2 text-base capitalize text-white"><UserRound size={18} className="text-teal-300"/>{roleName(key, p, d)}</strong>
            <p className="rounded-full bg-slate-800 px-3 py-1 text-xs font-medium text-slate-200">
            {p.sharing_declined ? "Sharing declined" : p.signed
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
          </div>
          {p.guest && p.invited && !p.signed && !p.declined && !p.sharing_declined &&
            (d.editable || ["APPROVED", "KYC_PENDING", "KYC_SUBMITTED", "KYC_VERIFIED"].includes(d.stage)) && (
            <form onSubmit={submit("Resend", key)}>
              {d.sms_available ? <ResendLink key={p.expires} expires={p.expires}/> : <p>SMS resend is unavailable.</p>}
              {resent === id + ":" + key && <p role="status" className="text-teal-300">SMS invitation sent. The participant can now open the link and request their code.</p>}
            </form>
          )}
          {((d.editable && !p.accepted) || p.replaceable) && (
            <form onSubmit={submit("Invite", key)} className="space-y-2">
              <InviteFields key={String(d.version)+String(d.sms_available)} sms={!!d.sms_available} slot={key} person={p} married={d.marital_status === "Married"}/>
              <label className="block">
                <input type="checkbox" name="consent" required /> I have permission to invite this person.
              </label>
              <button className={button + " inline-flex items-center gap-2 hover:bg-teal-200"}><Send size={16}/>{p.invited ? "Replace invitation" : "Send invitation"}</button>
            </form>
          )}
          {d.editable && (key === "co-applicant" || (key === "guarantor" && !d.policy.guarantor) || p.invited || p.accepted) && (
            <div className="border-t border-slate-700 pt-4">
              {confirmRole !== key ? (
                <button type="button" className="rounded-lg border border-rose-400/40 px-4 py-2 font-medium text-rose-200 hover:bg-rose-400/10"
                  onClick={() => setConfirmRole(key)}>
                  {key === "co-applicant" ? "Remove co-applicant and apply individually" :
                    key === "guarantor" && !d.policy.guarantor ? "Remove guarantor" : "Cancel participation"}
                </button>
              ) : (
                <form className="space-y-3 rounded-xl bg-slate-950/60 p-4" onSubmit={key === "co-applicant" ? submit("Individual") : submit("Cancel", key)}>
                  <p>{key === "co-applicant" ? "Continue with your income and debts alone? This cancels any invitation and restarts the review." :
                    key === "guarantor" && !d.policy.guarantor ? "Remove this guarantor and cancel any invitation?" :
                    "Cancel this participation? You will still need consent and documents for this role."}</p>
                  <div className="flex flex-wrap gap-3">
                    <button type="submit" className={button}>{busy ? "Saving..." : key === "co-applicant" ? "Continue individually" : "Confirm cancellation"}</button>
                    <button type="button" className="px-3 text-slate-200" onClick={() => setConfirmRole("")}>Keep participant</button>
                  </div>
                </form>
              )}
            </div>
          )}
        </div>
      ))}
      {notice && <p role="status" className="rounded-xl bg-teal-400/10 p-4 text-teal-200">{notice}</p>}
      {!Object.keys(d.roles).length && !notice && <p className="text-slate-300">Individual application. No other participants have been added.</p>}
      {d.editable && !d.roles.guarantor && (
        <form onSubmit={submit("Guarantor")}>
          <button className="rounded-lg border border-teal-400/40 px-4 py-2 text-teal-300">Add a guarantor</button>
        </form>
      )}
      </div>
      <div hidden={!!section && section !== evidenceSections[2]} className="space-y-4">
      {secured && <>
      <h4 className="text-lg font-semibold text-white">Collateral details</h4>
      {d.editable && <p>Add each asset separately and upload proof of ownership.</p>}
      {!Object.keys(d.assets).length ? <p>No assets recorded yet.</p> :
        <div className="grid gap-3 sm:grid-cols-3">
          {["Verified net value", "Loan-to-value ratio", "Maximum loan-to-value ratio"].map((title,i) =>
            <div key={title} className="rounded-xl border border-slate-700 bg-slate-800 p-4">
              <p className="text-sm text-slate-300">{title}</p>
              <strong className="text-lg text-teal-200">{[d.ltv == null ? "Awaiting valuation" : rupees(d.net), d.ltv == null ? "Pending" : d.ltv + "%", d.policy.max_ltv + "%"][i]}</strong>
            </div>)}
        </div>}
      {Object.entries(d.assets).map(([key, a]) => (
        <div className={card} key={key}>
          <strong>
            {a.kind} · {a.description}
          </strong>
          <div className="grid gap-3 sm:grid-cols-2">
            <p>Owner · {a.owner}</p><p>Asset being purchased · {a.financed ? "Yes" : "No"}</p>
            <p>Estimated value · {rupees(a.value)}</p><p>Outstanding loans · {rupees(a.charges)}</p>
            {d.reviews[key]?.value != null && <p>Bank valuation · {rupees(d.reviews[key].value!)}</p>}
            {d.reviews[key]?.at && <p>Reviewed · {stamp(d.reviews[key].at)}</p>}
          </div>
          {assetKeys.map(k => a[k] && <p className="break-words" key={k}>{assetFields[k]} · {a[k]}</p>)}
          <h5 className="font-semibold text-teal-200">Ownership documents and verification</h5>
          {upload(key, "Ownership and asset records")}
          {d.editable && (
            <form onSubmit={submit("Remove", key)}>
              <button className="text-rose-300">Remove asset and owner invitation</button>
            </form>
          )}
        </div>
      ))}
      {d.editable && (
        <details className={card + " group/asset"}>
          <summary className="flex list-none cursor-pointer items-center gap-2 font-semibold text-teal-300 [&::-webkit-details-marker]:hidden"><ChevronDown className="group-open/asset:rotate-180" size={18}/>Add collateral</summary>
          <form className="space-y-3" onSubmit={submit("Asset")}>
            <div className={grid}>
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
                {["Self", "Joint", ...(d.marital_status === "Married" ? ["Spouse"] : []), "Parent", "Third party"].map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            </label>
            </div>
            <div className={grid} key={assetKind}>
              {assetKeys.map(k => {
                if ((k === "chassis" || k === "engine") && assetKind !== "Vehicle") return null;
                if (k === "address" && !["Residential property", "Commercial property", "Land", "Other"].includes(assetKind)) return null;
                if (k === "registration" && ["Gold", "Silver", "Fixed deposit"].includes(assetKind)) return null;
                return <label key={k}>{assetFields[k]} (optional)
                  <input className={field} name={k} placeholder={{owner_name:"e.g. Asha Rao", address:"e.g. Flat 12, Lake Road, Mysuru", registration:assetKind === "Vehicle" ? "e.g. KA01AB1234" : "e.g. Deed 134/2024", chassis:"As printed on the registration certificate", engine:"As printed on the registration certificate"}[k]} maxLength={k === "address" ? 500 : k === "owner_name" ? 160 : 80}
                    defaultValue={k === "address" ? d.details["Property address"] : undefined} />
                </label>;
              })}
            </div>
            <label className="block">
              Asset description
              <input
                className={field}
                name="note"
                required
                key={assetKind}
                placeholder={assetKind === "Vehicle" ? "e.g. 2023 Honda City" : assetKind === "Gold" || assetKind === "Silver" ? "e.g. Two bangles, 30 g" : assetKind === "Fixed deposit" ? "e.g. 24-month bank deposit" : "e.g. 2-bedroom flat, 980 sq ft"}
                defaultValue={assetKind === "Vehicle" ? d.details["Make and model"] : assetKind.includes("property") ? d.details["Property address"] : ""}
              />
            </label>
            <div className={grid}>
              <label>
                Estimated value (₹)
                <input
                  className={field}
                  name="value" placeholder="e.g. 750000"
                  type="number"
                  min="1"
                  required
                  defaultValue={d.details["#Price"] || d.details["#On-road price"]}
                />
              </label>
              <label>
                Outstanding loans against this asset (₹)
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
      <section className={card}>
        <h4 className="text-lg font-semibold text-white">Branch appointments</h4>
        {d.custody?.visits?.length ? [...d.custody.visits].reverse().map(v =>
          <article key={v.id} className="space-y-1 rounded-xl bg-slate-950/50 p-4">
            <strong className="text-teal-200">{v.purpose} · {v.status}</strong>
            <p>{stamp(v.when)}</p><p>{v.branch} · {v.address}</p>
            {v.reference && <p>Reference · {v.reference}</p>}
            {v.note && <p>{v.note}</p>}
          </article>) : <p>No branch appointment scheduled.</p>}
        {d.custody && Object.entries(d.custody.items).map(([key,item]) => <p key={key}>{item.label} · {item.received ? "Received" : item.instructions}</p>)}
        {onBranch && !!d.custody_version && d.custody && (d.custody.visits.length > 0 || (canVisit(d) && (Object.keys(d.custody.originals ?? {}).length > 0 || Object.keys(d.custody.items).length > 0))) &&
          <button type="button" className={button} onClick={onBranch}>Manage branch appointments</button>}
      </section>
      </>}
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
      </div>
    </fieldset>
  );
}
