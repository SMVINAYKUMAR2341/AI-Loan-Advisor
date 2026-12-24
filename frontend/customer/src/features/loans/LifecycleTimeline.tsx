import { useEffect, useState } from "react";
import { AlertCircle, History, Loader2, RefreshCw } from "lucide-react";

/** One event of GET /loan-applications/{id}/timeline, oldest first. Customers get no actor ids. */
export interface LifecycleEvent {
    event_type: string;
    from_status: string | null;
    to_status: string;
    actor_type: string;
    reason: string | null;
    occurred_at: string | null;
}

/** Body of GET /loan-applications/{id}/timeline. */
export interface LifecycleTimelineData {
    application_id: string;
    tracking_id: string;
    lifecycle_status: string | null;
    decision: string | null;
    lifecycle_updated_at: string | null;
    events: LifecycleEvent[];
}

// Labels and badge colours of the lifecycle states (bugfix 2.1). The admin portal uses the same labels.
const STATUS_LABELS: Record<string, string> = {
    SUBMITTED: "Application submitted",
    PENDING_REVIEW: "Under officer review",
    DOCUMENTS_REQUIRED: "More documents requested",
    APPROVED: "Approved",
    REJECTED: "Rejected",
    KYC_PENDING: "KYC in progress",
    KYC_SUBMITTED: "KYC documents submitted",
    KYC_VERIFIED: "KYC verified",
    AGREEMENT_ISSUED: "Agreement issued",
    AGREEMENT_SIGNED: "Agreement signed",
    DISBURSED: "Loan disbursed",
    REPAYING: "Repaying",
    CLOSED: "Loan closed",
};

const STATUS_BADGES: Record<string, string> = {
    SUBMITTED: "bg-gray-500/20 text-gray-300 border-gray-500/30",
    PENDING_REVIEW: "bg-orange-500/20 text-orange-400 border-orange-500/30",
    DOCUMENTS_REQUIRED: "bg-yellow-500/20 text-yellow-400 border-yellow-500/30",
    APPROVED: "bg-green-500/20 text-green-400 border-green-500/30",
    REJECTED: "bg-red-500/20 text-red-400 border-red-500/30",
    KYC_PENDING: "bg-blue-500/20 text-blue-400 border-blue-500/30",
    KYC_SUBMITTED: "bg-blue-500/20 text-blue-400 border-blue-500/30",
    KYC_VERIFIED: "bg-teal-500/20 text-teal-400 border-teal-500/30",
    AGREEMENT_ISSUED: "bg-purple-500/20 text-purple-400 border-purple-500/30",
    AGREEMENT_SIGNED: "bg-purple-500/20 text-purple-400 border-purple-500/30",
    DISBURSED: "bg-emerald-500/20 text-emerald-400 border-emerald-500/30",
    REPAYING: "bg-cyan-500/20 text-cyan-400 border-cyan-500/30",
    CLOSED: "bg-gray-500/20 text-gray-400 border-gray-500/30",
};
const UNKNOWN_BADGE = "bg-gray-500/20 text-gray-400 border-gray-500/30";

const ACTOR_LABELS: Record<string, string> = {
    customer: "By you",
    admin: "By the bank",
    system: "Automatic update",
};

export const statusLabel = (status?: string | null) =>
    !status ? "Status unknown" : STATUS_LABELS[status] ?? status.replace(/_/g, " ");

const formatTime = (value: string | null) => {
    const date = value ? new Date(value) : null;
    return date && !Number.isNaN(date.getTime())
        ? date.toLocaleString(undefined, { year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })
        : "Time not recorded";
};

const errorMessage = (httpStatus: number) => {
    if (httpStatus === 401) return "Your session has expired. Please log in again to see the timeline.";
    if (httpStatus === 404) return "This application could not be found.";
    return "The timeline could not be loaded right now. Please try again.";
};

type LoadState =
    | { kind: "loading" }
    | { kind: "error"; message: string }
    | { kind: "ready"; data: LifecycleTimelineData };

/** Badge with the readable label of a lifecycle status. */
function LifecycleStatusBadge({ status }: { status?: string | null }) {
    return (
        <span className={`px-3 py-1 rounded-full text-xs font-medium border ${STATUS_BADGES[status ?? ""] ?? UNKNOWN_BADGE}`}>
            {statusLabel(status)}
        </span>
    );
}

export interface LifecycleTimelineProps {
    reviewSubmitted?: boolean;
    applicationId: string;
    /** Status from the loan list, shown until the timeline has loaded. */
    currentStatus?: string | null;
    revision?: number;
    /** Sends GET /loan-applications/{id}/timeline with the customer's token. Must keep its identity across renders. */
    request: (applicationId: string) => Promise<Response>;
}

/** Lifecycle history of one application, oldest first, with the current status as a badge. */
export function LifecycleTimeline({ applicationId, currentStatus, request, revision, reviewSubmitted = true }: LifecycleTimelineProps) {
    const [state, setState] = useState<LoadState>({ kind: "loading" });
    const [attempt, setAttempt] = useState(0);

    useEffect(() => {
        let active = true;
        setState(prev => prev.kind === "ready" && prev.data.application_id === applicationId ? prev : { kind: "loading" });
        const load = async (): Promise<LoadState> => {
            try {
                const res = await request(applicationId);
                if (!res.ok) return { kind: "error", message: errorMessage(res.status) };
                const body = (await res.json()) as LifecycleTimelineData;
                return { kind: "ready", data: { ...body, events: Array.isArray(body?.events) ? body.events : [] } };
            } catch {
                return { kind: "error", message: "The timeline could not be loaded. Check your connection and try again." };
            }
        };
        load().then((next) => {
            if (active) setState(next);
        });
        return () => {
            active = false;
        };
    }, [applicationId, request, attempt, revision, currentStatus]);

    const status = (state.kind === "ready" && state.data.lifecycle_status) || currentStatus;
    const collecting = !reviewSubmitted && (!status || ["SUBMITTED", "PENDING_REVIEW", "DOCUMENTS_REQUIRED"].includes(status));
    const events = state.kind === "ready" ? state.data.events : [];
    // Initial review placeholders can precede the customer's actual submission.
    const history = events.filter((event, index) => {
        if (collecting && event.to_status === "PENDING_REVIEW") return false;
        const prior = events[index - 1];
        return !prior || prior.to_status !== event.to_status || prior.reason !== event.reason ||
            prior.occurred_at !== event.occurred_at || prior.actor_type !== event.actor_type ||
            prior.event_type !== event.event_type || prior.from_status !== event.from_status;
    });

    return (
        <div className="min-w-0 rounded-2xl border border-slate-700 bg-slate-900 p-4 sm:p-5 [overflow-wrap:anywhere]">
            <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
                <div className="flex items-center gap-2 text-lg font-semibold text-white">
                    <History className="w-5 h-5 text-teal-300" />
                    Application timeline
                </div>
                {collecting && status !== "DOCUMENTS_REQUIRED" ? (
                    <span className="rounded-full bg-amber-400/10 px-3 py-1 text-xs font-medium text-amber-200">Awaiting your submission</span>
                ) : status && <LifecycleStatusBadge status={status} />}
            </div>

            {state.kind === "loading" && (
                <div className="flex items-center gap-2 text-sm text-gray-400" role="status">
                    <Loader2 className="w-4 h-4 animate-spin" />
                    Loading the timeline...
                </div>
            )}

            {state.kind === "error" && (
                <div className="flex flex-wrap items-center justify-between gap-3 p-3 bg-red-500/10 border border-red-500/30 rounded-lg" role="alert">
                    <div className="flex items-start gap-2 text-sm text-red-300">
                        <AlertCircle className="w-4 h-4 mt-0.5 shrink-0" />
                        <span>{state.message}</span>
                    </div>
                    <button
                        type="button"
                        onClick={() => setAttempt((n) => n + 1)}
                        className="px-3 py-1.5 bg-gray-700 hover:bg-gray-600 text-white rounded-lg text-sm font-medium transition flex items-center gap-2"
                    >
                        <RefreshCw className="w-3.5 h-3.5" />
                        Try again
                    </button>
                </div>
            )}

            {state.kind === "ready" && history.length === 0 && (
                <p className="text-sm text-gray-400">No status changes have been recorded for this application yet.</p>
            )}

            {state.kind === "ready" && history.length > 0 && (
                <ol>
                    {history.map((event, index) => {
                        const last = index === history.length - 1;
                        return (
                            <li key={`${index}-${event.occurred_at}-${event.to_status}`} className="flex gap-3">
                                <div className="flex flex-col items-center" aria-hidden="true">
                                    <span className={`mt-2 w-2.5 h-2.5 rounded-full shrink-0 ${last ? "bg-teal-400" : "bg-gray-500"}`} />
                                    {!last && <span className="w-px flex-1 bg-white/10" />}
                                </div>
                                <div className={`flex-1 min-w-0 ${last ? "" : "pb-4"}`}>
                                    <div className="flex flex-wrap items-center gap-2">
                                        {collecting && event.to_status === "SUBMITTED"
                                            ? <span className="font-medium text-slate-200">Application saved</span>
                                            : <LifecycleStatusBadge status={event.to_status} />}
                                        <span className="text-xs text-slate-400">{ACTOR_LABELS[event.actor_type] ?? event.actor_type}</span>
                                    </div>
                                    <time dateTime={event.occurred_at ?? undefined} className="block text-xs text-gray-400 mt-1">
                                        {formatTime(event.occurred_at)}
                                    </time>
                                    {event.reason && <p className="text-sm text-gray-300 mt-1 break-words">{event.reason}</p>}
                                </div>
                            </li>
                        );
                    })}
                </ol>
            )}
        </div>
    );
}
