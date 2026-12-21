import { useAdminFeed } from "@/hooks/use-admin-feed";

import { AdminLayout } from '@/components/layout/AdminLayout';
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  BarChart3,
  TrendingUp,
  Download,
  IndianRupee,
  FileText,
  PieChart as PieChartIcon,
  AlertTriangle,
  ArrowUpRight,
  ArrowDownRight,
  Calendar
} from 'lucide-react';
import {
  PieChart,
  Pie,
  Cell,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ResponsiveContainer,
  LineChart,
  Line,
  Legend,
  AreaChart,
  Area,
} from 'recharts';
import { useToast } from '@/hooks/use-toast';
import { adminApi, type ReportsData } from '@/services/api';

const formatCurrency = (value: number) => {
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: 0,
  }).format(value);
};

/** Shown in place of a chart that has no data. */
const ChartMessage = ({ message }: { message: string }) => (
  <div className="h-full flex items-center justify-center text-center text-sm text-gray-400">{message}</div>
);

export default function Reports() {
  const { toast } = useToast();
  const {data, isPending: loading, isError} = useAdminFeed("reports", () => adminApi.getReportsData());

  const handleExport = (reportType: string) => {
    toast({
      title: 'Export Started',
      description: `Generating ${reportType} report as PDF...`,
    });
  };

  if (loading || !data?.stats) {
    return (
      <AdminLayout>
      {isError && <p className="mb-4 text-amber-400" role="alert">Unable to refresh. Data may be outdated. Retrying automatically.</p>}
        <div className="flex items-center justify-center h-screen">
          <p className="text-white">{loading ? 'Loading reports...' : 'Report data is not available right now.'}</p>
        </div>
      </AdminLayout>
    );
  }

  // Every figure and chart comes from the backend aggregates of /admin/reports/stats.
  const { stats } = data;
  const monthlyTrends = data.monthlyTrends ?? [];
  const statusDistribution = (data.statusDistribution ?? []).filter((slice) => slice.value > 0);
  const emiSummary = data.emiSummary;
  const hasApplications = monthlyTrends.some((month) => month.applications > 0);
  const hasApplicationsOrDisbursements = monthlyTrends.some(
    (month) => month.applications > 0 || month.disbursementCount > 0
  );
  const hasEmiCollections = monthlyTrends.some((month) => month.emiCollected > 0);

  return (
    <AdminLayout>
      <div className="space-y-6">
        {/* Page Header - Enhanced */}
        <div className="p-6 bg-gradient-to-r from-purple-500/20 to-blue-500/20 rounded-2xl border border-purple-500/30 animate-fade-in-up">
          <div className="flex items-center justify-between flex-wrap gap-4">
            <div className="flex items-center gap-4">
              <div className="p-3 bg-purple-500/20 rounded-xl border border-purple-500/30">
                <BarChart3 className="h-6 w-6 text-purple-400" />
              </div>
              <div>
                <h1 className="text-2xl font-bold text-white">Reports & Analytics</h1>
                <p className="text-gray-400">Comprehensive insights into loan operations</p>
              </div>
            </div>
            <Button onClick={() => handleExport('Full')} className="bg-teal-500 hover:bg-teal-600 text-white">
              <Download className="h-4 w-4 mr-2" />
              Export Full Report
            </Button>
          </div>
        </div>

        {/* Quick Stats - Enhanced */}
        <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
          <Card className="bg-teal-500/10 border-teal-500/30 rounded-2xl animate-fade-in-up stagger-1">
            <CardContent className="pt-6">
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm text-gray-400">Total Applications</p>
                  <p className="text-2xl font-bold text-white">{stats.totalLoans}</p>
                </div>
                <FileText className="h-8 w-8 text-teal-400/30" />
              </div>
            </CardContent>
          </Card>
          <Card className="bg-green-500/10 border-green-500/30 rounded-2xl animate-fade-in-up stagger-2">
            <CardContent className="pt-6">
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm text-gray-400">Approval Rate</p>
                  <p className="text-2xl font-bold text-green-400">{stats.approvalRate}%</p>
                </div>
                <TrendingUp className="h-8 w-8 text-green-400/30" />
              </div>
            </CardContent>
          </Card>
          <Card className="bg-blue-500/10 border-blue-500/30 rounded-2xl animate-fade-in-up stagger-3">
            <CardContent className="pt-6">
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm text-gray-400">Total Disbursed</p>
                  <p className="text-2xl font-bold text-blue-400">{formatCurrency(stats.totalDisbursed)}</p>
                </div>
                <IndianRupee className="h-8 w-8 text-blue-400/30" />
              </div>
            </CardContent>
          </Card>
          <Card className="bg-cyan-500/10 border-cyan-500/30 rounded-2xl animate-fade-in-up stagger-4">
            <CardContent className="pt-6">
              <div className="flex items-center justify-between">
                <div>
                  <p className="text-sm text-gray-400">Active Customers</p>
                  <p className="text-2xl font-bold text-cyan-400">{stats.activeUsers}</p>
                </div>
                <BarChart3 className="h-8 w-8 text-cyan-400/30" />
              </div>
            </CardContent>
          </Card>
        </div>

        <Tabs defaultValue="loans" className="space-y-4">
          <TabsList className="bg-gray-900/95 border border-gray-700/50">
            <TabsTrigger value="loans" className="data-[state=active]:bg-teal-500/20 data-[state=active]:text-teal-400">Loan Performance</TabsTrigger>
            <TabsTrigger value="emi" className="data-[state=active]:bg-teal-500/20 data-[state=active]:text-teal-400">EMI Analytics</TabsTrigger>
          </TabsList>

          <TabsContent value="loans" className="space-y-6">
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
              {/* Loan Status Distribution */}
              <Card className="bg-gray-900/95 border-gray-700/50 rounded-2xl">
                <CardHeader className="flex flex-row items-center justify-between">
                  <CardTitle className="text-lg text-white flex items-center gap-2">
                    <div className="p-2 bg-purple-500/20 rounded-lg">
                      <PieChartIcon className="h-4 w-4 text-purple-400" />
                    </div>
                    Loan Status Distribution
                  </CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="h-[300px]">
                    {statusDistribution.length === 0 ? (
                      <ChartMessage message="No applications yet" />
                    ) : (
                    <ResponsiveContainer width="100%" height="100%">
                      <PieChart>
                        <Pie
                          data={statusDistribution}
                          cx="50%"
                          cy="50%"
                          innerRadius={70}
                          outerRadius={100}
                          paddingAngle={5}
                          dataKey="value"
                          label={({ name, value }) => `${name}: ${value}`}
                        >
                          {statusDistribution.map((entry, index) => (
                            <Cell key={`cell-${index}`} fill={entry.color} />
                          ))}
                        </Pie>
                        <Tooltip
                          contentStyle={{
                            backgroundColor: '#1f2937',
                            border: '1px solid #374151',
                            borderRadius: '12px'
                          }}
                        />
                      </PieChart>
                    </ResponsiveContainer>
                    )}
                  </div>
                </CardContent>
              </Card>

              {/* Monthly Applications Trend */}
              <Card>
                <CardHeader className="flex flex-row items-center justify-between">
                  <CardTitle className="text-lg">Application Trends</CardTitle>
                </CardHeader>
                <CardContent>
                  <div className="h-[300px]">
                    {!hasApplications ? (
                      <ChartMessage message="No applications in the last months" />
                    ) : (
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart data={monthlyTrends}>
                        <defs>
                          <linearGradient id="colorApps" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor="hsl(var(--chart-1))" stopOpacity={0.3} />
                            <stop offset="95%" stopColor="hsl(var(--chart-1))" stopOpacity={0} />
                          </linearGradient>
                        </defs>
                        <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
                        <XAxis dataKey="month" stroke="hsl(var(--muted-foreground))" />
                        <YAxis stroke="hsl(var(--muted-foreground))" />
                        <Tooltip
                          contentStyle={{
                            backgroundColor: 'hsl(var(--card))',
                            border: '1px solid hsl(var(--border))',
                            borderRadius: '8px'
                          }}
                        />
                        <Area
                          type="monotone"
                          dataKey="applications"
                          stroke="hsl(var(--chart-1))"
                          fillOpacity={1}
                          fill="url(#colorApps)"
                          strokeWidth={2}
                          name="Applications"
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                    )}
                  </div>
                </CardContent>
              </Card>
            </div>

            <Card>
              <CardHeader>
                <CardTitle className="text-lg">Applications vs Disbursements</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="h-[300px]">
                  {!hasApplicationsOrDisbursements ? (
                    <ChartMessage message="No applications or disbursements in the last months" />
                  ) : (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={monthlyTrends}>
                      <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
                      <XAxis dataKey="month" stroke="hsl(var(--muted-foreground))" />
                      <YAxis stroke="hsl(var(--muted-foreground))" allowDecimals={false} />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: 'hsl(var(--card))',
                          border: '1px solid hsl(var(--border))',
                          borderRadius: '8px'
                        }}
                      />
                      <Legend />
                      <Bar
                        dataKey="applications"
                        fill="hsl(var(--chart-1))"
                        radius={[4, 4, 0, 0]}
                        name="Applications"
                      />
                      <Bar
                        dataKey="disbursementCount"
                        fill="hsl(var(--chart-2))"
                        radius={[4, 4, 0, 0]}
                        name="Disbursements"
                      />
                    </BarChart>
                  </ResponsiveContainer>
                  )}
                </div>
              </CardContent>
            </Card>
          </TabsContent>

          <TabsContent value="emi" className="space-y-6">
            {emiSummary && (
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                {[
                  { label: 'EMI Collected', value: formatCurrency(emiSummary.collected), color: 'text-green-400' },
                  { label: 'EMI Outstanding', value: formatCurrency(emiSummary.outstanding), color: 'text-blue-400' },
                  { label: 'EMIs Paid', value: emiSummary.paid, color: 'text-white' },
                  {
                    label: 'EMIs Due / Overdue',
                    value: `${emiSummary.due} / ${emiSummary.overdue}`,
                    color: emiSummary.overdue > 0 ? 'text-red-400' : 'text-white',
                  },
                ].map((figure) => (
                  <Card key={figure.label} className="bg-gray-900/95 border-gray-700/50 rounded-2xl">
                    <CardContent className="pt-6">
                      <p className="text-sm text-gray-400">{figure.label}</p>
                      <p className={`text-2xl font-bold ${figure.color}`}>{figure.value}</p>
                    </CardContent>
                  </Card>
                ))}
              </div>
            )}
            <Card>
              <CardHeader>
                <CardTitle className="text-lg">EMI Collection Trend</CardTitle>
              </CardHeader>
              <CardContent>
                <div className="h-[300px]">
                  {!hasEmiCollections ? (
                    <ChartMessage message="No EMI payments in the last months" />
                  ) : (
                  <ResponsiveContainer width="100%" height="100%">
                    <LineChart data={monthlyTrends}>
                      <CartesianGrid strokeDasharray="3 3" stroke="hsl(var(--border))" />
                      <XAxis dataKey="month" stroke="hsl(var(--muted-foreground))" />
                      <YAxis stroke="hsl(var(--muted-foreground))" />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: 'hsl(var(--card))',
                          border: '1px solid hsl(var(--border))',
                          borderRadius: '8px'
                        }}
                        formatter={(value: number) => formatCurrency(value)}
                      />
                      <Line
                        type="monotone"
                        dataKey="emiCollected"
                        stroke="hsl(var(--success))"
                        strokeWidth={3}
                        dot={{ fill: 'hsl(var(--success))' }}
                        name="EMI Collected"
                      />
                    </LineChart>
                  </ResponsiveContainer>
                  )}
                </div>
              </CardContent>
            </Card>
          </TabsContent>
        </Tabs>
      </div>
    </AdminLayout>
  );
}
