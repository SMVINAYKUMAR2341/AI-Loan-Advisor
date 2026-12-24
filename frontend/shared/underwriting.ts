export type Debt = { lender: string; balance: number; emi: number };
export type Intake = {
  role: string;
  spouse: boolean;
  secured: boolean;
  details: Record<string, string>;
  debts: Debt[];
};
export const emptyIntake: Intake = {
  role: "individual",
  spouse: false,
  secured: false,
  details: {},
  debts: [],
};
export type Product = {
  fields: string[];
  document: string;
  collateral: boolean;
  guarantor: boolean;
  max_ltv: number;
  max_foir: number;
  version: string;
};
type Review = { status: string; note: string; value?: number; at: string };
export const assetFields = {
  owner_name: "Owner name",
  address: "Asset address",
  registration: "Registration number",
  chassis: "Chassis number",
  engine: "Engine number",
} as const;
export const assetKeys = Object.keys(assetFields) as (keyof typeof assetFields)[];
type Asset = Partial<Record<keyof typeof assetFields, string>> & {
  kind: string;
  owner: string;
  value: number;
  charges: number;
  description: string;
  financed: boolean;
};
export type Person = {
  guest?: boolean;
  relationship?: string;
  entry?: "self" | "prefill";
  sharing_declined?: string;
  replaceable?: boolean;
  note?: string;
  name?: string;
  spouse: boolean;
  invited?: string;
  accepted?: string;
  declined?: boolean;
  signed?: string;
  employment?: string;
  aadhaar_last4?: string;
  pan_last4?: string;
  share_agreement?: boolean;
  legacy_undertaking?: boolean;
  expires?: string;
  income: number;
  debt: number;
  details: string;
};
export type CaseData = {
  sms_available?: boolean;
  marital_status?: string;
  version: number;
  stage: string;
  product: string;
  document: string;
  policy: Product;
  editable: boolean;
  secured: boolean;
  amount: number;
  months: number;
  rate: number;
  emi: number;
  details: Intake["details"];
  debts: Debt[];
  pending: string[];
  missing: string[];
  assets: Record<string, Asset>;
  roles: Record<string, Person>;
  files: Record<string, string>;
  reviews: Record<string, Review>;
  net: number;
  ltv: number | null;
  budget: { monthly_income: number; foir: number; remaining: number };
  final?: Review;
  lien?: Review;
  clearance?: Review;
  released?: Review;
  history: { action: string; at: string; actor: string; target: string }[];
};
export function roleName(key: string, p: Person, d?: CaseData) {
  const asset = d?.assets[key.slice(0, -6)];
  return (
    (p.relationship ? p.relationship + " · " : p.spouse ? "Spouse · " : "") +
    (key.endsWith("-owner") ? "Asset owner · " + (asset?.description || "pledge") : key)
  );
}
export async function formValues(form: HTMLFormElement) {
  const result: Record<string, unknown> = {};
  const data = new FormData(form);
  if (data.getAll("extra_files").length > 3) throw Error("Choose up to three additional collateral files.");
  const extras: string[] = [];
  for (const [key, value] of data) {
    if (value instanceof File) {
      if (!value.size) continue;
      if (value.size > 3 * 1024 * 1024) throw Error("Maximum file size is 3 MB.");
      const encoded = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = () => reject(Error("Could not read file"));
        reader.readAsDataURL(value);
      });
      if (key === "extra_files") extras.push(encoded);
      else result[key] = encoded;
    } else {
      const input = form.elements.namedItem(key);
      if (input instanceof HTMLInputElement && input.type === "checkbox") result[key] = input.checked;
      else if (value || !["employment", "aadhaar_last4", "pan_last4", ...assetKeys].includes(key))
        result[key] = key === "pan_last4" ? value.toUpperCase() : value;
    }
  }
  if (extras.length) result.extra_files = extras;
  if (data.has("signature") && !String(result.signature).startsWith("data:image/png;base64,")) {
    throw Error("Draw your signature before signing.");
  }
  return result;
}
