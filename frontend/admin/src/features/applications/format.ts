export function purposeLabel(value?: string) {
  const labels: Record<string, string> = {
    PERSONAL: "Personal", MEDICAL: "Medical", EDUCATION: "Education",
    VENTURE: "Business", HOMEIMPROVEMENT: "Home improvement",
    DEBTCONSOLIDATION: "Debt consolidation",
    HOME: "Home purchase", VEHICLE: "Vehicle", WEDDING: "Wedding",
  };
  return value ? labels[value] ?? value : "Unavailable";
}

export const foirLabel = (value?: number | null) =>
  typeof value === "number" && Number.isFinite(value) ? value.toFixed(2) + "%" : "Unavailable";
