import {CheckCircle,AlertCircle,Clock,TrendingUp,CreditCard,IndianRupee,Wallet,FileText,Sparkles} from "lucide-react";
import {ResponsiveContainer,PieChart,Pie,Tooltip,Legend,BarChart,CartesianGrid,XAxis,YAxis,Bar,RadarChart,PolarGrid,PolarAngleAxis,PolarRadiusAxis,Radar} from "recharts";
import {money as formatCurrency} from "./planning";


type Factor = {factor:string; description:string; impact:string; shap_value?:number};

// Saved assessments may contain several encoded categories for one question.
// Combine their signed contributions before ranking the questions.
const topics: [RegExp,string,string][] = [
  [/percent_income|loan_payment_burden|loan_to_income/, "Loan compared with income", "How much you want to borrow compared with your annual income."],
  [/home_ownership|housing_status/, "Housing situation", "Whether you rent, own your home or have another housing arrangement."],
  [/loan_intent|loan_purpose/, "Loan purpose", "What you plan to use the loan for."],
  [/loan_amnt|loan_amount|loan_request/, "Requested loan amount", "The amount you asked to borrow."],
  [/defaults|repayment_history/, "Repayment history", "Whether you reported any defaults on previous loans."],
  [/credit_score|credit_rating/, "Credit score", "The credit score used in this assessment."],
  [/emp_exp|employment_experience/, "Work experience", "How many years you have worked."],
  [/employment/, "Employment", "The employment details you provided."],
  [/cred_hist|credit_history/, "Credit history", "How long you have used credit."],
  [/income/, "Income", "The income recorded in your application."],
  [/debt|dti|foir/, "Existing debts", "How much of your income goes towards existing repayments."],
  [/education/, "Education", "The education level you provided."],
  [/person_age|^age$/, "Age", "Your age when you applied."],
  [/gender/, "Gender", "The gender recorded in your application."],
];

function customerFactors(rows: Factor[] = []) {
  const groups = new Map<string, Factor>();
  for (const row of rows) {
    const key = (row.factor || "").toLowerCase().replace(/[^a-z0-9]+/g, "_");
    const [,factor,description] = topics.find(([pattern]) => pattern.test(key)) ??
      [null,"Other application details","Additional information considered in your assessment."];
    const previous = groups.get(factor);
    const signed = (f:Factor) => (f.impact === "negative" ? -1 : 1) * Math.abs(f.shap_value ?? 0);
    const total = (previous ? signed(previous) : 0) + signed(row);
    const numeric = Number.isFinite(row.shap_value) || Number.isFinite(previous?.shap_value);
    groups.set(factor,{factor,description,impact:numeric ? (total > 0 ? "positive" : total < 0 ? "negative" : "neutral") : row.impact,
      shap_value:numeric ? Math.abs(total) : undefined});
  }
  return Array.from(groups.values()).sort((a,b)=>(b.shap_value ?? 0)-(a.shap_value ?? 0));
}
export type ResultData = {
  reference:string;
  budget:{foir:number} | null;
  analysis?: {
    model_version:string; model_score:number|null; decision:string; lifecycle_status:string; decision_reason:string;
    approval_probability:number|null; risk:Record<string,number|null>;
    credit_score:{display:string;rating:string}; interest_rate:{annual:number};
    emi:{monthly:number; total_interest:number; total_repayment:number};
    loan_details:{amount:number; duration_years:number; duration_months:number};
    income_analysis:{monthly_income:number; annual_income:number; emi_to_income_ratio:number; debt_to_income_ratio:number};
    explanations:Factor[]; recomputed?:Factor[];
  }
};
export default function PredictionCharts({data,decision,submitted}:{data:ResultData;decision?:string;submitted?:boolean}) {
  const advisorResult=data.analysis;
  if (!advisorResult || !data.budget || advisorResult.approval_probability == null) return null;
  const state = decision || advisorResult.lifecycle_status || advisorResult.decision;
  const rejected = state === "REJECTED";
  const approved = ["APPROVED","KYC_PENDING","KYC_SUBMITTED","KYC_VERIFIED","AGREEMENT_ISSUED","AGREEMENT_SIGNED","DISBURSED","REPAYING","CLOSED"].includes(state);
  const label = rejected ? "Rejected" : approved ? "Approved" : "Pending";
  const tone = rejected ? "text-red-400" : approved ? "text-green-400" : "text-amber-300";
  const message = rejected ? "This application is closed. You can still view your loan records."
    : approved ? "Congratulations! Your application is approved. Complete any remaining verification steps before disbursement."
    : state === "DOCUMENTS_REQUIRED" && !submitted ? "Check the requested changes and upload the required documents."
    : submitted ? "Your application is awaiting an officer’s decision. We’ll notify you when it changes."
    : "You can upload documents now. Submit your completed application for an officer’s decision.";
  const factorsForDisplay = customerFactors(advisorResult.recomputed?.length ? advisorResult.recomputed : advisorResult.explanations);
  const totalInfluence = factorsForDisplay.reduce((sum, f) => sum + (f.shap_value ?? 0), 0);
  const share = (factor: Factor) => totalInfluence ? 100 * (factor.shap_value ?? 0) / totalInfluence : 0;
  return <div className="prediction-results space-y-5 text-gray-200 break-words">
{/* Page Title */}
<div className="text-center mb-6">
    <h2 className="text-2xl xl:text-3xl font-bold text-white mb-2">Loan Analysis Results</h2>
<p className="text-slate-300">Your comprehensive loan eligibility assessment</p>
<p className="text-xs text-slate-400">Application {data.reference}</p>
</div>

{/* Decision Banner - Large and Prominent */}
<div className={`p-4 sm:p-6 rounded-2xl border-2 ${approved
    ? 'bg-gray-900 border-green-500'
    : rejected
        ? 'bg-gray-900 border-red-500'
        : 'bg-gray-900 border-yellow-500'
    }`}>
    <div className="flex flex-col xl:flex-row items-center justify-between gap-6">
        <div className="flex items-center gap-4">
            {approved && <CheckCircle className="w-16 h-16 text-green-400" />}
            {rejected && <AlertCircle className="w-16 h-16 text-red-400" />}
            {!approved && !rejected && <Clock className="w-16 h-16 text-yellow-400" />}
            <div>
                <h3 className={`text-xl xl:text-2xl font-bold ${approved ? 'text-green-400'
                    : rejected ? 'text-red-400' : 'text-yellow-400'
                    }`}>
                    {label.toUpperCase()}
                </h3>
                <p className="text-gray-300 text-sm mt-1">{message}</p>
            </div>
        </div>
        <div className="text-center md:text-right bg-gray-800 rounded-2xl p-6">
            <div className="text-4xl font-bold text-white">{Number(advisorResult.approval_probability.toFixed(1))}%</div>
            <div className="text-gray-400">Approval Score</div>
        </div>
    </div>
</div>

{/* KYC STATUS SUMMARY PANEL - REMOVED BY USER REQUEST */}

{/* Financial Summary Grid - Large Cards */}
<div className="grid grid-cols-2 xl:grid-cols-4 gap-4">
    <div className="p-6 bg-gray-900 border-2 border-teal-500 rounded-2xl text-center">
        <TrendingUp className="w-8 h-8 text-teal-400 mx-auto mb-2" />
        <p className="text-gray-400 text-sm">Credit Score</p>
        <p className="text-xl xl:text-2xl font-bold text-teal-400">{advisorResult.credit_score.display}</p>
        <p className="text-teal-300 text-sm">{advisorResult.credit_score.rating}</p>
    </div>
    <div className="p-6 bg-gray-900 border-2 border-purple-500 rounded-2xl text-center">
        <CreditCard className="w-8 h-8 text-purple-400 mx-auto mb-2" />
        <p className="text-gray-400 text-sm">Interest Rate</p>
        <p className="text-xl xl:text-2xl font-bold text-purple-400">{advisorResult.interest_rate.annual}%</p>
        <p className="text-purple-300 text-sm">per annum</p>
    </div>
    <div className="p-6 bg-gray-900 border-2 border-blue-500 rounded-2xl text-center">
        <IndianRupee className="w-8 h-8 text-blue-400 mx-auto mb-2" />
        <p className="text-gray-400 text-sm">Monthly EMI</p>
        <p className="text-xl xl:text-2xl font-bold text-blue-400">{formatCurrency(advisorResult.emi.monthly)}</p>
        <p className="text-blue-300 text-sm">{advisorResult.income_analysis.emi_to_income_ratio.toFixed(1)}% of income</p>
    </div>
    <div className="p-6 bg-gray-900 border-2 border-orange-500 rounded-2xl text-center">
        <Wallet className="w-8 h-8 text-orange-400 mx-auto mb-2" />
        <p className="text-gray-400 text-sm">Total Repayment</p>
        <p className="text-xl xl:text-2xl font-bold text-orange-400">{formatCurrency(advisorResult.emi.total_repayment)}</p>
        <p className="text-orange-300 text-sm">Interest: {formatCurrency(advisorResult.emi.total_interest)}</p>
    </div>
</div>


{/* Loan & Income Details */}
<div className="grid grid-cols-1 md:grid-cols-2 gap-4">
    <div className="p-3 sm:p-5 bg-gray-900 rounded-2xl border-2 border-gray-700">
        <h4 className="text-lg font-semibold text-white mb-4 flex items-center gap-2">
            <FileText className="w-5 h-5 text-teal-400" />
            Loan Details
        </h4>
        <div className="space-y-3">
            <div className="flex justify-between">
                <span className="text-gray-400">Loan Amount</span>
                <span className="text-white font-semibold">{formatCurrency(advisorResult.loan_details.amount)}</span>
            </div>
            <div className="flex justify-between">
                <span className="text-gray-400">Duration</span>
                <span className="text-white font-semibold">{advisorResult.loan_details.duration_years} years ({advisorResult.loan_details.duration_months} months)</span>
            </div>
        </div>
    </div>
    <div className="p-6 bg-gray-900 rounded-2xl border-2 border-gray-700">
        <h4 className="text-lg font-semibold text-white mb-4 flex items-center gap-2">
            <IndianRupee className="w-5 h-5 text-teal-400" />
            Income Analysis
        </h4>
        <div className="space-y-3">
            <div className="flex justify-between">
                <span className="text-gray-400">Monthly Income</span>
                <span className="text-white font-semibold">{formatCurrency(advisorResult.income_analysis.monthly_income)}</span>
            </div>
            <div className="flex justify-between">
                <span className="text-gray-400">Annual Income</span>
                <span className="text-white font-semibold">{formatCurrency(advisorResult.income_analysis.annual_income)}</span>
            </div>
            <div className="flex justify-between">
                <span className="text-gray-400">EMI-to-Income (FOIR)</span>
                <span className="text-white font-semibold">{advisorResult.income_analysis.emi_to_income_ratio.toFixed(1)}%</span>
            </div>
            <div className="flex justify-between text-xs text-gray-400 mt-0">
                <span>Existing DTI: {advisorResult.income_analysis.debt_to_income_ratio}%</span>
<span>Including EMI: {data.budget.foir}%</span>
            </div>
        </div>
    </div>
</div>

{/* SHAP Explanations with Professional Charts */}
<div className="p-6 bg-gray-900 rounded-2xl border-2 border-gray-700">
    <h4 className="text-lg font-semibold text-white mb-4 flex items-center gap-2">
        <Sparkles className="w-5 h-5 text-purple-400" />
        Decision Factors (AI Explanation)
    </h4>

    {/* Professional ML Visualizations - Best Practices */}
    <div className="space-y-6 mb-6">

        {/* Key Risk Metrics - Quick Summary Cards */}
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <div className="bg-gradient-to-br from-purple-900/50 to-purple-800/30 rounded-xl p-4 border border-purple-500/30">
                <p className="text-purple-300 text-xs font-medium mb-1">Approval Score</p>
                <p className="text-xl font-bold text-white">{Number(advisorResult.approval_probability.toFixed(1))}%</p>
                <p className={"text-xs font-semibold mt-1 " + tone}>{label.toUpperCase()}</p>
            </div>
            <div className="bg-gradient-to-br from-blue-900/50 to-blue-800/30 rounded-xl p-4 border border-blue-500/30">
                <p className="text-blue-300 text-xs font-medium mb-1">Credit Rating</p>
                <p className="text-xl font-bold text-white">{advisorResult.credit_score.rating}</p>
                <p className="text-xs text-blue-400 mt-1">{advisorResult.credit_score.display}</p>
            </div>

            <div className="bg-gradient-to-br from-amber-900/50 to-amber-800/30 rounded-xl p-4 border border-amber-500/30">
                <p className="text-amber-300 text-xs font-medium mb-1">EMI to Income</p>
                <p className="text-xl font-bold text-white">{advisorResult.income_analysis.emi_to_income_ratio.toFixed(1)}%</p>
                <p className="text-xs text-amber-400 mt-1">{advisorResult.income_analysis.emi_to_income_ratio < 40 ? 'Healthy' : advisorResult.income_analysis.emi_to_income_ratio < 50 ? 'Borderline' : 'High Risk'}</p>
            </div>
            <div className="bg-gradient-to-br from-green-900/50 to-green-800/30 rounded-xl p-4 border border-green-500/30">
                <p className="text-green-300 text-xs font-medium mb-1">Interest Rate</p>
                <p className="text-xl font-bold text-white">{advisorResult.interest_rate.annual.toFixed(2)}%</p>
                <p className="text-xs text-green-400 mt-1">p.a.</p>
            </div>
        </div>

        {/* Row 1: SHAP Vertical Bar + Approval Pie */}
        <div className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr))] [&>*]:min-w-0">

            {/* Chart 1: SHAP Feature Importance - PREMIUM HORIZONTAL BARS */}
            <div className="bg-gradient-to-br from-gray-800 via-gray-800 to-gray-900 rounded-xl p-5 border border-gray-700/50 shadow-xl">
                <div className="flex items-center gap-2 mb-2">
                    <div className="w-8 h-8 bg-gradient-to-br from-purple-500 to-blue-500 rounded-lg flex items-center justify-center">
                        <span className="text-white text-sm">📊</span>
                    </div>
                    <div>
                        <p className="text-white text-sm font-semibold">Feature Impact Analysis</p>
                        <p className="text-gray-400 text-xs">SHAP values show each factor’s share of the model’s assessment.</p>
                    </div>
                </div>

                {/* Custom horizontal bars - normalized to add up to 100% */}
                <div className="space-y-3 mt-4">
                    {(() => {
                        if (!totalInfluence) return <p>Numerical contributions unavailable.</p>
                        return factorsForDisplay.filter(f => (f.shap_value ?? 0) > 0).map((f, idx: number) => {
                            const normalizedPercent = share(f);
                            return (
                                <div key={idx} className="group">
                                    <div className="flex items-center justify-between mb-1">
                                        <div className="flex items-center gap-2">
                                            <span className={`w-5 h-5 rounded-full flex items-center justify-center text-xs ${f.impact === 'positive' ? 'bg-green-500/20 text-green-400' : 'bg-red-500/20 text-red-400'}`}>
                                                {f.impact === 'positive' ? '↑' : '↓'}
                                            </span>
                                            <span className="text-gray-300 text-sm font-medium">{f.factor}</span>
                                        </div>
                                        <span className={`text-sm font-bold ${f.impact === 'positive' ? 'text-green-400' : 'text-red-400'}`}>
                                            {normalizedPercent.toFixed(1)}%
                                        </span>
                                    </div>
                                    <div className="h-3 bg-gray-700/50 rounded-full overflow-hidden">
                                        <div
                                            className={`h-full rounded-full transition-all duration-500 group-hover:opacity-80 ${f.impact === 'positive'
                                                ? 'bg-gradient-to-r from-green-600 to-emerald-400'
                                                : 'bg-gradient-to-r from-red-600 to-rose-400'
                                                }`}
                                            style={{ width: `${normalizedPercent}%` }}
                                        />
                                    </div>
                                </div>
                            );
                        });
                    })()}
                </div>

                {/* Legend */}
                <div className="flex items-center justify-center gap-6 mt-4 pt-3 border-t border-gray-700/50">
                    <div className="flex items-center gap-2">
                        <div className="w-3 h-3 rounded-full bg-gradient-to-r from-green-600 to-emerald-400"></div>
                        <span className="text-gray-400 text-xs">Raised the model score</span>
                    </div>
                    <div className="flex items-center gap-2">
                        <div className="w-3 h-3 rounded-full bg-gradient-to-r from-red-600 to-rose-400"></div>
                        <span className="text-gray-400 text-xs">Lowered the model score</span>
                    </div>
                </div>
            </div>

            {/* Chart 2: Approval Score - PIE CHART */}
            <div className="bg-gray-800 rounded-xl p-4">
                <p className="text-gray-400 text-sm mb-1 font-medium">⭐ Approval Score</p>
                <p className="text-gray-400 text-xs mb-3">Score after lending rules. The bank decides separately.</p>
                <ResponsiveContainer width="100%" height={260}>
                    <PieChart>
                        <Pie
                            data={[
                                { name: 'Approval Score', value: advisorResult.approval_probability, fill: advisorResult.approval_probability >= 60 ? '#22C55E' : advisorResult.approval_probability >= 35 ? '#F59E0B' : '#EF4444' },
                                { name: 'Remaining', value: 100 - advisorResult.approval_probability, fill: '#374151' }
                            ]}
                            cx="50%"
                            cy="50%"
                            innerRadius={60}
                            outerRadius={90}
                            startAngle={90}
                            endAngle={-270}
                            dataKey="value"
                            stroke="none"
                        >
                        </Pie>
                        <text x="50%" y="45%" textAnchor="middle" fill="#fff" fontSize="36" fontWeight="bold">
                            {Number(advisorResult.approval_probability.toFixed(1))}%
                        </text>
                        <text x="50%" y="58%" textAnchor="middle" fill={advisorResult.approval_probability >= 60 ? '#22C55E' : advisorResult.approval_probability >= 35 ? '#F59E0B' : '#EF4444'} fontSize="16" fontWeight="600">
                            {label.toUpperCase()}
                        </text>
                        <Tooltip
                            contentStyle={{ backgroundColor: '#1F2937', border: '1px solid #374151', borderRadius: '8px' }}
                            formatter={(value: number, name: string) => name === 'Remaining' ? null : [`${value}%`, 'Assessment score']}
                        />
                    </PieChart>
                </ResponsiveContainer>
            </div>
        </div>

        {/* Row 2: Loan Breakdown Donut + User vs Benchmark Thresholds */}
        <div className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr))] [&>*]:min-w-0">

            {/* Chart 3: Loan Cost Breakdown - DONUT CHART */}
            <div className="bg-gray-800 rounded-xl p-4 overflow-visible">
                <p className="text-gray-400 text-sm mb-1 font-medium">💰 Loan Cost Breakdown</p>
                <p className="text-gray-400 text-xs mb-3">Principal vs Interest Distribution</p>
                <ResponsiveContainer width="100%" height={220}>
                    <PieChart>
                        <Pie
                            data={[
                                { name: 'Principal', value: advisorResult.loan_details.amount, fill: '#8B5CF6' },
                                { name: 'Interest', value: advisorResult.emi.total_interest, fill: '#F59E0B' }
                            ]}
                            cx="50%"
                            cy="45%"
                            innerRadius={40}
                            outerRadius={65}
                            paddingAngle={3}
                            dataKey="value"
                            stroke="none"
                        >
                        </Pie>














                        <Tooltip
                            contentStyle={{
                                backgroundColor: '#ffffff',
                                border: '1px solid #E5E7EB',
                                borderRadius: '8px',
                                padding: '10px 14px',
                                boxShadow: '0 4px 12px rgba(0,0,0,0.15)',
                                color: '#1F2937'
                            }}
                            wrapperStyle={{ zIndex: 1000 }}
                            formatter={(value: number, name: string) => [`₹${value.toLocaleString("en-IN")}`, name]}
                            labelStyle={{ color: '#1F2937', fontWeight: 'bold' }}
                            itemStyle={{ color: '#374151' }}
                        />
                        <Legend
                            verticalAlign="bottom"
                            iconType="circle"
                            formatter={(value: string, entry) => {
                                const slice = Number((entry?.payload as { value?: number } | undefined)?.value);
                                const total = advisorResult.emi.total_repayment;
                                const percent = total > 0 ? ((slice / total) * 100).toFixed(0) : '0';
                                return <span style={{ color: '#D1D5DB' }}>{value}: {percent}%</span>;
                            }}
                        />
                    </PieChart>
                </ResponsiveContainer>
                <div className="flex justify-between text-xs text-gray-400 mt-1 px-4">
                    <span>Monthly EMI: <span className="text-white font-semibold">₹{advisorResult.emi.monthly.toLocaleString("en-IN")}</span></span>
                    <span>Total: <span className="text-white font-semibold">₹{advisorResult.emi.total_repayment.toLocaleString("en-IN")}</span></span>
                </div>
            </div>

            {/* Chart 4: Grouped Vertical Bar Chart */}
            <div className="bg-gradient-to-br from-gray-800 via-gray-800 to-gray-900 rounded-xl p-5 border border-gray-700/50 shadow-xl">
                <div className="flex items-center gap-2 mb-4">
                    <div className="w-8 h-8 bg-gradient-to-br from-blue-500 to-cyan-500 rounded-lg flex items-center justify-center">
                        <span className="text-white text-sm">📊</span>
                    </div>
                    <div>
                        <p className="text-white text-sm font-semibold">Your Profile vs Benchmark</p>
                        <p className="text-gray-400 text-xs">Illustrative benchmarks only</p>
                    </div>
                </div>

                <ResponsiveContainer width="100%" height={200}>
                    <BarChart
                        data={[
                            {
                                name: 'EMI/Income',
                                you: Math.min(advisorResult.income_analysis.emi_to_income_ratio, 100),
                                ideal: 40
                            },
                            {
                                name: 'DTI Ratio',
                                you: Math.min(advisorResult.income_analysis.debt_to_income_ratio || 0, 100),
                                ideal: 30
                            },
                            {
                                name: 'Approval',
                                you: advisorResult.approval_probability,
                                ideal: 60
                            },
                        ]}
                        margin={{ top: 20, right: 20, left: 0, bottom: 5 }}
                        barGap={4}
                        barCategoryGap="20%"
                    >
                        <CartesianGrid strokeDasharray="3 3" stroke="#374151" vertical={false} />
                        <XAxis dataKey="name" tick={{ fill: '#D1D5DB', fontSize: 11 }} axisLine={{ stroke: '#4B5563' }} />
                        <YAxis domain={[0, 100]} tick={{ fill: '#9CA3AF', fontSize: 10 }} tickFormatter={(v) => `${v}%`} axisLine={{ stroke: '#4B5563' }} />
                        <Tooltip
                            contentStyle={{ backgroundColor: '#1F2937', border: '1px solid #374151', borderRadius: '8px' }}
                            formatter={(value: number, name: string) => [`${value.toFixed(1)}%`, name === 'you' ? 'Your Value' : 'Benchmark Target']}
                            labelStyle={{ color: '#fff', fontWeight: 'bold' }}
                        />
                        <Legend
                            formatter={(value: string) => <span style={{ color: '#D1D5DB', fontSize: '12px' }}>{value === 'you' ? 'You' : 'Benchmark'}</span>}
                        />
                        <Bar dataKey="you" name="you" fill="#8B5CF6" radius={[4, 4, 0, 0]} />
                        <Bar dataKey="ideal" name="ideal" fill="#22C55E" radius={[4, 4, 0, 0]} />
                    </BarChart>
                </ResponsiveContainer>
            </div>
        </div>

        {/* Row 3: Full Width Risk Profile Radar */}
        <div className="bg-gray-800 rounded-xl p-4">
            <p className="text-gray-400 text-sm mb-1 font-medium">🔍 Risk Assessment Radar</p>
<p className="text-xs text-gray-400">Higher is stronger. Income uses monthly income per ₹1,000 as a proxy. Credit uses the estimated band midpoint.</p>
{Object.values(advisorResult.risk).every(Number.isFinite) ?             <ResponsiveContainer width="100%" height={320}>
                <RadarChart cx="50%" cy="50%" outerRadius="57%" data={[
                    { subject: 'Income', A: advisorResult.risk.income, fullMark: 100 },
                    { subject: 'Debt Mgmt', A: advisorResult.risk.debt, fullMark: 100 },
                    { subject: 'EMI Afford', A: advisorResult.risk.emi, fullMark: 100 },
                    { subject: 'Credit', A: advisorResult.risk.credit, fullMark: 100 },
                    { subject: 'ML Score', A: advisorResult.risk.overall, fullMark: 100 }
                ]}>
                    <PolarGrid gridType="polygon" stroke="#4B5563" />
                    <PolarAngleAxis dataKey="subject" tick={{ fill: '#D1D5DB', fontSize: 12, fontWeight: 500 }} />
                    <PolarRadiusAxis angle={90} domain={[0, 100]} tick={{ fill: '#6B7280', fontSize: 9 }} axisLine={false} />
                    <Radar name="Your Profile" dataKey="A" stroke="#8B5CF6" fill="#8B5CF6" fillOpacity={0.5} strokeWidth={2} dot={{ fill: '#A78BFA', r: 5, strokeWidth: 0 }} />
                    <Radar name="Benchmark (100)" dataKey="fullMark" stroke="#22C55E" fill="none" strokeWidth={2} strokeDasharray="4 4" />
                    <Tooltip
                        contentStyle={{ backgroundColor: '#1F2937', border: '1px solid #374151', borderRadius: '8px' }}
                        formatter={(value: number) => [`${value.toFixed(0)}/100`, '']}
                    />
                    <Legend
                        wrapperStyle={{ paddingTop: '10px' }}
                        formatter={(value: string) => <span style={{ color: '#9CA3AF' }}>{value}</span>}
                    />
                </RadarChart>
            </ResponsiveContainer> : <p>Incomplete risk data</p>}
        </div>
    </div>

    <section aria-label="Why this score" className="rounded-xl border border-teal-400/30 bg-slate-900 p-5">
        <header className="mb-4 border-b border-slate-700 pb-3">
            <h3 className="text-lg font-semibold text-teal-200">Why this score?</h3>
            <p className="mt-1 text-sm text-slate-300">How the recorded factors affected the model score.</p>
        </header>
        <div className="grid gap-4 md:grid-cols-2">
            <p className="text-sm text-slate-300">{totalInfluence
                ? "Each percentage is a share of the total influence shown here. It does not represent a change in approval probability."
                : "Numerical SHAP contributions are unavailable for this application."}</p>
            {factorsForDisplay.map(f => {
                const positive = f.impact === "positive";
                const amount = share(f);
                return <section key={f.factor} className="space-y-2 border-b border-slate-800 pb-4">
                    <h4 className="font-semibold">{f.factor}</h4>
                    <p className="text-sm text-slate-300">{f.description}</p>
                    {amount > 0 && <>
                        <div className={"flex justify-between text-sm font-medium " + (positive ? "text-emerald-300" : "text-rose-300")}>
                            <span>{positive ? "Raised the score" : "Lowered the score"}</span><span>{amount.toFixed(1)}%</span>
                        </div>
                        <div className="h-2 overflow-hidden rounded-full bg-slate-800">
                            <div className={"h-full rounded-full " + (positive ? "bg-emerald-400" : "bg-rose-400")} style={{width: amount + "%"}}/>
                        </div>
                    </>}
                </section>;
            })}
        </div>
    </section>
</div>
  </div>;
}
