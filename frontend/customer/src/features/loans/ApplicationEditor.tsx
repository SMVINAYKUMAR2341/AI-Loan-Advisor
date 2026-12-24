import { useEffect, useRef, useState } from "react";

const fields = [
  ["loan_amount", "Loan amount (₹)", 1, 1e12],
  ["loan_duration", "Tenure (months)", 6, 360],
  ["monthly_income", "Monthly income (₹)", 0.01, 1e12],
  ["monthly_debt_payments", "Monthly debt payments (₹)", 0, 1e12],
] as const;
type Values = Record<typeof fields[number][0], number> & { employment_status: string };
type Workflow = {
  revision: number;
  editable: boolean;
  review_paused: boolean;
  submitted: boolean;
  values: Values;
  draft: Values | null;
  history: { revision: number; at: string; changed: string[]; checks: string[] }[];
};
const button = "rounded-lg border border-slate-600 px-3 py-2 font-medium text-teal-200 hover:bg-slate-800 disabled:opacity-50";
const input = "block w-full rounded-lg bg-slate-950 p-2 border border-slate-600 mt-1 text-white";
const labels = (items: string[]) => items.join(", ").replace(/_/g, " ");

export function ApplicationEditor({ id, request, refresh }: {
  id: string;
  request: (path: string, init?: RequestInit) => Promise<Response>;
  refresh: () => Promise<void>;
}) {
  const path = "/api/v1/applications/" + encodeURIComponent(id);
  const [state, setState] = useState<Workflow>();
  const [editing, edit] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState("");
  const [message, inform] = useState("");
  const [attempt, retry] = useState(0);
  const pending = useRef(false);

  useEffect(() => {
    fail("");
    const controller = new AbortController();
    async function read() {
      try {
        const response = await request(path + "/workflow", { cache: "no-store", signal: controller.signal });
        if (!response.ok) throw Error();
        const data: Workflow = await response.json();
        if (controller.signal.aborted) return;
        setState(data);
        if (data.editable && data.review_paused && data.draft) {
          edit(true);
          inform("Saved changes restored. Review them before continuing.");
        }
      } catch {
        if (!controller.signal.aborted) fail("Unable to load application editing.");
      }
    }
    void read();
    return () => controller.abort();
  }, [path, attempt]);

  function reload() {
    if (editing && !window.confirm("Reload the saved application? Unsaved changes will be lost.")) return;
    edit(false);
    inform("");
    setState(undefined);
    retry(n => n + 1);
    void refresh();
  }

  async function change(method: "PUT" | "DELETE" | "POST", form?: HTMLFormElement) {
    if (!state || pending.current) return;
    if (method === "DELETE" && !window.confirm("Discard your draft and keep the submitted application?")) return;
    pending.current = true;
    setBusy(true);
    fail("");
    inform("");
    try {
      let body: string | undefined;
      if (form) {
        const data = new FormData(form);
        const values = Object.fromEntries(fields.map(([key]) => [key, Number(data.get(key))]));
        body = JSON.stringify({ revision: state.revision, values: { ...values, employment_status: data.get("employment_status") } });
      }
      const endpoint = method === "POST" ? "/submit-changes" : method === "DELETE" ? "/draft?revision=" + state.revision : "/draft";
      const response = await request(path + endpoint, {
        method, body, headers: { "Content-Type": "application/json" },
      });
      const result = await response.json().catch(() => null);
      if (!response.ok || !result) throw Error(typeof result?.detail === "string" ? result.detail : "Unable to update. Check your values and try again.");
      setState(result);
      edit(false);
      inform(method === "PUT" ? "Draft saved." : method === "DELETE" ? "Draft discarded." : result.submitted ? "Changes submitted for review." : "Changes saved. Submit for review separately when ready.");
      await refresh();
    } catch (e) {
      fail((e as Error).message);
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  const recovery = error && <div role="alert" className="space-y-2">
    <p className="text-rose-300">{error}</p>
    <button type="button" disabled={busy} className={button} onClick={reload}>Reload saved application</button>
  </div>;
  if (!state) return recovery || null;
  if (!state.editable && !state.history.length) return null;
  const values = state.draft ?? state.values;
  return <section aria-label="Application changes" className="space-y-3 rounded-xl border border-slate-700 bg-slate-950/30 p-4">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <div aria-live="polite">
        {message && <p className="text-teal-200">{message}</p>}
        {state.editable && (state.review_paused
          ? <p className="text-amber-200">Review paused until you submit or discard your saved draft.</p>
          : <p>{state.submitted ? "Submitted for officer review" : "Complete the remaining submission steps for officer review"}</p>)}
      </div>
      {state.editable && !editing && <button type="button" className={button} disabled={busy} onClick={() => edit(true)}>
        {state.draft ? "Resume draft" : "Edit application"}
      </button>}
    </div>
    {editing && state.editable && <form className="space-y-3" onSubmit={e => {
      e.preventDefault();
      const submitter = (e.nativeEvent as SubmitEvent).submitter;
      void change(submitter?.getAttribute("value") === "submit" ? "POST" : "PUT", e.currentTarget);
    }}>
      <p className="text-slate-300">Saving pauses review and keeps the submitted details below unchanged. Submitting replaces them and restarts affected checks.{!state.submitted && " You will still need to submit for officer review separately."}</p>
      <fieldset disabled={busy} className="grid gap-3 sm:grid-cols-2">
        {fields.map(([key, label, min, max]) => <label key={key}>{label}
          <input className={input} required name={key} type="number" min={min} max={max}
            step={key === "loan_duration" ? 1 : 0.01} defaultValue={values[key]}/>
        </label>)}
        <label>Employment
          <select name="employment_status" required className={input} defaultValue={values.employment_status}>
            {["Employed", "Self-Employed", "Unemployed"].map(v => <option key={v}>{v}</option>)}
          </select>
        </label>
      </fieldset>
      <div className="flex flex-wrap gap-2">
        <button className={button} type="submit" value="save" disabled={busy}>Save Draft</button>
        <button className="rounded-lg bg-teal-300 px-3 py-2 font-semibold text-slate-950 disabled:opacity-50" type="submit" value="submit" disabled={busy}>{state.submitted ? "Submit Changes" : "Apply Changes"}</button>
        <button className={button} type="button" disabled={busy} onClick={() => { edit(false); fail(""); inform(""); }}>Cancel</button>
      </div>
    </form>}
    {state.editable && state.draft && <button type="button" disabled={busy} className={button} onClick={() => change("DELETE")}>Discard Draft</button>}
    {busy && <p role="status">Updating application…</p>}
    {recovery}
    {state.history.length > 0 && <details>
      <summary className="cursor-pointer font-medium text-teal-200">Revision history</summary>
      {state.history.map(item => <div key={item.revision} className="mt-3 border-t border-slate-700 pt-2">
        <strong>Revision {item.revision} · {new Date(item.at).toLocaleString()}</strong>
        <p>{item.changed.length ? "Changed " + labels(item.changed) : "Original submission"}</p>
        {!!item.checks.length && <p className="text-slate-400">Checks restarted · {labels(item.checks)}</p>}
      </div>)}
    </details>}
  </section>;
}
