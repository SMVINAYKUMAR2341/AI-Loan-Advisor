import { useEffect, useState } from 'react';
import { AlertTriangle, History, Loader2, RefreshCw } from 'lucide-react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { adminApi, type AdminLifecycleTimeline } from '@/services/api';
import { cn } from '@/lib/utils';

// Labels and badge colours of the lifecycle states (bugfix 2.1). The customer portal uses the same labels.
export const STATUS_LABELS: Record<string, string> = {
    SUBMITTED: 'Application submitted',
    PENDING_REVIEW: 'Under officer review',
    DOCUMENTS_REQUIRED: 'More documents requested',
    APPROVED: 'Approved',
    REJECTED: 'Rejected',
    KYC_PENDING: 'KYC in progress',
    KYC_SUBMITTED: 'KYC documents submitted',
    KYC_VERIFIED: 'KYC verified',
    AGREEMENT_ISSUED: 'Agreement issued',
    AGREEMENT_SIGNED: 'Agreement signed',
    DISBURSED: 'Loan disbursed',
    REPAYING: 'Repaying',
    CLOSED: 'Loan closed',
};

const STATUS_BADGES: Record<string, string> = {
    SUBMITTED: 'bg-gray-500/20 text-gray-300 border-gray-500/30',
    PENDING_REVIEW: 'bg-orange-500/20 text-orange-400 border-orange-500/30',
    DOCUMENTS_REQUIRED: 'bg-yellow-500/20 text-yellow-400 border-yellow-500/30',
    APPROVED: 'bg-green-500/20 text-green-400 border-green-500/30',
    REJECTED: 'bg-red-500/20 text-red-400 border-red-500/30',
    KYC_PENDING: 'bg-blue-500/20 text-blue-400 border-blue-500/30',
    KYC_SUBMITTED: 'bg-blue-500/20 text-blue-400 border-blue-500/30',
    KYC_VERIFIED: 'bg-teal-500/20 text-teal-400 border-teal-500/30',
    AGREEMENT_ISSUED: 'bg-purple-500/20 text-purple-400 border-purple-500/30',
    AGREEMENT_SIGNED: 'bg-purple-500/20 text-purple-400 border-purple-500/30',
    DISBURSED: 'bg-emerald-500/20 text-emerald-400 border-emerald-500/30',
    REPAYING: 'bg-cyan-500/20 text-cyan-400 border-cyan-500/30',
    CLOSED: 'bg-gray-500/20 text-gray-400 border-gray-500/30',
};
const UNKNOWN_BADGE = 'bg-gray-500/20 text-gray-400 border-gray-500/30';

const ACTOR_LABELS: Record<string, string> = {
    customer: 'Customer',
    admin: 'Admin',
    system: 'System',
};

const statusLabel = (status?: string | null) =>
    !status ? 'Status unknown' : STATUS_LABELS[status] ?? status.replace(/_/g, ' ');

const formatTime = (value: string | null) => {
    const date = value ? new Date(value) : null;
    return date && !Number.isNaN(date.getTime()) ? date.toLocaleString() : 'Time not recorded';
};

type LoadState =
    | { kind: 'loading' }
    | { kind: 'error'; message: string }
    | { kind: 'ready'; data: AdminLifecycleTimeline };

/** Badge with the readable label of a lifecycle status; the status code shows on hover. */
export function LifecycleStatusBadge({ status, className }: { status?: string | null; className?: string }) {
    return (
        <Badge
            variant="outline"
            title={status ?? undefined}
            className={cn(STATUS_BADGES[status ?? ''] ?? UNKNOWN_BADGE, className)}
        >
            {statusLabel(status)}
        </Badge>
    );
}

interface LifecycleTimelineCardProps {
    applicationId: string;
    /** The timeline reloads when this changes, for example the application's lifecycle_updated_at. */
    refreshKey?: string | null;
}

/** Lifecycle history of one application from GET /admin/applications/{id}/timeline, oldest first. */
export function LifecycleTimelineCard({ applicationId, refreshKey }: LifecycleTimelineCardProps) {
    const [state, setState] = useState<LoadState>({ kind: 'loading' });
    const [attempt, setAttempt] = useState(0);

    useEffect(() => {
        let active = true;
        setState({ kind: 'loading' });
        adminApi
            .getTimeline(applicationId)
            .then((data) => {
                if (active) setState({ kind: 'ready', data: { ...data, events: Array.isArray(data?.events) ? data.events : [] } });
            })
            .catch((error: unknown) => {
                if (active) {
                    setState({
                        kind: 'error',
                        message: error instanceof Error && error.message ? error.message : 'Please try again.',
                    });
                }
            });
        return () => {
            active = false;
        };
    }, [applicationId, refreshKey, attempt]);

    return (
        <Card className="bg-gray-900/95 border-gray-700/50 rounded-2xl">
            <CardHeader>
                <CardTitle className="text-white flex items-center gap-2">
                    <History className="h-5 w-5 text-teal-400" />
                    Lifecycle Timeline
                </CardTitle>
            </CardHeader>
            <CardContent>
                {state.kind === 'loading' && (
                    <div className="flex items-center gap-2 text-sm text-gray-400" role="status">
                        <Loader2 className="h-4 w-4 animate-spin text-teal-400" />
                        Loading the timeline...
                    </div>
                )}

                {state.kind === 'error' && (
                    <div className="flex flex-wrap items-center justify-between gap-3 p-3 rounded-lg bg-red-500/10 border border-red-500/30" role="alert">
                        <div className="flex items-start gap-2">
                            <AlertTriangle className="h-4 w-4 mt-0.5 shrink-0 text-red-400" />
                            <div>
                                <p className="text-sm text-red-300 font-medium">The timeline could not be loaded.</p>
                                <p className="text-xs text-gray-400">{state.message}</p>
                            </div>
                        </div>
                        <Button
                            size="sm"
                            variant="outline"
                            onClick={() => setAttempt((n) => n + 1)}
                            className="border-gray-700 text-white hover:bg-gray-800"
                        >
                            <RefreshCw className="h-4 w-4 mr-2" />
                            Retry
                        </Button>
                    </div>
                )}

                {state.kind === 'ready' && state.data.events.length === 0 && (
                    <div className="text-center py-8 text-gray-500">
                        <History className="h-12 w-12 mx-auto mb-2 opacity-50" />
                        <p>No lifecycle events recorded yet</p>
                    </div>
                )}

                {state.kind === 'ready' && state.data.events.length > 0 && (
                    <ol>
                        {state.data.events.map((event, index) => {
                            const last = index === state.data.events.length - 1;
                            return (
                                <li key={event.id ?? index} className="flex gap-3">
                                    <div className="flex flex-col items-center" aria-hidden="true">
                                        <span className={cn('mt-1.5 h-2.5 w-2.5 shrink-0 rounded-full', last ? 'bg-teal-400' : 'bg-gray-600')} />
                                        {!last && <span className="w-px flex-1 bg-gray-700" />}
                                    </div>
                                    <div className={cn('min-w-0 flex-1 space-y-1', !last && 'pb-5')}>
                                        <div className="flex flex-wrap items-center gap-2">
                                            <LifecycleStatusBadge status={event.to_status} />
                                            {event.from_status && (
                                                <span className="text-xs text-gray-500">from {statusLabel(event.from_status)}</span>
                                            )}
                                            <Badge variant="outline" className="border-gray-600 bg-gray-800/60 text-gray-300">
                                                {ACTOR_LABELS[event.actor_type] ?? event.actor_type}
                                            </Badge>
                                            {event.actor_id && (
                                                <span className="font-mono text-xs text-gray-500" title={event.actor_id}>
                                                    {event.actor_id.slice(0, 8)}
                                                </span>
                                            )}
                                        </div>
                                        <p className="text-xs text-gray-400">
                                            <time dateTime={event.occurred_at ?? undefined}>{formatTime(event.occurred_at)}</time>
                                        </p>
                                        {event.reason && <p className="text-sm text-gray-300 break-words">{event.reason}</p>}
                                    </div>
                                </li>
                            );
                        })}
                    </ol>
                )}
            </CardContent>
        </Card>
    );
}
