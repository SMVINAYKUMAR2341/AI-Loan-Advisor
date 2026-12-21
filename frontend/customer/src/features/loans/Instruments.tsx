import { useEffect, useState, type FormEvent } from "react";
import { SignaturePad } from "../kyc/SignaturePad";
import { downloadInstrument, requestOK, type Requester, type Checklist, type Instrument } from "../../../../shared/instruments";

const primary = "rounded-lg bg-teal-300 px-4 py-2 text-slate-950 font-semibold disabled:opacity-50";
const field = "block w-full bg-slate-950 rounded-lg border border-slate-600 p-2 mt-1";

function SigningForm({ item, otp, send, busy }: {
  item: Instrument; otp: boolean; busy: boolean;
  send: (body: Record<string, unknown>) => Promise<void>;
}) {
  const [ink, setInk] = useState<string | null>(null);
  const terms = { revision: item.revision, digest: item.digest };
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void send({ ...terms, action: "Sign", password: form.get("password"),
      consent: form.has("consent"), code: form.get("code") || "", signature: ink });
  }
  return (
    <form className="space-y-3" onSubmit={submit}>
      <label className="block"><input type="checkbox" name="consent" required />{" "}
        I have read and accept this instrument separately. Bank instructions require independent activation by the account bank.
      </label>
      <SignaturePad onChange={setInk} disabled={busy} />
      <label className="block">Confirm your account password
        <input className={field} autoComplete="current-password" type="password" name="password" required />
      </label>
      {otp && <>
        <button type="button" disabled={busy} className="text-teal-300" onClick={() => send({ ...terms, action: "Code" })}>Email a code for this document</button>
        <label className="block">Six-digit code<input className={field} name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required /></label>
      </>}
      <button type="submit" disabled={busy || !ink} className={primary}>Sign {item.title.toLowerCase()}</button>
    </form>
  );
}

export function Instruments({ id, request, onRefresh }: { id: string; request: Requester; onRefresh?: () => void }) {
  const [data, setData] = useState<Checklist>();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const base = "/instruments/" + id;
  async function run(action?: () => Promise<unknown>, success = "") {
    setBusy(true);
    setMessage("");
    try {
      await action?.();
      setData(await (await requestOK(request, base)).json());
      setMessage(success);
      if (action) onRefresh?.();
    } catch (e) {
      setMessage((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => { void run(); }, [base]);
  if (!message && !data?.active) return null;
  return <section aria-label="Separate documents" className="space-y-3 rounded-xl bg-slate-900 p-4 border border-slate-700 text-left text-sm text-slate-200">
    <div className="flex items-center justify-between gap-3">
      <h4 className="text-lg font-semibold">Separate documents</h4>
      <button type="button" className="text-teal-300" disabled={busy} onClick={() => { void run(); onRefresh?.(); }}>Refresh</button>
    </div>
    {message && <p role="status" className="text-amber-200">{message}</p>}
    {data && !data.issued && <p>Borrower signed. The lender must countersign section 21 and confirm any separate requirements.</p>}
    {data?.countersigned_at && <p className="text-teal-200 break-all">Borrower and lender signed · {new Date(data.countersigned_at).toLocaleString()} · SHA-256 {data.final_sha256}</p>}
    {data?.issued && !data.entries.length && <p>No additional signatures required.</p>}
    {data?.entries.map(item => <article key={item.kind + item.revision + item.status} className="border-t border-slate-700 pt-3 space-y-3">
      <div className="flex flex-wrap justify-between gap-2">
        <strong>{item.title}</strong>
        <span className={item.status === "Verified" ? "text-teal-300" : "text-amber-200"}>{item.status}</span>
      </div>
      {!item.terms ? <p>Only the invited guarantor can sign and access this copy.</p> : <>
        <p className="text-slate-400">{item.role} · {item.name} · Revision {item.revision}</p>
        <p className="leading-relaxed">{item.terms}</p>
        {item.history?.map(h => <p key={h.revision}>Revision {h.revision} · {h.status} · {new Date(h.at).toLocaleDateString()} · {h.note}</p>)}
        {item.can_sign && !data.closed && <SigningForm item={item} otp={data.otp} busy={busy} send={body =>
          run(() => requestOK(request, base + "/" + item.kind, body), body.action === "Code" ? "Check your email. The code expires in five minutes." : "Signed copy sent for officer review.")} />}
        {!item.can_sign && !item.sha256 && !data.closed && <p>Confirm your participation first.</p>}
        {item.sha256 && <>
          <p className="text-xs break-all text-slate-400">Signed {new Date(item.signed_at!).toLocaleString()} · SHA-256 {item.sha256}</p>
          <button type="button" className="text-teal-300" disabled={busy} onClick={() => run(() => downloadInstrument(request, base, item))}>Download signed copy</button>
        </>}
      </>}
    </article>)}
  </section>;
}
