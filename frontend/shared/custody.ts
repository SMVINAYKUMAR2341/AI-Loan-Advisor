import type { CaseData, Intake } from "./underwriting";
export type Branch = { code: string; address: string; active: boolean; vault: boolean; holidays: string[] };
export type Visit = {
  heir?: boolean;
  id: string;
  branch: string;
  when: string;
  address: string;
  purpose: string;
  status: string;
  proposer: string;
  note: string;
  reference?: string;
};
export type Deadline = {
  key: string;
  kind: string;
  start: string;
  due: string;
  completed?: string;
  late: number;
  days: number;
  estimate?: number;
  scope: string;
  extension: boolean;
  unclaimed: boolean;
  metal: boolean;
};
export type Item = {
  heir?: boolean;
  label: string;
  asset: string;
  instructions: string;
  condition?: string;
  receipt?: string;
  received?: string;
  branch?: string;
  storage?: string;
  pages?: number;
  retained?: boolean;
  accepted?: string;
  returned?: string;
  ack?: string;
  incident_open?: boolean;
  problem?: string;
  remedy?: string;
  handover?: string;
};
export type Ledger = {
  originals?: Record<string, { instructions: string; checked?: string; reference?: string; branch?: string }>;
  payments?: { amount: number; reference: string; at: string; key: string }[];
  visits: Visit[];
  items: Record<string, Item>;
  inspections: Record<
    string,
    { at: string; findings: string; gross?: number; net?: number; carats?: number; value?: number }
  >;
  charges: Record<
    string,
    { registry: string; reference: string; created: string; removed?: string; satisfaction?: string }
  >;
  events: { key: string; action: string; at: string; actor?: string; branch?: string; note: string }[];
  issued: Record<string, { label: string; reference: string; at: string }>;
  delays: Record<string, { reason: string; bank: boolean }>;
  service?: string;
};
export type Case = CaseData & { custody_version?: number; custody: Ledger; tracking: Deadline[] };
export type Dossier = {
  form: Record<string, string | number | boolean>;
  original?: Intake;
  case?: Case;
  branches: Branch[];
  bank?: Record<string, string>;
  agreement?: Record<string, string>;
  payouts: Record<string, string>[];
  repayments: Record<string, string>[];
  files: { id: string; label: string; at: string; current: boolean; revision: number }[];
  kyc: {
    id: string;
    file_name: string;
    document_type: string;
    verification_status: string;
    verification_notes?: string;
    uploaded_at: string;
    available: boolean;
  }[];
};
export const stamp = (s?: string) =>
  s
    ? new Date(s).toLocaleString("en-IN", {
        timeZone: "Asia/Kolkata",
        dateStyle: "medium",
        timeStyle: "short",
      }) + " IST"
    : "Pending";
export const appointment = (d: Case) =>
  d.custody.visits.find((x) => ["Confirmed", "Proposed"].includes(x.status));
export const canVisit = (d: Case) =>
  !d.released &&
  (d.stage === "CLOSED" ||
    (d.editable && !!d.custody.originals) ||
    (!d.final && ["APPROVED", "KYC_PENDING", "KYC_SUBMITTED", "KYC_VERIFIED"].includes(d.stage)));
export const dueLabel = (x: Deadline) =>
  x.completed ? "Returned " + x.completed : x.late ? x.late + " days overdue" : "Due " + x.due;
export const metal = (kind: string) => ["Gold", "Silver"].includes(kind);
