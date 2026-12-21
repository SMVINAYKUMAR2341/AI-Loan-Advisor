import { useEffect, useState, type FormEvent } from "react";
import { API_BASE_URL, getAuthHeaders } from "@/services/api";
import { SignaturePad } from "./OfficerSignature";
import { saveChecked, requestOK, downloadInstrument, type Checklist, type Instrument, type Requester } from "../../../../shared/instruments";

const request: Requester = (path, init) => fetch(API_BASE_URL + path, { ...init, headers: getAuthHeaders() });
const submit = "bg-teal-300 text-slate-950 rounded-lg px-4 py-2 font-semibold disabled:opacity-40";
const field = "block bg-slate-950 border border-slate-600 rounded-md p-2 w-full mt-1";
const options = [["note", "Demand promissory note"], ["debit", "Single debit mandate · instalment 1"],
  ["standing", "Standing instruction · all remaining instalments"]];

export function InstrumentReview({ id, updated }: { id: string; updated: () => unknown }) {
  const [data, setData] = useState<Checklist>();
  const [signature, setSignature] = useState<string | null>(null);
  const [reviewed, setReviewed] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [opened, setOpened] = useState<string[]>([]);
  const path = "/admin/instruments/" + id;
  async function load(action?: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await action?.();
      setData(await (await requestOK(request, path)).json());
      if (action) updated();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => { void load(); }, [path]);
  function issue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    void load(() => requestOK(request, path, {
      signature, password: form.get("password"), borrower_sha256: reviewed,
      reference: form.get("reference"), selected: form.getAll("kind"), confirmed: form.has("confirmed"),
    }));
  }
  function review(event: FormEvent<HTMLFormElement>, item: Instrument) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const decision = ((event.nativeEvent as SubmitEvent).submitter as HTMLButtonElement)?.value;
    if (!decision) return;
    void load(() => requestOK(request, path + "/" + item.kind, {
      decision, note: form.get("note"), checked: form.has("checked"), sha256: item.sha256, revision: item.revision,
    }));
  }
  return <section className="border-t border-slate-700 pt-4 space-y-3 text-slate-200 text-sm">
    <div className="flex justify-between items-center gap-2">
      <h3 className="font-semibold text-lg">Lender signature and separate documents</h3>
      <button type="button" className="text-teal-300" disabled={busy} onClick={() => load()}>Refresh</button>
    </div>
    {error && <p role="alert" className="text-rose-300">{error}</p>}
    {data?.active && !data.issued && !data.closed &&
      <form onSubmit={issue} className="space-y-3">
        <p>Review the borrower-signed PDF and its attachment register. Your signature will be recorded in section 21 on behalf of the lender.</p>
        <button className="text-teal-300" disabled={busy} type="button" onClick={() => load(async () => {
          const file = await requestOK(request, "/admin/applications/" + id + "/agreement/download");
          await saveChecked(file, data.borrower_sha256, "Borrower-agreement-" + id + ".pdf");
          setReviewed(data.borrower_sha256!);
        })}>Download borrower-signed copy</button>
        {reviewed && <p className="text-xs break-all">SHA-256 {reviewed}</p>}
        <p>Select only the documents required by the sanction. Leave the optional items unchecked if none apply. This checklist locks on issue.</p>
        {options.map(([key, label]) => <label key={key} className="block">
          <input name="kind" type="checkbox" value={key} /> {label}
        </label>)}
        {data.guarantee && <p className="text-teal-300">Guarantor agreement included automatically.</p>}
        <label className="block">Sanction reference<input className={field} name="reference" required minLength={3} maxLength={100} /></label>
        <label className="block"><input type="checkbox" name="confirmed" required /> I reviewed the agreement and attachments, checked the sanction requirements and sign for the lender.</label>
        <SignaturePad onChange={setSignature} disabled={busy} />
        <label className="block">Confirm officer password<input required type="password" name="password" autoComplete="current-password" className={field} /></label>
        <button className={submit} disabled={busy || !signature || !reviewed || reviewed !== data.borrower_sha256}>Countersign and issue documents</button>
      </form>}
    {data?.countersigned_at && <p className="break-all text-teal-200">Both parties signed · {new Date(data.countersigned_at).toLocaleString()} · SHA-256 {data.final_sha256}</p>}
    {data?.issued && <p>Sanction {data.reference} · {data.entries.filter(x => x.status === "Verified").length} of {data.entries.length} verified</p>}
    {data?.entries.map(item => <article key={item.kind + item.revision + item.status} className="space-y-3 border-t border-slate-700 pt-3">
      <p className="font-semibold">{item.title} · <span className="text-teal-300">{item.status}</span></p>
      <p>{item.name} · {item.role} · Revision {item.revision}</p>
      <p>{item.terms}</p>
      {item.history?.map(h => <p key={h.revision}>Revision {h.revision} · {h.status} · {new Date(h.at).toLocaleString()} · {h.note}</p>)}
      {item.sha256 && <>
        <p className="text-xs break-all">{item.method} · {new Date(item.signed_at!).toLocaleString()} · SHA-256 {item.sha256}</p>
        <button type="button" className="text-teal-300" disabled={busy} onClick={() => load(async () => {
          await downloadInstrument(request, path, item);
          setOpened(prev => [...prev, item.sha256!]);
        })}>Download signed copy for review</button>
      </>}
      {item.status === "Pending verification" && !data.closed &&
        <form className="space-y-3" onSubmit={e => review(e, item)}>
          <label className="block">Verification reference or correction instructions visible to signer
            <input className={field} required name="note" minLength={3} maxLength={240} />
          </label>
          <label className="block"><input type="checkbox" name="checked" /> I checked the signed copy, identity, terms and required supporting evidence{item.kind === "note" ? ", including any required original" : ""}.</label>
          <p>Verification records officer review only. Bank registration and payment collection are separate.</p>
          <div className="flex gap-3 flex-wrap">
            <button value="Verify" className={submit} disabled={busy || !opened.includes(item.sha256!)}>Verify signature</button>
            <button value="Return" className="text-amber-300" disabled={busy}>Return for correction</button>
          </div>
        </form>}
    </article>)}
  </section>;
}
