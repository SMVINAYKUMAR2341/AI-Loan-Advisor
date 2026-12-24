import { useEffect, useRef, useState } from 'react';
import { API_BASE_URL, getToken } from '../../services/api';

type Props = { applicationId: string };
type State = {
    eligible: boolean;
    mandate: { id: string; method: 'UPI' | 'BANK'; limit_paise: number } | null;
    next_emi: { id: string; amount_paise: number; due_date: string; due: boolean; reservation: string | null } | null;
};
const base = API_BASE_URL + '/payments/mandates';
const money = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const cash = (paise: number) => money.format(paise / 100);
const primary = 'rounded-lg bg-blue-700 px-4 py-2 font-medium text-white disabled:opacity-50';

async function request(path: string, options: RequestInit = {}) {
    const token = getToken();
    if (!token) throw new Error('Please sign in again.');
    const result = await fetch(base + path, {
        ...options, cache: 'no-store',
        headers: { Authorization: 'Bearer ' + token, ...options.headers },
    });
    const data = await result.json();
    if (!result.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'AutoPay unavailable. Please refresh.');
    return data;
}

export default function Mandates({ applicationId }: Props) {
    return <Panel key={applicationId} applicationId={applicationId} />;
}

function Panel({ applicationId }: Props) {
    const path = '/' + encodeURIComponent(applicationId);
    const [state, setState] = useState<State>();
    const [busy, setBusy] = useState(true);
    const [error, setError] = useState('');
    const [message, setMessage] = useState('');
    const running = useRef(false);
    const mandate = state?.mandate;
    const emi = state?.next_emi;

    useEffect(() => {
        const controller = new AbortController();
        request(path, { signal: controller.signal })
            .then(data => { if (!controller.signal.aborted) setState(data); })
            .catch(reason => { if (!controller.signal.aborted) setError(reason.message); })
            .finally(() => { if (!controller.signal.aborted) setBusy(false); });
        return () => controller.abort();
    }, [path]);

    async function run(action: 'refresh' | 'enable' | 'cancel' | 'reserve', method?: string) {
        if (running.current) return;
        running.current = true;
        setBusy(true);
        setError('');
        setMessage('');
        try {
            if (action === 'enable' && emi) {
                setState(await request('', {
                    method: 'POST', headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ application_id: applicationId, method, limit_paise: emi.amount_paise, consent: true }),
                }));
            } else if (action === 'cancel' && mandate) {
                setState(await request(path + '/' + mandate.id, { method: 'DELETE' }));
                setMessage('AutoPay cancelled. Existing payment attempts remain unchanged.');
            } else {
                if (action === 'reserve' && mandate && emi) {
                    const result = await request(path + '/' + mandate.id + '/reserve-due/' + emi.id, {
                        method: 'POST', headers: { 'Idempotency-Key': crypto.randomUUID() },
                    });
                    setMessage('Sandbox reservation · ' + result.status);
                }
                setState(await request(path));
            }
        } catch (reason) {
            setError(reason instanceof Error ? reason.message : 'Refresh to check AutoPay.');
        } finally {
            running.current = false;
            setBusy(false);
        }
    }

    return <section aria-busy={busy} className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 text-sm text-slate-900">
        <div className="flex items-center justify-between">
            <h2 className="text-lg font-semibold">AutoPay · Sandbox · {applicationId.slice(0, 8).toUpperCase()}</h2>
            <button type="button" disabled={busy} className="text-blue-700" onClick={() => run('refresh')}>Refresh</button>
        </div>
        <p className="text-slate-600">Simulate one due EMI at a time. No money moves. A reservation blocks manual payment while pending.</p>
        {busy && <p role="status">Updating AutoPay…</p>}
        {message && <p role="status">{message}</p>}
        {error && <p role="alert" className="text-red-700">{error}</p>}
        {state && !emi && <p>No eligible instalment scheduled.</p>}
        {emi && <div className="rounded-lg bg-slate-50 p-4">
            <strong className="text-lg">{cash(emi.amount_paise)}</strong> · Due {emi.due_date}
            {emi.reservation && <p>Payment status · {emi.reservation}</p>}
        </div>}
        {mandate ? <>
            <p>{state?.eligible ? 'Active' : 'Unavailable'} · {mandate.method} · Limit {cash(mandate.limit_paise)} per EMI</p>
            {emi && emi.amount_paise > mandate.limit_paise && <p>Cancel and authorize again to cover this higher EMI.</p>}
            <div className="flex flex-wrap items-center gap-4">
                <button type="button" className={primary} onClick={() => run('reserve')}
                    disabled={busy || !emi?.due || !!emi.reservation || emi.amount_paise > mandate.limit_paise}>Reserve due EMI</button>
                <button type="button" disabled={busy} className="text-red-700" onClick={() => run('cancel')}>Cancel AutoPay</button>
            </div>
        </> : emi && <form key={emi.id + ':' + emi.amount_paise} className="space-y-3" onSubmit={event => {
            event.preventDefault();
            void run('enable', String(new FormData(event.currentTarget).get('method')));
        }}>
            <label>Method <select name="method" disabled={busy} className="rounded border p-2">
                <option value="UPI">UPI AutoPay</option><option value="BANK">Bank mandate</option>
            </select></label>
            <label className="block"><input type="checkbox" required disabled={busy} /> I authorize simulated recurring payments up to {cash(emi.amount_paise)} per EMI until cancellation or loan closure.</label>
            <button className={primary} disabled={busy}>Enable sandbox AutoPay</button>
        </form>}
    </section>;
}
