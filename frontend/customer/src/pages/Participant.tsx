import { useEffect, useState } from "react";
import { API_BASE_URL } from "@/services/api";
import { GuestGuarantee } from "@/features/loans/Instruments";
import { Invitations, type Invitation } from "@/features/loans/Underwriting";

function request(path:string, init?:RequestInit) {
  return fetch(API_BASE_URL + path, {...init, credentials:"omit", cache:"no-store",
    headers:{"Content-Type":"application/json"}});
}

export default function Participant() {
  const [token] = useState(()=>new URLSearchParams(location.hash.slice(1)).get("token"));
  const [verified,setVerified] = useState<{session:string; invitation:Invitation & { agreement_issued?: boolean }}>();
  const [sent,setSent] = useState(0);
  const [remaining,setRemaining] = useState(0);
  const [returnForGuarantee, setReturnForGuarantee] = useState(false);
  const [result,setResult] = useState("");
  useEffect(()=>{
    if (!sent || verified || result) return;
    const timer = window.setInterval(()=>{
      const seconds = Math.max(0, Math.ceil((sent + 60000 - Date.now()) / 1000));
      setRemaining(seconds);
      if (!seconds) window.clearInterval(timer);
    },1000);
    return ()=>window.clearInterval(timer);
  },[sent,verified,result]);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  useEffect(()=>{
    if(token) history.replaceState(history.state,"",location.pathname);
  },[token]);

  async function submit(code?:string) {
    if(busy || !token) return;
    setBusy(true);
    setError("");
    try {
      const response = await request(code ? "/guest/verify" : "/guest/code",{
        method:"POST", body:JSON.stringify({token,code})
      });
      const data = await response.json();
      if(!response.ok) throw Error(typeof data.detail==="string" ? data.detail : "Check your invitation and try again.");
      if(code) setVerified(data);
      else {
        setSent(Date.now());
        setRemaining(60);
      }
    } catch(e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  function verifyAgain() {
    setVerified(undefined);
    setResult("");
    setReturnForGuarantee(false);
    setSent(0);
    setRemaining(0);
    setError("");
  }
  const button = "rounded-lg bg-teal-300 px-4 py-2 font-semibold text-slate-950 disabled:opacity-50";
  return <main className="min-h-screen bg-slate-950 px-4 py-12 text-slate-100">
    <div className="mx-auto max-w-2xl space-y-5">
      <h1 className="text-2xl font-semibold">Loan participation</h1>
      {result ? <><p role="status">{result}</p>
        {returnForGuarantee && <button className={button} onClick={verifyAgain}>Verify again for the guarantee</button>}</> : !token ? <p>Open the full invitation link from your SMS.</p> :
        verified ? <><Invitations request={request} guest={{...verified,done(action){
          if (action === "Sign" && verified.invitation.key === "guarantor") {
            setVerified(undefined);
            setReturnForGuarantee(true);
            setResult("Participation signed. The separate guarantee needs a fresh SMS verification. If it is not ready yet, reopen your invitation later.");
            return;
          }
          setVerified(undefined);
          setResult(action==="Accept" ? "Submitted for review. When signing is available, reopen your SMS link and verify again." :
            action==="Sign" ? "Your signature was recorded." : action==="DeclineSharing" ? "You declined agreement sharing." : "Participation declined.");
        }}}/>
        {verified.invitation.key === "guarantor" && verified.invitation.signed && verified.invitation.agreement_issued && (
          <GuestGuarantee request={request} session={verified.session} />
        )}
        <button className="text-teal-300" onClick={verifyAgain}>Session expired? Verify again</button></> :
        <section className="space-y-4 rounded-xl border border-slate-700 bg-slate-900 p-6">
          <p>Verify your mobile to see who invited you and review your role. Verification does not accept the invitation.</p>
          {sent > 0 && <form key={sent} className="space-y-4" onSubmit={e=>{
            e.preventDefault();
            void submit(String(new FormData(e.currentTarget).get("code")));
          }}>
            <label className="block">SMS verification code · valid for 5 minutes
              <input required name="code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} autoComplete="one-time-code"
                className="mt-2 block w-full rounded-lg bg-slate-950 p-3"/>
            </label>
            <button disabled={busy} className={button}>Verify and review</button>
          </form>}
          <button disabled={busy || remaining > 0} className={sent ? "text-teal-300" : button} onClick={()=>submit()}>{remaining ? `Resend code in ${remaining}s` : sent ? "Resend code" : "Send SMS code"}</button>
          {error && <p role="alert">{error}</p>}
        </section>}
    </div>
  </main>;
}
