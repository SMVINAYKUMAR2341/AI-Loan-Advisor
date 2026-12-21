export const purposes = {
  PERSONAL: ["Personal", "Planned expense", "Savings to use", "Other contributions", "Allow for living costs and an emergency reserve."],
  MEDICAL: ["Medical", "Estimated treatment cost", "Confirmed insurance cover", "Savings or assistance", "Use confirmed reimbursements only. No diagnosis or medical record is needed."],
  EDUCATION: ["Education", "Fees and living costs", "Scholarships", "Family contribution", "Include the course and grace period if repayments start later. Check the lender’s interest terms."],
  VENTURE: ["Business", "Project cost", "Owner contribution", "Confirmed funding", "Use sustainable take-home income, not business turnover."],
  HOMEIMPROVEMENT: ["Home improvement", "Renovation budget", "Savings to use", "Other funding", "Allow for work that falls outside your contractor’s estimate."],
  DEBTCONSOLIDATION: ["Debt consolidation", "Payoff quotes including fees", "Cash contribution", "Other funding", "Include all current EMIs in the budget. Only subtract payments for debts that will actually close."],
  HOME: ["Home purchase", "Purchase cost", "Down payment", "Other contributions", "This estimate does not establish property value or lender financing limits."],
  VEHICLE: ["Vehicle", "On-road cost", "Down payment", "Trade-in credit", "Include ongoing fuel, insurance and maintenance in your living costs."],
  WEDDING: ["Wedding", "Event budget", "Savings to use", "Family contribution", "Include only contributions already confirmed."],
} as const;

export type Purpose = keyof typeof purposes;
export const money = (n: number) => new Intl.NumberFormat("en-IN", {
  style: "currency", currency: "INR", maximumFractionDigits: 0,
}).format(n);

export interface Scenario {
  purpose: Purpose;
  cost: number;
  funding: number;
  other: number;
  rate: number;
  months: number;
  delay: number;
  income: number | null;
  debt: number;
  living: number;
  replaced: number;
  joint: boolean;
  jointIncome: number;
  jointDebt: number;
}

export function payment(principal: number, rate: number, months: number) {
  const r = rate / 1200;
  return r === 0 ? principal / months : principal * r / -Math.expm1(-months * Math.log1p(r));
}

export function plan(s: Scenario) {
  const fields = [s.cost, s.funding, s.other, s.rate, s.months, s.delay, s.income ?? 0, s.debt,
    s.living, s.replaced, s.jointIncome, s.jointDebt];
  if (fields.some(n => !Number.isFinite(n) || n < 0 || n > 1e9) || !s.cost || s.rate > 100 ||
      !Number.isInteger(s.months) || !s.months || s.months > 360 || !Number.isInteger(s.delay) || s.delay > 120)
    throw new Error("Check the amounts, rate and number of months.");
  const joint = s.joint && s.income !== null;
  if (s.income === 0 || (joint && !s.jointIncome)) throw new Error("Enter positive income for each borrower or skip the budget.");
  const replaced = s.purpose === "DEBTCONSOLIDATION" ? s.replaced : 0;
  if (replaced > s.debt) throw new Error("Payments being replaced cannot exceed your existing debt payments.");
  const amount = Math.max(0, s.cost - s.funding - s.other);
  const delay = s.purpose === "EDUCATION" ? s.delay : 0;
  // Illustration assumes a single full draw and simple interest during deferment.
  const deferred = amount * s.rate / 1200 * delay;
  const balance = amount + deferred;
  const emi = payment(balance, s.rate, s.months);
  const total = emi * s.months;
  const income = (s.income ?? 0) + (joint ? s.jointIncome : 0);
  const debt = s.debt - replaced + (joint ? s.jointDebt : 0);
  const obligations = debt + emi;
  const available = (earnings: number) => earnings - obligations - s.living;
  const budget = s.income === null ? null : {
    income, debt, obligations, emiShare: emi / income * 100, foir: obligations / income * 100,
    remaining: available(income), reduced: available(income * .8),
    primaryOnly: joint ? available(s.income) : null,
    secondOnly: joint ? available(s.jointIncome) : null,
    beforePayoff: replaced ? available(income) - replaced : null,
  };
  const longer = s.months <= 348 ? s.months + 12 : null;
  const alternative = longer ? payment(balance, s.rate, longer) : null;
  return {amount, deferred, balance, emi, total, interest: total - amount, budget, longer,
    alternative, alternativeTotal: longer ? alternative * longer : null};
}
