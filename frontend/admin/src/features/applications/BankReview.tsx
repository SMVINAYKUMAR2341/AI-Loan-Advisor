import { useRef, useState } from "react";
import { API_BASE_URL, apiFetch, getAuthHeaders } from "@/services/api";
import { Button } from "@/components/ui/button";

type Bank = {
  profile_name?: string;
  name_review_required?: boolean;
  id: string;
  bank_revision: string;
  verification_status: string;
  account_holder_name: string;
  bank_name: string;
  account_number_masked: string;
  ifsc_code: string;
  proof_document_id: string | null;
  proof_type: string | null;
};

export function BankReview({ id, bank, documents, paused, refresh }: {
  id: string;
  bank?: Bank | null;
  documents: { id: string; file_name: string }[];
  paused: boolean;
  refresh: () => unknown;
}) {
  const [number, setNumber] = useState("");
  const [reason, setReason] = useState("");
  const [downloaded, setDownloaded] = useState(false);
  const [confirmed, setConfirmed] = useState(false);
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const lock = useRef(false);
  if (!bank) return <p className="text-slate-400">No bank account submitted.</p>;
  const proof = bank.proof_document_id;
  const verified = bank.verification_status === "VERIFIED";
  const pending = bank.verification_status === "PRELIMINARY";
  const ready = pending && proof && bank.id && bank.bank_revision;

  async function act(action: "download" | "approve" | "correct") {
    if (paused || lock.current || !bank || !proof) return;
    lock.current = true;
    setBusy(true);
    setMessage("");
    try {
      if (action === "download") {
        const response = await fetch(API_BASE_URL + "/admin/documents/" + encodeURIComponent(proof) + "/view",
          { headers: getAuthHeaders(), cache: "no-store" });
        if (!response.ok) throw new Error("Cannot open proof. Check review permissions and submission status.");
        const blob = await response.blob();
        const ext = new Map([["application/pdf","pdf"],["image/png","png"],["image/jpeg","jpg"],["image/jpg","jpg"]]).get(blob.type);
        if (!ext || !blob.size) throw new Error("Proof is empty or unsupported.");
        const link = document.createElement("a");
        link.href = URL.createObjectURL(blob);
        link.download = "bank-proof-" + proof + "." + ext;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 60000);
        setDownloaded(true);
        return;
      }
      const approved = action === "approve";
      await apiFetch("/admin/applications/" + encodeURIComponent(id) + "/verify-bank", {
        method: "POST",
        body: JSON.stringify({
          approved, ownership_confirmed: approved && confirmed, bank_details_id: bank.id, bank_revision: bank.bank_revision,
          proof_document_id: proof, ...(approved ? { account_number: number } : { reason: reason.trim() })
        })
      });
      setNumber("");
      setReason("");
      setDownloaded(false);
      setMessage("Decision saved.");
      await refresh();
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Review failed. Refresh and retry.");
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }

  return <section className="space-y-3 rounded-xl border border-slate-700 bg-slate-900 p-5 text-sm text-slate-200">
    <h3 className="text-lg font-semibold">Bank verification</h3>
    <p className={verified ? "text-green-300" : "text-amber-300"}>
      {verified ? "Officer verified" : pending ? "Awaiting verification" :
        bank.verification_status === "REJECTED" ? "Correction requested" : "Customer must re-enter details"}
    </p>
    <p>{bank.account_holder_name} · {bank.bank_name} · {bank.account_number_masked} · {bank.ifsc_code}</p>
    {proof ? <Button variant="outline" disabled={busy || paused} onClick={() => act("download")}>
      Download {bank.proof_type === "CANCELLED_CHEQUE" ? "cancelled cheque" : "statement"}
    </Button> : <p>Waiting for a cancelled cheque or bank statement.</p>}
    <p className="break-all text-slate-400">{documents.find(d => d.id === proof)?.file_name}</p>
    {ready && <fieldset disabled={busy || paused} className="space-y-3">
      <p>Download and check the holder name, bank and IFSC. Enter the full account number from the proof only if they match.</p>
      <label className="block">Account number from proof
        <input className="block w-full rounded bg-slate-800 p-2" autoComplete="off" inputMode="numeric"
          value={number} maxLength={18} onChange={e => setNumber(e.target.value.replace(/\D/g, ""))}/>
      </label>
      {bank.name_review_required && <div className="rounded-lg bg-amber-950/40 p-3 text-amber-100">
        <p>Applicant name · {bank.profile_name || "Missing — request a profile correction"}</p>
        {bank.profile_name && <label><input type="checkbox" checked={confirmed} disabled={!downloaded}
          onChange={e=>setConfirmed(e.target.checked)}/> I checked the identity and bank documents and confirmed the applicant owns this account despite the name difference.</label>}
      </div>}
      <Button disabled={!downloaded || number.length < 9 || (!!bank.name_review_required && !confirmed)} onClick={() => act("approve")}>Approve account</Button>
      <label className="block">Correction instructions for customer
        <textarea className="block w-full rounded bg-slate-800 p-2" maxLength={500} value={reason}
          placeholder="Explain what to replace. Omit account numbers." onChange={e => setReason(e.target.value)}/>
      </label>
      <Button variant="outline" disabled={!reason.trim()} onClick={() => act("correct")}>Request correction</Button>
    </fieldset>}
    {message && <p role="status">{message}</p>}
  </section>;
}
