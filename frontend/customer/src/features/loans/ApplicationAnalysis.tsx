import { ReportActions } from "../../../../shared/ReportActions";
import { lazy, Suspense, useEffect, useRef, useState } from "react";
import type { ResultData } from "./PredictionCharts";
const PredictionCharts = lazy(() => import("./PredictionCharts"));


interface Analysis extends ResultData {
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
  approval_probability?: number | null;
  decision?: string;
  decision_reason?: string;
  credit_score?: { score: number | null; rating: string | null };
  risk?: Record<string, number | null>;
  explanations?: Array<{ factor?: string; impact?: string; description?: string }>;
}

export function ApplicationAnalysis({ id, request, decision, submitted, onApply, onNext, nextLabel }: {
  onApply?: () => void; onNext?: () => void; nextLabel?: string;
  decision?: string; submitted?: boolean;
  id: string;
  request: (path: string, init?: RequestInit) => Promise<Response>;
}) {
  const [data, setData] = useState<Analysis | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<AbortController>();
  useEffect(() => {
    void load();
    return () => pending.current?.abort();
  }, [id]);
  async function load() {
    const controller = new AbortController();
    pending.current = controller;
    setLoading(true);
    setError("");
    try {
      const res = await request("/loan-application/" + encodeURIComponent(id) + "/analysis?explain=true",
        { signal: controller.signal, cache: "no-store" });
      if (!res.ok) throw new Error(res.status === 401 ? "Please sign in again." :
        res.status === 404 ? "No estimate is available for this application." : "Unable to load your report. Try again.");
      const snapshot = await res.json();
      if (!controller.signal.aborted) setData(snapshot);
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error ? e.message : "Unable to load estimate.");
    } finally {
      if (!controller.signal.aborted) setLoading(false);
    }
  }

  return <div className="space-y-5 text-gray-200">
    {loading && <p role="status">Loading assessment…</p>}
    {error && <p className="text-red-300" role="alert">{error} <button onClick={()=>load()}>Retry</button></p>}
    {data && <>
      {data.analysis?.approval_probability != null && data.budget ?
        <Suspense fallback={<p>Loading charts…</p>}><PredictionCharts data={data} decision={decision} submitted={submitted}/></Suspense> :
        <p>ML score unavailable for this application.</p>}
      {onNext && <section className="next-loan">
        <h3>Next Steps</h3>
        <ul>
          {!submitted && <li>Upload supporting documents and complete any participant or collateral requirements.</li>}
          <li>Complete KYC verification with identity and address proof.</li>
          <li>Confirm your bank account details.</li>
          <li>Review and sign the loan agreement once available.</li>
        </ul>
        <button type="button" onClick={onNext}>{nextLabel}</button>
      </section>}
      <section aria-label="Loan assessment report">
        <ReportActions onApply={onApply} key={"ReportActions:" + id} reference={id}

        load={signal => request("/loan-application/" + encodeURIComponent(id) + "/report", { signal, cache: "no-store" })}

        qrLoad={() => request("/loan-application/" + encodeURIComponent(id) + "/report-qr", { cache: "no-store" })} />

      </section>
      {data.rules_only && <p>Model unavailable at submission. Figures use calculation rules only.</p>}
    </>}
  </div>;
}
