import { guardAction } from "../../../../shared/actionGate";
import { useRef as useActionRef } from "react";
import { useEffect, useState } from "react";

type Invite = {id: string; status: string; reference: string; amount: number; open: boolean; expires_at: string};
type Props = {applicationId?: string; request: (path: string, options?: RequestInit) => Promise<Response>};

export function JointReview({applicationId, request}: Props) {
    const activeActions = useActionRef(new Set<string>()).current;
    const [rows, setRows] = useState<Invite[]>([]);
    const [canInvite, setCanInvite] = useState(false);
    const [mobile, setMobile] = useState("");
    const [confirmed, setConfirmed] = useState<Record<string, boolean>>({});
    const [busy, setBusy] = useState(false);
    const [error, setError] = useState("");
    const [stale, setStale] = useState(false);
    useEffect(() => {
        if (busy) return;
        let active = true, loading = false;
        async function refresh() {
            if (document.hidden || loading) return;
            loading = true;
            try {
                const res = await request(applicationId ? "/joint/" + applicationId : "/joint", {cache:"no-store"});
                if (!res.ok) throw Error();
                const result = await res.json();
                if (active) {
                    setStale(false);
                    setRows(applicationId ? [result.invitation].filter(Boolean) : result.invitations);
                    setCanInvite(!!result.can_invite);
                }
            } catch { if (active) setStale(true); }
            finally { loading = false; }
        }
        void refresh();
        const timer = window.setInterval(refresh, 15000);
        document.addEventListener("visibilitychange", refresh);
        window.addEventListener("focus", refresh);
        return () => {
            active = false;
            window.clearInterval(timer);
            document.removeEventListener("visibilitychange", refresh);
            window.removeEventListener("focus", refresh);
        };
    }, [applicationId, busy, request]);
    const submit = guardAction(activeActions, "submit", async (id: string, action: string) => {
        setBusy(true);
        setError("");
        try {
            const invite = action === "INVITE";
            const res = await request("/joint/" + id + (invite ? "/invite" : "/respond"), {
                method: "POST", body: JSON.stringify(invite ? {mobile, consent:confirmed[id]} : {action, consent:!!confirmed[id]})
            });
            if (!res.ok) {
                const {detail} = await res.json();
                throw Error(typeof detail === "string" ? detail : "Check your information.");
            }
            setConfirmed({});
            setMobile("");
        } catch (e) { setError(e instanceof Error ? e.message : "Check your connection and retry."); }
        finally { setBusy(false); }
    });
    const consent = (id:string, label:string) => <label className="block py-2">
        <input type="checkbox" checked={!!confirmed[id]} onChange={e => setConfirmed({...confirmed,[id]: e.target.checked})}/> {label}
    </label>;
    const button = (id:string, action:string, label:string, disabled=false) =>
        <button type="button" className="mr-2 rounded border border-teal-600 px-3 py-2 text-teal-200 disabled:opacity-40"
            onClick={() => submit(id,action)} disabled={busy || disabled || stale}>{label}</button>;
    if (!applicationId && !rows.length && !stale) return null;
    return <section className="rounded-xl border border-gray-700 bg-gray-900 p-4 text-sm text-gray-200 space-y-2">
        <h3 className="font-semibold">Joint review invitations</h3>
        <p>Consent allows a joint review only. Separate identity checks and a signed loan agreement are still required.</p>
        {stale && <p role="alert">Cannot refresh invitations. Retrying automatically.</p>}
        {error && <p role="alert">{error}</p>}
        {rows.map(r => <div key={r.id} className="border-t border-gray-700 py-2 space-y-2">
            <p>{r.reference} · ₹{r.amount.toLocaleString("en-IN")} · {r.status}</p>
            {r.status === "PENDING" && r.open && <p>Respond by {new Date(r.expires_at).toLocaleString()}</p>}
            {!applicationId && r.status === "PENDING" && r.open && <>
                {consent(r.id,"I checked the reference with the applicant and consent to this review. The applicant and staff can see my response.")}
                {button(r.id,"ACCEPT","Accept review",!confirmed[r.id])}
                {button(r.id,"DECLINE","Decline")}
            </>}
            {(r.status === "ACCEPTED" || (applicationId && r.status === "PENDING")) &&
                button(r.id,"WITHDRAW","Withdraw")}
        </div>)}
        {applicationId && canInvite && <div>
            <input type="tel" className="p-2 rounded bg-gray-800 w-full" placeholder="Registered mobile including country code if used"
                aria-label="Co-borrower registered mobile" value={mobile} maxLength={15}
                onChange={e => {setMobile(e.target.value); setConfirmed({});}}/>
            {consent(applicationId,"I have permission to invite this person and share my application reference and amount with their account.")}
            {button(applicationId,"INVITE","Send invitation",!confirmed[applicationId] || !/^\+?\d{10,15}$/.test(mobile))}
        </div>}
    </section>;
}
