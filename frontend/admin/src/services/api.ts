// API Configuration for Bank Admin Hub
// Connects to the same backend as customer frontend

import { API_BASE_URL, readAuthResponse } from '../../../shared/api';
export { API_BASE_URL };

// Helper to get auth token (admin must be logged in)
export const getAuthHeaders = () => {
    const token = localStorage.getItem('admin_token');
    return {
        'Authorization': `Bearer ${token}`,
        'Content-Type': 'application/json'
    };
};

/**
 * A non-2xx answer from the backend. `message` is the readable `detail`, `body` is the whole
 * JSON body (for example `unmet_preconditions` on a 409). A request that got no answer
 * (network error) throws a plain Error instead.
 */
export class ApiError extends Error {
    readonly status: number;
    readonly code: string | null;
    readonly body: Record<string, unknown>;

    constructor(status: number, message: string, body: Record<string, unknown>) {
        super(message);
        this.name = 'ApiError';
        this.status = status;
        this.code = typeof body.error_code === 'string' ? body.error_code : null;
        this.body = body;
    }
}

/** A random UUID (v4) for the Idempotency-Key header. crypto.randomUUID exists only in secure contexts (HTTPS, localhost). */
export const newIdempotencyKey = (): string => {
    if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40; // version 4
    bytes[8] = (bytes[8] & 0x3f) | 0x80; // RFC 4122 variant
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
};

// Generic fetch wrapper with error handling
export async function apiFetch<T>(endpoint: string, options?: RequestInit): Promise<T> {
    try {
        const response = await fetch(`${API_BASE_URL}${endpoint}`, {
            ...options,
            headers: {
                ...getAuthHeaders(),
                ...(options?.headers || {})
            }
        });

        if (!response.ok) {
            const parsed: unknown = await response.json().catch(() => null);
            const body = parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : {};
            const detail = typeof body.detail === 'string' && body.detail ? body.detail : 'The server rejected the request.';
            throw new ApiError(response.status, detail, body);
        }

        return response.json();
    } catch (error) {
        if (error instanceof TypeError) {
            throw new Error('Unable to connect to the loan service. Check that the backend is running and try again.');
        }
        throw error;
    }
}

// Helper for file downloads
export async function downloadFile(endpoint: string, filename: string) {
    const response = await fetch(`${API_BASE_URL}${endpoint}`, {
        headers: getAuthHeaders() // This already includes Content-Type: application/json, might need to override
    });

    if (!response.ok) throw new Error('Download failed');

    const blob = await response.blob();
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    window.URL.revokeObjectURL(url);
    document.body.removeChild(a);
}

/** One event of GET /admin/applications/{id}/timeline, oldest first. */
export interface AdminLifecycleEvent {
    id: string;
    seq: number;
    event_type: string;
    from_status: string | null;
    to_status: string;
    /** "customer", "admin" or "system". */
    actor_type: string;
    actor_id: string | null;
    reason: string | null;
    occurred_at: string | null;
    details: Record<string, unknown>;
}

/** Body of GET /admin/applications/{id}/timeline. */
export interface AdminLifecycleTimeline {
    application_id: string;
    tracking_id: string;
    lifecycle_status: string | null;
    decision: string | null;
    lifecycle_updated_at: string | null;
    events: AdminLifecycleEvent[];
}

/** One disbursement precondition (backend app/disbursement.py), with a readable message. */
export interface DisbursementPrecondition {
    code: string;
    label: string;
    passed: boolean;
    message: string;
}

/** The application's bank account that the payout goes to; only the masked number is sent. */
export interface DisbursementPayoutAccount {
    bank_name: string | null;
    account_number_masked: string | null;
    ifsc_code: string | null;
    account_holder_name: string | null;
    is_verified: boolean;
}

/** The application's disbursement that is not FAILED. */
export interface DisbursementSummary {
    disbursement_id: string;
    utr: string | null;
    status: string;
    amount: number | null;
    processed_at: string | null;
}

/** Body of GET /admin/applications/{id}/disbursement-check: the checks the payout applies. */
export interface DisbursementCheck {
    application_id: string;
    tracking_id: string;
    lifecycle_status: string | null;
    can_disburse: boolean;
    preconditions: DisbursementPrecondition[];
    unmet_preconditions: DisbursementPrecondition[];
    payout_account: DisbursementPayoutAccount | null;
    principal: number | null;
    processing_fee: number | null;
    /** Principal minus processing fee: the amount paid out. Null without an agreement. */
    net_amount: number | null;
    interest_rate: number | null;
    tenure_months: number | null;
    monthly_emi: number | null;
    payout_mode: string | null;
    existing_disbursement: DisbursementSummary | null;
}

/** Body of POST /admin/disbursements/{id} with HTTP 200 (also for a repeated Idempotency-Key). */
export interface DisbursementResult {
    attempt_id?: string;
    amount_paise?: number;
    message: string;
    disbursement_id: string;
    application_id: string;
    status: string;
    /** Generated by the server. */
    utr: string | null;
    /** The admin's external reference, as entered. */
    transaction_ref: string | null;
    amount: number;
    principal_amount: number | null;
    processing_fee: number | null;
    net_amount: number;
    payout_mode: string | null;
    lifecycle_status: string | null;
    payout_account: {
        bank_name: string | null;
        account_number_masked: string | null;
        ifsc_code: string | null;
    } | null;
    processed_at: string | null;
    emi_schedule: {
        instalments: number;
        first_due_date: string | null;
        last_due_date: string | null;
        monthly_emi: number | null;
    } | null;
}

/** One month of the dashboard and report charts (backend app/aggregates.py). Amounts in rupees. */
export interface MonthlyTrend {
    month: string;
    applications: number;
    /** Amount paid out by the month's disbursements that are not FAILED. */
    disbursements: number;
    disbursementCount: number;
    emiCollected: number;
}

/** A pie chart slice: applications per decision derived from the lifecycle status. */
export interface StatusSlice {
    name: string;
    value: number;
    color: string;
}

export interface DashboardStats {
    total_loans: number;
    pending_review: number;
    approved: number;
    rejected: number;
    total_disbursed: number;
    approval_rate: number;
    total_collected: number;
    /** Empty when the months hold no data. */
    monthly_trends: MonthlyTrend[];
    status_distribution: StatusSlice[];
}

/** GET /admin/reports/stats */
export interface ReportsData {
    stats: {
        totalLoans: number;
        approvalRate: number;
        totalDisbursed: number;
        activeUsers: number;
        totalCollected: number;
    };
    monthlyTrends: MonthlyTrend[];
    statusDistribution: StatusSlice[];
    emiSummary: {
        paid: number;
        due: number;
        overdue: number;
        collected: number;
        outstanding: number;
    };
}

// Admin API endpoints
type ScheduleRow = {
        id: string;
        application_id: string;
        user_id: string;
        customer_name: string;
        mobile_number: string;
        emi_number: number;
        amount: number;
        payment_amount: number | null;
        payment_method: string | null;
        status: string;
        paid_at: string | null;
        due_date: string | null;
    };

async function readRepaymentSchedule(): Promise<ScheduleRow[]> {
    const rows: ScheduleRow[] = [];
    const size = 250;
    let cursor = "";
    while (true) {
        const query = new URLSearchParams({ page_size: String(size) });
        if (cursor) query.set("after_id", cursor);
        const page = await apiFetch<ScheduleRow[]>("/admin/repayments?" + query);
        rows.push(...page);
        if (page.length < size) break;
        const next = page[page.length - 1].id;
        if (!next || next <= cursor) throw new Error("Could not refresh the full repayment schedule.");
        cursor = next;
    }
    return rows.sort((a, b) =>
        (b.paid_at || "").localeCompare(a.paid_at || "") ||
        (a.due_date || "").localeCompare(b.due_date || "") ||
        a.emi_number - b.emi_number);
}

export const adminApi = {
    // Auth
    // Auth
    login: async (credentials: { email: string; password: string; pin: string; admin_id: string; otp?: string }) => {
        try {
            const submit = (otp?: string) => fetch(`${API_BASE_URL}/admin/login`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ ...credentials, otp })
            });
            let res = await submit(credentials.otp);
            if (res.status === 401 && !credentials.otp) {
                const error = await res.clone().json().catch(() => null);
                if ([error?.detail, error?.message, error?.error?.message].includes('Authenticator code required')) {
                    const otp = window.prompt('Enter the six-digit code from your authenticator app')?.trim();
                    if (otp) res = await submit(otp);
                }
            }
            return readAuthResponse(res, 'Login');
        } catch (error) {
            if (error instanceof TypeError) {
                throw new Error('Unable to connect to the loan service. Check that the backend is running and try again.');
            }
            throw error;
        }
    },

    // Dashboard
    getStats: () => apiFetch<DashboardStats>('/admin/dashboard/stats'),

    // Applications
    getPayoutCandidates: async () => {
        const rows: any[] = [];
        for (;;) {
            const page = await apiFetch<any[]>(`/admin/payout-candidates?offset=${rows.length}`);
            rows.push(...page);
            if (page.length < 100) return rows;
        }
    },
    getApplications: async (status?: string) => {
        const query = new URLSearchParams({ limit: '100' });
        if (status) query.set('status', status);
        const rows: any[] = [];
        for (;;) {
            const page = await apiFetch<any[]>(`/admin/applications?${query}`);
            rows.push(...page);
            if (page.length < 100) return rows;
            const next = page[page.length - 1].id;
            if (!next || next === query.get('cursor')) throw new Error('Invalid loan cursor');
            query.set('cursor', next);
        }
    },

    getApplicationDetails: (id: string) =>
        apiFetch<any>(`/admin/applications/${id}`),

    getApplicationFullDetails: (id: string) =>
        apiFetch<any>(`/admin/applications/${id}/details`),

    getTimeline: (id: string) =>
        apiFetch<AdminLifecycleTimeline>(`/admin/applications/${encodeURIComponent(id)}/timeline`),

    updateApplicationDecision: (id: string, decision: string, justification: string, revision: string) =>
        apiFetch<{ message: string; decision: string; application_id: string }>(
            `/admin/applications/${id}/decision?expected_revision=${encodeURIComponent(revision)}&decision=${encodeURIComponent(decision)}&justification=${encodeURIComponent(justification)}`,
            { method: 'PUT' }
        ),

    requestDocuments: (id: string, documentTypes: string, message: string, requireOfficeVisit: boolean, revision: string) =>
        apiFetch<{ message: string; documents_requested: string[]; office_visit_required: boolean }>(
            `/admin/applications/${id}/request-documents?expected_revision=${encodeURIComponent(revision)}&document_types=${encodeURIComponent(documentTypes)}&message=${encodeURIComponent(message)}&require_office_visit=${requireOfficeVisit}`,
            { method: 'POST' }
        ),

    agreementResponse: (id: string, signal: AbortSignal) =>
        fetch(`${API_BASE_URL}/admin/applications/${encodeURIComponent(id)}/agreement/download`, {
            headers: getAuthHeaders(), cache: "no-store", signal
        }),
    reportResponse: (id: string, signal: AbortSignal) =>
        fetch(`${API_BASE_URL}/admin/applications/${encodeURIComponent(id)}/download-report`, {
            headers: getAuthHeaders(), cache: "no-store", signal
        }),
    downloadReport: (id: string, trackingId?: string) =>
        downloadFile(`/admin/applications/${id}/download-report`, `Loan_Report_${trackingId || id}.pdf`),

    // Customers
    getCustomers: () => apiFetch<any[]>('/admin/customers'),

    // Disbursements
    getDisbursementCheck: (appId: string) =>
        apiFetch<DisbursementCheck>(`/admin/applications/${encodeURIComponent(appId)}/disbursement-check`),

    /**
     * Pay out an approved loan. The server makes the UTR; `transactionRef` is the admin's optional
     * external reference. A retry of the same attempt must send the same `idempotencyKey`, so the
     * server returns the payout the first request may have made instead of refusing it.
     */
    processDisbursement: (
        appId: string,
        details: { transactionRef?: string; remarks?: string },
        idempotencyKey: string
    ) => {
        const params = new URLSearchParams();
        const transactionRef = details.transactionRef?.trim();
        const remarks = details.remarks?.trim();
        if (transactionRef) params.set('transaction_ref', transactionRef);
        if (remarks) params.set('remarks', remarks);
        const query = params.toString();
        return apiFetch<DisbursementResult>(
            `/admin/disbursements/${encodeURIComponent(appId)}${query ? `?${query}` : ''}`,
            { method: 'POST', headers: { 'Idempotency-Key': idempotencyKey } }
        );
    },

    getDisbursements: () => apiFetch<any[]>('/admin/disbursements'),

    getRepayments: readRepaymentSchedule,

    // Notifications
    sendNotification: (userId: string, type: 'sms' | 'email', trigger: string, message: string) =>
        apiFetch<{ message: string; notification_id: string }>(
            `/admin/notifications/send?user_id=${userId}&notification_type=${type}&trigger=${trigger}&message=${encodeURIComponent(message)}`,
            { method: 'POST' }
        ),

    getNotifications: () => apiFetch<any[]>('/admin/notifications'),

    // Documents (KYC)
    getDocuments: (status?: string) => {
        const query = status ? `?status=${status}` : '';
        return apiFetch<any[]>(`/admin/documents${query}`);
    },

    verifyDocument: (docId: string, status: 'VERIFIED' | 'REJECTED', notes?: string) =>
        fetch(`${API_BASE_URL}/admin/documents/${docId}/verify`, {
            method: 'POST',
            headers: getAuthHeaders(),
            body: JSON.stringify({
                status: status,
                notes: notes || ''
            })
        }).then(async res => {
            if (!res.ok) {
                const err = await res.json().catch(() => ({ detail: 'Verification failed' }));
                throw new Error(err.detail || 'Verification failed');
            }
            return res.json();
        }),

    getAgreement: (appId: string) =>
        apiFetch<{
            id: string;
            application_id: string;
            agreement_version: string;
            loan_amount: number;
            interest_rate: number;
            tenure_months: number;
            emi_amount: number;
            processing_fee: number;
            total_payable: number;
            agreement_summary: string;
            consent_given: boolean;
            signed_at: string | null;
            status: string;
        }>(`/admin/applications/${appId}/agreement`),

    downloadAgreement: (appId: string) =>
        downloadFile(`/admin/applications/${appId}/agreement/download`, `Loan_Agreement_${appId.substring(0, 8)}.pdf`),

    // Admin Profile
    getProfile: () =>
        apiFetch<{
            permissions: string[];
            id: string;
            customer_id: string;
            email: string;
            mobile_number: string;
            first_name: string;
            last_name: string;
            role: string;
            created_at: string;
        }>('/admin/profile'),

    updateProfile: (data: { first_name?: string; last_name?: string; email?: string }) =>
        apiFetch<{ message: string }>(
            '/admin/profile',
            { method: 'PUT', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(data) }
        ),

    changePassword: (currentPassword: string, newPassword: string) =>
        apiFetch<{ message: string }>(
            '/admin/change-password',
            { method: 'PUT', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }) }
        ),

    changePin: (currentPin: string, newPin: string) =>
        apiFetch<{ message: string }>(
            '/admin/change-pin',
            { method: 'PUT', headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ current_pin: currentPin, new_pin: newPin }) }
        ),

    // Support Tickets
    getTickets: (status?: string) => {
        const query = status && status !== 'ALL' ? `?status=${status}` : '';
        return apiFetch<any[]>(`/admin/tickets${query}`);
    },

    getTicketDetails: (id: string) =>
        apiFetch<{
            id: string;
            ticket_id: string;
            subject: string;
            category: string;
            priority: string;
            status: string;
            created_at: string;
            user_id: string;
            messages: Array<{
                id: string;
                sender_type: string;
                message: string;
                created_at: string;
            }>;
            user?: {
                first_name: string;
                last_name: string;
                email: string;
            };
        }>(`/admin/tickets/${id}`),

    replyTicket: (ticketId: string, message: string) =>
        apiFetch(`/admin/tickets/${ticketId}/messages`, { method: 'POST', body: JSON.stringify({ message }) }),

    updateTicketStatus: (ticketId: string, status: string) =>
        apiFetch(`/admin/tickets/${ticketId}/status`, { method: 'PUT', body: JSON.stringify({ status }) }),

    sendBulkReminders: () =>
        fetch(`${API_BASE_URL}/admin/notifications/bulk-reminders`, {
            method: 'POST',
            headers: {
                'Content-Type': 'application/json',
                'Authorization': `Bearer ${localStorage.getItem('admin_token')}`
            }
        }).then(res => res.json()),

    getReportsData: (): Promise<Partial<ReportsData>> =>
        fetch(`${API_BASE_URL}/admin/reports/stats`, {
            headers: {
                'Authorization': `Bearer ${localStorage.getItem('admin_token')}`
            }
        }).then(res => res.json()),

    // Notification Templates
    getNotificationTemplates: () =>
        apiFetch<{
            id: string;
            trigger_type: string;
            channel: string;
            template_text: string;
            is_active: boolean;
            updated_at: string | null;
        }[]>('/admin/notification-templates'),

    updateNotificationTemplate: (trigger: string, channel: string, templateText: string) =>
        apiFetch<{ message: string; id: string; trigger_type: string; channel: string; template_text: string }>(
            `/admin/notification-templates/${trigger}/${channel}?template_text=${encodeURIComponent(templateText)}`,
            { method: 'PUT' }
        ),

    getNotificationTemplate: (trigger: string, channel: string) =>
        apiFetch<{
            id?: string;
            trigger_type: string;
            channel: string;
            template_text: string;
            is_default?: boolean;
        }>(`/admin/notification-templates/${trigger}/${channel}`),
};
