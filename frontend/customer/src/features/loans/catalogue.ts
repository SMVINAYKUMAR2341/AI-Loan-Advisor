export type Entry = {
  support_type?:"CSIS"|"PMVL"|null;
  id:string; kind:"scheme"|"bank"; category:string; title:string; benefit:string; description:string;
  source_url:string; purpose:string; state:string|null; max_income:number|null; max_amount:number|null;
  rate:number|null; valid_until:string; version:number; updated_at:string;
};
export type Profile = { income:string; amount:string; region:string; technical?:string; merit?:string; aid?:string };

export function screening(row: Entry, p: Profile) {
  const flags:string[] = [], missing:string[] = [];
  if (row.support_type) {
    const csis = row.support_type === "CSIS";
    const admission = csis ? p.technical : p.merit;
    const criterion = csis ? "technical or professional course in India" : "merit admission at a listed institution";
    if (!admission) missing.push(criterion);
    if (admission === "no") flags.push("requires " + criterion);
    if (p.aid !== "no") missing.push("compatibility with other aid");
    const limit = csis ? 450000 : 800000;
    if (!p.income && row.max_income == null) missing.push("annual family income");
    else if (+p.income > limit && (row.max_income == null || +p.income <= row.max_income))
      flags.push("above interest support threshold");
  }
  if (row.state) {
    if (!p.region) missing.push("residence");
    else if (row.state.toLowerCase() !== p.region.toLowerCase()) flags.push("outside selected state");
  }
  if (row.max_income !== null) {
    if (!p.income) missing.push("annual family income");
    else if (+p.income > row.max_income) flags.push("above income threshold");
  }
  if (row.max_amount !== null) {
    if (!p.amount) missing.push("amount");
    else if (+p.amount > row.max_amount) flags.push("amount above listed limit");
  }
  const status = flags.length ? flags.join(" · ") : missing.length ? "Check " + missing.join(" and ") :
    row.support_type || row.state || row.max_income !== null || row.max_amount !== null ? "Potential match" : "Check provider criteria";
  return {status, rank:flags.length ? 2 : missing.length ? 1 : 0};
}

export function validSource(url:string) {
  try { return new URL(url).protocol === 'https:'; } catch { return false; }
}

export function interestSupport(row:Entry, p:Profile, annual:string, delay:string) {
  if (!row.support_type || !p.income || p.aid !== "no" || screening(row,p).rank !== 0 ||
      !annual || !(+annual>0 && +annual<=100) || !Number.isInteger(+delay) || +delay<1 || +delay>120 ||
      !(+p.amount>0 && +p.amount<=1e9) || !(+p.income>=0)) return null;
  const before = +p.amount * +annual * +delay / 1200;
  const points = row.support_type === "CSIS" ? +annual : Math.min(+annual,3);
  const benefit = Math.min(+p.amount,1000000) * points * +delay / 1200;
  return {before, benefit, after: Math.max(0,before-benefit)};
}
