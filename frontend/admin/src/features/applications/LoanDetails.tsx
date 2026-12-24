import { OfferPanel } from "../../../../shared/OfferPanel";
import { ReportActions, hasIndependentSigning } from "../../../../shared/ReportActions";
import { guardAction } from "../../../../shared/actionGate";
import { useRef as useActionRef } from "react";
import { BankReview } from "./BankReview";
import { InstrumentReview } from "./InstrumentReview";
import { JointStatus } from './JointStatus';
import { SecurityReview } from './SecurityReview';
import { useAdminFeed } from "@/hooks/use-admin-feed";
import { purposeLabel, foirLabel } from "./format";
import { useState, useEffect } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import { AdminLayout } from '@/components/layout/AdminLayout';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Badge } from '@/components/ui/badge';
import { Textarea } from '@/components/ui/textarea';
import { Checkbox } from '@/components/ui/checkbox';
import {
    ArrowLeft, FileText, User, Mail, Phone, Calendar, CreditCard,
    CheckCircle, XCircle, FileWarning, Loader2, Eye,
    Building2, TrendingUp, AlertTriangle, Clock, ShieldCheck
} from 'lucide-react';
import { adminApi } from '@/services/api';
import { useToast } from '@/hooks/use-toast';
import { LifecycleStatusBadge, LifecycleTimelineCard } from '@/features/applications/LifecycleTimelineCard';

const formatCurrency = (value: number) => {
    return new Intl.NumberFormat('en-IN', {
        style: 'currency',
        currency: 'INR',
        maximumFractionDigits: 0,
    }).format(value);
};

const getStatusColor = (status: string) => {
    switch (status?.toUpperCase()) {
        case 'APPROVED': return 'bg-green-500/20 text-green-400 border-green-500/30';
        case 'REJECTED': return 'bg-red-500/20 text-red-400 border-red-500/30';
        case 'DOCUMENTS_REQUIRED': return 'bg-yellow-500/20 text-yellow-400 border-yellow-500/30';
        case 'PENDING_REVIEW': return 'bg-orange-500/20 text-orange-400 border-orange-500/30';
        default: return 'bg-gray-500/20 text-gray-400 border-gray-500/30';
    }
};

export default function LoanDetails() {
    const activeActions = useActionRef(new Set<string>()).current;
    const { id } = useParams<{ id: string }>();
    const navigate = useNavigate();
    const { toast } = useToast();

    const {data, refetch: fetchDetails, isPending: loading, isError} =
        useAdminFeed("application-" + id, () => adminApi.getApplicationFullDetails(id!));
    const [justification, setJustification] = useState('');
    const [processing, setProcessing] = useState(false);

    // Request Documents state
    const [showDocRequest, setShowDocRequest] = useState(false);
    const [docTypes, setDocTypes] = useState('');
    const [docMessage, setDocMessage] = useState('');
    const [requireOfficeVisit, setRequireOfficeVisit] = useState(false);

    useEffect(() => {
        setJustification('');
        setShowDocRequest(false);
        setDocTypes('');
        setDocMessage('');
        setRequireOfficeVisit(false);
    }, [id, data?.review_revision]);

    const handleDecision = guardAction(activeActions, "handleDecision", async (decision: 'APPROVED' | 'REJECTED') => {
        if (!justification || justification.trim().length < 10) {
            toast({
                title: 'Justification Required',
                description: 'Please provide a justification (at least 10 characters).',
                variant: 'destructive',
            });
            return;
        }

        setProcessing(true);
        try {
            await adminApi.updateApplicationDecision(id!, decision, justification, data.review_revision);
            toast({
                title: 'Success',
                description: `Application ${decision.toLowerCase()} successfully.`,
            });

            setJustification('');
        } catch (error: any) {
            toast({
                title: 'Error',
                description: error.message || 'Failed to update decision.',
                variant: 'destructive',
            });
        }
        await fetchDetails();
        setProcessing(false);
    });

    const handleRequestDocuments = guardAction(activeActions, "handleDecision", async () => {
        if (!docTypes.trim()) {
            toast({
                title: 'Documents Required',
                description: 'Please specify which documents are required.',
                variant: 'destructive',
            });
            return;
        }

        setProcessing(true);
        try {
            await adminApi.requestDocuments(id!, docTypes, docMessage, requireOfficeVisit, data.review_revision);
            toast({
                title: 'Success',
                description: 'Document request sent to customer.',
            });

            setShowDocRequest(false);
            setDocTypes('');
            setDocMessage('');
            setRequireOfficeVisit(false);
        } catch (error: any) {
            toast({
                title: 'Error',
                description: error.message || 'Failed to send document request.',
                variant: 'destructive',
            });
        }
        await fetchDetails();
        setProcessing(false);
    });



    if (loading) {
        return (
            <AdminLayout>
                <div className="flex items-center justify-center h-64">
                    <Loader2 className="h-8 w-8 animate-spin text-teal-400" />
                </div>
            </AdminLayout>
        );
    }

    if (!data) {
        return (
            <AdminLayout>
                <div className="text-center py-12">
                    <p className="text-gray-400">Application not found.</p>
                    <Button onClick={() => navigate('/loans')} className="mt-4">Back to Applications</Button>
                </div>
            </AdminLayout>
        );
    }

    const { application, customer, prediction, documents, officer_review, agreement } = data;
    // The decision is derived from the lifecycle status; show it only when it adds something (e.g. APPROVED during KYC).
    const lifecycleStatus: string | undefined = application?.lifecycle_status;
    const canReview = lifecycleStatus === "PENDING_REVIEW" || lifecycleStatus === "DOCUMENTS_REQUIRED";
    const showDecisionBadge = !lifecycleStatus || prediction?.decision !== lifecycleStatus;

    return (
        <AdminLayout>
            <div className="space-y-6">
                {/* Header */}
                <div className="flex items-center justify-between">
                    <div className="flex items-center gap-4">
                        <Button
                            variant="outline"
                            size="icon"
                            onClick={() => navigate('/loans')}
                            className="border-gray-700 text-gray-400 hover:text-white"
                        >
                            <ArrowLeft className="h-4 w-4" />
                        </Button>
                        <div>
                            <h1 className="text-2xl font-bold text-white">Loan Application Details</h1>
                            <p className="text-gray-400 text-sm">ID: {application?.tracking_id || application?.id}</p>
                        </div>
                    </div>
                    <div className="flex flex-wrap items-center justify-end gap-2">
                        {lifecycleStatus && (
                            <LifecycleStatusBadge status={lifecycleStatus} className="text-sm px-4 py-2" />
                        )}
                        {showDecisionBadge && (
                            <Badge className={`text-sm px-4 py-2 ${getStatusColor(prediction?.decision)}`} title="Decision">
                                {prediction?.decision || 'PENDING'}
                            </Badge>
                        )}
                    </div>
                </div>

                <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
                    {/* Left Column - Customer & Loan Info */}
                    <div className="lg:col-span-2 space-y-6">
                        {application.underwriting && ["KYC_VERIFIED", "AGREEMENT_ISSUED", "AGREEMENT_SIGNED"].includes(lifecycleStatus ?? "") &&
                            <OfferPanel applicationId={id!} mode="admin" token={localStorage.getItem("admin_token") ?? ""} onChanged={() => void fetchDetails()} />}
                        {application.underwriting && <SecurityReview key={id} id={id!}/>}
                        {/* Customer Information */}
                        <Card className="bg-gray-900/95 border-gray-700/50 rounded-2xl">
                            <CardHeader>
                                <CardTitle className="text-white flex items-center gap-2">
                                    <User className="h-5 w-5 text-teal-400" />
                                    Customer Information
                                </CardTitle>
                            </CardHeader>
                            <CardContent className="grid grid-cols-2 gap-4">
                                <div className="space-y-1">
                                    <p className="text-xs text-gray-500">Customer Name</p>
                                    <p className="text-white font-medium">{customer?.first_name} {customer?.last_name}</p>
                                </div>
                                <div className="space-y-1">
                                    <p className="text-xs text-gray-500">Customer ID</p>
                                    <p className="text-white font-mono">{customer?.customer_id}</p>
                                </div>
                                <div className="space-y-1">
                                    <p className="text-xs text-gray-500 flex items-center gap-1"><Mail className="h-3 w-3" /> Email</p>
                                    <p className="text-white">{customer?.email}</p>
                                </div>
                                <div className="space-y-1">
                                    <p className="text-xs text-gray-500 flex items-center gap-1"><Phone className="h-3 w-3" /> Mobile</p>
                                    <p className="text-white">{customer?.mobile_number}</p>
                                </div>
                                <div className="space-y-1">
                                    <p className="text-xs text-gray-500 flex items-center gap-1"><Calendar className="h-3 w-3" /> Account Created</p>
                                    <p className="text-white">{customer?.created_at ? new Date(customer.created_at).toLocaleDateString() : 'N/A'}</p>
                                </div>
                            </CardContent>
                        </Card>

                        {/* Loan Details */}
                        <Card className="bg-gray-900/95 border-gray-700/50 rounded-2xl">
                            <CardHeader>
                                <CardTitle className="text-white flex items-center gap-2">
                                    <CreditCard className="h-5 w-5 text-teal-400" />
                                    Loan Details
                                </CardTitle>
                            </CardHeader>
                            <CardContent className="grid grid-cols-2 md:grid-cols-3 gap-4">
                                <div className="space-y-1">
                                    <p className="text-xs text-gray-500">Loan Amount</p>
                                    <p className="text-2xl font-bold text-green-400">{formatCurrency(application?.loan_amount || 0)}</p>
                                </div>
                                <div className="space-y-1">
                                    <p className="text-xs text-gray-500">Purpose</p>
                                    <p className="text-white">{purposeLabel(application?.loan_purpose)}</p>
                                </div>
                                <div className="space-y-1">
                                    <p className="text-xs text-gray-500">Tenure</p>
                                    <p className="text-white">{application?.loan_duration} months</p>
                                </div>
                                <div className="space-y-1">
                                    <p className="text-xs text-gray-500">Interest Rate</p>
                                    <p className="text-white">{prediction?.interest_rate?.toFixed(2)}% p.a.</p>
                                </div>
                                <div className="space-y-1">
                                    <p className="text-xs text-gray-500">Monthly EMI</p>
                                    <p className="text-yellow-400 font-medium">{formatCurrency(prediction?.emi || 0)}</p>
                                </div>
                                <div className="space-y-1">
                                    <p className="text-xs text-gray-500">Applied On</p>
                                    <p className="text-white">{application?.created_at ? new Date(application.created_at).toLocaleDateString() : 'N/A'}</p>
                                </div>
                            </CardContent>
                        </Card>

                        {/* Application assessment */}
                        <Card className="bg-gray-900/95 border-gray-700/50 rounded-2xl">
                            <CardHeader>
                                <CardTitle className="text-white flex items-center gap-2">
                                    <TrendingUp className="h-5 w-5 text-purple-400" />
                                    Application assessment
                                </CardTitle>
                            </CardHeader>
                            <CardContent className="space-y-4">
                                <div className="flex items-center justify-between">
                                    <span className="text-gray-400">Applicant FOIR</span>
                                    <strong className="text-white">{foirLabel(application.foir)}</strong>
                                </div>
                                <p className="text-sm text-gray-300">Existing plus proposed monthly payments divided by the primary applicant’s income.</p>
                                {!application.underwriting && application.joint_requested && <p className="rounded-lg p-3 bg-amber-950 text-amber-200">
                                    Joint review requested. Only the primary applicant’s figures are included. Approval is blocked until independent verification is supported.
                                </p>}
                                {!application.underwriting && application.joint_requested && <JointStatus applicationId={application.id} />}
                                {prediction?.decision_reason && (
                                    <div className="p-3 bg-gray-800/50 rounded-lg border border-gray-700">
                                        <p className="text-xs text-gray-500 mb-1">Initial assessment reason</p>
                                        <p className="text-gray-300 text-sm">{prediction.decision_reason}</p>
                                    </div>
                                )}
                                <div className="grid grid-cols-2 gap-4 pt-2">
                                    <div className="space-y-1">
                                        <p className="text-xs text-gray-500">Estimated rating</p>
                                        <p className="text-white">{prediction?.credit_rating || 'N/A'}</p>
                                    </div>
                                    <div className="space-y-1">
                                        <p className="text-xs text-gray-500">Total Repayment</p>
                                        <p className="text-white">{formatCurrency(prediction?.total_repayment || 0)}</p>
                                    </div>
                                </div>
                            </CardContent>
                        </Card>

                        <BankReview key={[id, data.bank_details?.bank_revision, data.bank_details?.proof_document_id, data.bank_details?.verification_status].join(":")}
                            id={id!} bank={data.bank_details} documents={documents ?? []} paused={isError} refresh={fetchDetails} />
                        {/* KYC Documents */}
                        <Card className="bg-gray-900/95 border-gray-700/50 rounded-2xl">
                            <CardHeader>
                                <CardTitle className="text-white flex items-center gap-2">
                                    <FileText className="h-5 w-5 text-blue-400" />
                                    KYC Documents
                                </CardTitle>
                            </CardHeader>
                            <CardContent>
                                {documents && documents.length > 0 ? (
                                    <div className="space-y-3">
                                        {documents.map((doc: any) => (
                                            <div key={doc.id} className="flex items-center justify-between p-3 bg-gray-800/50 rounded-lg border border-gray-700">
                                                <div className="flex items-center gap-3">
                                                    <FileText className="h-5 w-5 text-gray-400" />
                                                    <div>
                                                        <p className="text-white font-medium">{doc.document_type}</p>
                                                        <p className="text-xs text-gray-500">{doc.file_name}</p>
                                                    </div>
                                                </div>
                                                <div className="flex items-center gap-2">
                                                    {doc.verified ? (
                                                        <Badge className="bg-green-500/20 text-green-400">Verified</Badge>
                                                    ) : (
                                                        <Badge className="bg-yellow-500/20 text-yellow-400">Pending</Badge>
                                                    )}
                                                    <Button size="sm" variant="outline" className="border-gray-700">
                                                        <Eye className="h-4 w-4" />
                                                    </Button>
                                                </div>
                                            </div>
                                        ))}
                                    </div>
                                ) : (
                                    <div className="text-center py-8 text-gray-500">
                                        <FileWarning className="h-12 w-12 mx-auto mb-2 opacity-50" />
                                        <p>No documents uploaded yet</p>
                                    </div>
                                )}
                            </CardContent>
                        </Card>

                        {/* Lifecycle Timeline */}
                        <LifecycleTimelineCard applicationId={id!} refreshKey={application?.lifecycle_updated_at} />
                    </div>

                    {/* Right Column - Actions */}
                    <div className="space-y-6">
                        {/* Previous Review */}
                        {officer_review && (
                            <Card className="bg-gray-900/95 border-gray-700/50 rounded-2xl">
                                <CardHeader>
                                    <CardTitle className="text-white flex items-center gap-2">
                                        <Clock className="h-5 w-5 text-gray-400" />
                                        Previous Review
                                    </CardTitle>
                                </CardHeader>
                                <CardContent className="space-y-3">
                                    <Badge className={getStatusColor(officer_review.final_decision)}>
                                        {officer_review.final_decision}
                                    </Badge>
                                    <p className="text-sm text-gray-300">{officer_review.justification}</p>
                                    <p className="text-xs text-gray-500">
                                        Reviewed: {officer_review.reviewed_at ? new Date(officer_review.reviewed_at).toLocaleString() : 'N/A'}
                                    </p>
                                </CardContent>
                            </Card>
                        )}

                        {isError && <p role="alert" className="text-amber-300">Unable to refresh. Review actions are paused. <button onClick={() => fetchDetails()} className="underline">Retry</button></p>}
                        {canReview && !isError && (
                        <Card className="bg-gray-900/95 border-gray-700/50 rounded-2xl">
                            <CardHeader>
                                <CardTitle className="text-white">Take Action</CardTitle>
                            </CardHeader>
                            <CardContent className="space-y-4">
                                <p className="text-sm text-amber-200">Your decision reason is shared with the customer. Leave out internal notes.</p>
                                <Textarea
                                    placeholder="Enter justification for your decision (required, min 10 chars)..."
                                    value={justification}
                                    onChange={(e) => setJustification(e.target.value)}
                                    className="bg-gray-800/50 border-gray-700 text-white min-h-[100px]"
                                />
                                <div className="grid grid-cols-2 gap-3">
                                    <Button
                                        onClick={() => handleDecision('APPROVED')}
                                        disabled={processing || (!application.underwriting && application.joint_requested)}
                                        className="w-full bg-green-600 hover:bg-green-700 text-white"
                                    >
                                        {processing ? <Loader2 className="h-4 w-4 animate-spin mr-2" /> : <CheckCircle className="h-4 w-4 mr-2" />}
                                        {application.underwriting ? "Preliminary approval" : "Approve"}
                                    </Button>
                                    <Button
                                        onClick={() => handleDecision('REJECTED')}
                                        disabled={processing}
                                        className="w-full bg-red-600 hover:bg-red-700 text-white"
                                    >
                                        {processing ? <Loader2 className="h-4 w-4 animate-spin mr-2" /> : <XCircle className="h-4 w-4 mr-2" />}
                                        Reject
                                    </Button>
                                </div>
                                <Button
                                    onClick={() => setShowDocRequest(!showDocRequest)}
                                    variant="outline"
                                    className="w-full border-yellow-600 text-yellow-400 hover:bg-yellow-600/20"
                                >
                                    <FileWarning className="h-4 w-4 mr-2" />
                                    Request Documents
                                </Button>

                                {/* Request Documents Form */}
                                {showDocRequest && (
                                    <div className="p-4 bg-yellow-500/10 border border-yellow-500/30 rounded-lg space-y-3">
                                        <Input
                                            placeholder="Document types (comma-separated): e.g., PAN Card, Salary Slip"
                                            value={docTypes}
                                            onChange={(e) => setDocTypes(e.target.value)}
                                            className="bg-gray-800/50 border-gray-700 text-white"
                                        />
                                        <Textarea
                                            placeholder="Additional message to customer..."
                                            value={docMessage}
                                            onChange={(e) => setDocMessage(e.target.value)}
                                            className="bg-gray-800/50 border-gray-700 text-white"
                                        />
                                        <div className="flex items-center gap-2">
                                            <Checkbox
                                                id="officeVisit"
                                                checked={requireOfficeVisit}
                                                onCheckedChange={(checked) => setRequireOfficeVisit(checked as boolean)}
                                            />
                                            <label htmlFor="officeVisit" className="text-sm text-yellow-400">
                                                Require customer to visit branch with hard copies
                                            </label>
                                        </div>
                                        <Button
                                            onClick={handleRequestDocuments}
                                            disabled={processing}
                                            className="w-full bg-yellow-600 hover:bg-yellow-700 text-white"
                                        >
                                            {processing ? <Loader2 className="h-4 w-4 animate-spin mr-2" /> : <Building2 className="h-4 w-4 mr-2" />}
                                            Send Request
                                        </Button>
                                    </div>
                                )}
                            </CardContent>
                        </Card>

                        )}
                        {/* Professional Agreement Panel */}
                        {agreement && (
                            <Card className="bg-gray-900 border-teal-500/30 rounded-2xl overflow-hidden relative group">
                                <div className="absolute top-0 right-0 p-6 opacity-5 group-hover:opacity-10 transition-opacity pointer-events-none">
                                    <ShieldCheck className="h-24 w-24 text-teal-400" />
                                </div>
                                <CardHeader>
                                    <CardTitle className="text-white flex items-center justify-between">
                                        <div className="flex items-center gap-2">
                                            <FileText className="h-5 w-5 text-teal-400" />
                                            Term loan agreement
                                        </div>
                                        <Badge className={agreement.consent_given ? 'bg-teal-500/20 text-teal-400 border-teal-500/30' : 'bg-yellow-500/20 text-yellow-400 border-yellow-500/30'}>
                                            {agreement.status}
                                        </Badge>
                                    </CardTitle>
                                </CardHeader>
                                <CardContent className="space-y-6">
                                    <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                                        <div className="p-3 rounded-xl bg-gray-800/50 border border-gray-700">
                                            <p className="text-xs text-gray-500 mb-1">Loan Amount</p>
                                            <p className="text-white font-bold">{formatCurrency(agreement.loan_amount)}</p>
                                        </div>
                                        <div className="p-3 rounded-xl bg-gray-800/50 border border-gray-700">
                                            <p className="text-xs text-gray-500 mb-1">Interest Rate</p>
                                            <p className="text-teal-400 font-bold">{agreement.interest_rate}% p.a.</p>
                                        </div>
                                        <div className="p-3 rounded-xl bg-gray-800/50 border border-gray-700">
                                            <p className="text-xs text-gray-500 mb-1">Monthly EMI</p>
                                            <p className="text-yellow-400 font-bold">{formatCurrency(agreement.emi_amount)}</p>
                                        </div>
                                        <div className="p-3 rounded-xl bg-gray-800/50 border border-gray-700">
                                            <p className="text-xs text-gray-500 mb-1">Total Payable</p>
                                            <p className="text-white font-bold">{formatCurrency(agreement.total_payable)}</p>
                                        </div>
                                    </div>

                                    {agreement.agreement_summary?.includes('\f') && (
                                        <details className="text-sm text-gray-300">
                                            <summary className="cursor-pointer text-teal-300">Terms, signature and annexures · sections 1–{agreement.agreement_summary.split('\f').length}</summary>
                                            {agreement.agreement_summary.split('\f').map((page: string, i: number) => (
                                                <details key={i} className="border-b border-white/10 py-3">
                                                    <summary className="cursor-pointer text-teal-300">Section {i + 1} · {page.split('\n')[0]}</summary>
                                                    <div className={page.startsWith('Amortization') ? 'overflow-x-auto whitespace-pre font-mono text-xs py-3' : 'whitespace-pre-wrap py-3'}>{page.slice(page.indexOf('\n'))}</div>
                                                </details>
                                            ))}
                                        </details>
                                    )}
                                    {hasIndependentSigning(agreement.agreement_version) && agreement.signed_at && (
                                        <InstrumentReview key={id} id={id!} updated={fetchDetails} />
                                    )}
                                    {agreement.signed_at && (
                                        <div className="p-4 rounded-2xl bg-teal-500/5 border border-teal-500/20 space-y-4">
                                            <div className="flex items-center justify-between">
                                                <div className="space-y-1">
                                                    <p className="text-teal-400 font-bold flex items-center gap-2 text-sm">
                                                        <ShieldCheck className="h-4 w-4" />
                                                        BORROWER CONSENT RECORDED
                                                    </p>
                                                    <p className="text-xs text-gray-500">
                                                        Preview the signed PDF to review the recorded signature.
                                                    </p>
                                                </div>
                                                <div className="text-right">
                                                    <p className="text-xs text-gray-400">Signed On</p>
                                                    <p className="text-xs text-white font-medium">{new Date(agreement.signed_at).toLocaleString()}</p>
                                                </div>
                                            </div>
                                            {agreement.signature_png && (
                                                <div className="p-3 rounded-xl bg-white border border-gray-700 inline-block">
                                                    <img
                                                        src={agreement.signature_png}
                                                        alt="Borrower drawn signature"
                                                        className="h-16 max-w-xs object-contain"
                                                    />
                                                </div>
                                            )}
                                            {(agreement.pdf_sha256 || agreement.ip_address_hash) && (
                                                <div className="grid grid-cols-1 md:grid-cols-2 gap-2 text-[11px] font-mono text-gray-400 pt-2 border-t border-teal-500/10">
                                                    {agreement.pdf_sha256 && (
                                                        <div className="truncate" title={agreement.pdf_sha256}>
                                                            PDF SHA-256: <span className="text-gray-200">{agreement.pdf_sha256}</span>
                                                        </div>
                                                    )}
                                                    {agreement.ip_address_hash && (
                                                        <div className="truncate" title={agreement.ip_address_hash}>
                                                            IP Hash: <span className="text-gray-200">{agreement.ip_address_hash}</span>
                                                        </div>
                                                    )}
                                                </div>
                                            )}
                                        </div>
                                    )}

                                    <ReportActions agreement key={id} reference={id!}
                                        load={signal => adminApi.agreementResponse(id!, signal)} />
                                </CardContent>
                            </Card>
                        )}

                        {/* Quick Actions */}
                        <Card className="bg-gray-900/95 border-gray-700/50 rounded-2xl">
                            <CardHeader>
                                <CardTitle className="text-white">Quick Actions</CardTitle>
                            </CardHeader>
                            <CardContent className="space-y-3">
                                <ReportActions key={id} reference={application?.tracking_id || id!}
                                    load={signal => adminApi.reportResponse(id!, signal)} />
                            </CardContent>
                        </Card>
                    </div>
                </div>
            </div>
        </AdminLayout>
    );
}
