import { OfferPanel } from "../../../../shared/OfferPanel";
import Mandates from "../loans/Mandates";
import Prepayment from '../loans/Prepayment';
import { UsersRound, Building2, ChartColumn, Files } from "lucide-react";
import { ReportActions, hasIndependentSigning } from "../../../../shared/ReportActions";
import { guardAction } from "../../../../shared/actionGate";
import { useRef as useActionRef } from "react";
import { useState, useEffect, useRef } from "react";
import type { ComponentType, InputHTMLAttributes, ReactNode } from "react";
import { JointReview } from '@/features/loans/JointReview';
import { Invitations, ParticipationChoice, PurposeFields, SecurityCase, evidenceSections, type EvidenceSection } from '@/features/loans/Underwriting';
import { LoanCentre } from '@/features/loans/LoanCentre';
import { emptyIntake, type Intake } from '../../../../shared/underwriting';
import { API_BASE_URL, logout as endCustomerSession } from "@/services/api";
import { useNavigate } from "react-router-dom";
import { SmokeyBackground } from "@/components/ui/login-form";
import { LifecycleTimeline, statusLabel } from "@/features/loans/LifecycleTimeline";
import { Instruments } from "@/features/loans/Instruments";
import { SignaturePad } from "@/features/kyc/SignaturePad";

// Profile Components (used in Security & Settings)
import { ProfileOverview } from "@/components/profile/ProfileOverview";
import { SecurityManagement } from "@/components/profile/SecurityManagement";
import { ConsentPermissions } from "@/components/profile/ConsentPermissions";
import { CommunicationPreferences } from "@/components/profile/CommunicationPreferences";
import { ProfileData } from "@/types/profile";

import {
    Home, Wallet, FileText, TrendingUp, CreditCard, FolderOpen, Shield, History,
    HelpCircle, LogOut, Menu, X, ChevronRight, AlertCircle, Calendar, IndianRupee,
    CheckCircle, Clock, ArrowUpRight, Sparkles, User, Bell, Download, Plus,
    ShieldCheck, Landmark, PenTool, Lock, Loader, Loader2, Trash2, Upload
} from "lucide-react";

import { ApplicationAnalysis } from "@/features/loans/ApplicationAnalysis";
import { purposes, type Purpose } from "@/features/loans/planning";

function purposeLabel(purpose: string) {
    return purposes[purpose as Purpose]?.[0] || purpose;
}

type SectionKey = "home" | "loans" | "apply" | "repayments" | "notifications" | "documents" | "security" | "activity" | "support";

const navItems: { key: SectionKey; label: string; icon: typeof Home; description: string }[] = [
    { key: "home", label: "Home", icon: Home, description: "Dashboard overview" },
    { key: "loans", label: "My Loans", icon: Wallet, description: "View your loans" },
    { key: "apply", label: "Apply for Loan", icon: FileText, description: "New loan application" },
    { key: "repayments", label: "Repayments & EMIs", icon: CreditCard, description: "Payment schedule" },
    { key: "notifications", label: "Notifications", icon: Bell, description: "View all notifications" },
    { key: "documents", label: "Documents", icon: FolderOpen, description: "Upload & manage" },
    { key: "security", label: "Security & Settings", icon: Shield, description: "Profile & security" },
    { key: "activity", label: "Activity & Audit Log", icon: History, description: "Transaction history" },
    { key: "support", label: "Support", icon: HelpCircle, description: "Get help" },
];

// =========== TYPES ===========
interface LoanAdvisorResult {
    application_id: string;
    tracking_id: string;
    decision: string;
}
interface LoanApplicationItem {
    id: string; loan_amount: number; loan_purpose: string; decision: string; status: string;
    interest_rate?: number; created_at: string;
    can_delete?: boolean; review_submitted?: boolean; underwriting?: boolean; joint_requested?: boolean; tracking_id?: string; kyc_status?: string; emi?: number; tenure?: number; lifecycle_status?: string | null;
}
type LoanTab = "Prediction" | EvidenceSection | "KYC & bank" | "Records";
const loanTabs = [
    ["Prediction", ChartColumn], [evidenceSections[0], Files], [evidenceSections[1], UsersRound],
    [evidenceSections[2], Building2], ["KYC & bank", Shield],
] as const;
const collecting = (app: LoanApplicationItem) => !!app.underwriting &&
    ["PENDING_REVIEW", "DOCUMENTS_REQUIRED"].includes(app.lifecycle_status || app.decision);
const canVerify = (app: LoanApplicationItem) => collecting(app) || app.decision === "APPROVED";
const customerStage = (app: LoanApplicationItem) => collecting(app)
    ? app.review_submitted ? "Sent for review" : app.lifecycle_status === "DOCUMENTS_REQUIRED" ? "Update documents" : "Finish application"
    : statusLabel(app.lifecycle_status || app.decision);
interface DisbursementItem {
    id: string; application_id: string; amount: number; transaction_ref: string;
    status: string; loan_purpose: string; processed_at: string;
}
interface RepaymentItem {
    simulation_enabled?: boolean;
    sandbox_servicing?: boolean;
    id: string; application_id: string; emi_number: number; due_date: string; emi_amount: number;
    payment_status: string; payment_date?: string; payment_amount?: number; payment_reference?: string;
}
interface KYCDocumentItem {
    id: string; document_type: string; file_name: string; verification_status: string; uploaded_at: string;
    application_id?: string;
}
interface KYCStatus {
    collecting: boolean; review_submitted: boolean; review_sent_at?: string | null; review_missing: string[]; awaiting_sanction: boolean; signing_blockers?: string[]; offer_version?: number | null; offer_required?: boolean; offer_accepted?: boolean;
    profile_name?: string;
    application_id: string; loan_status: string; kyc_eligible: boolean;
    step_1_documents: string; step_1_docs_required: number; step_1_docs_uploaded: number; step_1_docs_verified: number;
    step_2_bank_details: string; step_3_agreement: string; overall_status: string;
    can_proceed_to_disbursement: boolean; documents: KYCDocumentItem[];
    required_document_types: string[]; missing_document_types: string[]; can_proceed_to_bank: boolean;
}
interface ReusableDocument { id: string; document_type: string; verified_at?: string | null }
/** Lender account the customer repays into, from GET /lender/repayment-account. */
interface LenderRepaymentAccount {
    bank_name: string; account_holder_name: string; account_number: string; ifsc_code: string; branch_name?: string | null;
}
interface LoanAgreement {
    id: string; loan_amount: number; interest_rate: number; tenure_months: number; emi_amount: number;
    processing_fee: number; total_payable: number; agreement_text: string; consent_statement?: string | null; consent_given: boolean;
    signed_at: string | null; status: string; agreement_version: string;
}
interface AccountData {
    customer_id: string; title: string; first_name: string; middle_name?: string; last_name: string;
    mobile_number: string; email: string; date_of_birth?: string; gender?: string; kyc_verified: boolean;
    created_at: string; pan_number?: string; address_line1?: string; address_line2?: string; city?: string;
    state?: string; pincode?: string; role?: string; terms_consent?: boolean; privacy_consent?: boolean; data_consent?: boolean;
}
interface ActivityEvent {
    id: string; category?: string; action?: string; severity?: string; description: string;
    timestamp: string; device?: string; location?: string; ip_address?: string;
}
interface ActivityData { events: ActivityEvent[]; total_events: number }
interface SessionItem {
    id: string; started_at: string; browser: string; os: string; location: string;
    device_type?: string; is_active: boolean; is_new_device?: boolean; last_activity?: string;
}
interface Ticket {
    id: string; ticket_id: string; subject: string; category: string; priority: string; status: string; created_at: string;
    messages?: { id: string; sender_type: string; message: string; created_at: string }[];
}
interface NotificationItem { id: string; type: string; trigger: string; message: string; status: string; sent_at: string }
type PaymentMethod = 'card' | 'upi' | 'netbanking' | 'wallet' | null;

// =========== HELPERS ===========
const getToken = () => localStorage.getItem('access_token') || sessionStorage.getItem('access_token');

/** fetch against the API with the bearer token; JSON content-type is added for string bodies. */
const authFetch = (path: string, init: RequestInit = {}) =>
    fetch(`${API_BASE_URL}${path}`, {
        ...init,
        headers: {
            Authorization: `Bearer ${getToken()}`,
            ...(typeof init.body === 'string' ? { 'Content-Type': 'application/json' } : {}),
            ...(init.headers || {}),
        },
    });

/** GET /loan-applications/{id}/timeline for the application details modal (module level, so its identity is stable). */
const requestApplicationTimeline = (applicationId: string) =>
    authFetch(`/loan-applications/${encodeURIComponent(applicationId)}/timeline`);

/** A random UUID (v4) for the Idempotency-Key header. crypto.randomUUID exists only in secure contexts (HTTPS, localhost). */
const newIdempotencyKey = (): string => {
    if (typeof crypto.randomUUID === 'function') return crypto.randomUUID();
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40; // version 4
    bytes[8] = (bytes[8] & 0x3f) | 0x80; // RFC 4122 variant
    const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('');
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
};

const errorDetail = async (res: Response, fallback: string) => {
    const body = await res.json().catch(() => ({}));
    return (body && body.detail) || fallback;
};

const asArray = <T,>(value: unknown): T[] => (Array.isArray(value) ? value : []);
const num = (value: unknown) => (typeof value === 'number' && isFinite(value) ? value : Number(value) || 0);

const formatCurrency = (amount: number) =>
    new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR', maximumFractionDigits: 0 }).format(num(amount));

const downloadBlob = (blob: Blob, filename: string) => {
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = filename;
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    a.remove();
    // Give the browser time to start the download before releasing the object URL.
    window.setTimeout(() => window.URL.revokeObjectURL(url), 1000);
};

const kycLabel = (status?: string) =>
    status === 'COMPLETED' ? 'Completed' : status === 'IN_PROGRESS' ? 'In Progress' : status === 'BLOCKED' ? 'Blocked' : 'Pending';
const kycBadge = (status?: string) =>
    status === 'COMPLETED' ? 'bg-green-500/20 text-green-400' : status === 'IN_PROGRESS' ? 'bg-blue-500/20 text-blue-400' :
        status === 'BLOCKED' ? 'bg-red-500/20 text-red-400' : 'bg-yellow-500/20 text-yellow-400';

const INITIAL_LOAN_FORM = {
    gender: 'Male', age: '', employment_status: 'Employed', education_level: 'Bachelor', experience: '', job_tenure: '',
    monthly_income: '', monthly_debt_payments: '', loan_amount: '', loan_duration: 60, loan_purpose: 'PERSONAL',
    marital_status: 'Single', number_of_dependents: 0, home_ownership_status: 'Rent', property_area: 'Urban',
    joint_requested: false, cibil_score: '', previous_loan_defaults: 'No'
};
const EMPTY_BANK_FORM = {
    account_holder_name: '', bank_name: '', account_number: '', confirm_account_number: '', ifsc_code: '', account_type: 'SAVINGS'
};

/** Neutral profile built from the logged-in user; real values are filled in from /user/me. */
const buildInitialProfile = (id: string, fullName: string): ProfileData => ({
    user: { id, fullName, email: '', phone: '', accountStatus: 'kyc_pending', createdAt: new Date().toISOString() },
    kyc: { status: 'not_started', verificationsCompleted: [] },
    security: {
        lastLogin: new Date().toISOString(),
        lastLoginDevice: { browser: 'Unknown', os: 'Unknown' },
        otpLoginEnabled: false,
        activeSessions: [],
    },
    consents: [],
    preferences: { smsNotifications: true, emailNotifications: true, paymentReminders: true, promotionalOffers: false, criticalAlerts: true },
    financial: { creditHealth: 'medium' },
    activityLog: [],
});

// =========== FORM FIELDS (module level so inputs keep focus across renders) ===========
const darkInputStyle = { color: '#ffffff', backgroundColor: '#1f2937' };
type Option = string | [string | number, string];

const SelectField = ({ label, value, onChange, options }: {
    label: string; value: string | number; onChange: (value: string) => void; options: Option[];
}) => (
    <div>
        <label className="block text-gray-300 mb-2 text-sm">{label}</label>
        <select value={value} onChange={(e) => onChange(e.target.value)} style={darkInputStyle}
            className="w-full px-4 py-3 bg-gray-800 border border-gray-600 rounded-xl text-white">
            {options.map((o) => {
                const [v, l] = Array.isArray(o) ? o : [o, o];
                return <option key={v} value={v}>{l}</option>;
            })}
        </select>
    </div>
);

const NumberField = ({ label, value, onChange, placeholder, icon: Icon, min = "0", max, hint }: {
    label: string; value: string; onChange: (value: string) => void; placeholder: string;
    icon?: ComponentType<{ className?: string }>; min?: string; max?: string; hint?: string;
}) => {
    const input = (
        <input type="number" min={min} max={max} value={value} onChange={(e) => onChange(e.target.value)}
            onWheel={(e) => e.currentTarget.blur()} placeholder={placeholder} style={darkInputStyle}
            className={`w-full ${Icon ? 'pl-10 pr-4' : 'px-4'} py-3 bg-gray-800 border border-gray-600 rounded-xl text-white placeholder-gray-400`} />
    );
    return (
        <div>
            <label className="block text-gray-300 mb-2 text-sm">{label}</label>
            {Icon ? (
                <div className="relative">
                    <Icon className="absolute left-4 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400" />
                    {input}
                </div>
            ) : input}
            {hint && <p className="text-xs text-gray-500 mt-1">{hint}</p>}
        </div>
    );
};

const FormSection = ({ icon: Icon, title, grid, children }: {
    icon: ComponentType<{ className?: string }>; title: string; grid: string; children: ReactNode;
}) => (
    <div className="mb-6">
        <h4 className="text-white font-medium mb-4 flex items-center gap-2">
            <Icon className="w-4 h-4" /> {title}
        </h4>
        <div className={`grid ${grid} gap-4`}>{children}</div>
    </div>
);

/** Labeled text input used by the bank, card, password and PIN forms. */
const TextField = ({ label, labelClass = "block text-gray-400 text-sm mb-2", className, ...props }: {
    label: string; labelClass?: string; className: string;
} & InputHTMLAttributes<HTMLInputElement>) => (
    <div>
        <label className={labelClass}>{label}</label>
        <input {...props} className={className} />
    </div>
);

function TicketThread({ticket, refresh}: {ticket: Ticket; refresh: () => void}) {
    const activeActions = useActionRef(new Set<string>()).current;
    const [draft, setDraft] = useState("");
    const [busy, setBusy] = useState(false);
    const [failed, setFailed] = useState(false);
    const send = guardAction(activeActions, "send", async () => {
        if (!draft.trim() || busy) return;
        setBusy(true);
        setFailed(false);
        try {
            const res = await authFetch(`/tickets/${ticket.id}/messages`, {
                method: "POST", body: JSON.stringify({message: draft.trim()})
            });
            if (!res.ok) throw new Error();
            setDraft("");
            refresh();
        } catch {
            setFailed(true);
        } finally {
            setBusy(false);
        }
    });
    return <details className="mt-4 pt-4 border-t border-gray-700">
        <summary className="text-sm text-teal-300 cursor-pointer">View conversation ({ticket.messages?.length ?? 0})</summary>
        {ticket.messages?.map(m => <div key={m.id} className="mt-4 text-sm">
            <p className="text-gray-400">{m.sender_type === "ADMIN" ? "Support" : "You"} · {new Date(m.created_at).toLocaleString()}</p>
            <p className="whitespace-pre-wrap break-words text-white">{m.message}</p>
        </div>)}
        <textarea aria-label="Reply to support" placeholder="Write a reply" disabled={busy} value={draft}
            onChange={e => setDraft(e.target.value)} className="w-full mt-4 rounded bg-gray-900 p-3 text-white" />
        {failed && <p role="alert">Could not confirm delivery. Check the conversation before retrying.</p>}
        <button type="button" disabled={busy || !draft.trim()} onClick={send}
            className="mt-2 rounded bg-teal-400 px-4 py-2 text-gray-950 disabled:opacity-50">
            {busy ? "Sending…" : ticket.status === "RESOLVED" ? "Reopen and reply" : "Send reply"}
        </button>
    </details>;
}

export default function Dashboard() {
    const activeActions = useActionRef(new Set<string>()).current;
    const navigate = useNavigate();
    const [activeSection, setActiveSection] = useState<SectionKey>(() => new URLSearchParams(location.search).get("section") === "apply" ? "apply" : "home");
    const [sidebarOpen, setSidebarOpen] = useState(true);
    const [isMobile, setIsMobile] = useState(false);
    const [isAuthenticated, setIsAuthenticated] = useState<boolean | null>(null);
    const [profileData, setProfileData] = useState<ProfileData | null>(null);
    const [securitySubSection, setSecuritySubSection] = useState<"account" | "profile" | "security" | "consent" | "communication">("account");

    // Loan advisor
    const [loanFormData, setLoanFormData] = useState(INITIAL_LOAN_FORM);
    const [intake,setIntake] = useState(emptyIntake);
    const [draftStatus,setDraftStatus] = useState("");
    const [hasSavedDraft, setHasSavedDraft] = useState(false);
    const handleDraft = async (save:boolean) => {
        try {
            const response=await authFetch("/loan-draft",save?{method:"PUT",body:JSON.stringify({form:loanFormData,intake})}:{cache:"no-store"});
            if(!response.ok) throw Error("Could not access the draft.");
            if(save) { setHasSavedDraft(true); return setDraftStatus("Draft saved to your account."); }
            const data=await response.json();
            if(!data) { setHasSavedDraft(false); return setDraftStatus("No saved draft."); }
            setHasSavedDraft(true);
            setLoanFormData({...INITIAL_LOAN_FORM,...data.form});
            changeIntake({...emptyIntake,...data.intake});
            setDraftStatus("Saved draft restored. Review before submitting.");
        } catch(e){setDraftStatus((e as Error).message)}
    };
    const [discardingDraft, setDiscardingDraft] = useState(false);
    const discardDraft = async () => {
        if (discardingDraft || !confirm("Discard the saved draft? Submitted applications and the current form will stay unchanged.")) return;
        setDiscardingDraft(true);
        try {
            const response = await authFetch("/loan-draft", {method: "DELETE"});
            if (!response.ok) throw Error();
            setHasSavedDraft(false);
            setDraftStatus("Saved draft discarded.");
        } catch {
            alert("Could not discard the draft. Please try again.");
        } finally {
            setDiscardingDraft(false);
        }
    };
    const resumeDraftFromLoans = async () => {
        setAdvisorResult(null);
        setEditingFrom(null);
        setSelectedApplicationId(null);
        setActiveSection("apply");
        await handleDraft(false);
    };
    const changeIntake = (v:Intake) => {
        setIntake(v);
        setReviewed(false);
        loanSubmitKey.current=null;
    };
    const [assessmentPage, setAssessmentPage] = useState<LoanTab>("Prediction");
    const [editingFrom, setEditingFrom] = useState<LoanAdvisorResult | null>(null);
    const [copyError, setCopyError] = useState("");
    const [advisorResult, setAdvisorResult] = useState<LoanAdvisorResult | null>(null);
    const [isSubmitting, setIsSubmitting] = useState(false);
    // Synchronous guard: isSubmitting only takes effect after a re-render, so a second
    // click or Enter in the same frame would otherwise send a second request.
    const loanSubmitInFlight = useRef(false);
    // Idempotency-Key of the current submission attempt: kept for a retry after a
    // network error, cleared after a response or a form change.
    const loanSubmitKey = useRef<string | null>(null);
    const [formError, setFormError] = useState('');
    const [reviewed, setReviewed] = useState(false);

    // Loans, disbursements, repayments
    const [loanApplications, setLoanApplications] = useState<LoanApplicationItem[]>([]);
    const [loanApplicationsLoading, setLoanApplicationsLoading] = useState(false);
    const [selectedApplicationId, setSelectedApplicationId] = useState<string | null>(null);
    const [revision, setRevision] = useState(0);
    const [showRecords, setShowRecords] = useState<boolean | null>(null);
    const [deletingLoan, setDeletingLoan] = useState<string | null>(null);
    const [deleteMessage, setDeleteMessage] = useState("");
    const [disbursements, setDisbursements] = useState<DisbursementItem[]>([]);
    const [scheduleRows, setRepayments] = useState<RepaymentItem[]>([]);
    const [repaymentsLoading, setRepaymentsLoading] = useState(false);

    // KYC workflow
    const [kycStatus, setKycStatus] = useState<KYCStatus | null>(null);
    const [kycLoading, setKycLoading] = useState(false);
    const [kycStep, setKycStep] = useState(1);
    const [kycError, setKycError] = useState('');
    const [kycSuccess, setKycSuccess] = useState('');
    const [documentNumbers, setDocumentNumbers] = useState<{ [key: string]: string }>({});
    const [previousDocuments, setPreviousDocuments] = useState<ReusableDocument[]>([]);
    const [showPreviousDocs, setShowPreviousDocs] = useState(false);
    const [agreement, setAgreement] = useState<LoanAgreement | null>(null);
    const [editingBank, setEditingBank] = useState(false);
    const [bankUnavailable, setBankUnavailable] = useState(false);
    const [bankForm, setBankForm] = useState(EMPTY_BANK_FORM);
    const [savedBankDetails, setSavedBankDetails] = useState<{
        account_holder_name: string;
        bank_name: string;
        account_number_masked: string;
        ifsc_code: string;
        account_type: string;
        is_verified: boolean;
        verification_ref?: string;
        verification_status?: string;
        verification_reason?: string;
        proof_document_id?: string | null;
        proof_type?: string | null;
        requires_reentry?: boolean;
    } | null>(null);
    const [agreementConsent, setAgreementConsent] = useState(false);
    const [signaturePng, setSignaturePng] = useState<string | null>(null);
    const [signingInProgress, setSigningInProgress] = useState(false);
    const signingInFlightRef = useRef(false);
    const kycApplicationRef = useRef<string | null>(null);
    const [repaymentAccount, setRepaymentAccount] = useState<LenderRepaymentAccount | null>(null);
    const [userDocuments, setUserDocuments] = useState<KYCDocumentItem[]>([]);
    const [userDocumentsLoading, setUserDocumentsLoading] = useState(false);

    // Account & security
    const [accountData, setAccountData] = useState<AccountData | null>(null);
    const [accountLoading, setAccountLoading] = useState(false);
    const [passwordForm, setPasswordForm] = useState({ current: '', new_password: '', confirm: '' });
    const [pinForm, setPinForm] = useState({ current: '', new_pin: '', confirm: '' });
    const [changeError, setChangeError] = useState('');
    const [changeSuccess, setChangeSuccess] = useState('');

    // Payment gateway
    const [showPaymentGateway, setShowPaymentGateway] = useState(false);
    const [paymentMethod, setPaymentMethod] = useState<PaymentMethod>(null);
    const [paymentStep, setPaymentStep] = useState<'method' | 'details' | 'processing' | 'success'>('method');
    const [paymentResult, setPaymentResult] = useState<{ amount: number; reference: string } | null>(null);

    // Activity, sessions, tickets, notifications
    const [activityTab, setActivityTab] = useState<"all" | "security" | "loans" | "kyc" | "payments" | "profile" | "sessions">("all");
    const [activityData, setActivityData] = useState<ActivityData>({ events: [], total_events: 0 });
    const [activityLoading, setActivityLoading] = useState(false);
    const [sessions, setSessions] = useState<SessionItem[]>([]);
    const [tickets, setTickets] = useState<Ticket[]>([]);
    const [ticketsLoading, setTicketsLoading] = useState(false);
    const [showTicketModal, setShowTicketModal] = useState(false);
    const [ticketForm, setTicketForm] = useState({ subject: '', category: 'General', priority: 'Medium', message: '' });
    const [notifications, setNotifications] = useState<NotificationItem[]>([]);
    const [notificationsLoading, setNotificationsLoading] = useState(false);

    // =========== DATA LOADING ===========
    // Manual refreshes supersede in-flight reads. Background refreshes never blank the current screen.
    const reads = useRef(new Map<string, AbortController>());
    useEffect(() => () => {
        reads.current.forEach(controller => controller.abort());
        reads.current.clear();
    }, []);
    const loadList = async <T,>(path: string, setter: (items: T[]) => void, setLoading?: (b: boolean) => void, silent = false) => {
        const previous = reads.current.get(path);
        if (silent && previous) return;
        previous?.abort();
        const controller = new AbortController();
        reads.current.set(path, controller);
        if (!silent) setLoading?.(true);
        try {
            const res = await authFetch(path, { signal: controller.signal, cache: 'no-store' });
            const body = res.ok ? await res.json() : null;
            if (!controller.signal.aborted && Array.isArray(body)) setter(body);
        } catch (error) {
            if (!controller.signal.aborted) console.error(`Failed to fetch ${path}:`, error);
        } finally {
            if (reads.current.get(path) === controller) {
                reads.current.delete(path);
                if (!silent) setLoading?.(false);
            }
        }
    };

    const fetchLoanApplications = (silent = false) => loadList<LoanApplicationItem>('/loan-applications?summary_only=true', setLoanApplications, setLoanApplicationsLoading, silent);
    const fetchRepayments = (silent = false) => loadList<RepaymentItem>('/repayments/me', setRepayments, setRepaymentsLoading, silent);
    const fetchDisbursements = (silent = false) => loadList<DisbursementItem>('/disbursements/me', setDisbursements, undefined, silent);
    const fetchNotifications = (silent = false) => loadList<NotificationItem>('/notifications/me', setNotifications, setNotificationsLoading, silent);
    const fetchTickets = (silent = false) => loadList<Ticket>('/tickets', setTickets, setTicketsLoading, silent);
    const lenderRead = useRef(0);
    const fetchRepaymentAccount = async () => {
        const version = ++lenderRead.current;
        try {
            const res = await authFetch('/lender/repayment-account');
            const details = res.ok ? await res.json() : null;
            if (version === lenderRead.current) setRepaymentAccount(details);
        } catch (error) {
            console.error('Failed to fetch /lender/repayment-account:', error);
        }
    };

    /** Documents across all of the user's applications, newest first. */
    const documentsRead = useRef(0);
    const fetchUserDocuments = async (apps: LoanApplicationItem[]) => {
        const version = ++documentsRead.current;
        if (!userDocuments.length) setUserDocumentsLoading(true);
        try {
            const lists = await Promise.all(apps.map(async (app) => {
                const res = await authFetch(`/documents/${app.id}`).catch(() => null);
                return res && res.ok ? asArray<KYCDocumentItem>(await res.json()) : [];
            }));
            if (version !== documentsRead.current) return;
            setUserDocuments(lists.flat().sort((a, b) => +new Date(b.uploaded_at) - +new Date(a.uploaded_at)));
        } catch (error) {
            console.error("Failed to fetch documents:", error);
        } finally {
            if (version === documentsRead.current) setUserDocumentsLoading(false);
        }
    };

    const fetchAccountData = async () => {
        setAccountLoading(true);
        try {
            const res = await authFetch('/user/me');
            if (res.status === 401) {
                handleLogout();
                return;
            }
            if (res.ok) {
                const data: AccountData = await res.json();
                setAccountData(data);
                setProfileData(prev => prev ? {
                    ...prev,
                    user: {
                        ...prev.user,
                        fullName: `${data.first_name || ''} ${data.last_name || ''}`.trim() || prev.user.fullName,
                        email: data.email || prev.user.email,
                        phone: data.mobile_number || prev.user.phone,
                        id: data.customer_id || prev.user.id,
                        createdAt: data.created_at || prev.user.createdAt,
                        accountStatus: data.kyc_verified ? 'kyc_verified' : 'kyc_pending',
                    }
                } : prev);
            }
        } catch (error) {
            console.error("Failed to fetch account:", error);
        } finally {
            setAccountLoading(false);
        }
    };

    const fetchActivityData = async (category: string) => {
        setActivityLoading(true);
        try {
            const endpoint = category === "all" ? "/activity" : category === "sessions" ? "/sessions" : `/activity/${category}`;
            const res = await authFetch(endpoint);
            const data = res.ok ? await res.json() : {};
            if (category === "sessions") setSessions(asArray<SessionItem>(data?.sessions));
            else setActivityData({ events: asArray<ActivityEvent>(data?.events), total_events: num(data?.total_events) });
        } catch (error) {
            console.error("Failed to fetch activity:", error);
        } finally {
            setActivityLoading(false);
        }
    };

    const terminateSession = guardAction(activeActions, "terminateSession", async (sessionId: string) => {
        try {
            await authFetch(`/sessions/${sessionId}`, { method: 'DELETE' });
            fetchActivityData("sessions");
        } catch (error) {
            console.error("Failed to terminate session:", error);
        }
    });

    // =========== ACCOUNT ACTIONS ===========
    const submitCredentialChange = guardAction(activeActions, "submitCredentialChange", async (path: string, body: object, success: string, fallback: string, reset: () => void) => {
        try {
            const res = await authFetch(path, { method: 'PUT', body: JSON.stringify(body) });
            if (res.ok) {
                setChangeSuccess(success);
                reset();
            } else {
                setChangeError(await errorDetail(res, fallback));
            }
        } catch {
            setChangeError('Network error - please try again');
        }
    });

    const handleChangePassword = () => {
        setChangeError('');
        setChangeSuccess('');
        if (passwordForm.new_password !== passwordForm.confirm) return setChangeError('New passwords do not match');
        if (passwordForm.new_password.length < 8) return setChangeError('Password must be at least 8 characters');
        submitCredentialChange('/user/password',
            { current_password: passwordForm.current, new_password: passwordForm.new_password },
            'Password changed successfully!', 'Failed to change password',
            () => setPasswordForm({ current: '', new_password: '', confirm: '' }));
    };

    const handleChangePin = () => {
        setChangeError('');
        setChangeSuccess('');
        if (pinForm.new_pin !== pinForm.confirm) return setChangeError('New PINs do not match');
        if (!/^\d{6}$/.test(pinForm.new_pin)) return setChangeError('PIN must be exactly 6 digits');
        submitCredentialChange('/user/pin',
            { current_pin: pinForm.current, new_pin: pinForm.new_pin },
            'PIN changed successfully!', 'Failed to change PIN',
            () => setPinForm({ current: '', new_pin: '', confirm: '' }));
    };

    const handleCreateTicket = guardAction(activeActions, "handleCreateTicket", async () => {
        if (!ticketForm.subject || !ticketForm.message) return;
        try {
            const res = await authFetch('/tickets', {
                method: 'POST',
                body: JSON.stringify({
                    subject: ticketForm.subject,
                    category: ticketForm.category,
                    priority: ticketForm.priority,
                    initial_message: ticketForm.message
                })
            });
            if (res.ok) {
                setShowTicketModal(false);
                setTicketForm({ subject: '', category: 'General', priority: 'Medium', message: '' });
                fetchTickets();
            }
        } catch (error) {
            console.error("Failed to create ticket:", error);
        }
    });

    // =========== LOAN APPLICATION ACTIONS ===========
    const deleteAssessment = guardAction(activeActions, "deleteAssessment", async (app: LoanApplicationItem) => {
        if (!app.can_delete || !confirm("Permanently delete assessment " + (app.tracking_id || app.id.slice(0,8)) +
            " and its documents? This cannot be undone. Audit history is retained.")) return;
        setDeletingLoan(app.id);
        setDeleteMessage("");
        try {
            const response = await authFetch("/loan-applications/" + encodeURIComponent(app.id), {method:"DELETE"});
            if (!response.ok) throw Error(await errorDetail(response, "Unable to delete this assessment."));
            setLoanApplications(rows => rows.filter(item => item.id !== app.id));
            if (advisorResult?.application_id === app.id) setAdvisorResult(null);
            if (selectedApplicationId === app.id) setSelectedApplicationId(null);
            if (kycApplicationRef.current === app.id) {
                kycApplicationRef.current = null;
                setBankForm(EMPTY_BANK_FORM);
                setSavedBankDetails(null);
                setKycStatus(null);
            }
            if (editingFrom?.application_id === app.id) {
                setEditingFrom(null);
                setLoanFormData(INITIAL_LOAN_FORM);
                changeIntake(emptyIntake);
            }
            const result = await response.json();
            setDeleteMessage(result.cleanup_pending
                ? "Application deleted. Some uploaded files could not be removed. Contact support."
                : "Application permanently deleted.");
        } catch (err) {
            setDeleteMessage((err as Error).message);
        } finally {
            setDeletingLoan(null);
            void fetchLoanApplications(true);
        }
    });

    const NUMERIC_FIELDS = ['age', 'experience', 'job_tenure', 'monthly_income', 'monthly_debt_payments', 'loan_amount', 'number_of_dependents', 'coapplicant_income', 'cibil_score'];

    const handleLoanFormChange = (field: string, value: string | number | boolean) => {
        if(field==="loan_purpose") changeIntake({...intake,details:{},debts:[],secured:false});
        if(field==="marital_status"&&value!=="Married"&&intake.spouse) changeIntake({...intake,role:"individual",spouse:false});
        if (NUMERIC_FIELDS.includes(field)) {
            // Block negative values but allow clearing the field
            if (value.toString().includes('-')) return;
            const numValue = Number(value);
            if (value !== '' && !isNaN(numValue) && numValue < 0) return;
        }
        setReviewed(false);
        setLoanFormData(prev => ({ ...prev, [field]: value }));
        setFormError('');
        // Changed details make a new submission attempt with a new key.
        loanSubmitKey.current = null;
    };

    const handleLoanSubmit = async () => {
        if (!reviewed || loanSubmitInFlight.current) return;
        loanSubmitInFlight.current = true;
        try {
            const f = loanFormData;
            if(!Object.keys(intake.details).length || Object.values(intake.details).some(v=>!v.trim())) return setFormError("Complete the funding details for your purpose.");
            if(f.loan_purpose==="DEBTCONSOLIDATION"&&!intake.debts.length) return setFormError("Add the debts you plan to consolidate.");
            if (!f.age || parseInt(f.age) < 18) return setFormError('Please enter a valid age (18+)');
            if (!f.monthly_income || parseFloat(f.monthly_income) <= 0) return setFormError('Please enter your monthly income');
            if (!f.loan_amount || parseFloat(f.loan_amount) <= 0) return setFormError('Please enter the loan amount');
            if (!f.cibil_score) return setFormError('Please enter your CIBIL score');
            const cibilScore = parseInt(f.cibil_score);
            if (isNaN(cibilScore) || cibilScore < 300 || cibilScore > 900) return setFormError('CIBIL score must be between 300 and 900');

            setIsSubmitting(true);
            setFormError('');
            setAdvisorResult(null);
            setKycStatus(null);

            // One key per submission attempt. When fetch fails without a response the key is
            // kept, so the retry returns the application the first request may have created.
            const idempotencyKey = loanSubmitKey.current ?? newIdempotencyKey();
            loanSubmitKey.current = idempotencyKey;
            const res = await authFetch('/loan-application?receipt_only=true', {
                method: 'POST',
                headers: { 'Idempotency-Key': idempotencyKey },
                body: JSON.stringify({
                    gender: f.gender,
                    age: parseInt(f.age),
                    employment_status: f.employment_status,
                    education_level: f.education_level,
                    experience: parseInt(f.experience) || 0,
                    job_tenure: parseInt(f.job_tenure) || 0,
                    monthly_income: parseFloat(f.monthly_income),
                    monthly_debt_payments: parseFloat(f.monthly_debt_payments) || 0,
                    loan_amount: parseFloat(f.loan_amount),
                    loan_duration: f.loan_duration,
                    loan_purpose: f.loan_purpose,
                    marital_status: f.marital_status,
                    number_of_dependents: f.number_of_dependents,
                    home_ownership_status: f.home_ownership_status,
                    property_area: f.property_area,
                    intake,
                    joint_requested: intake.role==="co-applicant",
                    cibil_score: cibilScore,
                    previous_loan_defaults: f.previous_loan_defaults
                })
            });
            if (!res.ok) {
                if ([408, 429, 502, 503, 504].includes(res.status)) {
                    const delay = Number(res.headers.get("Retry-After")) || 5;
                    throw new Error(`Submission unconfirmed. Wait ${delay} seconds and retry with the same details.`);
                }
                if (res.status < 500) loanSubmitKey.current = null;
                if (res.status === 401) throw new Error('Session expired. Please log in again.');
                if (res.status===422) {
                    const problem=await res.json();
                    throw new Error(problem.errors?.[0]?.msg || problem.detail || "Check your application details.");
                }
                throw new Error(await errorDetail(res, 'Application could not be submitted'));
            }
            const result = await res.json();
            loanSubmitKey.current = null; // the application exists: the next submission is a new attempt
            setHasSavedDraft(false);
            setDraftStatus("");
            setEditingFrom(null);
            setAssessmentPage("Prediction");
            setCopyError("");
            setAdvisorResult({
                application_id: result.id,
                tracking_id: result.tracking_id || result.id.slice(0, 8).toUpperCase(),
                decision: result.decision,
            });
            setReviewed(false);
            setLoanFormData(INITIAL_LOAN_FORM);
            setDraftStatus("");
            setIntake(emptyIntake);

        } catch (error) {
            setFormError((error as Error).message || 'Could not confirm submission. Retry without changing the details.');
        } finally {
            loanSubmitInFlight.current = false;
            setIsSubmitting(false);
        }
    };

    const handleDownloadAgreement = async (appId: string) => {
        if (!appId) return;
        try {
            const res = await authFetch(`/kyc/${appId}/agreement/download`);
            if (!res.ok) {
                throw new Error(await errorDetail(res, 'The official agreement could not be downloaded.'));
            }
            const blob = await res.blob();
            if (blob.size === 0) {
                throw new Error('The agreement PDF was empty. Please try again.');
            }
            downloadBlob(blob, `LoanAgreement_${appId.slice(0, 8)}.pdf`);
        } catch (err) {
            console.error("Download error:", err);
            alert(err instanceof Error ? err.message : "Failed to download agreement. Please try again.");
        }
    };

    // =========== KYC ACTIONS ===========
    const loadingKyc = useRef(false);
    const kycReadFailed = useRef(false);
    const kycRead = useRef(0);
    const agreementRead = useRef(0);
    const resetKycFor = (appId: string) => {
        if (kycApplicationRef.current === appId) return;
        kycApplicationRef.current = appId;
        setDocumentNumbers({});
        setShowPreviousDocs(false);
        setPreviousDocuments([]);
        setAgreement(null);
        setAgreementConsent(false);
        setSignaturePng(null);
        setSavedBankDetails(null);
        setEditingBank(false);
        setBankUnavailable(false);
        setBankForm(EMPTY_BANK_FORM);
        setKycSuccess('');
        setKycError('');
        setKycStatus(null);
        setKycStep(1);
    };

    const fetchKycStatus = async (appId: string, silent = false) => {
        if (kycApplicationRef.current !== appId) return;
        if (silent && (loadingKyc.current || signingInFlightRef.current)) return;
        loadingKyc.current = true;
        const version = ++kycRead.current;
        const current = () => kycApplicationRef.current === appId && version === kycRead.current;
        if (!silent) setKycLoading(true);
        try {
            const res = await authFetch(`/kyc/${appId}/status`);
            if (res.ok) {
                const data: KYCStatus = await res.json();
                if (!current()) return;
                data.documents = asArray<KYCDocumentItem>(data.documents);
                setKycStatus(data);
                if (!silent || kycReadFailed.current) setKycError('');
                kycReadFailed.current = false;
                let readyForReview = false;
                try {
                    const bankRes = await authFetch(`/kyc/${appId}/bank-details`);
                    if (bankRes.ok) {
                        const bankJson = await bankRes.json();
                        const bank = bankJson?.bank_details;
                        readyForReview = !bank?.requires_reentry && !!bank?.proof_document_id &&
                            ["PRELIMINARY", "VERIFIED"].includes(bank.verification_status);
                        if (current()) {
                            setBankUnavailable(false);
                            setSavedBankDetails(bank ?? null);
                        }
                    } else throw Error("Bank details unavailable");
                } catch {
                    if (current()) setBankUnavailable(true);
                    return;
                }
                if (!current()) return;
                // The agreement GET issues a contract. Only fetch on explicit customer action.
                if (data.step_2_bank_details !== 'COMPLETED' || !data.can_proceed_to_bank ||
                    (data.offer_required && !data.offer_accepted)) {
                    ++agreementRead.current;
                    setAgreement(null);
                    setAgreementConsent(false);
                    setSignaturePng(null);
                }
                if (!data.can_proceed_to_bank) setKycStep(1);
                else if (silent && !bankUnavailable && !data.review_submitted && (kycStep === 1 || kycStep === 2) && kycStatus?.can_proceed_to_bank) return;
                else if (data.step_3_agreement === 'COMPLETED') setKycStep(4);
                else if (readyForReview) setKycStep(3);
                else if (data.step_2_bank_details !== 'COMPLETED') setKycStep(2);
                else setKycStep(3);
            } else if (res.status === 403 || res.status === 404) {
                if (!current()) return;
                const reason = await errorDetail(res, 'This application is no longer eligible for verification.');
                if (!current()) return;
                kycReadFailed.current = true;
                setKycStatus(null);
                setKycError(reason);
            } else {
                // Any other failure must set an error, otherwise the auto-fetch would retry forever
                if (!current()) return;
                if (silent) return;
                const reason = await errorDetail(res, 'Unable to fetch KYC status. Please try again.');
                if (!current()) return;
                kycReadFailed.current = true;
                setKycStatus(null);
                setKycError(reason);
            }
        } catch (error) {
            console.error("KYC fetch error:", error);
            if (!current()) return;
            if (silent) return;
            kycReadFailed.current = true;
            setKycError('Unable to fetch KYC status. Please try again.');
            setKycStatus(null);
        } finally {
            if (current()) { loadingKyc.current = false; setKycLoading(false); }
        }
    };

    const uploadDocument = guardAction(activeActions, (appId: string, docType: string, _category: string, _file: File) => "upload:"+appId+":"+docType, async (appId: string, docType: string, docCategory: string, file: File, input?: HTMLInputElement, replaceId?: string) => {
        if (input) input.value = '';
        setKycError('');
        setKycSuccess('');
        if (file.size > 5 * 1024 * 1024) return setKycError('File size must be less than 5MB');
        if (!['application/pdf', 'image/jpeg', 'image/jpg', 'image/png'].includes(file.type)) return setKycError('File must be PDF, JPG, or PNG');
        if (!getToken()) return setKycError('You must be logged in to upload documents');

        const formData = new FormData();
        formData.append('file', file);
        formData.append('document_type', docType);
        formData.append('document_category', docCategory);
        if (replaceId) formData.append('replace_id', replaceId);
        try {
            const res = await authFetch(`/kyc/${appId}/documents`, { method: 'POST', body: formData });
            if (res.ok) {
                const result = await res.json();
                setKycSuccess(docCategory === "CANCELLED_CHEQUE" ? "Cancelled cheque saved." : `${docCategory.replace(/_/g, " ")} uploaded successfully. Total documents uploaded: ${result.total_uploaded}.`);
                if (replaceId) setKycSuccess("File replaced. The new document is awaiting verification.");
                await fetchKycStatus(appId, true);
            } else {
                setKycError(await errorDetail(res, 'Upload failed'));
            }
        } catch (error) {
            console.error('Upload exception:', error);
            setKycError('Network error uploading document');
        } finally {
            if (input) input.value = '';
        }
    });

    const deleteDocument = guardAction(activeActions, "deleteDocument", async (appId: string, documentId: string) => {
        setKycError('');
        setKycSuccess('');
        try {
            const res = await authFetch(`/kyc/${appId}/documents/${documentId}`, { method: 'DELETE' });
            if (res.ok) {
                setKycSuccess('File removed from this application.');
                await fetchKycStatus(appId, true);
            } else {
                setKycError(await errorDetail(res, 'Failed to delete document'));
            }
        } catch {
            setKycError('Network error deleting document');
        }
    });

    const fetchPreviousDocuments = async (excludeApplicationId?: string) => {
        try {
            const query = excludeApplicationId ? `?exclude_application_id=${encodeURIComponent(excludeApplicationId)}` : '';
            const res = await authFetch(`/kyc/user-verified-documents${query}`);
            if (res.ok) {
                const docs = asArray<ReusableDocument>((await res.json())?.reusable_documents);
                if (excludeApplicationId && kycApplicationRef.current !== excludeApplicationId) return [];
                setPreviousDocuments(docs);
                return docs;
            }
        } catch (error) {
            console.error('Error fetching previous documents:', error);
        }
        return [];
    };

    const linkPreviousDocument = guardAction(activeActions, "linkPreviousDocument", async (appId: string, sourceDocumentId: string) => {
        try {
            const res = await authFetch(`/kyc/${appId}/link-previous-document`, {
                method: 'POST',
                body: JSON.stringify({ source_document_id: sourceDocumentId })
            });
            if (res.ok) {
                const result = await res.json();
                setKycSuccess(`${result.document_type} linked successfully! (${result.total_uploaded} documents uploaded)`);
                fetchKycStatus(appId);
                setShowPreviousDocs(false);
            } else {
                setKycError(await errorDetail(res, 'Failed to link document'));
            }
        } catch {
            setKycError('Network error linking document');
        }
    });

    const submitBankDetails = guardAction(activeActions, "submitBankDetails", async (appId: string) => {
        setKycError('');
        setKycSuccess('');
        if (bankForm.account_number !== bankForm.confirm_account_number) return setKycError('Account numbers do not match');
        try {
            const res = await authFetch(`/kyc/${appId}/bank-details`, { method: 'POST', body: JSON.stringify(bankForm) });
            if (res.ok) {
                const result = await res.json();
                await fetchKycStatus(appId);
                if (kycApplicationRef.current !== appId) return;
                if ((result.verification_status === 'PRELIMINARY' || result.is_verified) && !result.requires_reentry) {
                    setEditingBank(false);
                    setBankForm(EMPTY_BANK_FORM);
                    setKycSuccess(result.is_verified ? 'Bank account verified.' : 'Bank details saved.');
                } else {
                    setKycSuccess('');
                    setKycError(result.verification_reason || result.message || 'Bank verification failed. Please correct your details.');
                    setKycStep(2);
                }
            } else {
                setKycError(await errorDetail(res, 'Submission failed'));
            }
        } catch {
            setKycError('Network error submitting bank details');
        }
    });

    const fetchAgreement = async (appId: string) => {
        if (kycApplicationRef.current !== appId) return;
        const version = ++agreementRead.current;
        const current = () => kycApplicationRef.current === appId && agreementRead.current === version;
        try {
            const res = await authFetch(`/kyc/${appId}/agreement`);
            if (res.ok) {
                const data = await res.json();
                if (!current()) return;
                setAgreement(data?.agreement ?? null);
                setKycError('');
            } else {
                const reason = await errorDetail(res, 'Unable to load the loan agreement. Please try again.');
                if (current()) {
                    if (reason.includes("Awaiting final verification")) {
                        setKycError("");
                        await fetchKycStatus(appId);
                    } else setKycError(reason);
                }
            }
        } catch (error) {
            if (!current()) return;
            console.error("Agreement fetch error:", error);
            setKycError("Unable to load the loan agreement. Please try again.");
        }
    };

    const signAgreement = async (appId: string) => {
        if (signingInFlightRef.current) return;
        setKycError('');
        if (!agreementConsent) return setKycError('You must accept the terms to proceed');
        if (!signaturePng) return setKycError('Please draw your signature in the signature pad');

        signingInFlightRef.current = true;
        setSigningInProgress(true);
        try {
            const res = await authFetch(`/kyc/${appId}/agreement/sign`, {
                method: 'POST',
                body: JSON.stringify({
                    consent_checkbox: true,
                    consent_text_acknowledged: agreement?.consent_statement || `I, the borrower, have read and agree to all terms and conditions of this loan agreement. Signed on ${new Date().toISOString()}.`,
                    signature_png: signaturePng,
                    signature_timestamp: new Date().toISOString()
                })
            });
            if (res.ok) {
                setKycSuccess('Agreement signed and authenticated successfully!');
                setSignaturePng(null);
                setAgreementConsent(false);
                await fetchKycStatus(appId);
                await fetchAgreement(appId);
                setTimeout(() => setKycSuccess(''), 5000);
            } else {
                setKycError(await errorDetail(res, 'Signing failed'));
            }
        } catch {
            setKycError('Network error signing agreement');
        } finally {
            signingInFlightRef.current = false;
            setSigningInProgress(false);
        }
    };

    const completeKyc = guardAction(activeActions, "completeKyc", async (appId: string) => {
        setKycError('');
        try {
            const res = await authFetch(`/kyc/${appId}/complete`, { method: 'POST' });
            if (res.ok) {
                setKycSuccess('KYC completed! Your verification is complete and ready for disbursement.');
                fetchKycStatus(appId);
            } else {
                setKycError(await errorDetail(res, 'Completion failed'));
            }
        } catch {
            setKycError('Network error completing KYC');
        }
    });

    // =========== DERIVED DATA (from real API data) ===========
    const stages = new Map(loanApplications.map(loan => [loan.id, loan.lifecycle_status || loan.decision]));
    const hasPayout = Array.from(stages.values()).some(stage => ["DISBURSED", "REPAYING", "CLOSED"].includes(stage));
    const repayments = scheduleRows.filter(row => ["DISBURSED", "REPAYING", "CLOSED"].includes(stages.get(row.application_id) || ""));
    const unpaidRepayments = repayments
        .filter(r => ["DISBURSED", "REPAYING"].includes(stages.get(r.application_id) || "") &&
            ["DUE", "OVERDUE"].includes(r.payment_status) && !r.payment_amount && Number(r.emi_amount) > 0)
        .sort((a, b) => +new Date(a.due_date) - +new Date(b.due_date) || a.emi_number - b.emi_number);
    const nextDueEmi = unpaidRepayments[0] || null;
    const activeLoan = loanApplications.find(l => ["DISBURSED", "REPAYING"].includes(stages.get(l.id) || "")) || null;
    const activeLoanUnpaid = activeLoan ? unpaidRepayments.filter(r => r.application_id === activeLoan.id) : [];
    const activeLoanHasSchedule = !!activeLoan && repayments.some(r => r.application_id === activeLoan.id);
    const activeLoanOutstanding = activeLoan
        ? (activeLoanHasSchedule ? activeLoanUnpaid.reduce((sum, r) => sum + num(r.emi_amount), 0) : activeLoan.loan_amount)
        : 0;
    const activeLoanNextEmi = activeLoanUnpaid[0] || null;

    // =========== PAYMENT GATEWAY ===========
    const [paymentTarget, setPaymentTarget] = useState<RepaymentItem | null>(null);
    const handlePayNow = () => {
        if (!nextDueEmi?.simulation_enabled) {
            alert('No pending EMI to pay.');
            return;
        }
        setPaymentTarget(nextDueEmi);
        setShowPaymentGateway(true);
        setPaymentStep('method');
        setPaymentMethod(null);
        setPaymentResult(null);
    };

    const processPayment = guardAction(activeActions, "processPayment", async () => {
        if (!nextDueEmi?.simulation_enabled || !paymentTarget || paymentTarget.id !== nextDueEmi?.id || paymentTarget.emi_amount !== nextDueEmi?.emi_amount) {
            closePaymentGateway();
            alert('Your payment schedule changed. Review the updated instalment before paying.');
            return;
        }
        const emi = paymentTarget;
        const reference = `SIM-${emi.id}`;
        const methodCode = { card: 'CARD', upi: 'UPI', netbanking: 'NETBANKING', wallet: 'WALLET' }[paymentMethod || 'upi'];
        setPaymentStep('processing');
        try {
            const res = await authFetch('/repayments', {
                method: 'POST',
                body: JSON.stringify({
                    application_id: emi.application_id,
                    emi_number: emi.emi_number,
                    amount: emi.emi_amount,
                    payment_method: methodCode,
                    payment_reference: reference
                })
            });
            if (!res.ok) {
                alert(`Payment Failed: ${await errorDetail(res, 'Unknown error')}`);
                setPaymentStep('details');
                return;
            }
            const data = await res.json().catch(() => ({}));
            setPaymentResult({ amount: num(data.amount) || emi.emi_amount, reference: data.payment_reference || reference });
            setPaymentStep('success');
            fetchRepayments();
            fetchLoanApplications();
        } catch (error) {
            console.error("Payment error:", error);
            alert("Payment error occurred.");
            setPaymentStep('details');
        }
    });

    const closePaymentGateway = () => {
        setPaymentTarget(null);
        setShowPaymentGateway(false);
        setPaymentStep('method');
        setPaymentMethod(null);
    };

    // =========== EFFECTS ===========
    // Authentication guard
    useEffect(() => {
        const accessToken = getToken();
        const userId = localStorage.getItem("user_id") || sessionStorage.getItem("user_id");
        const customerId = localStorage.getItem("customer_id") || sessionStorage.getItem("customer_id");
        if (!accessToken || (!userId && !customerId)) {
            setIsAuthenticated(false);
            navigate(location.search === "?section=apply" ? "/login?next=apply" : "/login", { replace: true });
            return;
        }
        const storedName = localStorage.getItem("first_name") || sessionStorage.getItem("first_name");
        setProfileData(buildInitialProfile(customerId || userId || '', storedName || 'Customer'));
        setIsAuthenticated(true);
    }, [navigate]);

    // A different session in another tab must never populate this dashboard.
    useEffect(() => {
        const session = getToken();
        const checkSession = () => {
            if (getToken() !== session) window.location.reload();
        };
        window.addEventListener("storage", checkSession);
        return () => window.removeEventListener("storage", checkSession);
    }, []);

    // Responsive sidebar
    useEffect(() => {
        const checkMobile = () => {
            const mobile = window.innerWidth < 1024;
            setIsMobile(mobile);
            setSidebarOpen(!mobile);
        };
        checkMobile();
        window.addEventListener("resize", checkMobile);
        return () => window.removeEventListener("resize", checkMobile);
    }, []);

    // Account details populate the profile header everywhere
    useEffect(() => {
        if (isAuthenticated) fetchAccountData();
    }, [isAuthenticated]);

    useEffect(() => {
        if (!isAuthenticated) return;
        authFetch("/loan-draft", { cache: "no-store" })
            .then((response) => response.ok ? response.json() : null)
            .then((draft) => setHasSavedDraft(!!draft))
            .catch(() => setHasSavedDraft(false));
    }, [isAuthenticated]);

    // Keep visible views in sync across independent admin/customer origins.
    // Quiet reads preserve forms and do not open a report or generate an agreement.
    const receiptId = advisorResult?.application_id;
    const [security, setSecurity] = useState<{id:string; secured:boolean}>();
    const [recordTab, setRecordTab] = useState("Application");
    const managedLoan = loanApplications.find(item => item.id === receiptId)?.underwriting;
    useEffect(() => {
        if (!receiptId || managedLoan === false) return;
        const controller = new AbortController();
        void authFetch("/underwriting/" + encodeURIComponent(receiptId), {signal:controller.signal, cache:"no-store"})
            .then(async response => {
                if (!response.ok) return;
                const data = await response.json();
                if (!controller.signal.aborted && typeof data.secured === "boolean")
                    setSecurity({id:receiptId, secured:data.secured || data.policy.collateral || Object.keys(data.assets).length > 0});
            }).catch(() => { /* Keep the step accessible if the case cannot be loaded. */ });
        return () => controller.abort();
    }, [receiptId, managedLoan]);
    const selectedLoan = loanApplications.find(item => item.id === selectedApplicationId);
    const verificationOpen = !!selectedApplicationId && (!selectedLoan || canVerify(selectedLoan));
    useEffect(() => {
        if (!isAuthenticated) return;
        const refresh = (silent: boolean) => {
            if (silent && (document.hidden || !getToken())) return;
            switch (activeSection) {
                case "home":
                    fetchNotifications(silent);
                    fetchLoanApplications(silent);
                    fetchRepayments(silent);
                    break;
                case "loans":
                    fetchLoanApplications(silent);
                    fetchDisbursements(silent);
                    fetchRepaymentAccount();
                    if (silent) setRevision(n => n + 1);
                    break;
                case "repayments":
                    fetchRepayments(silent);
                    fetchLoanApplications(silent);
                    break;
                case "apply":
                    if (receiptId || selectedApplicationId) fetchLoanApplications(silent);
                    if (silent && verificationOpen && selectedApplicationId) fetchKycStatus(selectedApplicationId, true);
                    break;
                case "notifications":
                    fetchNotifications(silent);
                    break;
                case "documents":
                    fetchLoanApplications(silent);
                    break;
                case "support":
                    fetchTickets(silent);
                    break;
            }
        };
        refresh(false);
        let lastRefresh = 0;
        const sync = () => {
            if (document.hidden || Date.now() - lastRefresh < 1000) return;
            lastRefresh = Date.now();
            refresh(true);
        };
        const timer = window.setInterval(sync, 15000);
        window.addEventListener("focus", sync);
        window.addEventListener("online", sync);
        document.addEventListener("visibilitychange", sync);
        return () => {
            window.clearInterval(timer);
            window.removeEventListener("focus", sync);
            window.removeEventListener("online", sync);
            document.removeEventListener("visibilitychange", sync);
        };
    }, [activeSection, isAuthenticated, receiptId, selectedApplicationId, verificationOpen, kycStep, kycStatus?.can_proceed_to_bank, bankUnavailable]);

    // Documents are listed per application, so reload them when the application list changes
    useEffect(() => {
        if (activeSection === "documents") fetchUserDocuments(loanApplications);
    }, [activeSection, loanApplications]);

    useEffect(() => {
        if (activeSection === "security" && securitySubSection === "security") fetchActivityData("sessions");
    }, [activeSection, securitySubSection]);

    useEffect(() => {
        if (activeSection === "activity") fetchActivityData(activityTab);
    }, [activeSection, activityTab]);

    // KYC opened from "My Loans": load its status once (errors stop the retry)
    useEffect(() => {
        if (activeSection === 'apply' && verificationOpen && selectedApplicationId && !kycStatus && !kycLoading && !kycError) {
            fetchKycStatus(selectedApplicationId);
        }
    }, [activeSection, selectedApplicationId, verificationOpen, kycStatus, kycLoading, kycError]);

    const handleLogout = endCustomerSession;

    const handleSectionChange = (key: SectionKey) => {
        // Opening "Apply for Loan" from the menu starts from the form, not a stale KYC screen
        if (key === "apply") {
            setAdvisorResult(null);
            setSelectedApplicationId(null);
            setKycStatus(null);
            setKycError('');
        }
        setActiveSection(key);
        if (isMobile) setSidebarOpen(false);
    };

    const openKycFor = (applicationId: string) => {
        const app = loanApplications.find(item => item.id === applicationId);
        if (app) setAdvisorResult({application_id: app.id, tracking_id: app.tracking_id || app.id.slice(0,8), decision: app.decision});
        setAssessmentPage("KYC & bank");
        resetKycFor(applicationId);
        setKycLoading(false);
        setKycStatus(null);
        setKycError('');
        setSelectedApplicationId(applicationId);
        setActiveSection('apply');
    };

    const showAssessment = (result: LoanAdvisorResult, page: LoanTab = "Prediction") => {
        setSelectedApplicationId(null);
        setKycStatus(null);
        setAssessmentPage(page);
        setAdvisorResult(result);
        setEditingFrom(null);
        setCopyError("");
        setActiveSection("apply");
    };
    const openSavedAssessment = (app: LoanApplicationItem, page: LoanTab = "Prediction") =>
        showAssessment({application_id: app.id, tracking_id: app.tracking_id || app.id.slice(0,8), decision: app.decision}, page);
    const copyAssessment = guardAction(activeActions, "copyAssessment", async (result: LoanAdvisorResult) => {
        setCopyError("");
        try {
            const response = await authFetch("/my-loans/" + encodeURIComponent(result.application_id), {cache: "no-store"});
            if (!response.ok) throw Error();
            const snapshot = await response.json();
            if (!snapshot.form) throw Error();
            const form = Object.fromEntries(Object.entries(INITIAL_LOAN_FORM).map(([key, initial]) => {
                const value = snapshot.form[key] ?? initial;
                return [key, typeof initial === "string" ? String(value) : value];
            })) as typeof INITIAL_LOAN_FORM;
            setLoanFormData(form);
            changeIntake({...emptyIntake, ...snapshot.original});
            setSelectedApplicationId(null);
            setEditingFrom(result);
            setDraftStatus("");
            setFormError("");
            setAdvisorResult(null);
        } catch {
            setCopyError("Could not open the saved inputs. Please try again.");
        }
    });
    useEffect(() => {
        if (activeSection === "apply") document.getElementById("loan-workflow")?.scrollIntoView?.({block: "start"});
    }, [activeSection, receiptId, assessmentPage, selectedApplicationId, kycStep]);

    const getRealSecurityData = () => {
        if (sessions.length === 0) return profileData!.security;
        const sorted = [...sessions].sort((a, b) => +new Date(b.started_at) - +new Date(a.started_at));
        const latest = sorted[0];
        return {
            lastLogin: latest.started_at,
            lastLoginDevice: { browser: latest.browser || "Unknown", os: latest.os || "Unknown", location: latest.location || "Unknown" },
            otpLoginEnabled: false,
            activeSessions: sorted.map((s, index) => ({
                id: s.id,
                device: `${s.browser || 'Unknown'} on ${s.os || 'Unknown'}`,
                location: s.location || "Unknown",
                lastActive: s.last_activity || s.started_at,
                isCurrent: index === 0
            }))
        };
    };

    const getRealConsentData = () => {
        if (!accountData) return profileData!.consents;
        const acceptedAt = accountData.created_at || new Date().toISOString();
        return ([
            [accountData.terms_consent, "terms-1", "v2.1", "Terms of Service", "terms"],
            [accountData.privacy_consent, "privacy-1", "v1.8", "Privacy Policy", "privacy"],
            [accountData.data_consent, "credit-1", "v1.0", "Credit Bureau Data Access", "credit_bureau"],
        ] as const)
            .filter(([given]) => given)
            .map(([, id, version, purpose, consentType]) => ({ id, version, purpose, acceptedAt, consentType }));
    };

    // Loading state
    if (isAuthenticated === null) {
        return (
            <div className="min-h-screen bg-gray-900 flex items-center justify-center">
                <div className="text-white text-lg">Loading...</div>
            </div>
        );
    }

    if (!isAuthenticated || !profileData) {
        return null;
    }

    // =========== SECTION RENDERERS ===========

    // HOME SECTION - Main Dashboard
    const renderHomeSection = () => {
        const paidPercent = activeLoan && activeLoan.loan_amount > 0
            ? Math.min(100, Math.max(0, ((activeLoan.loan_amount - activeLoanOutstanding) / activeLoan.loan_amount) * 100))
            : 0;

        // Alerts derived from the user's real repayments and applications
        const today = new Date();
        const alerts: { id: string; type: 'warning' | 'info' | 'success'; message: string; action?: string; onAction?: () => void }[] = [];
        unpaidRepayments.forEach((r) => {
            const days = Math.ceil((+new Date(r.due_date) - +today) / 86400000);
            if (r.payment_status === 'OVERDUE' || days < 0) {
                alerts.push({ id: `od-${r.id}`, type: 'warning', message: `EMI #${r.emi_number} is overdue (${formatCurrency(r.emi_amount)})`, action: 'View schedule', onAction: () => setActiveSection('repayments') });
            } else if (days <= 7) {
                alerts.push({ id: `due-${r.id}`, type: 'warning', message: `EMI due in ${days} day${days === 1 ? '' : 's'}`, action: 'View schedule', onAction: () => setActiveSection('repayments') });
            }
        });
        loanApplications
            .filter(a => a.decision === 'APPROVED' && a.kyc_status !== 'COMPLETED')
            .forEach(a => alerts.push({ id: `kyc-${a.id}`, type: 'info', message: `Complete KYC for application ${a.tracking_id || a.id.slice(0, 8)}`, action: 'View', onAction: () => openKycFor(a.id) }));
        if (accountData?.kyc_verified) alerts.push({ id: 'kyc-verified', type: 'success', message: 'KYC verification complete' });

        return (
        <div className="space-y-6">
            {/* Welcome Banner */}
            <div className="p-6 bg-gradient-to-r from-teal-500/20 to-blue-500/20 rounded-2xl border border-teal-500/30">
                <div className="flex items-center justify-between">
                    <div>
                        <h2 className="text-2xl font-bold text-white">Welcome back, {profileData.user.fullName.split(' ')[0]}!</h2>
                        <p className="text-gray-300 mt-1">Here's your financial overview</p>
                    </div>
                    <div className="hidden md:flex items-center gap-2 px-4 py-2 bg-teal-500/20 rounded-full">
                        <CheckCircle className="w-4 h-4 text-teal-400" />
                        <span className="text-teal-400 text-sm font-medium">Account Active</span>
                    </div>
                </div>
            </div>

            {/* Main Grid */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                {/* Active Loan Summary */}
                <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                    <div className="flex items-center justify-between mb-4">
                        <h3 className="text-lg font-semibold text-white flex items-center gap-2">
                            <Wallet className="w-5 h-5 text-teal-400" />
                            Active Loan
                        </h3>
                        {activeLoan && <span className="text-xs text-gray-400">{activeLoan.tracking_id || activeLoan.id.slice(0, 8)}</span>}
                    </div>
                    {activeLoan ? (
                        <div className="space-y-4">
                            <div className="flex justify-between items-center">
                                <span className="text-gray-400">Sanctioned Amount</span>
                                <span className="text-white font-semibold">{formatCurrency(activeLoan.loan_amount)}</span>
                            </div>
                            <div className="flex justify-between items-center">
                                <span className="text-gray-400">Outstanding</span>
                                <span className="text-yellow-400 font-semibold">{formatCurrency(activeLoanOutstanding)}</span>
                            </div>
                            <div className="h-2 bg-gray-700 rounded-full overflow-hidden">
                                <div className="h-full bg-gradient-to-r from-teal-500 to-teal-400 rounded-full" style={{ width: `${paidPercent}%` }} />
                            </div>
                            <div className="pt-2 border-t border-white/10">
                                <div className="flex justify-between items-center">
                                    <div>
                                        <p className="text-gray-400 text-sm">Next EMI</p>
                                        <p className="text-white font-bold text-lg">{activeLoanNextEmi ? formatCurrency(activeLoanNextEmi.emi_amount) : '-'}</p>
                                    </div>
                                    <div className="text-right">
                                        <p className="text-gray-400 text-sm">Due Date</p>
                                        <p className="text-teal-400 font-medium flex items-center gap-1">
                                            <Calendar className="w-4 h-4" />
                                            {activeLoanNextEmi ? new Date(activeLoanNextEmi.due_date).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' }) : '-'}
                                        </p>
                                    </div>
                                </div>
                            </div>
                        </div>
                    ) : (
                        <p className="text-gray-400 text-sm">No active loan yet. Disbursed loans will appear here.</p>
                    )}
                </div>

                <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                    <h3 className="text-lg font-semibold text-white mb-3">Private loan estimate</h3>
                    <p className="text-gray-300 mb-5">Plan costs, test a joint budget and save a report without applying.</p>
                    <a href="/estimate" className="inline-flex items-center gap-2 text-teal-300">Plan my payments <ArrowUpRight className="w-4 h-4"/></a>
                    <a className="block mt-3 text-teal-300" href="/schemes">Find schemes and track subsidies →</a>
                </div>
                <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                    <h3 className="text-lg font-semibold text-white mb-3">Applications</h3>
                    <p className="text-gray-300 mb-5">Open an application to see its status or request the estimate and report.</p>
                    <button onClick={() => handleSectionChange("loans")} className="block text-teal-300">My applications →</button>
                    <button onClick={() => handleSectionChange("apply")} className="block mt-3 text-teal-300">Start application →</button>
                </div>

                <Invitations request={authFetch}/>
                <JointReview request={authFetch} />
                {/* Alerts Panel */}
                <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                    <div className="flex items-center justify-between mb-4">
                        <h3 className="text-lg font-semibold text-white flex items-center gap-2">
                            <Bell className="w-5 h-5 text-teal-400" />
                            Alerts & Notifications
                        </h3>
                    </div>
                    <div className="space-y-3">
                        {alerts.map((alert) => (
                            <div
                                key={alert.id}
                                className={`p-4 rounded-xl border flex items-center justify-between ${alert.type === 'warning'
                                    ? 'bg-yellow-500/10 border-yellow-500/30'
                                    : alert.type === 'success'
                                        ? 'bg-green-500/10 border-green-500/30'
                                        : 'bg-blue-500/10 border-blue-500/30'
                                    }`}
                            >
                                <div className="flex items-center gap-3">
                                    {alert.type === 'warning' && <AlertCircle className="w-5 h-5 text-yellow-400" />}
                                    {alert.type === 'success' && <CheckCircle className="w-5 h-5 text-green-400" />}
                                    {alert.type === 'info' && <Clock className="w-5 h-5 text-blue-400" />}
                                    <span className="text-white text-sm">{alert.message}</span>
                                </div>
                                {alert.action && (
                                    <button onClick={alert.onAction} className="text-teal-400 text-sm font-medium hover:text-teal-300 transition">
                                        {alert.action}
                                    </button>
                                )}
                            </div>
                        ))}
                        {/* Real Notifications from Admin */}
                        {notifications.slice(0, 3).map((notif) => {
                            const trigger = notif.trigger || '';
                            return (
                                <div
                                    key={notif.id}
                                    className={`p-4 rounded-xl border flex items-center justify-between ${trigger.includes('overdue') ? 'bg-red-500/10 border-red-500/30' :
                                        trigger.includes('due') ? 'bg-yellow-500/10 border-yellow-500/30' :
                                            trigger.includes('disburs') ? 'bg-green-500/10 border-green-500/30' :
                                                'bg-blue-500/10 border-blue-500/30'
                                        }`}
                                >
                                    <div className="flex items-center gap-3">
                                        {trigger.includes('overdue') && <AlertCircle className="w-5 h-5 text-red-400" />}
                                        {trigger.includes('due') && !trigger.includes('overdue') && <Clock className="w-5 h-5 text-yellow-400" />}
                                        {trigger.includes('disburs') && <CheckCircle className="w-5 h-5 text-green-400" />}
                                        {!trigger.includes('due') && !trigger.includes('disburs') && <Bell className="w-5 h-5 text-blue-400" />}
                                        <div>
                                            <span className="text-white text-sm">{notif.message}</span>
                                            <p className="text-xs text-gray-500">{new Date(notif.sent_at).toLocaleDateString()}</p>
                                        </div>
                                    </div>
                                </div>
                            );
                        })}
                        {alerts.length === 0 && notifications.length === 0 && (
                            <p className="text-gray-400 text-sm">No alerts right now. You're all caught up!</p>
                        )}
                    </div>
                </div>
            </div>
        </div>
        );
    };

    // MY LOANS SECTION
    const renderLoansSection = () => {
        // Data is loaded by the section effect; fetching here during render looped forever when the list was empty
        const drafts = loanApplications.filter(app => app.can_delete);
        const records = loanApplications.filter(app => !app.can_delete);
        const viewingRecords = showRecords ?? (!drafts.length && !hasSavedDraft && records.length > 0);
        const visibleLoans = viewingRecords ? records : drafts;
        return (
            <div className="space-y-6">
                <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                    <h3 className="text-xl font-semibold text-white mb-6">My Loans</h3>
                    <div className="mb-5 flex flex-wrap gap-2 rounded-xl bg-slate-950/60 p-1">
                        {[false, true].map(record => <button key={String(record)} type="button"
                            aria-pressed={viewingRecords === record}
                            onClick={() => { setShowRecords(record); setDeleteMessage(""); }}
                            className={`flex-1 rounded-lg px-4 py-3 text-sm font-semibold ${viewingRecords === record ? "bg-teal-300 text-slate-950" : "text-slate-300 hover:bg-slate-800"}`}>
                            {record ? "Loan records" : "Unfinished applications"} ({record ? records.length : drafts.length + Number(!!hasSavedDraft)})
                        </button>)}
                    </div>
                    {deleteMessage && <p role="status" className="mb-4 text-sm text-slate-200">{deleteMessage}</p>}
                    {!viewingRecords && hasSavedDraft && <div className="mx-auto mb-6 max-w-lg rounded-xl border border-teal-500/40 bg-teal-500/10 p-5 text-left">
                                <p className="text-teal-300 text-sm font-semibold mb-1">Saved draft application</p>
                                <p className="text-white font-medium">Your loan application draft is ready to continue.</p>
                                <p className="text-gray-400 text-sm mt-1 mb-4">It has not been submitted for assessment yet.</p>
                                <button disabled={discardingDraft} onClick={resumeDraftFromLoans} className="px-4 py-2 bg-teal-500 hover:bg-teal-600 rounded-lg text-white font-medium transition">Resume draft</button>
                                <button disabled={discardingDraft} onClick={discardDraft} className="ml-4 text-sm text-slate-300 hover:text-rose-300">Discard saved draft</button>
                            </div>}
                    {loanApplicationsLoading ? (
                        <p className="text-gray-400">Loading your loan applications...</p>
                    ) : visibleLoans.length === 0 ? (
                        <div className="text-center py-8">
                            {(viewingRecords || !hasSavedDraft) && <p className="text-gray-400 mb-4">{viewingRecords ? "No loan records yet." : "No unfinished applications."}</p>}
                            <button
                                onClick={() => setActiveSection('apply')}
                                className="px-4 py-2 bg-teal-500 hover:bg-teal-600 rounded-lg text-white font-medium transition"
                            >
                                Apply for a Loan
                            </button>
                        </div>
                    ) : (
                        <div className="overflow-x-auto">
                            <table className="w-full">
                                <thead>
                                    <tr className="border-b border-white/10">
                                        <th className="text-center py-3 px-4 text-gray-400 font-medium">Application ID</th>
                                        <th className="text-center py-3 px-4 text-gray-400 font-medium">Purpose</th>
                                        <th className="text-right py-3 px-4 text-gray-400 font-medium">Amount</th>
                                        <th className="text-center py-3 px-4 text-gray-400 font-medium">Decision</th>
                                        <th className="text-center py-3 px-4 text-gray-400 font-medium">KYC Status</th>
                                        <th className="text-center py-3 px-4 text-gray-400 font-medium">Applied On</th>
                                        <th className="text-center py-3 px-4 text-gray-400 font-medium">Actions</th>
                                    </tr>
                                </thead>
                                <tbody>
                                    {visibleLoans.map((app) => (
                                        <tr key={app.id} className="border-b border-white/5 hover:bg-white/5 transition">
                                            <td className="py-4 px-4 text-white font-mono text-sm text-center">{app.tracking_id || app.id.slice(0, 8)}</td>
                                            <td className="py-4 px-4 text-white text-center">{purposeLabel(app.loan_purpose)}</td>
                                            <td className="py-4 px-4 text-white text-right">{formatCurrency(app.loan_amount)}</td>
                                            <td className="py-4 px-4 text-center">
                                                <span className={`inline-flex items-center justify-center px-3 py-1 rounded-xl text-xs ${app.decision === 'APPROVED' ? 'bg-green-500/20 text-green-400' :
                                                    app.decision === 'REJECTED' ? 'bg-red-500/20 text-red-400' :
                                                        'bg-yellow-500/20 text-yellow-400'
                                                    }`}>
                                                    {customerStage(app)}
                                                </span>
                                            </td>
                                            <td className="py-4 px-4 text-center">
                                                {canVerify(app) ? (
                                                    <span className={`px-3 py-1 rounded-full text-xs inline-block ${kycBadge(app.kyc_status)}`}>
                                                        {kycLabel(app.kyc_status)}
                                                    </span>
                                                ) : (
                                                    <span className="text-gray-500 text-xs">N/A</span>
                                                )}
                                            </td>
                                            <td className="py-4 px-4 text-gray-400 text-sm text-center">{new Date(app.created_at).toLocaleDateString()}</td>
                                            <td className="py-4 px-4 text-center">
                                                <div className="flex items-center justify-center gap-2 flex-wrap">
                                                    <button disabled={deletingLoan === app.id} onClick={() => { setRecordTab("Application"); openSavedAssessment(app, app.review_submitted ? "Records" : "Prediction"); }}
                                                        className="inline-flex items-center gap-2 rounded-lg bg-teal-300 px-3 py-2 text-sm font-semibold text-slate-950 hover:bg-teal-200 whitespace-nowrap">
                                                        <FolderOpen size={16}/>{app.review_submitted ? "Track application" : "Open loan"}
                                                    </button>
                                                    {app.can_delete && <button disabled={!!deletingLoan} onClick={() => deleteAssessment(app)}
                                                        className="inline-flex items-center gap-1.5 rounded-lg px-2 py-2 text-sm font-medium text-rose-300 hover:bg-rose-500/10 disabled:opacity-50">
                                                        <Trash2 size={16}/>{deletingLoan === app.id ? "Deleting…" : "Delete"}
                                                    </button>}
                                                </div>
                                            </td>
                                        </tr>
                                    ))}
                                </tbody>
                            </table>
                        </div>
                    )}
                </div>

                {disbursements.length > 0 && hasPayout && (
                <div className="p-6 bg-gradient-to-br from-green-900/30 to-teal-900/30 rounded-2xl border border-green-500/30">
                    <div className="flex items-center gap-3 mb-6">
                        <div className="p-2 bg-green-500/20 rounded-lg">
                            <IndianRupee className="w-6 h-6 text-green-400" />
                        </div>
                        <h3 className="text-xl font-semibold text-white">Bank Transactions - Amount Received</h3>
                    </div>

                    <div className="space-y-4">
                            {disbursements.map((disbursement) => (
                                <div key={disbursement.id} className="p-4 bg-gray-800/50 rounded-xl border border-green-500/20 hover:border-green-500/40 transition">
                                    <div className="flex items-center justify-between mb-3">
                                        <div className="flex items-center gap-3">
                                            <div className="p-2 bg-green-500/20 rounded-lg">
                                                <CheckCircle className="w-5 h-5 text-green-400" />
                                            </div>
                                            <div>
                                                <p className="text-white font-semibold">Amount Credited</p>
                                                <p className="text-gray-400 text-sm">{disbursement.loan_purpose}</p>
                                            </div>
                                        </div>
                                        <div className="text-right">
                                            <p className="text-2xl font-bold text-green-400">+{formatCurrency(disbursement.amount)}</p>
                                            <span className={`px-2 py-1 rounded-full text-xs ${disbursement.status === 'COMPLETED' ? 'bg-green-500/20 text-green-400' :
                                                disbursement.status === 'PROCESSING' ? 'bg-yellow-500/20 text-yellow-400' :
                                                    'bg-gray-500/20 text-gray-400'
                                                }`}>
                                                {disbursement.status}
                                            </span>
                                        </div>
                                    </div>
                                    <div className="grid grid-cols-3 gap-4 pt-3 border-t border-white/10">
                                        <div>
                                            <p className="text-gray-500 text-xs">Transaction Ref</p>
                                            <p className="text-white font-mono text-sm">{disbursement.transaction_ref || 'N/A'}</p>
                                        </div>
                                        <div>
                                            <p className="text-gray-500 text-xs">Application ID</p>
                                            <p className="text-white font-mono text-sm">{disbursement.application_id.slice(0, 8)}...</p>
                                        </div>
                                        <div>
                                            <p className="text-gray-500 text-xs">Received On</p>
                                            <p className="text-white text-sm">{disbursement.processed_at ? new Date(disbursement.processed_at).toLocaleDateString() : 'Pending'}</p>
                                        </div>
                                    </div>
                                </div>
                            ))}
                        </div>

                </div>)}
            </div>
        );
    };


    // APPLY FOR LOAN SECTION - Bank-Grade AI Loan Advisor

    const renderApplySection = () => {
        if (advisorResult) {
            const { application_id: id, tracking_id } = advisorResult;
            const app = loanApplications.find(item => item.id === id);
            const decision = app?.decision || advisorResult.decision;
            const rejected = decision === "REJECTED" || app?.lifecycle_status === "REJECTED";
            const managed = !rejected && (app?.underwriting ?? true);
            const canContinue = !rejected && (app ? canVerify(app) : decision === "APPROVED");
            const unsecured = security?.id === id && !security.secured;
            const tabs = loanTabs.filter(([name]) => name === "Prediction" ||
                (name === "KYC & bank" ? canContinue : managed && !(unsecured && name === evidenceSections[2])));
            const current = (assessmentPage === "Records" || tabs.some(([name]) => name === assessmentPage)) ? assessmentPage : "Prediction";
            const index = tabs.findIndex(([name]) => name === current);
            const evidence = evidenceSections.find(name => name === current);
            const chooseTab = (name: LoanTab) => {
                setRecordTab("Application");
                if (name === "KYC & bank" && selectedApplicationId === id) {
                    setAssessmentPage(name);
                    void fetchKycStatus(id, true);
                } else if (name === "KYC & bank") openKycFor(id);
                else setAssessmentPage(name);
            };
            return <section id="loan-workflow" data-prediction={current === "Prediction"} data-step={current} className="mx-auto max-w-6xl scroll-mt-28 space-y-5 rounded-2xl border border-slate-700 bg-gray-900 p-4 text-slate-200 sm:p-6">
                <header className="flex flex-wrap items-center justify-between gap-3">
                    <div>
                        <button className="text-sm text-teal-300" onClick={() => handleSectionChange("loans")}>← My Loans</button>
                        <h2 className="mt-2 text-2xl font-bold text-white">{current === "Records" ? "Loan records" : "Loan application"}</h2>
                        <button type="button" className="my-2 flex items-center gap-2 rounded-lg border border-slate-600 px-3 py-2 text-sm text-teal-200"
                            onClick={() => chooseTab(current === "Records" ? (canContinue ? "KYC & bank" : "Prediction") : "Records")}>
                            <FolderOpen size={16}/>{current === "Records" ? (canContinue && app?.review_submitted ? "View loan agreement" : "Back to application") : "View loan records"}
                        </button>
                        <button title="Copy reference" className="text-sm text-slate-400" onClick={() => navigator.clipboard.writeText(tracking_id)}>Reference <span className="font-mono text-teal-300">{tracking_id}</span></button>
                    </div>
                    {app && <div className="text-right">
                        <p className="font-semibold text-white">{purposeLabel(app.loan_purpose)} · {formatCurrency(app.loan_amount)}</p>
                        <p className="text-sm text-teal-200">{customerStage(app)}</p>
                    </div>}
                </header>
                {current !== "Records" && <nav aria-label="Application steps" className="grid grid-cols-2 gap-1 rounded-2xl border border-slate-700 bg-slate-950/60 p-1.5 sm:grid-cols-3 xl:flex">
                    {tabs.map(([name, Icon]) => <button key={name} type="button" aria-pressed={current === name}
                        onClick={() => chooseTab(name)}
                        className={"flex flex-1 flex-col items-center justify-center gap-1.5 rounded-xl px-2 py-3 text-center text-xs font-semibold transition " +
                            (current === name ? "bg-teal-300 text-slate-950" : "text-slate-300 hover:bg-slate-800")}>
                        <Icon size={19}/>{name}
                    </button>)}
                </nav>}
                {current === "Prediction" && <>
                    <ApplicationAnalysis key={id} id={id} request={authFetch}
                        decision={rejected ? "REJECTED" : decision} submitted={app?.review_submitted}
                        onApply={rejected ? undefined : () => copyAssessment(advisorResult)}
                        onNext={canContinue ? () => chooseTab("KYC & bank") : undefined}
                        nextLabel={app?.review_submitted || app?.kyc_status === "IN_PROGRESS" ? "View Verification Status" : "Start KYC Verification"}/>
                    {copyError && <p role="alert" className="text-rose-300">{copyError}</p>}
                </>}
                {evidence && <section className="loan-stage">
                    {evidence !== evidenceSections[2] && <p className="stage-guide">{evidence === evidenceSections[0] ? "Confirm your loan purpose and upload the supporting documents." : "Invite a co-applicant or guarantor and track their consent and documents."}</p>}
                    {app && collecting(app) && app.review_submitted && <p className="text-amber-200">Changing evidence requires resubmission for review.</p>}
                    <SecurityCase key={id} id={id} request={authFetch} section={evidence}
                        onBranch={() => { setRecordTab("Branch & custody"); setAssessmentPage("Records"); }}
                        onSecurity={secured => setSecurity({id, secured})}
                        onSaved={() => { void fetchLoanApplications(true); if (selectedApplicationId === id) void fetchKycStatus(id,true); }}/>
                </section>}
                {selectedApplicationId === id && canContinue &&
                    <div className="loan-stage" hidden={current !== "KYC & bank"}>{renderKYCSection(id)}</div>}
                {current === "Records" && <>
                    <LoanCentre key={id} request={authFetch} id={id} initialTab={recordTab}/>
                    {app && !managed && app.joint_requested && <JointReview request={authFetch} applicationId={id}/>}
                    {app?.lifecycle_status === "DOCUMENTS_REQUIRED" && <button className="text-teal-300" onClick={() => handleSectionChange("notifications")}>Check document requests →</button>}
                    <LifecycleTimeline reviewSubmitted={app && collecting(app) ? !!app.review_submitted : true} applicationId={id} currentStatus={app?.lifecycle_status} revision={revision} request={requestApplicationTimeline}/>
                </>}
                {current !== "Records" && (current !== "Prediction" || rejected || !app?.review_submitted) && <footer className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-700 pt-4 text-sm">
                    {rejected ? <button className="text-teal-300" onClick={() => handleSectionChange("loans")}>Back to My Loans</button> :
                     index === 0 ? null :
                        <button onClick={() => chooseTab(tabs[index-1][0])}>← {tabs[index-1][0]}</button>}
                    {!rejected && index+1 < tabs.length && current !== "KYC & bank" &&
                        <button className="rounded-lg bg-teal-300 px-4 py-2 font-semibold text-slate-950" onClick={() => chooseTab(tabs[index+1][0])}>Continue to {tabs[index+1][0]} →</button>}
                </footer>}
            </section>;
        }

        // Otherwise show the application form
        return (
            <div id="loan-workflow" className="scroll-mt-28 space-y-6">
                {editingFrom && <div className="space-y-2 rounded-xl bg-slate-900 p-4 text-slate-200">
                    <button className="text-teal-300" onClick={() => showAssessment(editingFrom)}>← Return to saved prediction {editingFrom.tracking_id}</button>
                    <p>Predicting again saves a separate assessment. Your previous application, documents and signatures stay with the original reference.</p>
                </div>}
                {/* Application Form */}
                <div className="p-6 bg-gray-900 rounded-2xl border-2 border-purple-500">
                    <div className="flex items-center gap-3 mb-6">
                        <Sparkles className="w-6 h-6 text-purple-400" />
                        <div>
                            <h3 className="text-xl font-semibold text-white">Apply for a loan</h3>
                            <p className="text-gray-400 text-sm">Your prediction is saved in My Loans. Send it for review after completing your documents. <a href="/estimate" className="text-teal-300 underline">Get a private estimate instead</a></p>
                        </div>
                    </div>

                    {formError && (
                        <div className="p-4 bg-red-900 border-2 border-red-500 rounded-xl mb-6 text-red-300">
                            {formError}
                        </div>
                    )}

                    <div className="flex flex-wrap gap-4 text-teal-300 text-sm">
                        <button type="button" disabled={discardingDraft} onClick={()=>handleDraft(true)}>Save draft</button>
                        {hasSavedDraft && <>
                            <button type="button" disabled={discardingDraft} onClick={()=>handleDraft(false)}>Resume saved draft</button>
                            <button type="button" disabled={discardingDraft} onClick={discardDraft} className="text-slate-300">Discard saved draft</button>
                        </>}
                        <span role="status">{draftStatus}</span>
                    </div>
                    <SelectField label="Loan purpose" value={loanFormData.loan_purpose} onChange={v=>handleLoanFormChange("loan_purpose",v)}
                        options={Object.entries(purposes).map(([k,p]):Option=>[k,p[0]])}/>
                    <PurposeFields request={authFetch} product={loanFormData.loan_purpose} value={intake} onChange={changeIntake}/>
                    <FormSection icon={User} title="Personal & Employment" grid="grid-cols-2 md:grid-cols-4">
                        <SelectField label="Gender *" value={loanFormData.gender} onChange={(v) => handleLoanFormChange('gender', v)} options={['Male', 'Female']} />
                        <NumberField label="Age *" value={loanFormData.age} onChange={(v) => handleLoanFormChange('age', v)} placeholder="e.g., 30" />
                        <SelectField label="Employment *" value={loanFormData.employment_status} onChange={(v) => handleLoanFormChange('employment_status', v)} options={['Employed', 'Self-Employed', 'Unemployed']} />
                        <SelectField label="Education" value={loanFormData.education_level} onChange={(v) => handleLoanFormChange('education_level', v)} options={['High School', 'Associate', 'Bachelor', 'Master', 'PhD']} />
                        <NumberField label="Experience (years)" value={loanFormData.experience} onChange={(v) => handleLoanFormChange('experience', v)} placeholder="e.g., 5" />
                        <NumberField label="Job Tenure (years)" value={loanFormData.job_tenure} onChange={(v) => handleLoanFormChange('job_tenure', v)} placeholder="e.g., 3" />
                        <SelectField label="Marital Status" value={loanFormData.marital_status} onChange={(v) => handleLoanFormChange('marital_status', v)} options={['Single', 'Married', 'Divorced', 'Widowed']} />
                    </FormSection>

                    <FormSection icon={IndianRupee} title="Financial Details" grid="grid-cols-1 md:grid-cols-3">
                        <NumberField label="Monthly Income (₹) *" icon={IndianRupee} value={loanFormData.monthly_income} onChange={(v) => handleLoanFormChange('monthly_income', v)} placeholder="e.g., 50000" />
                        <NumberField label="Monthly Debt Payments (₹)" icon={IndianRupee} value={loanFormData.monthly_debt_payments} onChange={(v) => handleLoanFormChange('monthly_debt_payments', v)} placeholder="Existing EMIs, loans, etc." />
                        <NumberField label="CIBIL Score *" icon={TrendingUp} min="300" max="900" value={loanFormData.cibil_score} onChange={(v) => handleLoanFormChange('cibil_score', v)} placeholder="e.g., 750 (300-900)" hint="Enter your CIBIL score (300-900)" />
                    </FormSection>

                    <FormSection icon={FileText} title="Loan Details" grid="grid-cols-1 md:grid-cols-3">
                        <NumberField label="Loan Amount (₹) *" icon={IndianRupee} value={loanFormData.loan_amount} onChange={(v) => handleLoanFormChange('loan_amount', v)} placeholder="e.g., 500000" />
                        <SelectField label="Duration" value={loanFormData.loan_duration} onChange={(v) => handleLoanFormChange('loan_duration', parseInt(v))}
                            options={[[12, '1 Year (12 months)'], [24, '2 Years (24 months)'], [36, '3 Years (36 months)'], [60, '5 Years (60 months)'], [84, '7 Years (84 months)'], [120, '10 Years (120 months)'], [180, '15 Years (180 months)'], [240, '20 Years (240 months)']]} />
                        <SelectField label="Previous Loan Defaults?" value={loanFormData.previous_loan_defaults} onChange={(v) => handleLoanFormChange('previous_loan_defaults', v)}
                            options={[['No', 'No - Never Defaulted'], ['Yes', 'Yes - Has Previous Defaults']]} />
                    </FormSection>

                    <FormSection icon={Home} title="Household" grid="grid-cols-2 md:grid-cols-3">
                        <SelectField label="Dependents" value={loanFormData.number_of_dependents} onChange={(v) => handleLoanFormChange('number_of_dependents', parseInt(v))}
                            options={[0, 1, 2, 3, 4, 5].map((n): Option => [n, String(n)])} />
                        <SelectField label="Home Ownership" value={loanFormData.home_ownership_status} onChange={(v) => handleLoanFormChange('home_ownership_status', v)} options={['Rent', 'Own', 'Mortgage', 'Other']} />
                        <SelectField label="Property Area *" value={loanFormData.property_area} onChange={(v) => handleLoanFormChange('property_area', v)} options={['Urban', 'Semi-Urban', 'Rural']} />
                    </FormSection>

                    <div className="space-y-3 p-4 bg-gray-800 rounded-xl mb-6 text-gray-200">
                        <h4 className="text-white font-medium">{purposeLabel(loanFormData.loan_purpose)} financing</h4>
                        <p className="text-sm">{purposes[loanFormData.loan_purpose as Purpose][4]}</p>
                        <ParticipationChoice married={loanFormData.marital_status==="Married"} value={intake} onChange={changeIntake}/>
                        <p>{formatCurrency(Number(loanFormData.loan_amount))} · {loanFormData.loan_duration} months · {intake.role}</p>
                        <label className="flex items-start gap-3">
                            <input type="checkbox" className="mt-1" checked={reviewed} onChange={e=>setReviewed(e.target.checked)}/>
                            I have reviewed these details and want to save this prediction in My Loans.
                        </label>
                    </div>

                    {/* Submit Button */}
                    <button
                        type="button"
                        onClick={handleLoanSubmit}
                        disabled={!reviewed || isSubmitting}
                        className="w-full py-4 bg-gradient-to-r from-purple-500 to-blue-500 hover:from-purple-600 hover:to-blue-600 disabled:opacity-50 disabled:cursor-not-allowed rounded-xl text-white font-semibold text-lg transition-all flex items-center justify-center gap-2"
                    >
                        {isSubmitting ? (
                            <>
                                <div className="w-5 h-5 border-2 border-white/30 border-t-white rounded-full animate-spin" />
                                Calculating prediction…
                            </>
                        ) : (
                            <>
                                <Sparkles className="w-5 h-5" />
                                {editingFrom ? "Predict again" : "Get loan prediction"}
                            </>
                        )}
                    </button>
                </div>
            </div>
        );
    };

    const submitForReview = guardAction(activeActions, "submitForReview", async (id: string) => {
        setKycError("");
        setKycSuccess("");
        try {
            const response = await authFetch("/kyc/" + encodeURIComponent(id) + "/submit-review", {method: "POST"});
            if (!response.ok) throw Error(await errorDetail(response, "Unable to submit your application."));
            await Promise.all([fetchKycStatus(id), fetchLoanApplications()]);
            if (kycApplicationRef.current === id) {
                setRecordTab("Application");
                setAssessmentPage("Records");
            }
        } catch (error) {
            if (kycApplicationRef.current === id) setKycError((error as Error).message);
        }
    });
    const renderKYCSection = (applicationId: string) => {
        if (!applicationId) return null;
        const savedAccount = !!savedBankDetails && !savedBankDetails.requires_reentry &&
            ["PRELIMINARY", "VERIFIED"].includes(savedBankDetails.verification_status ?? "");
        const canReview = savedAccount && !!savedBankDetails?.proof_document_id &&
            (kycStatus?.collecting || kycStatus?.awaiting_sanction || kycStatus?.step_2_bank_details === "COMPLETED");
        const progress = kycStep;
        const cheque = kycStatus?.documents.find(doc => ["BANK_PROOF_CANCELLED_CHEQUE","CANCELLED_CHEQUE"].includes(doc.document_type));

        // Show loading state (status is fetched by an effect, never during render)
        if (kycLoading && !kycStatus) {
            return (
                <div className="space-y-4">
                    <div className="flex items-center justify-center py-12">
                        <div className="text-center">
                            <div className="animate-spin rounded-full h-12 w-12 border-b-2 border-teal-500 mx-auto mb-4"></div>
                            <p className="text-gray-400">Loading KYC status...</p>
                        </div>
                    </div>
                </div>
            );
        }

        // Show error state if KYC fetch failed
        if (kycError && !kycStatus) {
            return (
                <div className="mt-8 p-6 bg-gray-900 rounded-2xl border border-red-500/30">
                    <div className="p-6 bg-red-900/20 rounded-xl border border-red-500/30">
                        <div className="flex items-center gap-3 mb-3">
                            <div className="w-10 h-10 rounded-full bg-red-500/20 flex items-center justify-center">
                                <AlertCircle className="w-5 h-5 text-red-400" />
                            </div>
                            <h4 className="text-lg font-semibold text-red-400">Unable to Load KYC</h4>
                        </div>
                        <p className="text-red-300 mb-4">{kycError}</p>
                        <div className="flex gap-3">
                            <button
                                onClick={() => {
                                    setKycError('');
                                    fetchKycStatus(applicationId);
                                }}
                                className="px-4 py-2 bg-red-500/20 hover:bg-red-500/30 text-red-400 rounded-lg font-medium transition"
                            >
                                Try Again
                            </button>
                            <button
                                onClick={() => {
                                    setKycStatus(null);
                                    setKycError('');
                                    setAdvisorResult(null);
                                    setSelectedApplicationId(null);
                                    setActiveSection('loans');
                                }}
                                className="px-4 py-2 bg-gray-700 hover:bg-gray-600 text-white rounded-lg font-medium transition"
                            >
                                Back to Application
                            </button>
                        </div>
                    </div>
                </div>
            );
        }

        return (
            <div className="space-y-4">
                {kycStep === 2 && <button className="mb-4 text-sm text-teal-300" onClick={() => setKycStep(1)}>← Back to KYC documents</button>}
                {bankUnavailable && <p role="alert" className="rounded-lg bg-amber-950 p-3 text-amber-100">We could not load your bank details. We will retry automatically. You do not need to enter them again.</p>}
                {/* KYC Stepper */}
                <div className="kyc-progress flex items-center justify-between mb-8 relative">
                    <div className="absolute top-4 left-0 right-0 h-1 bg-gray-700 -z-10" />
                    <div
                        className="absolute top-4 left-0 h-1 bg-gradient-to-r from-teal-500 to-green-500 -z-10 transition-all duration-500"
                        style={{ width: `${((progress - 1) / 3) * 100}%` }}
                    />

                    {[
                        { step: 1, label: "Documents", icon: FileText },
                        { step: 2, label: "Bank Details", icon: CreditCard },
                        { step: 3, label: "Loan Agreement", icon: FileText },
                        { step: 4, label: "Complete", icon: CheckCircle },
                    ].map(({ step, label, icon: Icon }) => (
                        <div key={step} aria-current={progress === step ? "step" : undefined} className="flex min-w-0 flex-col items-center text-center">
                            <div
                                className={`w-8 h-8 rounded-full flex items-center justify-center transition-all ${progress >= step
                                    ? 'bg-gradient-to-r from-teal-500 to-green-500 text-white'
                                    : 'bg-gray-700 text-gray-400'
                                    }`}
                            >
                                <Icon className="w-4 h-4" />
                            </div>
                            <span className={`text-[10px] sm:text-xs mt-2 ${progress >= step ? 'text-green-400' : 'text-gray-500'}`}>
                                {label}
                            </span>
                        </div>
                    ))}
                </div>

                {/* Error/Success Messages */}
                {kycError && (
                    <div className="p-4 mb-4 bg-red-900 border border-red-500/30 rounded-xl text-red-400">
                        {kycError}
                    </div>
                )}
                {kycSuccess && (
                    <div className="p-4 mb-4 bg-green-900 border border-green-500/30 rounded-xl text-green-400">
                        {kycSuccess}
                    </div>
                )}

                {/* Step 1: Document Upload */}
                {kycStep === 1 && (
                    <div className="space-y-4">
                        <h4 className="text-lg font-semibold text-white flex items-center gap-2">
                            <FileText className="w-5 h-5 text-teal-400" />
                            Upload Identity & Address Proof
                        </h4>
                        <p className="text-gray-400 text-sm">Upload required documents. Bank statement must be fresh (within last 3-6 months).</p>

                        {/* Previous Documents Reuse Section */}
                        <div className="mb-6 p-4 bg-gradient-to-r from-blue-900/20 to-teal-900/20 rounded-xl border border-blue-500/30">
                            <div className="flex items-start gap-3">
                                <div className="w-10 h-10 rounded-full bg-blue-500/20 flex items-center justify-center mt-1">
                                    <Shield className="w-5 h-5 text-blue-400" />
                                </div>
                                <div className="flex-1">
                                    <h5 className="text-white font-semibold mb-1">Second Loan Application?</h5>
                                    <p className="text-gray-300 text-sm mb-3">
                                        If you've completed KYC before, you can reuse verified identity documents (Aadhaar, PAN). 
                                        <span className="text-yellow-400 font-medium"> Bank statements must be uploaded fresh for each application.</span>
                                    </p>
                                    <button
                                        onClick={async () => {
                                            const docs = await fetchPreviousDocuments(applicationId);
                                            if (docs.length > 0) {
                                                setShowPreviousDocs(!showPreviousDocs);
                                            } else {
                                                setKycError('No previous verified documents found. Please upload documents below.');
                                            }
                                        }}
                                        className="px-4 py-2 bg-blue-500/20 hover:bg-blue-500/30 text-blue-400 rounded-lg text-sm font-medium transition-all flex items-center gap-2"
                                    >
                                        <FileText className="w-4 h-4" />
                                        {showPreviousDocs ? 'Hide' : 'Show'} Previous Documents
                                    </button>
                                </div>
                            </div>
                        </div>

                        {/* Previous Documents Modal */}
                        {showPreviousDocs && previousDocuments.length > 0 && (
                            <div className="mb-6 p-5 bg-gray-800 rounded-xl border border-blue-500/30">
                                <h5 className="text-white font-semibold mb-3 flex items-center gap-2">
                                    <CheckCircle className="w-5 h-5 text-green-400" />
                                    Verified Documents from Previous Applications
                                </h5>
                                <div className="space-y-2">
                                    {previousDocuments.map((doc) => (
                                        <div key={doc.id} className="flex items-center justify-between p-3 bg-gray-700/50 rounded-lg hover:bg-gray-700 transition-all">
                                            <div className="flex items-center gap-3">
                                                <div className="w-10 h-10 rounded-full bg-green-500/20 flex items-center justify-center">
                                                    <CheckCircle className="w-5 h-5 text-green-400" />
                                                </div>
                                                <div>
                                                    <p className="text-white font-medium">{doc.document_type.replace(/_/g, ' ')}</p>
                                                    <p className="text-gray-400 text-xs">Verified on {new Date(doc.verified_at).toLocaleDateString()}</p>
                                                </div>
                                            </div>
                                            <button
                                                onClick={() => linkPreviousDocument(applicationId, doc.id)}
                                                className="px-4 py-2 bg-green-500/20 hover:bg-green-500/30 text-green-400 rounded-lg text-sm font-medium transition-all"
                                            >
                                                Use This Document
                                            </button>
                                        </div>
                                    ))}
                                </div>
                                <p className="text-gray-400 text-xs mt-3">
                                    ℹ️ Click "Use This Document" to link verified documents to this application
                                </p>
                            </div>
                        )}

                        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                            {[
                                { label: "Aadhaar Card", type: "ADDRESS_PROOF", code: "AADHAAR", icon: FileText, desc: "Identity - Can reuse from previous application", reusable: true },
                                { label: "PAN Card", type: "ID_PROOF", code: "PAN", icon: FileText, desc: "Identity - Can reuse from previous application", reusable: true },
                                { label: "Bank Statement", type: "ADDRESS_PROOF", code: "BANK_STATEMENT", icon: CreditCard, desc: "⚠️ REQUIRED FRESH - Last 3-6 months", reusable: false },
                                { label: "Passport (Optional)", type: "ID_PROOF", code: "PASSPORT", icon: Shield, desc: "Additional identity proof", reusable: true }
                            ].map((doc) => {
                                const Icon = doc.icon;
                                const isUploaded = kycStatus?.documents.some(d => d.document_type.includes(doc.code));

                                return (
                                    <div key={doc.code} className="relative">
                                        {/* Highlight bank statement as required fresh */}
                                        {doc.code === "BANK_STATEMENT" && !isUploaded && (
                                            <div className="absolute -top-2 -right-2 z-10">
                                                <span className="flex h-5 w-5">
                                                    <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-yellow-400 opacity-75"></span>
                                                    <span className="relative inline-flex rounded-full h-5 w-5 bg-yellow-500 items-center justify-center text-xs font-bold text-black">!</span>
                                                </span>
                                            </div>
                                        )}
                                        <button
                                            onClick={() => {
                                                const input = document.getElementById(`file-upload-${doc.code}`);
                                                if (input) input.click();
                                            }}
                                            disabled={isUploaded}
                                            className={`w-full flex items-center gap-4 p-4 rounded-xl border transition-all group text-left ${
                                                doc.code === "BANK_STATEMENT" && !isUploaded
                                                    ? 'bg-yellow-900/20 border-yellow-500/50 hover:bg-yellow-900/30'
                                                    : isUploaded
                                                    ? 'bg-green-900/20 border-green-500/50 cursor-default'
                                                    : 'bg-gray-800 hover:bg-gray-700 border-white/10 hover:border-teal-500/50'
                                            }`}
                                        >
                                            <div className={`w-12 h-12 rounded-full flex items-center justify-center transition ${
                                                isUploaded 
                                                    ? 'bg-green-500/20' 
                                                    : doc.code === "BANK_STATEMENT"
                                                    ? 'bg-yellow-500/20'
                                                    : 'bg-teal-900 group-hover:bg-teal-800'
                                            }`}>
                                                {isUploaded ? (
                                                    <CheckCircle className="w-6 h-6 text-green-400" />
                                                ) : (
                                                    <Icon className={`w-6 h-6 ${doc.code === "BANK_STATEMENT" ? 'text-yellow-400' : 'text-teal-400'} group-hover:scale-110 transition`} />
                                                )}
                                            </div>
                                            <div className="flex-1">
                                                <div className="flex items-center justify-between">
                                                    <p className="text-white font-semibold">{doc.label}</p>
                                                    {isUploaded && <span className="text-[10px] bg-green-500/20 text-green-400 px-2 py-0.5 rounded-full">UPLOADED</span>}
                                                    {!isUploaded && doc.reusable && <span className="text-[10px] bg-blue-500/20 text-blue-400 px-2 py-0.5 rounded-full">REUSABLE</span>}
                                                    {!isUploaded && doc.code === "BANK_STATEMENT" && <span className="text-[10px] bg-yellow-500/20 text-yellow-400 px-2 py-0.5 rounded-full font-bold">FRESH REQUIRED</span>}
                                                </div>
                                                <p className={`text-xs ${doc.code === "BANK_STATEMENT" ? 'text-yellow-300 font-medium' : 'text-gray-400'}`}>{doc.desc}</p>
                                        {["AADHAAR_FRONT", "AADHAAR_BACK", "PAN"].includes(doc.code) && (
                                            <input
                                                type="text"
                                                placeholder={`Enter ${doc.label} Number`}
                                                value={documentNumbers[doc.code] || ''}
                                                onChange={(e) => setDocumentNumbers(prev => ({ ...prev, [doc.code]: e.target.value }))}
                                                className="mt-2 w-full bg-gray-900/50 border border-gray-700 rounded-lg px-3 py-2 text-white text-sm focus:ring-2 focus:ring-teal-500 focus:border-teal-500 transition"
                                            />
                                        )}
                                            </div>
                                        </button>
                                        <input
                                            id={`file-upload-${doc.code}`}
                                            type="file"
                                            className="hidden"
                                            accept=".pdf,.jpg,.jpeg,.png"
                                            onChange={(e) => {
                                                const file = e.target.files?.[0];
                                                if (file) uploadDocument(applicationId, doc.type, doc.code, file, e.target);
                                            }}
                                        />
                                    </div>
                                );
                            })}
                        </div>

                        {/* Bank Statement Warning */}
                        <div className="p-4 bg-yellow-900/20 rounded-xl border border-yellow-500/30">
                            <div className="flex items-start gap-3">
                                <AlertCircle className="w-5 h-5 text-yellow-400 mt-0.5" />
                                <div>
                                    <h5 className="text-yellow-400 font-semibold mb-1">Bank Statement Must Be Fresh</h5>
                                    <p className="text-gray-300 text-sm">
                                        Bank statements must be from the <span className="font-semibold">last 3-6 months</span> for each new loan application. 
                                        This helps us verify your current income, existing EMI payments, and financial health.
                                    </p>
                                </div>
                            </div>
                        </div>

                        {/* Uploaded Documents */}
                        {kycStatus && kycStatus.documents.length > 0 && (
                            <div className="mt-4 p-4 bg-gray-800 rounded-xl">
                                <h5 className="text-white font-medium mb-2">Uploaded: {kycStatus.step_1_docs_uploaded}. Required types: {kycStatus.required_document_types.join(", ")}</h5>
                                <div className="space-y-2">
                                    {kycStatus.documents.map((doc: KYCDocumentItem) => {
                                        const docCode = doc.document_type.split('_').pop() || '';
                                        const docTypeInfo = [
                                            { label: "Cancelled cheque", type: "BANK_PROOF", code: "CANCELLED_CHEQUE" },
                                            { label: "Aadhaar Card", type: "ADDRESS_PROOF", code: "AADHAAR" },
                                            { label: "PAN Card", type: "ID_PROOF", code: "PAN" },
                                            { label: "Bank Statement", type: "ADDRESS_PROOF", code: "BANK_STATEMENT" },
                                            { label: "Passport", type: "ID_PROOF", code: "PASSPORT" },
                                            { label: "Driving License", type: "ID_PROOF", code: "DRIVING_LICENSE" }
                                        ].find(d => doc.document_type.includes(d.code));
                                        
                                        return (
                                            <div key={doc.id} className="flex items-center justify-between p-3 bg-gray-700/50 rounded-lg group hover:bg-gray-700 transition-all">
                                                <div className="flex items-center gap-3 flex-1">
                                                    <CheckCircle className="w-4 h-4 text-green-400" />
                                                    <div>
                                                        <span className="text-green-400 text-sm font-medium block">{docTypeInfo?.label ?? doc.document_type.replace(/_/g, " ")}</span>
                                                        <span className="text-xs text-gray-400">{doc.verification_status}</span>
                                                    </div>
                                                </div>
                                                <div className="flex items-center gap-2">
                                                    {/* Reupload Button */}
                                                    <button
                                                        onClick={() => {
                                                            const input = document.getElementById(`file-reupload-${docCode}`);
                                                            if (input) input.click();
                                                        }}
                                                        className="px-3 py-1.5 bg-blue-600 hover:bg-blue-500 text-white text-xs rounded-lg transition-all flex items-center gap-1.5"
                                                        title="Reupload document"
                                                    >
                                                        <Upload className="w-3.5 h-3.5" />
                                                        Replace file
                                                    </button>
                                                    <input
                                                        id={`file-reupload-${docCode}`}
                                                        type="file"
                                                        className="hidden"
                                                        accept=".pdf,.jpg,.jpeg,.png"
                                                        onChange={(e) => {
                                                            const file = e.target.files?.[0];
                                                            if (file && docTypeInfo) uploadDocument(applicationId, docTypeInfo.type, docTypeInfo.code, file, e.target, doc.id);
                                                        }}
                                                    />
                                                    {/* Delete Button */}
                                                    <button
                                                        onClick={() => {
                                                            if (confirm(`Are you sure you want to delete ${doc.document_type}?`)) {
                                                                deleteDocument(applicationId, doc.id);
                                                            }
                                                        }}
                                                        className="px-3 py-1.5 bg-red-600 hover:bg-red-500 text-white text-xs rounded-lg transition-all flex items-center gap-1.5"
                                                        title="Delete document"
                                                    >
                                                        <Trash2 className="w-3.5 h-3.5" />
                                                        Delete
                                                    </button>
                                                </div>
                                            </div>
                                        );
                                    })}
                                </div>
                            </div>
                        )}

                        {kycStatus && kycStatus.can_proceed_to_bank && (
                            <button
                                onClick={() => setKycStep(canReview ? 3 : 2)}
                                className="w-full mt-4 py-3 bg-gradient-to-r from-teal-500 to-green-500 rounded-xl text-white font-semibold hover:from-teal-600 hover:to-green-600 transition-all"
                            >
                                {canReview ? "Continue →" : "Continue to bank details →"}
                            </button>
                        )}
                        {kycStatus && !kycStatus.can_proceed_to_bank && (
                            <div className="mt-4 p-3 bg-blue-900/30 border border-blue-500/30 rounded-xl text-blue-300 text-sm">
                                📋 Upload or replace: {kycStatus.missing_document_types.join(", ")} to proceed to bank details
                            </div>
                        )}
                    </div>
                )}

                {/* Step 2: Bank Details */}
                {kycStep === 2 && !bankUnavailable && (
                    <div className="space-y-4">
                        <h4 className="text-lg font-semibold text-white flex items-center gap-2">
                            <CreditCard className="w-5 h-5 text-teal-400" />
                            Bank Account for Disbursement
                        </h4>
                        <div className="space-y-2 rounded-xl bg-slate-800 p-4 text-sm text-slate-200">
                            <strong>Proof of account ownership</strong>
                            <p>Use the statement from Documents if it shows your name, account number and IFSC. Otherwise upload a cancelled cheque showing all three. Changes may require resubmission.</p>
                            <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-600 bg-slate-900 p-4">
                              <div>
                                <p className="font-semibold text-white">Cancelled cheque</p>
                                {cheque && <p className="text-teal-200">Uploaded {new Date(cheque.uploaded_at).toLocaleDateString("en-IN")} · {cheque.verification_status === "VERIFIED" ? "Verified" : cheque.verification_status === "REJECTED" ? "Correction needed" : "Awaiting verification"}</p>}
                                <p className="text-xs text-slate-400">PDF, JPG or PNG up to 5 MB</p>
                              </div>
                              <div className="flex flex-wrap gap-2">
                              <label className="cursor-pointer rounded-lg bg-teal-300 px-4 py-2 font-semibold text-slate-950 focus-within:ring-2">
                                {cheque ? "Replace file" : "Upload cancelled cheque"}
                                <input type="file" accept="application/pdf,image/jpeg,image/png" className="sr-only"
                                    onChange={e => {
                                        const file = e.target.files?.[0];
                                        if (file) uploadDocument(applicationId, "BANK_PROOF", "CANCELLED_CHEQUE", file, e.target, cheque?.id);
                                    }} />
                              </label>
                              {cheque && <button type="button" className="rounded-lg border border-rose-400/50 px-4 py-2 text-rose-200"
                                onClick={() => { if (confirm("Remove the cancelled cheque from this application? You may need to submit proof again.")) void deleteDocument(applicationId, cheque.id); }}>
                                Remove file
                              </button>}
                              </div>
                            </div>
                            {savedBankDetails?.verification_status === "REJECTED" &&
                                <p role="alert" className="text-amber-200">{savedBankDetails.verification_reason} Correct the proof or account details, save again and resubmit.</p>}
                        </div>
                        {savedBankDetails && (
                            <div className={`p-4 rounded-xl border ${savedBankDetails.requires_reentry ? 'bg-yellow-900/20 border-yellow-500/40' : savedBankDetails.is_verified ? 'bg-green-900/20 border-green-500/30' : 'bg-amber-900/20 border-amber-500/30'}`}>
                                <div className="flex items-center justify-between gap-4">
                                    <div>
                                        <p className="text-sm text-gray-300">
                                            Saved Account: <span className="font-mono text-white">{savedBankDetails.account_number_masked}</span> ({savedBankDetails.bank_name} · {savedBankDetails.ifsc_code})
                                        </p>
                                    </div>
                                    <span className={`px-2.5 py-1 rounded-full text-xs font-semibold ${savedBankDetails.requires_reentry ? 'bg-yellow-500/20 text-yellow-300' : savedBankDetails.is_verified ? 'bg-green-500/20 text-green-300' : 'bg-amber-500/20 text-amber-300'}`}>
                                        {savedBankDetails.verification_status === 'REJECTED' ? 'Correction required' : savedBankDetails.requires_reentry ? 'Re-entry required' : savedBankDetails.is_verified ? 'Verified' : !savedBankDetails.proof_document_id ? 'Proof required' : kycStatus?.review_submitted ? 'Verification pending' : 'Saved'}
                                    </span>
                                </div>
                                {savedBankDetails.requires_reentry && (
                                    <p className="text-xs text-yellow-300 mt-2">
                                        Re-enter the account details below exactly as shown on the proof.
                                    </p>
                                )}
                            </div>
                        )}
                        {savedAccount && !editingBank ? (
                            <div className="flex flex-wrap items-center justify-between gap-3">
                                <button type="button" className="rounded-lg border border-slate-600 px-4 py-2 text-teal-200"
                                    onClick={() => { setEditingBank(true); setKycSuccess(""); }}>Change bank account</button>
                                {canReview && <button type="button" className="rounded-lg bg-teal-300 px-5 py-3 font-semibold text-slate-950"
                                    onClick={() => setKycStep(3)}>Continue to loan agreement &rarr;</button>}
                            </div>
                        ) : <>
                        {editingBank && savedAccount && <button type="button" className="text-teal-200"
                            onClick={() => { setEditingBank(false); setBankForm(EMPTY_BANK_FORM); setKycError(""); }}>Cancel changes</button>}
                        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                            {([
                                ['account_holder_name', 'Account holder name', 'As printed on your bank proof', (v: string) => v],
                                ['bank_name', 'Bank Name', 'e.g., State Bank of India', (v: string) => v],
                                ['account_number', 'Account Number', '9-18 digit account number', (v: string) => v.replace(/\D/g, '')],
                                ['confirm_account_number', 'Confirm Account Number', 'Re-enter account number', (v: string) => v.replace(/\D/g, '')],
                                ['ifsc_code', 'IFSC Code', 'e.g., ABCD0123456', (v: string) => v.toUpperCase()],
                            ] as const).map(([key, label, placeholder, clean]) => (
                                <TextField key={key} label={label} type="text" placeholder={placeholder}
                                    maxLength={key === 'ifsc_code' ? 11 : undefined}
                                    value={bankForm[key]}
                                    onChange={(e) => setBankForm({ ...bankForm, [key]: clean(e.target.value) })}
                                    className="w-full px-4 py-3 bg-gray-800 border border-white/20 rounded-xl text-white" />
                            ))}
                            <div>
                                <label className="block text-gray-400 text-sm mb-2">Account Type</label>
                                <select
                                    value={bankForm.account_type}
                                    onChange={(e) => setBankForm({ ...bankForm, account_type: e.target.value })}
                                    className="w-full px-4 py-3 bg-gray-800 border border-white/20 rounded-xl text-white"
                                >
                                    <option value="SAVINGS">Savings</option>
                                    <option value="CURRENT">Current</option>
                                </select>
                            </div>
                        </div>
                        <button
                            onClick={() => submitBankDetails(applicationId)}
                            className="w-full mt-4 py-3 bg-gradient-to-r from-teal-500 to-green-500 rounded-xl text-white font-semibold"
                        >
                            Save Bank Details →
                        </button>
                        </>}
                    </div>
                )}

                {/* Step 3: Agreement - RBI-Governor Grade Design */}
                {kycStep === 3 && kycStatus && (kycStatus.collecting || kycStatus.awaiting_sanction) && (
                    <section className="space-y-4 rounded-2xl border border-teal-400/25 bg-slate-900 p-5 text-slate-200">
                        <h4 className="text-xl font-semibold text-white">Loan agreement</h4>
                        {kycStatus.review_submitted && <p className="text-sm text-slate-300">
                            Documents sent for review{kycStatus.review_sent_at && " on " + new Date(kycStatus.review_sent_at).toLocaleString("en-IN", {
                                timeZone: "Asia/Kolkata", dateStyle: "medium", timeStyle: "short"
                            }) + " IST"}. Your agreement is still unsigned.
                        </p>}
                        <p className={savedBankDetails?.is_verified ? "text-green-300" : "text-amber-200"}>
                            {savedBankDetails?.is_verified ? "Bank account verified" :
                                savedBankDetails?.verification_status === "REJECTED" ? "Bank correction required" :
                                !savedBankDetails ? "Bank details unavailable" :
                                !savedBankDetails.proof_document_id ? "Bank proof required" :
                                kycStatus.review_submitted ? "Bank verification pending" : "Bank details saved"}
                            {savedBankDetails && <> · {savedBankDetails.account_number_masked}</>}
                            {savedBankDetails?.proof_document_id && (savedBankDetails.proof_type?.includes("CHEQUE") ? " · Cancelled cheque" : " · Bank statement")}
                        </p>
                        {kycStatus.collecting && !kycStatus.review_submitted && <button className="underline text-teal-200" onClick={() => setKycStep(2)}>Change account or proof</button>}
                        {kycStatus.collecting && !kycStatus.review_submitted ? <>
                            {kycStatus.review_missing.length ? <>
                                <p>Finish these items before submitting your application.</p>
                                <ul className="space-y-3">{kycStatus.review_missing.map((item,i) => {
                                    const participant = /consent and evidence/i.test(item);
                                    const section = participant ? evidenceSections[1] :
                                        /^purpose/i.test(item) ? evidenceSections[0] : evidenceSections[2];
                                    return <li key={i} className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-400/30 bg-amber-400/5 p-4">
                                        <div className="max-w-lg">
                                            <p className="font-semibold text-amber-200">{item.replace(/Co applicant/i, "Co-applicant")}</p>
                                            {participant && <p className="mt-1 text-sm text-slate-200">Check the invitation and required documents. Return here when the participant has accepted and uploaded their proof.</p>}
                                        </div>
                                        <button type="button" className="rounded-lg bg-teal-300 px-4 py-2 font-semibold text-slate-950" onClick={() => setAssessmentPage(section)}>Go to {section} &rarr;</button>
                                    </li>;
                                })}</ul>
                            </> : null}
                        </> : null}
                        {assessmentPage === "KYC & bank" &&
                            <LoanCentre key={applicationId} id={applicationId} request={authFetch} draft
                                submitDraft={kycStatus.collecting && !kycStatus.review_submitted &&
                                    !kycStatus.review_missing.length && canReview && !bankUnavailable
                                    ? async () => { await submitForReview(applicationId); } : undefined}/>}
                        {(kycStatus.review_submitted || !kycStatus.collecting) && <>
                            <p>Track your application in My Loans. We will notify you if you need to update a document, visit a branch or sign your agreement.</p>
                            <button type="button" className="rounded-xl bg-teal-300 px-5 py-3 font-semibold text-slate-950"
                                onClick={() => { setRecordTab("Application"); setAssessmentPage("Records"); }}>Track application</button>
                        </>}
                    </section>
                )}
                {kycStep === 3 && kycStatus && !kycStatus.collecting && !kycStatus.awaiting_sanction && (
                    <div className="space-y-6">
                        {/* Success Message */}
                        {kycSuccess && (
                            <div className="p-4 bg-green-900/30 border border-green-500/30 rounded-xl flex items-center gap-3 animate-fade-in">
                                <CheckCircle className="w-6 h-6 text-green-400" />
                                <p className="text-green-300 font-semibold">{kycSuccess}</p>
                            </div>
                        )}
                        
                        {/* Error Message */}
                        {kycError && (
                            <div className="p-4 bg-red-900/30 border border-red-500/30 rounded-xl flex items-center gap-3 animate-fade-in">
                                <AlertCircle className="w-6 h-6 text-red-400" />
                                <p className="text-red-300 font-semibold">{kycError}</p>
                            </div>
                        )}
                        
                        {/* Header Section – Trust & Identity */}
                        <div className="flex items-center justify-between border-b border-white/10 pb-4">
                            <div>
                                <h4 className="text-xl font-bold text-white flex items-center gap-2">
                                    <Shield className="w-6 h-6 text-teal-400" />
                                    Loan Agreement & Borrower Consent
                                </h4>
                                <p className="text-gray-400 text-sm mt-1">Check your terms and evidence before signing. Each required instrument has a separate signing record.</p>
                            </div>
                            <div className="flex gap-2 flex-wrap justify-end">
                                <span className="px-3 py-1 bg-blue-500/10 border border-blue-500/30 rounded-full text-blue-400 text-[10px] font-bold tracking-wider">LOAN AGREEMENT</span>
                            </div>
                        </div>

                        {kycStatus.offer_required && <OfferPanel key={kycStatus.offer_version} applicationId={applicationId} mode="customer" token={getToken() ?? ""} onChanged={() => void fetchKycStatus(applicationId)} />}
                        {kycStatus.offer_required && kycStatus.offer_accepted && !!kycStatus.signing_blockers?.length && (
                            <section role="status" className="rounded-xl bg-slate-800 p-5">
                                <h5 className="font-semibold text-white">Waiting for participant signatures</h5>
                                <ul className="mt-2 space-y-1 text-sm text-amber-200">
                                    {kycStatus.signing_blockers.map(item => <li key={item}>{item}</li>)}
                                </ul>
                            </section>
                        )}
                        {!agreement && (!kycStatus.offer_required || (kycStatus.offer_accepted && !kycStatus.signing_blockers?.length)) && (
                            <div className="text-center py-12 bg-gray-800/50 rounded-2xl border border-dashed border-white/10">
                                <div className="w-16 h-16 bg-teal-900/30 rounded-full flex items-center justify-center mx-auto mb-4 animate-pulse">
                                    <FileText className="w-8 h-8 text-teal-400" />
                                </div>
                                <h5 className="text-white font-semibold mb-2">Agreement review</h5>
                                <p className="text-gray-400 text-sm mb-6 max-w-xs mx-auto">Open the agreement to check the loan terms and signing requirements.</p>
                                <button
                                    onClick={() => fetchAgreement(applicationId)}
                                    className="px-8 py-3 bg-teal-500 hover:bg-teal-400 text-white rounded-xl font-bold transition-all shadow-lg shadow-teal-500/20"
                                >
                                    Review loan agreement
                                </button>
                            </div>
                        )}

                        {agreement && (
                            <div className="space-y-8">
                                {/* Professional Header */}
                                <div className="flex flex-col md:flex-row justify-between items-start md:items-center border-b border-white/10 pb-6 gap-4">
                                    <div>
                                        <h3 className="text-2xl font-bold text-white flex items-center gap-3">
                                            <FileText className="w-8 h-8 text-teal-400" />
                                            Loan Agreement
                                        </h3>
                                        <p className="text-gray-400 text-sm mt-1">Agreement ID: <span className="text-teal-400 font-mono">{agreement.id.toUpperCase().slice(0, 8)}</span> | Version {agreement.agreement_version}</p>
                                    </div>
                                    <div className="flex items-center gap-3 bg-teal-500/10 px-4 py-2 rounded-lg border border-teal-500/20">
                                        <ShieldCheck className="w-5 h-5 text-teal-400" />
                                        <span className="text-teal-400 font-bold text-sm tracking-widest uppercase">{agreement.signed_at ? 'SIGNED' : 'DRAFT'}</span>
                                    </div>
                                </div>

                                {/* The "Document" paper - PREMIUM DARK THEME */}
                                <div className="bg-[#0f172a] rounded-xl overflow-hidden shadow-[0_0_50px_-12px_rgba(0,0,0,0.5)] border border-white/10 relative">
                                    {/* Watermark */}
                                    <div className="absolute inset-0 flex items-center justify-center pointer-events-none opacity-[0.02] rotate-[-45deg]">
                                        <p className="text-white text-9xl font-black">{agreement.status || "CONFIDENTIAL"}</p>
                                    </div>

                                    <div className="p-8 md:p-12 text-gray-200 space-y-8 relative z-10">
                                        <div className="flex justify-between items-start">
                                            <div className="space-y-1">
                                                <h4 className="font-black text-3xl text-white tracking-tighter flex items-center gap-2">
                                                    <Sparkles className="w-6 h-6 text-teal-400" />
                                                    LoanAdvisor
                                                </h4>
                                                <p className="text-xs text-gray-500 font-medium">Financial Services</p>
                                            </div>
                                            <div className="text-right space-y-1">
                                                <div className="inline-flex flex-col items-end">
                                                    <p className="text-[10px] font-bold text-gray-500 uppercase tracking-widest">Digital Issue Date</p>
                                                    <p className="font-bold text-sm text-white">{new Date().toLocaleDateString('en-IN', { day: '2-digit', month: 'long', year: 'numeric' })}</p>
                                                </div>
                                            </div>
                                        </div>

                                        <div className="h-px bg-white/10" />

                                        {/* Summary Grid - High Tech Look */}
                                        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-4 gap-6">
                                            <div className="p-5 bg-white/5 rounded-xl border border-white/10 hover:border-teal-500/30 transition-colors group">
                                                <p className="text-[10px] font-bold text-gray-500 uppercase mb-2 group-hover:text-teal-400 transition-colors">Principal Amount</p>
                                                <p className="text-2xl font-black text-white">{formatCurrency(agreement.loan_amount)}</p>
                                            </div>
                                            <div className="p-5 bg-white/5 rounded-xl border border-white/10 hover:border-teal-500/30 transition-colors group">
                                                <p className="text-[10px] font-bold text-gray-500 uppercase mb-2 group-hover:text-teal-400 transition-colors">Interest Rate (p.a)</p>
                                                <p className="text-2xl font-black text-teal-400">{agreement.interest_rate}%</p>
                                            </div>
                                            <div className="p-5 bg-white/5 rounded-xl border border-white/10 hover:border-teal-500/30 transition-colors group">
                                                <p className="text-[10px] font-bold text-gray-500 uppercase mb-2 group-hover:text-teal-400 transition-colors">Tenure</p>
                                                <p className="text-2xl font-black text-white">{agreement.tenure_months} Months</p>
                                            </div>
                                            <div className="p-5 bg-white/5 rounded-xl border border-white/10 hover:border-emerald-500/30 transition-colors group">
                                                <p className="text-[10px] font-bold text-gray-500 uppercase mb-2 group-hover:text-emerald-400 transition-colors">Monthly EMI</p>
                                                <p className="text-2xl font-black text-emerald-400">{formatCurrency(agreement.emi_amount)}</p>
                                            </div>
                                        </div>

                                        {/* Detailed Terms Table - Dark Variant */}
                                        <div className="overflow-hidden border border-white/10 rounded-xl bg-white/[0.02]">
                                            <table className="w-full text-sm text-left">
                                                <thead className="bg-white/5 text-gray-400 uppercase text-[10px] font-bold tracking-wider">
                                                    <tr>
                                                        <th className="px-6 py-4">Description</th>
                                                        <th className="px-6 py-4">Details / Terms</th>
                                                    </tr>
                                                </thead>
                                                <tbody className="divide-y divide-white/5">
                                                    <tr className="hover:bg-white/[0.02] transition-colors">
                                                        <td className="px-6 py-4 font-semibold text-gray-400">Processing Fee</td>
                                                        <td className="px-6 py-4 text-white font-medium">{formatCurrency(agreement.processing_fee)} <span className="text-gray-500 text-xs ml-2 font-normal">(Deducted from disbursement)</span></td>
                                                    </tr>
                                                    <tr className="hover:bg-white/[0.02] transition-colors">
                                                        <td className="px-6 py-4 font-semibold text-gray-400">Total Repayment</td>
                                                        <td className="px-6 py-4 font-bold text-white text-lg">{formatCurrency(agreement.total_payable)}</td>
                                                    </tr>
                                                    <tr className="hover:bg-white/[0.02] transition-colors">
                                                        <td className="px-6 py-4 font-semibold text-gray-400">Late Payment Penalty</td>
                                                        <td className="px-6 py-4 text-rose-400 font-bold">2.0% per month on overdue amount</td>
                                                    </tr>
                                                    <tr className="hover:bg-white/[0.02] transition-colors">
                                                        <td className="px-6 py-4 font-semibold text-gray-400">Prepayment Option</td>
                                                        <td className="px-6 py-4 text-emerald-400 font-bold italic">Allowed after 6 EMIs with 0% NIL penalty</td>
                                                    </tr>
                                                    <tr className="hover:bg-white/[0.02] transition-colors">
                                                        <td className="px-6 py-4 font-semibold text-gray-400">Signature method</td>
                                                        <td className="px-6 py-4 text-gray-300">Drawn signature and recorded consent</td>
                                                    </tr>
                                                </tbody>
                                            </table>
                                        </div>

                                        {hasIndependentSigning(agreement.agreement_version) && <div className="space-y-2 text-sm text-slate-200">
                                            <p>Review the agreement before signing. To inspect verified uploads, download the PDF and open its Attachments panel. The lender signs separately in section 21.</p>
                                            <ReportActions agreement key={applicationId} reference={applicationId}
                                                load={signal => authFetch("/kyc/" + encodeURIComponent(applicationId) + "/agreement/download", { signal, cache: "no-store" })} />
                                        </div>}
                                        {/* Full Text Area */}
                                        <div className="space-y-4">
                                            <h5 className="font-bold text-white text-lg flex items-center gap-3">
                                                <div className="h-6 w-1 bg-teal-500 rounded-full" />
                                                {agreement.agreement_text.includes('\f') ? 'Sections 1–20 · Signature in section 21 · Instructions and annexures 22–' + agreement.agreement_text.split('\f').length : 'Standard Terms & Conditions'}
                                            </h5>
                                            <div className="p-6 bg-black/30 rounded-xl border border-white/5 max-h-96 overflow-y-auto leading-relaxed text-gray-200 text-sm scrollbar-thin scrollbar-thumb-white/10">
                                                {agreement.agreement_text.split('\f').map((page, i) => (
                                                    agreement.agreement_text.includes('\f') ? <details key={i} className="border-b border-white/10 py-3">
                                                    <summary className="cursor-pointer text-teal-300">Section {i + 1} · {page.split('\n')[0]}</summary>
                                                    <div className={page.startsWith('Amortization') ? 'overflow-x-auto whitespace-pre font-mono text-xs py-3' : 'whitespace-pre-wrap py-3'}>{page.slice(page.indexOf('\n'))}</div>
                                                </details> : <p key={i} className="whitespace-pre-line">{page}</p>
                                                ))}
                                            </div>
                                        </div>

                                        {/* Lender repayment account (Dark Emerald Theme) */}
                                        {repaymentAccount && (
                                            <div className="p-6 bg-emerald-950/20 rounded-xl border border-emerald-500/20 space-y-4 shadow-[inset_0_0_20px_rgba(16,185,129,0.05)]">
                                                <h5 className="font-bold text-emerald-400 flex items-center gap-2">
                                                    <Landmark className="w-5 h-5" />
                                                    Official Disbursement Accounts
                                                </h5>
                                                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                                                    <div className="p-4 bg-[#0f172a] rounded-xl border border-emerald-500/10 hover:border-emerald-500/30 transition-all shadow-lg group">
                                                        <p className="font-bold text-emerald-400 mb-2 group-hover:text-white transition-colors">{repaymentAccount.bank_name}</p>
                                                        <div className="space-y-1">
                                                            <div className="flex justify-between text-[11px]">
                                                                <span className="text-gray-500 uppercase font-bold">A/C Number</span>
                                                                <span className="text-gray-200 font-mono tracking-wider">{repaymentAccount.account_number}</span>
                                                            </div>
                                                            <div className="flex justify-between text-[11px]">
                                                                <span className="text-gray-500 uppercase font-bold">IFSC Code</span>
                                                                <span className="text-gray-200 font-mono tracking-wider">{repaymentAccount.ifsc_code}</span>
                                                            </div>
                                                        </div>
                                                    </div>
                                                </div>
                                                <p className="text-[10px] text-emerald-500/60 italic font-medium flex items-center gap-2">
                                                    <ShieldCheck className="w-3 h-3" />
                                                    Verify the account details before authorising any debit.
                                                </p>
                                            </div>
                                        )}

                                        <div className="flex flex-col lg:flex-row justify-between items-end gap-12 pt-8 border-t border-white/10">
                                            <div className="max-w-md w-full space-y-5">
                                                {/* Drawn Signature Pad */}
                                                <SignaturePad
                                                    disabled={agreement.signed_at !== null}
                                                    onChange={setSignaturePng}
                                                />

                                                {/* Security Info */}
                                                <div className="grid grid-cols-2 gap-3">
                                                    <div className="p-3 bg-blue-950/20 border border-blue-500/20 rounded-lg">
                                                        <div className="flex items-center gap-2 mb-1">
                                                            <ShieldCheck className="w-3 h-3 text-blue-400" />
                                                            <p className="text-xs font-bold text-blue-400 uppercase">IP record</p>
                                                        </div>
                                                        <p className="text-xs text-gray-500">Hashed at signing</p>
                                                    </div>
                                                    <div className="p-3 bg-purple-950/20 border border-purple-500/20 rounded-lg">
                                                        <div className="flex items-center gap-2 mb-1">
                                                            <Clock className="w-3 h-3 text-purple-400" />
                                                            <p className="text-xs font-bold text-purple-400 uppercase">Timestamp</p>
                                                        </div>
                                                        <p className="text-xs text-gray-500">{new Date().toLocaleTimeString()}</p>
                                                    </div>
                                                </div>

                                                <label className="flex items-start gap-4 cursor-pointer group p-4 rounded-xl hover:bg-white/5 transition-all border border-transparent hover:border-white/10">
                                                    <div className="relative flex items-center mt-1">
                                                        <input
                                                            type="checkbox"
                                                            checked={agreementConsent}
                                                            onChange={(e) => setAgreementConsent(e.target.checked)}
                                                            className="w-5 h-5 rounded-md border-white/20 bg-gray-800 text-teal-500 focus:ring-teal-500/50 transition-all"
                                                        />
                                                    </div>
                                                    <p className="text-[11px] leading-relaxed text-gray-400 group-hover:text-gray-200 transition-colors font-medium">
                                                        {agreement.consent_statement || 'I have read and agree to the loan agreement and the accompanying instructions where included.'}
                                                    </p>
                                                </label>

                                                <div className="flex gap-4">
                                                    <button
                                                        type="button"
                                                        onClick={() => signAgreement(applicationId)}
                                                        disabled={!agreementConsent || !signaturePng || agreement.signed_at !== null || signingInProgress}
                                                        className="flex-1 py-4 bg-gradient-to-r from-teal-500 to-emerald-600 disabled:opacity-30 disabled:from-gray-700 disabled:to-gray-800 disabled:cursor-not-allowed rounded-xl text-white font-black text-xs tracking-[0.2em] uppercase hover:scale-[1.02] active:scale-[0.98] transition-all shadow-[0_10px_20px_-10px_rgba(20,184,166,0.3)] flex items-center justify-center gap-3 group"
                                                    >
                                                        {signingInProgress ? (
                                                            <>
                                                                <Loader2 className="w-4 h-4 animate-spin" />
                                                                PROCESSING...
                                                            </>
                                                        ) : agreement.signed_at ? (
                                                            <>
                                                                <Lock className="w-4 h-4" />
                                                                SIGNED & TRANSMITTED
                                                            </>
                                                        ) : (
                                                            <>
                                                                <PenTool className="w-4 h-4 group-hover:rotate-12 transition-transform" />
                                                                Digitally Sign Now
                                                            </>
                                                        )}
                                                    </button>
                                                    <button
                                                        onClick={() => handleDownloadAgreement(applicationId)}
                                                        className="px-6 bg-white/5 text-gray-400 rounded-xl hover:bg-white/10 hover:text-white transition-all border border-white/10 group"
                                                        title="Download Official Agreement"
                                                    >
                                                        <Download className="w-5 h-5 group-hover:-translate-y-1 transition-transform" />
                                                    </button>
                                                </div>
                                            </div>

                                            {agreement.signed_at ? (
                                                <div className="relative">
                                                    <div className="rounded-lg border border-teal-500/30 p-5 text-teal-200">
                                                        <p className="font-semibold">Borrower signature recorded</p>
                                                        <p className="text-xs">{new Date(agreement.signed_at).toLocaleString()}</p>
                                                    </div>
                                                </div>
                                            ) : (
                                                <div className="w-48 h-32 border-2 border-dashed border-white/10 rounded-2xl flex flex-col items-center justify-center text-gray-600 space-y-2 opacity-50 bg-white/[0.01]">
                                                    <PenTool className="w-8 h-8 opacity-20" />
                                                    <span className="text-[10px] font-bold uppercase tracking-widest text-center">Awaiting<br />Borrower signature</span>
                                                </div>
                                            )}
                                        </div>
                                    </div>
                                </div>

                                <div className="border-t border-slate-700 py-4 text-sm text-slate-400">
                                    LoanAdvisor Financial Services · {agreement.agreement_version} · Contact support with your application reference for corrections.
                                </div>
                            </div>
                        )}
                    </div>
                )}

                {/* Step 4: Complete */}
                {kycStep === 4 && (
                    <div className="space-y-6">
                        <ReportActions agreement key={applicationId} reference={applicationId}
                            load={signal => authFetch("/kyc/" + encodeURIComponent(applicationId) + "/agreement/download", { signal, cache: "no-store" })} />
                        <Instruments key={applicationId} id={applicationId} request={authFetch} onRefresh={() => void fetchKycStatus(applicationId, true)} />
                        {kycStatus?.can_proceed_to_disbursement ? (
                            <div className="text-center space-y-6">
                                {/* Success Icon */}
                                <div className="w-24 h-24 mx-auto bg-gradient-to-r from-green-500 to-teal-500 rounded-full flex items-center justify-center shadow-2xl">
                                    <CheckCircle className="w-12 h-12 text-white" />
                                </div>
                                
                                {/* Success Message */}
                                <div>
                                    <h4 className="text-3xl font-bold text-white mb-2">🎉 KYC Completed Successfully!</h4>
                                    <p className="text-gray-400 text-lg">Your verification is complete and approved</p>
                                </div>

                                {/* Success Details Card */}
                                <div className="bg-gradient-to-br from-green-900/40 to-teal-900/40 border border-green-500/30 rounded-xl p-6 backdrop-blur-sm">
                                    <div className="space-y-4">
                                        <div className="flex items-center justify-between pb-3 border-b border-green-500/20">
                                            <span className="text-gray-400">Application Ref</span>
                                            <span className="text-white font-mono">{applicationId.slice(0, 8).toUpperCase()}</span>
                                        </div>
                                        <div className="flex items-center justify-between pb-3 border-b border-green-500/20">
                                            <span className="text-gray-400">Verification Status</span>
                                            <span className="text-green-400 font-semibold flex items-center gap-2">
                                                <CheckCircle className="w-4 h-4" />
                                                Verified & Approved
                                            </span>
                                        </div>
                                        <div className="flex items-center justify-between">
                                            <span className="text-gray-400">Disbursement Timeline</span>
                                            <span className="text-white font-semibold">24-48 hours</span>
                                        </div>
                                    </div>
                                </div>

                                {/* Next Steps */}
                                <div className="bg-blue-900/20 border border-blue-500/30 rounded-xl p-5">
                                    <h5 className="text-blue-300 font-semibold mb-3 flex items-center gap-2">
                                        <AlertCircle className="w-5 h-5" />
                                        What Happens Next?
                                    </h5>
                                    <ul className="text-gray-300 text-sm space-y-2 text-left">
                                        <li className="flex items-start gap-2">
                                            <CheckCircle className="w-4 h-4 text-green-400 mt-0.5 flex-shrink-0" />
                                            <span>Our team will verify your submitted documents</span>
                                        </li>
                                        <li className="flex items-start gap-2">
                                            <CheckCircle className="w-4 h-4 text-green-400 mt-0.5 flex-shrink-0" />
                                            <span>Loan amount will be credited to your bank account</span>
                                        </li>
                                        <li className="flex items-start gap-2">
                                            <CheckCircle className="w-4 h-4 text-green-400 mt-0.5 flex-shrink-0" />
                                            <span>You'll receive SMS & email confirmation upon disbursement</span>
                                        </li>
                                    </ul>
                                </div>

                                {/* Action Button */}
                                <button type="button" onClick={() => completeKyc(applicationId)}
                                    className="w-full py-3 bg-teal-300 rounded-xl text-slate-950 font-semibold">
                                    Confirm KYC & request disbursement
                                </button>
                                <button
                                    onClick={() => setActiveSection('home')}
                                    className="w-full py-4 bg-gradient-to-r from-teal-500 to-green-500 hover:from-teal-600 hover:to-green-600 rounded-xl text-white font-semibold text-lg transition-all shadow-lg"
                                >
                                    Back to Dashboard
                                </button>
                            </div>
                        ) : (
                            <div className="text-center space-y-6">
                                {/* Pending Icon */}
                                <div className="w-20 h-20 mx-auto bg-gradient-to-r from-blue-500 to-purple-500 rounded-full flex items-center justify-center">
                                    <CheckCircle className="w-10 h-10 text-white" />
                                </div>
                                <h4 className="text-2xl font-bold text-white">Almost There!</h4>
                                <p className="text-gray-400">Complete any remaining signatures. You can request payout once verification is complete.</p>

                                {/* Checklist */}
                                <div className="bg-gray-800/50 border border-gray-700 rounded-xl p-6 text-left">
                                    <h5 className="text-white font-semibold mb-4">Verification Checklist:</h5>
                                    <div className="space-y-3">
                                        <div className={`flex items-center gap-3 ${kycStatus?.step_1_documents === 'COMPLETED' ? 'text-green-400' : 'text-yellow-400'}`}>
                                            <CheckCircle className="w-5 h-5" />
                                            <span>
                                                {kycStatus?.step_1_documents === 'COMPLETED'
                                                    ? `Documents Verified by Admin (${kycStatus?.step_1_docs_verified ?? 0} verified)`
                                                    : `Documents Uploaded (${kycStatus?.step_1_docs_uploaded ?? 0}). Awaiting admin verification.`}
                                            </span>
                                        </div>
                                        <div className={`flex items-center gap-3 ${kycStatus?.step_2_bank_details === 'COMPLETED' ? 'text-green-400' : 'text-yellow-400'}`}>
                                            <CheckCircle className="w-5 h-5" />
                                            <span>{kycStatus?.step_2_bank_details === 'COMPLETED' ? 'Bank Details Submitted' : 'Bank Details Pending'}</span>
                                        </div>
                                        <div className={`flex items-center gap-3 ${kycStatus?.step_3_agreement === 'COMPLETED' ? 'text-green-400' : 'text-yellow-400'}`}>
                                            <CheckCircle className="w-5 h-5" />
                                            <span>{kycStatus?.step_3_agreement === 'COMPLETED' ? 'Agreement Signed' : 'Agreement Pending'}</span>
                                        </div>
                                    </div>
                                </div>


                            </div>
                        )}
                    </div>
                )}

            </div>
        );
    };



    // REPAYMENTS SECTION
    const renderRepaymentsSection = () => {
        const totalPaidEmis = repayments.filter(r => r.payment_status === "PAID").length;
        const nextEmiAmount = nextDueEmi?.emi_amount ?? 0;
        const payableAmount = paymentResult?.amount ?? paymentTarget?.emi_amount ?? nextEmiAmount;
        const loanForRate = (nextDueEmi && loanApplications.find(l => l.id === nextDueEmi.application_id))
            || activeLoan;
        const interestRate = loanForRate?.interest_rate;

        return (
            <div className="space-y-6">
                <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                    <h3 className="text-xl font-semibold text-white mb-6">Repayments & EMIs</h3>

                    {repaymentsLoading ? (
                        <div className="text-center py-8 text-gray-400">Loading repayments...</div>
                    ) : repayments.length === 0 ? (
                        <div className="text-center py-8">
                            <p className="text-gray-400">No repayment schedule found.</p>
                        </div>
                    ) : (
                        <>
                            <div className="grid grid-cols-1 md:grid-cols-3 gap-4 mb-6">
                                <div className="p-4 bg-yellow-500/10 border border-yellow-500/30 rounded-xl">
                                    <p className="text-gray-400 text-sm">Next EMI Due</p>
                                    <p className="text-2xl font-bold text-white mt-1">{formatCurrency(nextEmiAmount)}</p>
                                    <p className="text-yellow-400 text-sm mt-1 flex items-center gap-1">
                                        <Calendar className="w-4 h-4" />
                                        {nextDueEmi ? new Date(nextDueEmi.due_date).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : 'All EMIs paid'}
                                    </p>
                                </div>
                                <div className="p-4 bg-green-500/10 border border-green-500/30 rounded-xl">
                                    <p className="text-gray-400 text-sm">EMIs Paid</p>
                                    <p className="text-2xl font-bold text-white mt-1">{totalPaidEmis}</p>
                                    <p className="text-green-400 text-sm mt-1">of {repayments.length} total</p>
                                </div>
                                {interestRate != null && (
                                    <div className="p-4 bg-teal-500/10 border border-teal-500/30 rounded-xl">
                                        <p className="text-gray-400 text-sm">Interest Rate</p>
                                        <p className="text-2xl font-bold text-white mt-1">{interestRate}%</p>
                                        <p className="text-teal-400 text-sm mt-1">per annum</p>
                                    </div>
                                )}
                            </div>

                            {/* Repayment History Table */}
                            <div className="overflow-hidden rounded-xl border border-gray-700">
                                <table className="w-full text-sm text-left text-gray-400">
                                    <thead className="bg-gray-700/50 text-gray-300 uppercase font-medium">
                                        <tr>
                                            <th className="px-4 py-3">EMI No</th>
                                            <th className="px-4 py-3">Due Date</th>
                                            <th className="px-4 py-3">Amount</th>
                                            <th className="px-4 py-3">Status</th>
                                            <th className="px-4 py-3">Paid On</th>
                                        </tr>
                                    </thead>
                                    <tbody className="divide-y divide-gray-700">
                                        {repayments.map((r) => (
                                            <tr key={r.id} className="hover:bg-gray-700/30">
                                                <td className="px-4 py-3">#{r.emi_number}</td>
                                                <td className="px-4 py-3">{new Date(r.due_date).toLocaleDateString()}</td>
                                                <td className="px-4 py-3 font-medium text-white">{formatCurrency(r.emi_amount)}</td>
                                                <td className="px-4 py-3">
                                                    <span className={`px-2 py-1 rounded-full text-xs font-medium ${r.payment_status === 'PAID' ? 'bg-green-500/20 text-green-400' :
                                                        r.payment_status === 'OVERDUE' ? 'bg-red-500/20 text-red-400' :
                                                            'bg-yellow-500/20 text-yellow-400'
                                                        }`}>
                                                        {r.payment_status}
                                                    </span>
                                                </td>
                                                <td className="px-4 py-3">{r.payment_date ? new Date(r.payment_date).toLocaleDateString() : '-'}</td>
                                            </tr>
                                        ))}
                                    </tbody>
                                </table>
                            </div>

                            {nextDueEmi?.simulation_enabled && (
                                <button onClick={handlePayNow} className="mt-6 w-full rounded-xl bg-teal-300 py-3 font-semibold text-slate-950">
                                    Simulate instalment payment
                                </button>
                            )}
                        </>
                    )}
                </div>
                {Array.from(new Set(repayments.filter(r => r.sandbox_servicing).map(r => r.application_id))).map(id => (
                    <div key={id} className="space-y-4">
                        {stages.get(id) !== 'CLOSED' && <Mandates key={repayments.find(r => r.application_id === id && r.payment_status !== 'PAID')?.id} applicationId={id} />}
                        <Prepayment applicationId={id} onChanged={() => {
                            void fetchRepayments(true);
                            void fetchLoanApplications(true);
                        }} />
                    </div>
                ))}
                {showPaymentGateway && paymentTarget && (
                    <div className="fixed inset-0 z-50 grid place-items-center bg-black/80 p-4">
                        <section role="dialog" aria-modal="true" aria-label="Simulated payment" className="w-full max-w-md space-y-5 rounded-2xl border border-slate-700 bg-slate-900 p-6 text-slate-100">
                            <h3 className="text-xl font-semibold">Simulated instalment payment</h3>
                            <p className="text-sm text-slate-300">This updates the demo repayment schedule. No money is transferred.</p>
                            <p>EMI {paymentTarget.emi_number} · {formatCurrency(payableAmount)}</p>
                            {paymentStep === "success" ? <p role="status">Recorded · {paymentResult?.reference}</p> : <>
                                <label className="block">Simulated method
                                    <select value={paymentMethod || ""} disabled={paymentStep === "processing"} onChange={e => setPaymentMethod(e.target.value as PaymentMethod)}
                                        className="mt-2 block w-full rounded-lg border border-slate-600 bg-slate-950 p-3">
                                        <option value="">Choose method</option><option value="upi">UPI</option>
                                        <option value="card">Card</option><option value="netbanking">Net banking</option><option value="wallet">Wallet</option>
                                    </select>
                                </label>
                                <button disabled={!paymentMethod || paymentStep === "processing" || paymentTarget.id !== nextDueEmi?.id}
                                    onClick={processPayment} className="rounded-lg bg-teal-300 px-4 py-2 font-semibold text-slate-950 disabled:opacity-50">
                                    {paymentStep === "processing" ? "Recording…" : "Confirm simulation"}
                                </button>
                            </>}
                            <button disabled={paymentStep === "processing"} onClick={closePaymentGateway} className="block text-teal-300">Close</button>
                        </section>
                    </div>
                )}
            </div>
        );
    };

    // DOCUMENTS SECTION - KYC documents uploaded across the user's applications
    const renderDocumentsSection = () => (
        <div className="space-y-6">
            <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                <h3 className="text-xl font-semibold text-white mb-6">Documents</h3>
                {userDocumentsLoading ? (
                    <p className="text-gray-400">Loading documents...</p>
                ) : userDocuments.length === 0 ? (
                    <p className="text-gray-400">No documents uploaded yet. Open your loan in My Loans and choose KYC & bank to upload documents.</p>
                ) : (
                    <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                        {userDocuments.map((doc) => (
                            <div key={doc.id} className="p-4 bg-white/5 border border-white/10 rounded-xl flex items-center justify-between">
                                <div className="flex items-center gap-3">
                                    <FolderOpen className="w-5 h-5 text-teal-400" />
                                    <div>
                                        <p className="text-white font-medium">{(doc.document_type || doc.file_name || '').replace(/_/g, ' ')}</p>
                                        {doc.uploaded_at && <p className="text-gray-500 text-xs">Uploaded: {new Date(doc.uploaded_at).toLocaleDateString()}</p>}
                                    </div>
                                </div>
                                <span className={`px-3 py-1 rounded-full text-xs font-medium ${doc.verification_status === 'VERIFIED'
                                    ? 'bg-green-500/20 text-green-400'
                                    : doc.verification_status === 'REJECTED'
                                        ? 'bg-red-500/20 text-red-400'
                                        : 'bg-yellow-500/20 text-yellow-400'
                                    }`}>
                                    {doc.verification_status === 'VERIFIED' ? 'Verified' : doc.verification_status === 'REJECTED' ? 'Rejected' : 'Pending'}
                                </span>
                            </div>
                        ))}
                    </div>
                )}
                <button
                    onClick={() => setActiveSection('loans')}
                    className="mt-4 w-full py-3 bg-white/10 hover:bg-white/20 border border-white/20 rounded-xl text-white font-medium transition"
                >
                    + Upload Document
                </button>
            </div>
        </div>
    );

    // SECURITY & SETTINGS SECTION (Combined)
    const renderSecuritySection = () => (
        <div className="space-y-6">
            {/* Sub-navigation tabs */}
            <div className="flex gap-2 overflow-x-auto pb-2">
                {[
                    { key: "account", label: "Account Details", icon: User },

                    { key: "security", label: "Security", icon: Shield },
                    { key: "consent", label: "Consent", icon: FileText },
                    { key: "communication", label: "Communication", icon: Bell },
                ].map((tab) => {
                    const Icon = tab.icon;
                    return (
                        <button
                            key={tab.key}
                            onClick={() => setSecuritySubSection(tab.key as typeof securitySubSection)}
                            className={`flex items-center gap-2 px-4 py-2 rounded-xl whitespace-nowrap transition ${securitySubSection === tab.key
                                ? 'bg-teal-900 text-teal-400 border border-teal-700'
                                : 'bg-gray-800 text-gray-400 hover:bg-gray-700 border border-gray-700'
                                }`}
                        >
                            <Icon className="w-4 h-4" />
                            {tab.label}
                        </button>
                    );
                })}
            </div>

            {/* Account Details Tab */}
            {securitySubSection === "account" && (
                <div className="space-y-6">
                    {/* Profile Overview - Moved Here */}
                    {profileData?.user && <ProfileOverview user={profileData.user} />}

                    {/* Account Information Card */}
                    <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                        <h3 className="text-xl font-semibold text-white mb-6 flex items-center gap-2">
                            <User className="w-5 h-5 text-teal-400" />
                            Account Information
                        </h3>
                        {accountLoading ? (
                            <p className="text-gray-400">Loading account details...</p>
                        ) : accountData ? (
                            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                                <div className="p-4 bg-white/5 rounded-xl">
                                    <p className="text-gray-400 text-sm">Customer ID</p>
                                    <p className="text-white font-mono font-semibold text-lg">{accountData.customer_id}</p>
                                </div>
                                <div className="p-4 bg-white/5 rounded-xl">
                                    <p className="text-gray-400 text-sm">Full Name</p>
                                    <p className="text-white font-semibold">{accountData.title} {accountData.first_name} {accountData.middle_name} {accountData.last_name}</p>
                                </div>
                                <div className="p-4 bg-white/5 rounded-xl">
                                    <p className="text-gray-400 text-sm">Mobile Number</p>
                                    <p className="text-white font-medium">{accountData.mobile_number}</p>
                                </div>
                                <div className="p-4 bg-white/5 rounded-xl">
                                    <p className="text-gray-400 text-sm">Email Address</p>
                                    <p className="text-white font-medium">{accountData.email}</p>
                                </div>
                                <div className="p-4 bg-white/5 rounded-xl">
                                    <p className="text-gray-400 text-sm">Date of Birth</p>
                                    <p className="text-white font-medium">{accountData.date_of_birth || 'Not set'}</p>
                                </div>
                                <div className="p-4 bg-white/5 rounded-xl">
                                    <p className="text-gray-400 text-sm">Gender</p>
                                    <p className="text-white font-medium">{accountData.gender || 'Not set'}</p>
                                </div>
                                <div className="p-4 bg-white/5 rounded-xl md:col-span-2">
                                    <p className="text-gray-400 text-sm">Address</p>
                                    <p className="text-white font-medium">
                                        {accountData.address_line1}, {accountData.address_line2}, {accountData.city}, {accountData.state} - {accountData.pincode}
                                    </p>
                                </div>
                                <div className="p-4 bg-white/5 rounded-xl">
                                    <p className="text-gray-400 text-sm">PAN Number</p>
                                    <p className="text-white font-mono">{accountData.pan_number ? `${accountData.pan_number.slice(0, 4)}****${accountData.pan_number.slice(-2)}` : 'Not set'}</p>
                                </div>
                                <div className="p-4 bg-white/5 rounded-xl">
                                    <p className="text-gray-400 text-sm">KYC Status</p>
                                    <span className={`px-3 py-1 rounded-full text-sm font-medium ${accountData.kyc_verified
                                        ? 'bg-green-500/20 text-green-400 border border-green-500/30'
                                        : 'bg-yellow-500/20 text-yellow-400 border border-yellow-500/30'
                                        }`}>
                                        {accountData.kyc_verified ? '✓ Verified' : '⏳ Pending'}
                                    </span>
                                </div>
                                <div className="p-4 bg-white/5 rounded-xl">
                                    <p className="text-gray-400 text-sm">Account Created</p>
                                    <p className="text-white font-medium">{new Date(accountData.created_at).toLocaleDateString()}</p>
                                </div>
                                <div className="p-4 bg-white/5 rounded-xl">
                                    <p className="text-gray-400 text-sm">Account Role</p>
                                    <span className="px-3 py-1 bg-teal-500/20 text-teal-400 rounded-full text-sm font-medium">
                                        {accountData.role === 'bank_officer' ? 'Bank Officer' : 'Customer'}
                                    </span>
                                </div>
                            </div>
                        ) : (
                            <p className="text-gray-400">Unable to load account details</p>
                        )}
                    </div>

                    {/* Error/Success Messages */}
                    {changeError && (
                        <div className="p-4 bg-red-500/20 border border-red-500/30 rounded-xl text-red-400">{changeError}</div>
                    )}
                    {changeSuccess && (
                        <div className="p-4 bg-green-500/20 border border-green-500/30 rounded-xl text-green-400">{changeSuccess}</div>
                    )}

                    {/* Change Password Card */}
                    <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                        <h3 className="text-xl font-semibold text-white mb-6 flex items-center gap-2">
                            <Shield className="w-5 h-5 text-teal-400" />
                            Change Password
                        </h3>
                        <div className="space-y-4 max-w-md">
                            {([
                                ['current', 'Current Password', 'Enter current password'],
                                ['new_password', 'New Password', 'Enter new password (min 8 characters)'],
                                ['confirm', 'Confirm New Password', 'Confirm new password'],
                            ] as const).map(([key, label, placeholder]) => (
                                <TextField key={key} label={label} type="password" placeholder={placeholder}
                                    value={passwordForm[key]}
                                    onChange={(e) => setPasswordForm({ ...passwordForm, [key]: e.target.value })}
                                    className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-500 focus:outline-none focus:border-teal-500" />
                            ))}
                            <button
                                onClick={handleChangePassword}
                                className="w-full py-3 bg-teal-500 hover:bg-teal-600 rounded-xl text-white font-semibold transition"
                            >
                                Change Password
                            </button>
                        </div>
                    </div>

                    {/* Change PIN Card */}
                    <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                        <h3 className="text-xl font-semibold text-white mb-6 flex items-center gap-2">
                            <CreditCard className="w-5 h-5 text-teal-400" />
                            Change PIN
                        </h3>
                        <div className="space-y-4 max-w-md">
                            {([
                                ['current', 'Current PIN'],
                                ['new_pin', 'New PIN (6 digits)'],
                                ['confirm', 'Confirm New PIN'],
                            ] as const).map(([key, label]) => (
                                <TextField key={key} label={label} type="password" inputMode="numeric" maxLength={6} placeholder="••••••"
                                    value={pinForm[key]}
                                    onChange={(e) => setPinForm({ ...pinForm, [key]: e.target.value.replace(/\D/g, '').slice(0, 6) })}
                                    className="w-full px-4 py-3 bg-white/10 border border-white/20 rounded-xl text-white placeholder-gray-500 focus:outline-none focus:border-teal-500 tracking-widest" />
                            ))}
                            <button
                                onClick={handleChangePin}
                                className="w-full py-3 bg-teal-500 hover:bg-teal-600 rounded-xl text-white font-semibold transition"
                            >
                                Change PIN
                            </button>
                        </div>
                    </div>

                    {/* Security Notice */}
                    <div className="p-4 bg-yellow-500/10 border border-yellow-500/30 rounded-xl">
                        <div className="flex items-start gap-3">
                            <AlertCircle className="w-5 h-5 text-yellow-400 flex-shrink-0 mt-0.5" />
                            <div>
                                <p className="text-yellow-400 font-medium">Security Notice</p>
                                <p className="text-gray-400 text-sm mt-1">
                                    Password and PIN changes are logged for security. Never share your credentials with anyone.
                                </p>
                            </div>
                        </div>
                    </div>
                </div>
            )}

            {/* Sub-section content - Other tabs */}

            {securitySubSection === "security" && <SecurityManagement security={getRealSecurityData()} />}
            {securitySubSection === "consent" && <ConsentPermissions consents={getRealConsentData()} />}
            {securitySubSection === "communication" && <CommunicationPreferences preferences={profileData.preferences} />}
        </div>
    );

    const getSeverityColor = (severity?: string) => {
        switch (severity) {
            case "CRITICAL": return "bg-red-500/20 text-red-400 border-red-500/30";
            case "WARNING": return "bg-yellow-500/20 text-yellow-400 border-yellow-500/30";
            default: return "bg-teal-500/20 text-teal-400 border-teal-500/30";
        }
    };

    const getCategoryIcon = (category?: string) => {
        switch (category) {
            case "SECURITY": return <Shield className="w-4 h-4" />;
            case "LOAN": return <FileText className="w-4 h-4" />;
            case "KYC": return <FolderOpen className="w-4 h-4" />;
            case "PAYMENT": return <CreditCard className="w-4 h-4" />;
            default: return <User className="w-4 h-4" />;
        }
    };

    const renderActivitySection = () => (
        <div className="space-y-6">
            {/* Category Tabs */}
            <div className="flex flex-wrap gap-2 p-2 bg-gray-900 rounded-xl border border-gray-800">
                {[
                    { key: "all", label: "All Activity", icon: History },
                    { key: "security", label: "Security", icon: Shield },
                    { key: "loans", label: "Loans", icon: FileText },
                    { key: "kyc", label: "KYC", icon: FolderOpen },
                    { key: "payments", label: "Payments", icon: CreditCard },
                    { key: "profile", label: "Profile", icon: User },
                    { key: "sessions", label: "Sessions", icon: Menu },
                ].map(tab => {
                    const Icon = tab.icon;
                    const isActive = activityTab === tab.key;
                    return (
                        <button
                            key={tab.key}
                            onClick={() => setActivityTab(tab.key as typeof activityTab)}
                            className={`flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-medium transition ${isActive
                                ? "bg-teal-900 text-teal-400 border border-teal-700"
                                : "text-gray-400 hover:bg-gray-700 hover:text-white"
                                }`}
                        >
                            <Icon className="w-4 h-4" />
                            {tab.label}
                        </button>
                    );
                })}
            </div>

            {/* Sessions Tab */}
            {activityTab === "sessions" ? (
                <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                    <div className="flex items-center justify-between mb-6">
                        <h3 className="text-xl font-semibold text-white flex items-center gap-2">
                            <Menu className="w-5 h-5 text-teal-400" />
                            Active Sessions
                        </h3>
                        <span className="px-3 py-1 bg-teal-500/20 text-teal-400 rounded-full text-sm">
                            {sessions.length} active
                        </span>
                    </div>
                    {sessions.length === 0 ? (
                        <p className="text-gray-400 text-center py-8">No active sessions found</p>
                    ) : (
                        <div className="space-y-4">
                            {sessions.map((session: SessionItem) => (
                                <div key={session.id} className="p-4 bg-white/5 border border-white/10 rounded-xl flex items-center justify-between">
                                    <div className="flex items-center gap-4">
                                        <div className="w-10 h-10 bg-teal-500/20 rounded-full flex items-center justify-center">
                                            {session.device_type === "Mobile" ? (
                                                <Menu className="w-5 h-5 text-teal-400" />
                                            ) : (
                                                <Menu className="w-5 h-5 text-teal-400" />
                                            )}
                                        </div>
                                        <div>
                                            <p className="text-white font-medium">{session.device_type} - {session.browser}</p>
                                            <p className="text-gray-400 text-sm">{session.os} • {session.location}</p>
                                            <p className="text-gray-500 text-xs mt-1">
                                                Started: {new Date(session.started_at).toLocaleString()}
                                            </p>
                                        </div>
                                    </div>
                                    <div className="flex items-center gap-2">
                                        {session.is_new_device && (
                                            <span className="px-2 py-1 bg-yellow-500/20 text-yellow-400 rounded text-xs">New Device</span>
                                        )}
                                        <button
                                            onClick={() => terminateSession(session.id)}
                                            className="px-3 py-1.5 bg-red-500/20 hover:bg-red-500/30 text-red-400 rounded-lg text-sm transition"
                                        >
                                            End Session
                                        </button>
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}
                </div>
            ) : (
                /* Activity Events */
                <div className="p-6 bg-gray-800 rounded-2xl border border-gray-700">
                    <div className="flex items-center justify-between mb-6">
                        <h3 className="text-xl font-semibold text-white flex items-center gap-2">
                            <History className="w-5 h-5 text-teal-400" />
                            {activityTab === "all" ? "All Activity" : `${activityTab.charAt(0).toUpperCase() + activityTab.slice(1)} Activity`}
                        </h3>
                        <span className="text-gray-400 text-sm">
                            {activityData.total_events || activityData.events?.length || 0} events
                        </span>
                    </div>

                    {activityLoading ? (
                        <div className="text-center py-8 text-gray-400">Loading activity...</div>
                    ) : !activityData.events || activityData.events.length === 0 ? (
                        <div className="text-center py-8">
                            <History className="w-12 h-12 text-gray-600 mx-auto mb-3" />
                            <p className="text-gray-400">No activity found in this category</p>
                            <p className="text-gray-500 text-sm mt-1">Your actions will appear here</p>
                        </div>
                    ) : (
                        <div className="space-y-3">
                            {activityData.events.map((event: ActivityEvent, index: number) => (
                                <div key={event.id || index} className="p-4 bg-white/5 border border-white/10 rounded-xl">
                                    <div className="flex items-start gap-4">
                                        <div className={`w-10 h-10 rounded-full flex items-center justify-center flex-shrink-0 ${getSeverityColor(event.severity)}`}>
                                            {getCategoryIcon(event.category)}
                                        </div>
                                        <div className="flex-1 min-w-0">
                                            <div className="flex items-center gap-2 flex-wrap">
                                                <p className="text-white font-medium">{event.description || event.action}</p>
                                                <span className={`px-2 py-0.5 rounded text-xs ${getSeverityColor(event.severity)}`}>
                                                    {event.severity}
                                                </span>
                                            </div>
                                            <div className="flex flex-wrap gap-3 mt-2 text-sm text-gray-400">
                                                <span className="flex items-center gap-1">
                                                    <Clock className="w-3 h-3" />
                                                    {new Date(event.timestamp).toLocaleString()}
                                                </span>
                                                {event.device && event.device !== "Unknown - Unknown" && (
                                                    <span className="flex items-center gap-1">
                                                        <Menu className="w-3 h-3" />
                                                        {event.device}
                                                    </span>
                                                )}
                                                {event.location && event.location !== "Unknown, Unknown" && (
                                                    <span className="flex items-center gap-1">
                                                        <User className="w-3 h-3" />
                                                        {event.location}
                                                    </span>
                                                )}
                                            </div>
                                        </div>
                                    </div>
                                </div>
                            ))}
                        </div>
                    )}
                </div>
            )}

            {/* Security Notice */}
            <div className="p-4 bg-teal-500/10 border border-teal-500/30 rounded-xl">
                <div className="flex items-start gap-3">
                    <Shield className="w-5 h-5 text-teal-400 flex-shrink-0 mt-0.5" />
                    <div>
                        <p className="text-teal-400 font-medium">RBI Compliance Notice</p>
                        <p className="text-gray-400 text-sm mt-1">
                            All activities are logged immutably for regulatory compliance. Logs cannot be modified or deleted.
                        </p>
                    </div>
                </div>
            </div>
        </div>
    );

    // NOTIFICATIONS SECTION
    const renderNotificationsSection = () => (
        <div className="space-y-6">
            <div className="flex justify-between items-center mb-6">
                <div>
                    <h3 className="text-xl font-semibold text-white">Notifications</h3>
                    <p className="text-gray-400 text-sm">Stay updated with your loan status and alerts</p>
                </div>

            </div>

            <div className="space-y-4">
                {notificationsLoading ? (
                    <div className="text-center py-12">
                        <Loader className="w-8 h-8 text-teal-500 animate-spin mx-auto mb-4" />
                        <p className="text-gray-400">Loading notifications...</p>
                    </div>
                ) : notifications.length === 0 ? (
                    <div className="text-center py-12 bg-gray-800/50 rounded-xl border border-gray-700/50">
                        <Bell className="w-12 h-12 text-gray-600 mx-auto mb-4" />
                        <h3 className="text-lg font-medium text-white mb-2">No notifications yet</h3>
                        <p className="text-gray-400">You're all caught up!</p>
                    </div>
                ) : (
                    notifications.map((notif) => (
                        <div
                            key={notif.id}
                            className={`p-4 rounded-xl border transition-all ${notif.status === 'sent'
                                ? 'bg-gray-800/80 border-teal-500/30 ring-1 ring-teal-500/20'
                                : 'bg-gray-800/40 border-gray-700/50'
                                }`}
                        >
                            <div className="flex gap-4">
                                <div className={`p-2 rounded-lg h-fit ${notif.type === 'LOAN_DECISION' ? 'bg-blue-500/20 text-blue-400' :
                                    notif.type === 'LOAN_DISBURSED' ? 'bg-green-500/20 text-green-400' :
                                        notif.type === 'DOCUMENT_REQUEST' ? 'bg-yellow-500/20 text-yellow-400' :
                                            'bg-gray-700 text-gray-300'
                                    }`}>
                                    {notif.type === 'LOAN_DECISION' ? <FileText className="w-5 h-5" /> :
                                        notif.type === 'LOAN_DISBURSED' ? <Wallet className="w-5 h-5" /> :
                                            notif.type === 'DOCUMENT_REQUEST' ? <FolderOpen className="w-5 h-5" /> :
                                                <Bell className="w-5 h-5" />}
                                </div>
                                <div className="flex-1">
                                    <h4 className="text-white font-medium mb-1">
                                        {notif.trigger?.replace(/_/g, ' ') || 'Notification'}
                                    </h4>
                                    <p className="text-gray-300 text-sm whitespace-pre-wrap">{notif.message}</p>
                                    <span className="text-xs text-gray-500 mt-2 block">
                                        {new Date(notif.sent_at).toLocaleString()}
                                    </span>
                                </div>
                                {notif.status === 'sent' && (
                                    <div className="w-2 h-2 rounded-full bg-teal-500 mt-2"></div>
                                )}
                            </div>
                        </div>
                    ))
                )}
            </div>
        </div>
    );

    // SUPPORT SECTION
    const renderSupportSection = () => (
        <div className="space-y-6">
            <div className="flex justify-between items-center mb-6">
                <div>
                    <h3 className="text-xl font-semibold text-white">Support Tickets</h3>
                    <p className="text-gray-400 text-sm">Track your requests and issues</p>
                </div>
                <button
                    onClick={() => setShowTicketModal(true)}
                    className="px-4 py-2 bg-teal-500 hover:bg-teal-600 text-white rounded-lg flex items-center gap-2 transition"
                >
                    <Plus className="w-4 h-4" /> Raise Ticket
                </button>
            </div>

            {/* Ticket List */}
            {ticketsLoading ? (
                <div className="text-center py-8 text-gray-400">Loading tickets...</div>
            ) : tickets.length === 0 ? (
                <div className="text-center py-12 bg-gray-800 rounded-xl border border-gray-700">
                    <HelpCircle className="w-12 h-12 text-gray-600 mx-auto mb-3" />
                    <p className="text-gray-400">No support tickets found</p>
                    <p className="text-sm text-gray-500 mt-1">Need help? Raise a ticket above.</p>
                </div>
            ) : (
                <div className="grid gap-4">
                    {tickets.map((ticket) => (
                        <div key={ticket.id} className="p-4 bg-gray-800 rounded-xl border border-gray-700 hover:border-teal-500/50 transition">
                            <div className="flex justify-between items-start">
                                <div>
                                    <div className="flex items-center gap-2 mb-1">
                                        <span className="text-teal-400 font-mono text-sm">{ticket.ticket_id}</span>
                                        <span className={`px-2 py-0.5 rounded text-xs ${ticket.status === 'OPEN' ? 'bg-green-500/20 text-green-400' :
                                            ticket.status === 'RESOLVED' ? 'bg-blue-500/20 text-blue-400' :
                                                'bg-gray-500/20 text-gray-400'
                                            }`}>
                                            {ticket.status}
                                        </span>
                                        <span className={`px-2 py-0.5 rounded text-xs ${ticket.priority === 'High' ? 'bg-red-500/20 text-red-400' :
                                            ticket.priority === 'Medium' ? 'bg-yellow-500/20 text-yellow-400' :
                                                'bg-blue-500/20 text-blue-400'
                                            }`}>
                                            {ticket.priority}
                                        </span>
                                    </div>
                                    <h4 className="text-white font-medium text-lg">{ticket.subject}</h4>
                                    <p className="text-sm text-gray-400 mt-1">{ticket.category}</p>
                                </div>
                                <span className="text-xs text-gray-500">
                                    {new Date(ticket.created_at).toLocaleDateString()}
                                </span>
                            </div>
                            <TicketThread ticket={ticket} refresh={() => fetchTickets(true)} />
                        </div>
                    ))}
                </div>
            )}

            {/* TICKET MODAL */}
            {showTicketModal && (
                <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/60 backdrop-blur-sm">
                    <div className="bg-gray-900 border border-gray-700 rounded-2xl w-full max-w-lg p-6 shadow-xl relative animate-in fade-in zoom-in duration-200">
                        <button
                            onClick={() => setShowTicketModal(false)}
                            className="absolute top-4 right-4 text-gray-400 hover:text-white"
                        >
                            <X className="w-5 h-5" />
                        </button>

                        <h3 className="text-xl font-bold text-white mb-4 flex items-center gap-2">
                            <FileText className="w-5 h-5 text-teal-400" />
                            Raise Support Ticket
                        </h3>

                        <div className="space-y-4">
                            <div>
                                <label className="block text-sm font-medium text-gray-400 mb-1">Subject</label>
                                <input
                                    type="text"
                                    className="w-full bg-gray-800 border border-gray-700 rounded-lg px-4 py-2 text-white focus:ring-2 focus:ring-teal-500 focus:border-transparent outline-none"
                                    placeholder="Brief description of issue"
                                    value={ticketForm.subject}
                                    onChange={(e) => setTicketForm({ ...ticketForm, subject: e.target.value })}
                                />
                            </div>

                            <div className="grid grid-cols-2 gap-4">
                                <div>
                                    <label className="block text-sm font-medium text-gray-400 mb-1">Category</label>
                                    <select
                                        className="w-full bg-gray-800 border border-gray-700 rounded-lg px-4 py-2 text-white focus:ring-2 focus:ring-teal-500 outline-none"
                                        value={ticketForm.category}
                                        onChange={(e) => setTicketForm({ ...ticketForm, category: e.target.value })}
                                    >
                                        <option>General</option>
                                        <option>Loan Application</option>
                                        <option>Repayments</option>
                                        <option>KYC / Documents</option>
                                        <option>Technical Issue</option>
                                    </select>
                                </div>
                                <div>
                                    <label className="block text-sm font-medium text-gray-400 mb-1">Priority</label>
                                    <select
                                        className="w-full bg-gray-800 border border-gray-700 rounded-lg px-4 py-2 text-white focus:ring-2 focus:ring-teal-500 outline-none"
                                        value={ticketForm.priority}
                                        onChange={(e) => setTicketForm({ ...ticketForm, priority: e.target.value })}
                                    >
                                        <option>Low</option>
                                        <option>Medium</option>
                                        <option>High</option>
                                        <option>Critical</option>
                                    </select>
                                </div>
                            </div>

                            <div>
                                <label className="block text-sm font-medium text-gray-400 mb-1">Message</label>
                                <textarea
                                    className="w-full bg-gray-800 border border-gray-700 rounded-lg px-4 py-2 text-white focus:ring-2 focus:ring-teal-500 outline-none min-h-[120px]"
                                    placeholder="Describe your issue in detail..."
                                    value={ticketForm.message}
                                    onChange={(e) => setTicketForm({ ...ticketForm, message: e.target.value })}
                                ></textarea>
                            </div>

                            <button
                                onClick={handleCreateTicket}
                                disabled={!ticketForm.subject || !ticketForm.message}
                                className="w-full py-3 bg-teal-500 hover:bg-teal-600 disabled:opacity-50 disabled:cursor-not-allowed text-white rounded-lg font-medium transition mt-2"
                            >
                                Submit Ticket
                            </button>
                        </div>
                    </div>
                </div>
            )}

            {/* Contact Us Card */}
            <div className="mt-8 p-6 bg-gradient-to-br from-teal-900/30 to-blue-900/30 rounded-2xl border border-teal-500/30">
                <h3 className="text-xl font-semibold text-white mb-4 flex items-center gap-2">
                    <HelpCircle className="w-5 h-5 text-teal-400" />
                    Contact Us
                </h3>
                <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
                    <div className="p-4 bg-white/5 rounded-xl">
                        <p className="text-gray-400 text-sm mb-1">Customer Care (Toll-Free)</p>
                        <p className="text-white font-semibold text-lg">1800-XXX-XXXX</p>
                        <p className="text-gray-500 text-xs mt-1">Mon-Sat: 9 AM - 6 PM</p>
                    </div>
                    <div className="p-4 bg-white/5 rounded-xl">
                        <p className="text-gray-400 text-sm mb-1">Email Support</p>
                        <p className="text-teal-400 font-medium">support@loanadvisor.com</p>
                        <p className="text-gray-500 text-xs mt-1">Response within 24 hours</p>
                    </div>
                    <div className="p-4 bg-white/5 rounded-xl">
                        <p className="text-gray-400 text-sm mb-1">Branch Locator</p>
                        <button className="text-teal-400 font-medium hover:underline">Find Nearest Branch →</button>
                        <p className="text-gray-500 text-xs mt-1">500+ branches across India</p>
                    </div>
                </div>
                <div className="mt-4 p-3 bg-yellow-500/10 border border-yellow-500/30 rounded-lg">
                    <p className="text-yellow-400 text-sm flex items-center gap-2">
                        <AlertCircle className="w-4 h-4" />
                        For loan disbursement queries, please have your Application ID ready.
                    </p>
                </div>
            </div>
        </div>
    );

    // MAIN RENDER
    const renderActiveSection = () => {
        switch (activeSection) {
            case "home": return renderHomeSection();
            case "loans": return renderLoansSection();
            case "apply": return renderApplySection();
            case "repayments": return renderRepaymentsSection();
            case "notifications": return renderNotificationsSection();
            case "documents": return renderDocumentsSection();
            case "security": return renderSecuritySection();
            case "activity": return renderActivitySection();
            case "support": return renderSupportSection();
            default: return renderHomeSection();
        }
    };

    const highlightedSection = activeSection === "apply" && advisorResult ? "loans" : activeSection;
    const activeNavItem = navItems.find(item => item.key === highlightedSection);

    return (
        <main className="relative min-h-screen bg-gray-900">
            <SmokeyBackground className="fixed inset-0" color="#14b8a6" />

            <div className="relative z-10 flex min-h-screen">
                {/* Sidebar */}
                <aside
                    className={`fixed lg:static inset-y-0 left-0 z-30 flex flex-col bg-gray-900/95 backdrop-blur-xl border-r border-white/10 transition-all duration-300 ${sidebarOpen ? "w-72" : "w-0 lg:w-20"
                        }`}
                >
                    {/* Sidebar Header */}
                    <div className={`flex items-center justify-between p-4 border-b border-white/10 ${!sidebarOpen && "lg:justify-center"}`}>
                        {sidebarOpen && (
                            <div className="flex items-center gap-3">
                                <div className="w-10 h-10 bg-teal-500/20 rounded-xl flex items-center justify-center">
                                    <Home className="w-5 h-5 text-teal-400" />
                                </div>
                                <div>
                                    <h1 className="text-white font-bold text-lg">LoanAdvisor</h1>
                                    <p className="text-gray-400 text-xs">Banking Portal</p>
                                </div>
                            </div>
                        )}
                        <button
                            onClick={() => setSidebarOpen(!sidebarOpen)}
                            className="p-2 rounded-lg hover:bg-white/10 text-gray-400 hover:text-white transition-colors lg:block hidden"
                        >
                            {sidebarOpen ? <X size={20} /> : <Menu size={20} />}
                        </button>
                    </div>

                    {/* Navigation */}
                    <nav className="flex-1 py-4 overflow-y-auto">
                        <ul className="space-y-1 px-3">
                            {navItems.filter(item => item.key !== "repayments" || hasPayout).map((item) => {
                                const Icon = item.icon;
                                const isActive = highlightedSection === item.key;
                                return (
                                    <li key={item.key}>
                                        <button
                                            onClick={() => handleSectionChange(item.key)}
                                            className={`w-full flex items-center gap-3 px-3 py-3 rounded-xl transition-all duration-200 group ${isActive
                                                ? "bg-teal-500/20 text-teal-400 border border-teal-500/30"
                                                : "text-gray-400 hover:bg-white/5 hover:text-white"
                                                }`}
                                            title={!sidebarOpen ? item.label : undefined}
                                        >
                                            <Icon className={`w-5 h-5 flex-shrink-0 ${isActive ? "text-teal-400" : "text-gray-500 group-hover:text-teal-400"}`} />
                                            {sidebarOpen && (
                                                <>
                                                    <div className="flex-1 text-left">
                                                        <p className="text-sm font-medium">{item.label}</p>
                                                        <p className="text-xs text-gray-500">{item.description}</p>
                                                    </div>
                                                    {isActive && <ChevronRight className="w-4 h-4" />}
                                                </>
                                            )}
                                        </button>
                                    </li>
                                );
                            })}
                        </ul>
                    </nav>

                    {/* User Info & Logout */}
                    {sidebarOpen && (
                        <div className="p-4 border-t border-white/10">
                            <button
                                onClick={() => {
                                    setActiveSection('security');
                                    setSecuritySubSection('account');
                                }}
                                className="w-full flex items-center gap-3 p-3 rounded-xl bg-white/5 hover:bg-white/10 mb-3 transition-colors cursor-pointer"
                            >
                                <div className="w-10 h-10 bg-teal-500/20 rounded-full flex items-center justify-center">
                                    <span className="text-teal-400 font-semibold text-sm">
                                        {profileData.user.fullName.split(' ').map(n => n[0]).join('').slice(0, 2)}
                                    </span>
                                </div>
                                <div className="flex-1 min-w-0 text-left">
                                    <p className="text-white text-sm font-medium truncate">{profileData.user.fullName}</p>
                                    <p className="text-gray-500 text-xs truncate">Customer ID: {accountData?.customer_id || profileData.user.id}</p>
                                </div>
                            </button>
                            <button
                                onClick={handleLogout}
                                className="w-full flex items-center justify-center gap-2 py-2.5 px-4 bg-red-500/10 hover:bg-red-500/20 border border-red-500/30 rounded-xl text-red-400 text-sm font-medium transition-colors"
                            >
                                <LogOut size={16} />
                                Sign Out
                            </button>
                        </div>
                    )}
                </aside>

                {/* Mobile Overlay */}
                {isMobile && sidebarOpen && (
                    <div
                        className="fixed inset-0 bg-black/50 z-20"
                        onClick={() => setSidebarOpen(false)}
                    />
                )}

                {/* Mobile Menu Button */}
                {isMobile && (
                    <button
                        onClick={() => setSidebarOpen(true)}
                        className="fixed top-4 left-4 z-20 p-3 bg-gray-800/90 backdrop-blur-sm rounded-xl border border-white/10 text-white lg:hidden"
                    >
                        <Menu size={20} />
                    </button>
                )}

                {/* Main Content */}
                <div className="flex-1 flex flex-col min-h-screen">
                    {/* Header */}
                    <header className="sticky top-0 z-10 bg-gray-900/80 backdrop-blur-xl border-b border-white/10 px-6 py-4">
                        <div className="flex items-center justify-between max-w-6xl mx-auto">
                            <div>
                                <h2 className="text-xl font-bold text-white">{activeNavItem?.label}</h2>
                                <p className="text-sm text-gray-400">{activeNavItem?.description}</p>
                            </div>
                            <div className="flex items-center gap-2">
                                <span className={`px-3 py-1 rounded-full text-xs font-medium ${profileData.user.accountStatus === 'kyc_verified'
                                    ? 'bg-green-500/20 text-green-400 border border-green-500/30'
                                    : 'bg-yellow-500/20 text-yellow-400 border border-yellow-500/30'
                                    }`}>
                                    {profileData.user.accountStatus === 'kyc_verified' ? '✓ Verified' : '⏳ Pending'}
                                </span>
                                <button
                                    type="button"
                                    onClick={() => { setActiveSection('security'); setSecuritySubSection('account'); }}
                                    aria-label={`Open ${profileData.user.fullName} profile`}
                                    className="flex items-center gap-2 rounded-full border border-white/10 bg-white/5 px-2 py-1.5 hover:bg-white/10 transition-colors"
                                >
                                    <span className="flex h-8 w-8 items-center justify-center rounded-full bg-teal-500/20 text-xs font-semibold text-teal-300">
                                        {profileData.user.fullName.split(' ').map(n => n[0]).join('').slice(0, 2)}
                                    </span>
                                    <span className="max-w-[9rem] truncate text-sm font-medium text-white">
                                        {profileData.user.fullName.split(' ')[0]}
                                    </span>
                                </button>
                            </div>
                        </div>
                    </header>

                    {/* Content Area */}
                    <div className="flex-1 p-6 overflow-auto">
                        <div className="max-w-6xl mx-auto">
                            {renderActiveSection()}
                        </div>
                    </div>

                    {/* Footer */}
                    <footer className="border-t border-white/10 px-6 py-4">
                        <div className="max-w-6xl mx-auto flex items-center justify-between text-xs text-gray-500">
                            <p>© 2025 LoanAdvisor. All rights reserved.</p>
                            <p>Keep your login details private</p>
                        </div>
                    </footer>
                </div>
            </div>

        </main>
    );
}

