import { useState } from 'react';
import {WorkQueue} from './CustodyDesk';
import { useNavigate } from 'react-router-dom';
import { AdminLayout } from '@/components/layout/AdminLayout';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/components/ui/select';
import { Search, Eye, TrendingUp, Filter, Loader2, FileText, RefreshCw } from 'lucide-react';
import { adminApi } from '@/services/api';
import { useAdminFeed } from '@/hooks/use-admin-feed';
import { LifecycleStatusBadge, STATUS_LABELS } from './LifecycleTimelineCard';
import { foirLabel, purposeLabel } from './format';

const formatCurrency = (value: number) => {
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: 0,
  }).format(value);
};

interface LoanApp {
  id: string;
  tracking_id?: string;
  customer_name: string;
  customer_id: string;
  mobile_number: string;
  email: string;
  loan_amount: number;
  loan_purpose: string;
  decision: string;
  decision_reason: string | null;
  lifecycle_status?: string;
  joint_requested?: boolean;
  foir?: number | null;
  interest_rate: number;
  emi: number;
  created_at: string;
}

export default function LoanApplications() {
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState<string>('work');
  const navigate = useNavigate();
  const { data: loans = [], isPending: loading, isError, refetch, isFetching } =
    useAdminFeed<LoanApp[]>("applications", () => adminApi.getApplications());

  const filteredLoans = loans.filter((loan) => {
    const matchesSearch =
      (loan.customer_id || "").toLowerCase().includes(searchQuery.toLowerCase()) ||
      loan.customer_name.toLowerCase().includes(searchQuery.toLowerCase()) ||
      loan.id.toLowerCase().includes(searchQuery.toLowerCase()) ||
      (loan.tracking_id && loan.tracking_id.toLowerCase().includes(searchQuery.toLowerCase()));
    const stage = loan.lifecycle_status || loan.decision;
    const matchesStatus = statusFilter === 'work'
      ? ["PENDING_REVIEW", "DOCUMENTS_REQUIRED", "KYC_SUBMITTED", "KYC_VERIFIED", "AGREEMENT_SIGNED"].includes(stage)
      : statusFilter === 'all' || stage === statusFilter;
    return matchesSearch && matchesStatus;
  });

  return (
    <AdminLayout>
      <div className="space-y-6">
        {/* Page Header - Enhanced */}
        <div className="p-6 bg-gradient-to-r from-teal-500/20 to-blue-500/20 rounded-2xl border border-teal-500/30 animate-fade-in-up">
          <div className="flex items-center justify-between">
            <div className="flex items-center gap-4">
              <div className="p-3 bg-teal-500/20 rounded-xl border border-teal-500/30">
                <FileText className="h-6 w-6 text-teal-400" />
              </div>
              <div>
                <h1 className="text-2xl font-bold text-white">Loan Applications</h1>
                <p className="text-gray-400">Review submitted applications and track existing loans. Incomplete customer files stay off this list.</p>
              </div>
            </div>
            <div>
              <Button variant="outline" onClick={() => refetch()} disabled={isFetching}>
                <RefreshCw className="h-4 w-4 mr-2"/> Refresh
              </Button>
              {isError && <p role="alert" className="text-amber-300">Refresh failed. Data may be outdated.</p>}
            </div>
          </div>
        </div>

        <WorkQueue/>
        {/* Filters - Enhanced */}
        <Card className="bg-gray-900/95 border-gray-700/50 rounded-2xl animate-fade-in-up stagger-1">
          <CardContent className="pt-6">
            <div className="flex flex-col md:flex-row gap-4">
              <div className="relative flex-1">
                <Search className="absolute left-3 top-1/2 -translate-y-1/2 h-4 w-4 text-gray-400" />
                <Input
                  placeholder="Search by name or loan ID..."
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="pl-10 bg-gray-900/50 border-gray-700 text-white placeholder:text-gray-500"
                />
              </div>
              <div className="flex items-center gap-2">
                <Filter className="h-4 w-4 text-gray-400" />
                <Select value={statusFilter} onValueChange={setStatusFilter}>
                  <SelectTrigger className="w-[150px] bg-gray-900/50 border-gray-700 text-white">
                    <SelectValue placeholder="Filter by status" />
                  </SelectTrigger>
                  <SelectContent className="bg-gray-800 border-gray-700">
                    <SelectItem value="work">Officer queue</SelectItem>
                    <SelectItem value="all">All submitted</SelectItem>
                    {Object.entries(STATUS_LABELS).map(([key, label]) => (
                      <SelectItem key={key} value={key}>{label}</SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </div>
            </div>
          </CardContent>
        </Card>

        {/* Loans Table - Enhanced */}
        <Card className="bg-gray-900/95 border-gray-700/50 rounded-2xl animate-fade-in-up stagger-2">
          <CardHeader>
            <CardTitle className="text-white flex items-center gap-2">
              <div className="p-2 bg-blue-500/20 rounded-lg">
                <TrendingUp className="h-4 w-4 text-blue-400" />
              </div>
              Submitted applications
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow className="border-gray-700/50 hover:bg-transparent">
                    <TableHead className="text-gray-400">Customer ID</TableHead>
                    <TableHead className="text-gray-400">Reference ID</TableHead>
                    <TableHead className="text-gray-400">Customer</TableHead>
                    <TableHead className="text-gray-400">Amount</TableHead>
                    <TableHead className="text-gray-400">Purpose</TableHead>
                    <TableHead className="text-gray-400">FOIR</TableHead>
                    <TableHead className="text-gray-400">Stage</TableHead>
                    <TableHead className="text-gray-400">Date</TableHead>
                    <TableHead className="text-gray-400 text-right">Actions</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {loading ? (
                    <TableRow>
                      <TableCell colSpan={9} className="text-center py-8">
                        <Loader2 className="h-6 w-6 animate-spin mx-auto text-teal-400" />
                      </TableCell>
                    </TableRow>
                  ) : filteredLoans.length === 0 ? (
                    <TableRow>
                      <TableCell colSpan={9} className="text-center py-8 text-gray-400">
                        No submitted applications match this view
                      </TableCell>
                    </TableRow>
                  ) : filteredLoans.map((loan) => (
                    <TableRow key={loan.id} className="border-gray-700/50 hover:bg-gray-900/30 transition-colors">
                      <TableCell className="font-medium font-mono text-xs text-white">{loan.customer_id}</TableCell>
                      <TableCell className="font-mono text-white">{loan.tracking_id || loan.id.slice(0, 8).toUpperCase()}</TableCell>
                      <TableCell className="text-white">{loan.customer_name}</TableCell>
                      <TableCell className="text-white">{formatCurrency(loan.loan_amount)}</TableCell>
                      <TableCell className="text-white">{purposeLabel(loan.loan_purpose)}
                        {loan.joint_requested && <span className="block text-amber-300 text-xs">Joint review requested</span>}
                      </TableCell>
                      <TableCell className="text-white">{foirLabel(loan.foir)}</TableCell>
                      <TableCell><LifecycleStatusBadge status={loan.lifecycle_status || loan.decision}/></TableCell>
                      <TableCell className="text-gray-400">{new Date(loan.created_at).toLocaleDateString()}</TableCell>
                      <TableCell className="text-right">
                        <Button
                          variant="ghost"
                          size="sm"
                          onClick={() => navigate(`/loans/${loan.id}`)}
                          className="text-gray-400 hover:text-white hover:bg-white/10"
                        >
                          <Eye className="h-4 w-4" />
                        </Button>
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </CardContent>
        </Card>

      </div>
    </AdminLayout>
  );
}
