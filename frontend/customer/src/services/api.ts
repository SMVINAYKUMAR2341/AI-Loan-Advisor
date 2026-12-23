/**
 * API Service Layer for Backend Communication
 * Handles all API calls to FastAPI backend with JWT authentication
 */

import { API_BASE_URL, readAuthResponse } from '../../../shared/api';
export { API_BASE_URL };

// =============================================================================
// TOKEN MANAGEMENT
// =============================================================================

export function getToken(): string | null {
    return localStorage.getItem('access_token');
}

export function setToken(token: string): void {
    localStorage.setItem('access_token', token);
}

export function removeToken(): void {
    localStorage.removeItem('access_token');
    localStorage.removeItem('user_id');
    localStorage.removeItem('user_role');
    localStorage.removeItem('first_name');
}

export function isAuthenticated(): boolean {
    return !!getToken();
}

// Helper for authenticated requests
async function authFetch(url: string, options: RequestInit = {}): Promise<Response> {
    const token = getToken();
    const isFormData = options.body instanceof FormData;
    const headers: Record<string, string> = {
        ...(isFormData ? {} : { 'Content-Type': 'application/json' }),
        ...(options.headers as Record<string, string> || {}),
    };

    if (token) {
        headers['Authorization'] = `Bearer ${token}`;
    }

    return fetch(url, { ...options, headers });
}

// =============================================================================
// TYPES
// =============================================================================

export interface SignupData {
    mobile_number: string;
    email: string;
    password: string;
    pin?: string;
    security_hint?: string;
    role?: string;
    terms_consent: boolean;
    privacy_consent: boolean;
    data_consent: boolean;
    remember_device: boolean;
    enable_passkey: boolean;
    title?: string;
    first_name?: string;
    middle_name?: string;
    last_name?: string;
    date_of_birth?: string;
    gender?: string;
    nationality?: string;
    address_line1?: string;
    address_line2?: string;
    city?: string;
    state?: string;
    pincode?: string;
    same_as_permanent?: boolean;
    pan_number?: string;
    aadhaar_last4?: string;
    aadhaar_consent?: boolean;
    kyc_skipped?: boolean;
    final_consent?: boolean;
    has_signature?: boolean;
    signature_data?: string;
}

export interface LoginData {
    mobile_number: string;
    password: string;
    customer_id?: string;
    email?: string;
    pin?: string;
}

export interface UserResponse {
    id: string;
    customer_id: string | null;
    mobile_number: string;
    email: string | null;
    first_name: string | null;
    last_name: string | null;
    role: string;
    kyc_verified: boolean;
    kyc_skipped: boolean;
    is_active: boolean;
    created_at: string;
}

export interface LoginResponse {
    message: string;
    user_id: string;
    customer_id: string | null;
    first_name: string | null;
    role: string;
    access_token: string;
    token_type: string;
}

export interface CreditScoreResponse {
    score_band: string;
    rating: string;
    factors: Array<{ factor: string; impact: string; description: string }>;
    last_updated: string;
    eligibility_amount: number;
    eligibility_products: string[];
}

export interface EligibilityResponse {
    has_application: boolean;
    pre_approved_amount: number | null;
    max_eligible_amount: number;
    eligible_products: string[];
    approval_probability: number | null;
    credit_rating: string | null;
    income_to_emi_ratio: number | null;
}

export interface RepaymentItem {
    id: string;
    emi_number: number;
    due_date: string;
    emi_amount: number;
    principal_component: number;
    interest_component: number;
    outstanding_principal: number;
    payment_status: string;
    payment_date: string | null;
    payment_reference: string | null;
    late_fee: number;
}

export interface EMIScheduleResponse {
    application_id: string;
    loan_amount: number;
    interest_rate: number;
    tenure_months: number;
    monthly_emi: number;
    total_interest: number;
    total_repayment: number;
    schedule: RepaymentItem[];
    paid_emis: number;
    pending_emis: number;
    overdue_emis: number;
    next_emi_date: string | null;
    next_emi_amount: number | null;
}

export interface UpcomingEMI {
    application_id: string;
    loan_type: string;
    emi_number: number;
    due_date: string;
    emi_amount: number;
    days_until_due: number;
    is_overdue: boolean;
}

export interface KYCDocument {
    id: string;
    application_id: string;
    document_type: string;
    file_name: string;
    file_size: number | null;
    verification_status: string;
    verification_notes: string | null;
    uploaded_at: string;
    verified_at: string | null;
}

export interface ActivityEvent {
    id: string;
    action: string;
    entity_type: string | null;
    description: string | null;
    created_at: string;
    extra_data: Record<string, unknown> | null;
}

export interface ApplicationItem {
    id: string;
    user_id: string;
    customer_name: string | null;
    customer_id: string | null;
    loan_amount: number;
    loan_purpose: string;
    decision: string;
    approval_probability: number;
    created_at: string;
    reviewed: boolean;
}

export interface ApiError {
    detail: string;
}

// =============================================================================
// AUTH FUNCTIONS
// =============================================================================

export async function signup(data: SignupData): Promise<UserResponse> {
    const response = await fetch(`${API_BASE_URL}/signup`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
    });

    return readAuthResponse(response, 'Registration');
}

export async function login(data: LoginData): Promise<LoginResponse> {
    const response = await fetch(`${API_BASE_URL}/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data),
    });

    const result: LoginResponse = await readAuthResponse(response, 'Login');

    // Store JWT token and user info
    setToken(result.access_token);
    localStorage.setItem('user_id', result.user_id);
    localStorage.setItem('user_role', result.role);
    if (result.first_name) {
        localStorage.setItem('first_name', result.first_name);
    }
    if (result.customer_id) {
        localStorage.setItem('customer_id', result.customer_id);
    }

    return result;
}

export function logout(): void {
    const token = getToken();
    if (token) {
        void fetch(API_BASE_URL + '/logout', {
            method: 'POST', headers: {Authorization: 'Bearer ' + token}, keepalive: true,
        }).catch(() => undefined);
    }
    for (const key of ['user_id', 'customer_id', 'first_name', 'access_token']) {
        localStorage.removeItem(key);
        sessionStorage.removeItem(key);
    }
    removeToken();
    window.location.replace('/login');
}

// =============================================================================
// USER PROFILE
// =============================================================================

export async function getCurrentUser(): Promise<UserResponse> {
    const response = await authFetch(`${API_BASE_URL}/user/me`);
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to fetch user');
    }
    return response.json();
}

export async function updateProfile(data: Partial<UserResponse>): Promise<UserResponse> {
    const response = await authFetch(`${API_BASE_URL}/user/profile`, {
        method: 'PUT',
        body: JSON.stringify(data),
    });
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to update profile');
    }
    return response.json();
}

export async function changePassword(currentPassword: string, newPassword: string): Promise<{ message: string }> {
    const response = await authFetch(`${API_BASE_URL}/user/password`, {
        method: 'PUT',
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
    });
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to change password');
    }
    return response.json();
}

// =============================================================================
// CREDIT SCORE & ELIGIBILITY
// =============================================================================

export async function getCreditScore(): Promise<CreditScoreResponse> {
    const response = await authFetch(`${API_BASE_URL}/credit-score`);
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to fetch credit score');
    }
    return response.json();
}

export async function getEligibility(): Promise<EligibilityResponse> {
    const response = await authFetch(`${API_BASE_URL}/eligibility`);
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to fetch eligibility');
    }
    return response.json();
}

// =============================================================================
// LOAN APPLICATIONS
// =============================================================================

export async function submitLoanApplication(data: Record<string, unknown>): Promise<ApplicationItem> {
    const response = await authFetch(`${API_BASE_URL}/loan-application`, {
        method: 'POST',
        body: JSON.stringify(data),
    });
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to submit application');
    }
    return response.json();
}

export async function getMyApplications(): Promise<ApplicationItem[]> {
    return applicationPages('/my-applications');
}

async function applicationPages(path: string): Promise<ApplicationItem[]> {
    const rows: ApplicationItem[] = [];
    const query = new URLSearchParams({limit: '100'});
    for (;;) {
        const response = await authFetch(`${API_BASE_URL}${path}?${query}`);
        if (!response.ok) throw new Error((await response.json()).detail || 'Failed to fetch applications');
        const page: ApplicationItem[] = await response.json();
        rows.push(...page);
        if (page.length < 100) return rows;
        const next = page[page.length - 1].id;
        if (!next || next === query.get('cursor')) throw new Error('Invalid loan cursor');
        query.set('cursor', next);
    }
}

export async function getApplicationDetail(applicationId: string): Promise<ApplicationItem> {
    const response = await authFetch(`${API_BASE_URL}/application/${applicationId}`);
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to fetch application');
    }
    return response.json();
}

// =============================================================================
// REPAYMENTS & EMI
// =============================================================================

export async function getEMISchedule(applicationId: string): Promise<EMIScheduleResponse> {
    const response = await authFetch(`${API_BASE_URL}/repayments/${applicationId}`);
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to fetch EMI schedule');
    }
    return response.json();
}

export async function makePayment(repaymentId: string, paymentMethod: string): Promise<{ message: string; transaction_id: string }> {
    const response = await authFetch(`${API_BASE_URL}/repayments/pay`, {
        method: 'POST',
        body: JSON.stringify({ repayment_id: repaymentId, payment_method: paymentMethod }),
    });
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Payment failed');
    }
    return response.json();
}

export async function getUpcomingEMIs(): Promise<UpcomingEMI[]> {
    const response = await authFetch(`${API_BASE_URL}/repayments/upcoming`);
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to fetch upcoming EMIs');
    }
    return response.json();
}

// =============================================================================
// DOCUMENTS
// =============================================================================

export async function uploadDocument(applicationId: string, documentType: string, file: File, documentNumber?: string): Promise<KYCDocument> {
    const formData = new FormData();
    formData.append("file", file);
    formData.append("application_id", applicationId);
    formData.append("document_type", documentType);
    if (documentNumber) {
        formData.append("document_number", documentNumber);
    }

    const response = await authFetch(`${API_BASE_URL}/documents/upload`, {
        method: 'POST',
        body: formData,
    });
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to upload document');
    }
    return response.json();
}

export async function getDocuments(applicationId: string): Promise<KYCDocument[]> {
    const response = await authFetch(`${API_BASE_URL}/documents/${applicationId}`);
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to fetch documents');
    }
    return response.json();
}

// =============================================================================
// ACTIVITY LOG
// =============================================================================

export async function getActivityLog(limit: number = 50): Promise<{ total_events: number; events: ActivityEvent[] }> {
    const response = await authFetch(`${API_BASE_URL}/activity?limit=${limit}`);
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to fetch activity log');
    }
    return response.json();
}

// =============================================================================
// BANK OFFICER FUNCTIONS
// =============================================================================

export async function getAllApplications(): Promise<ApplicationItem[]> {
    return applicationPages('/applications');
}

export async function submitReview(applicationId: string, decision: string, justification: string): Promise<{ message: string; review_id: string }> {
    const response = await authFetch(`${API_BASE_URL}/review`, {
        method: 'POST',
        body: JSON.stringify({
            application_id: applicationId,
            final_decision: decision,
            justification: justification
        }),
    });
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to submit review');
    }
    return response.json();
}

export async function verifyDocument(documentId: string, status: string, notes?: string): Promise<KYCDocument> {
    const response = await authFetch(`${API_BASE_URL}/documents/${documentId}/verify`, {
        method: 'POST',
        body: JSON.stringify({ status, notes }),
    });
    if (!response.ok) {
        const error: ApiError = await response.json();
        throw new Error(error.detail || 'Failed to verify document');
    }
    return response.json();
}

// =============================================================================
// MOCK APIs - Bank Transactions & Validation
// =============================================================================

export interface BankTransaction {
    id: string;
    date: string;
    type: 'CREDIT' | 'DEBIT';
    category: string;
    description: string;
    amount: number;
    balance: number;
    reference: string;
    mode: string;
}

export interface BankTransactionsResponse {
    account_holder: string;
    account_number: string;
    bank_name: string;
    ifsc: string;
    period: { from: string; to: string };
    summary: {
        opening_balance: number;
        closing_balance: number;
        total_credits: number;
        total_debits: number;
        average_balance: number;
    };
    transactions: BankTransaction[];
}

export interface StatementAnalysis {
    analysis_date: string;
    period_analyzed: string;
    transactions_count: number;
    income_analysis: {
        monthly_salary: number;
        other_income: number;
        total_monthly_income: number;
        income_stability: string;
        salary_regularity: string;
    };
    expense_analysis: {
        fixed_expenses: Record<string, number>;
        variable_expenses: Record<string, number>;
        total_monthly_expenses: number;
    };
    financial_ratios: {
        debt_to_income: number;
        fixed_expense_ratio: number;
        savings_rate: number;
        emi_to_income: number;
        foir: number;
    };
    eligibility_assessment: {
        max_affordable_emi: number;
        recommended_loan_amount: number;
        risk_level: string;
        recommendation: string;
    };
    spending_patterns: {
        essential_spending: number;
        discretionary_spending: number;
        monthly_deficit: number;
        cash_flow_status: string;
    };
    red_flags: string[];
    green_flags: string[];
    overall_score: {
        score: number;
        rating: string;
        description: string;
    };
}

export async function getMockBankTransactions(): Promise<BankTransactionsResponse> {
    const response = await fetch(`${API_BASE_URL}/mock/bank-transactions`);
    if (!response.ok) {
        throw new Error('Failed to fetch bank transactions');
    }
    return response.json();
}

export async function getMockStatementAnalysis(loanAmount: number = 500000, tenure: number = 60): Promise<StatementAnalysis> {
    const response = await fetch(`${API_BASE_URL}/mock/analyze-statement?loan_amount=${loanAmount}&tenure=${tenure}`);
    if (!response.ok) {
        throw new Error('Failed to analyze statement');
    }
    return response.json();
}

// =============================================================================
// PUBLIC SITE DATA (no login)
// =============================================================================

/** GET /site/config: lender details, time estimates and the rate range. Unset values are null. */
export interface SiteConfig {
    lender: { name: string | null; cin: string | null; rbi_registration: string | null; address: string | null };
    grievance_officer: { name: string | null; email: string | null; phone: string | null };
    /** Free text such as "24-48 hours"; null means no estimate is shown. */
    time_estimates: { review: string | null; disbursement: string | null };
    /** Lowest and highest interest rate of the loan pricing, percent per annum. */
    rate_range: { min: number; max: number };
    processing_fee_percent: number;
}

/** GET /site/stats: landing page figures computed from the stored applications and disbursements. */
export interface SiteStats {
    applications_processed: number;
    amount_disbursed: number;
    as_of: string;
}

/** A public GET; resolves to null when the request fails, so callers hide the figure instead of showing an error. */
async function getPublic<T>(path: string): Promise<T | null> {
    try {
        const response = await fetch(`${API_BASE_URL}${path}`);
        return response.ok ? ((await response.json()) as T) : null;
    } catch {
        return null;
    }
}

let siteConfigRequest: Promise<SiteConfig | null> | null = null;

/** The site configuration, loaded once per page load (a failed load is tried again on the next call). */
export function getSiteConfig(): Promise<SiteConfig | null> {
    if (!siteConfigRequest) {
        siteConfigRequest = getPublic<SiteConfig>('/site/config').then((config) => {
            if (!config) siteConfigRequest = null;
            return config;
        });
    }
    return siteConfigRequest;
}

export function getSiteStats(): Promise<SiteStats | null> {
    return getPublic<SiteStats>('/site/stats');
}
