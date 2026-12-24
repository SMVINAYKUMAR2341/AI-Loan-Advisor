import { useEffect, useRef, useState } from 'react';
import { API_BASE_URL, getToken } from '../../services/api';

type Option = {
    mode: 'lower_emi' | 'shorter_term';
    version: string;
    emi: number;
    months: number;
    savings: number;
    schedule: { number: number; due_date: string; emi: number; outstanding: number }[];
};
type Quote = {
    closed?: boolean; quote_id: string; prepayment: number;
    principal: number; accrued_interest: number; foreclosure: number; as_of: string;
    schedule_version: string; current_emi: number; remaining_months: number;
    payable_now: number; options: Option[];
};
const format = new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' });
const cash = (value: number) => format.format(value);

type Props = { applicationId: string; onChanged?: () => void };

export default function Prepayment({ applicationId, onChanged }: Props) {
    return <Estimator key={applicationId} onChanged={onChanged} applicationId={applicationId} />;
}

function Estimator({ applicationId, onChanged }: Props) {
    const url = API_BASE_URL + '/servicing/' + encodeURIComponent(applicationId);
    const pending = useRef(false);
    const [busy, setBusy] = useState(false);
    const [notice, setNotice] = useState('');
    async function act(mode: Option['mode'] | 'foreclosure' | 'download') {
        if (pending.current || !quote) return;
        const download = mode === 'download';
        const close = mode === 'foreclosure';
        if (!download && !window.confirm(
            'Simulate ' + cash(close ? quote.foreclosure : quote.payable_now) +
            (close ? ' and close this sandbox loan?' : ' and replace future instalments?') +
            ' Any active AutoPay will be cancelled.')) return;
        pending.current = true;
        setBusy(true);
        setError('');
        setNotice('');
        try {
            const token = getToken();
            if (!token) throw new Error('Please sign in again.');
            const res = await fetch(url + (download ? '/closure-certificate' : '/prepayment'), {
                method: download ? 'GET' : 'POST', cache: 'no-store',
                headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
                body: download ? undefined : JSON.stringify({ quote_id: quote.quote_id, mode,
                    amount: close ? null : request.amount, simulate: true }),
            });
            if (!res.ok) {
                const data = await res.json();
                throw new Error(typeof data.detail === 'string' ? data.detail : 'Refresh and try again.');
            }
            if (download) {
                const link = document.createElement('a');
                link.href = URL.createObjectURL(await res.blob());
                link.download = 'closure-' + applicationId + '.txt';
                link.click();
                setTimeout(() => URL.revokeObjectURL(link.href), 1000);
            } else {
                const receipt = await res.json();
                setNotice('Sandbox payment recorded. ' + (receipt.autopay_revoked ? 'AutoPay cancelled.' : ''));
                setQuote(undefined);
                setAmount('');
                submit({ amount: '' });
                onChanged?.();
            }
        } catch (reason) {
            setError(reason instanceof Error ? reason.message : 'Please refresh and check the loan.');
        } finally {
            pending.current = false;
            setBusy(false);
        }
    }
    const [amount, setAmount] = useState('');
    const [request, submit] = useState({ amount: '' });
    const [quote, setQuote] = useState<Quote>();
    const [error, setError] = useState('');
    useEffect(() => {
        const controller = new AbortController();
        setQuote(undefined);
        setError('');
        async function load() {
            const query = request.amount ? '?' + new URLSearchParams({ amount: request.amount }) : '';
            const token = getToken();
            if (!token) throw new Error('Please sign in again.');
            const res = await fetch(url + '/prepayment' + query,
                { headers: { Authorization: 'Bearer ' + token }, signal: controller.signal, cache: 'no-store' });
            const data = await res.json();
            if (!res.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'Check the prepayment amount.');
            if (!controller.signal.aborted) setQuote(data);
        }
        load().catch(reason => {
            if (!controller.signal.aborted) setError(reason.message || 'Estimate unavailable');
        });
        return () => controller.abort();
    }, [url, request]);

    return <section className="space-y-4 rounded-xl border border-slate-200 bg-white p-5 text-slate-900">
        <h2 className="text-lg font-semibold">Prepayment and foreclosure · {applicationId.slice(0, 8).toUpperCase()}</h2>
        <p className="text-sm text-slate-600">Sandbox only. No real money moves. Simulations include accrued interest through today and assume zero fees and taxes. Confirming cancels active AutoPay.</p>
        {notice && <p role="status" className="text-green-800">{notice}</p>}
        {error && <p role="alert" className="text-red-700">{error}</p>}
        {!quote && !error && <p role="status">Calculatingâ€¦</p>}
        {quote?.closed ? <div>
            <p>Loan closed · {cash(0)} outstanding</p>
            <button disabled={busy} type="button" className="text-blue-700 underline" onClick={() => act('download')}>
                Download sandbox certificate and final statement
            </button>
        </div> : <>
        {quote && <div className="rounded-lg bg-slate-50 p-4">
            <p>Estimated foreclosure on {quote.as_of}</p>
            <strong className="text-2xl">{cash(quote.foreclosure)}</strong>
            <p>Principal {cash(quote.principal)} + accrued interest {cash(quote.accrued_interest)}</p>
            <p>Current EMI {cash(quote.current_emi)} Â· {quote.remaining_months} instalments left</p>
            <small>Schedule {quote.schedule_version.slice(0, 10)}</small>
            {!amount && !request.amount && <button type="button" disabled={busy}
                className="mt-3 block rounded border border-blue-700 px-3 py-2 text-blue-700"
                onClick={() => act('foreclosure')}>Simulate foreclosure</button>}
        </div>}
        <form className="flex flex-wrap items-end gap-3" onSubmit={event => { event.preventDefault(); event.stopPropagation(); setNotice(''); setQuote(undefined); submit({ amount }); }}>
            <label>Principal to prepay (â‚¹)
                <input className="mt-1 block rounded border p-2" disabled={busy} type="number" min="0.01" step="0.01"
                    placeholder="Optional" value={amount} onChange={event => setAmount(event.target.value)} />
            </label>
            <button disabled={busy} className="rounded bg-blue-700 px-4 py-2 text-white">{amount ? 'Compare options' : 'Refresh foreclosure'}</button>
        </form>
        {quote && amount === request.amount && quote.options.length > 0 && <>
            <p>Remaining principal {cash(quote.principal - quote.prepayment)}</p>
            <p>Estimated payment today including interest <strong>{cash(quote.payable_now)}</strong></p>
            <div className="grid gap-3 md:grid-cols-2">{quote.options.map(o =>
                <article key={o.version} className="min-w-0 rounded-lg border p-3">
                    <h3 className="font-semibold">{o.mode === 'lower_emi' ? 'Reduce EMI' : 'Keep EMI where possible'}</h3>
                    <p>{cash(o.emi)} first EMI Â· {o.months} instalments</p>
                    <p>Interest saved {cash(o.savings)}</p>
                    <details><summary className="cursor-pointer text-blue-700">Projected schedule</summary>
                        <div className="max-h-60 overflow-auto"><table className="w-full text-left text-sm">
                            <thead><tr><th>Due</th><th>EMI</th><th>Balance</th></tr></thead>
                            <tbody>{o.schedule.map(row => <tr key={row.number}><td>{row.due_date}</td>
                                <td>{cash(row.emi)}</td><td>{cash(row.outstanding)}</td></tr>)}</tbody>
                        </table></div>
                    </details>
                    <button type="button" disabled={busy} className="mt-3 rounded bg-blue-700 px-3 py-2 text-white"
                        onClick={() => act(o.mode)}>Simulate this option</button>
                </article>)}</div>
        </>}
        </>}
    </section>;
}
