import { useEffect, useRef, useState } from "react";
import { money } from "./planning";

interface Analysis {
  created_at: string;
  reference: string;
  amount: number;
  months: number;
  rate: number;
  emi: number;
  total_interest: number;
  total_repayment: number;
  joint: boolean;
  rules_only: boolean;
  budget: { emi_to_income_ratio: number; foir: number; remaining: number } | null;
}

export function ApplicationAnalysis({ id, request, download }: {
  id: string;
  request: (path: string, init?: RequestInit) => Promise<Response>;
  download: (file: Blob, name: string) => void;
}) {
  const [data, setData] = useState<Analysis | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<AbortController>();
  useEffect(()=>()=>pending.current?.abort(), []);
  async function load(pdf = false) {
    const controller = new AbortController();
    pending.current = controller;
    setLoading(true);
    setError("");
    try {
      const res = await request("/loan-application/" + encodeURIComponent(id) + "/analysis" + (pdf ? "?pdf=true" : ""),
        { signal: controller.signal, cache: "no-store" });
      if (!res.ok) throw new Error(res.status === 401 ? "Please sign in again." :
        res.status === 404 ? "No estimate is available for this application." : "Unable to load your report. Try again.");
      if (pdf) {
        const file = await res.blob();
        if (!controller.signal.aborted) download(file, "Estimate-" + id.slice(0,8) + ".pdf");
      } else {
        const snapshot = await res.json();
        if (!controller.signal.aborted) setData(snapshot);
      }
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Unable to load estimate.");
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  const rows: [string, string][] = data ? [
    ["Requested amount", money(data.amount)],["Term", data.months + " months"],
    ["Estimated annual rate", data.rate + "%"],["Estimated monthly EMI",money(data.emi)],
    ["Total interest",money(data.total_interest)],["Total repayment",money(data.total_repayment)],
  ] : [];
  if (data?.budget) rows.push(["New EMI / income",data.budget.emi_to_income_ratio + "%"],
    ["All debt payments / income", data.budget.foir + "%"],["Before living costs",money(data.budget.remaining)]);

  return <div className="space-y-3 rounded-xl border border-teal-600/40 bg-teal-950/20 p-4 text-gray-200">
    <button type="button" aria-expanded={!!data} disabled={loading} className="text-teal-300 font-semibold hover:underline"
      onClick={()=>{ if (data) { setData(null); setError(""); } else load(); }}>
      {loading ? "Loading…" : data ? "Hide estimate & report" : "View estimate & report"}
    </button>
    {error && <p className="text-red-300" role="alert">{error}</p>}
    {data && <>
      <p className="text-sm">Estimate at submission · {new Date(data.created_at).toLocaleDateString("en-IN")}</p>
      <dl>{rows.map(([label,value])=><div className="flex justify-between gap-3 border-t border-white/10 py-2" key={label}>
        <dt>{label}</dt><dd className="font-medium text-white">{value}</dd>
      </div>)}</dl>
      {data.joint && <p>Uses the primary applicant’s figures only. A joint request needs separate verification.</p>}
      {data.rules_only && <p>Model unavailable at submission. Figures use calculation rules only.</p>}
      <p className="text-sm text-gray-300">Illustration only. Fees and taxes excluded. See your lender documents for any final offer.</p>
      <button type="button" disabled={loading} onClick={()=>load(true)} className="rounded-lg bg-teal-300 px-4 py-2 font-semibold text-slate-950">Download private PDF</button>
    </>}
  </div>;
}
