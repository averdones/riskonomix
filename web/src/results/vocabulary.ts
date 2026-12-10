/**
 * One vocabulary for every results card, table, chart and tooltip: the same
 * quantity always has the same name, unit and number of decimals.
 */
import type { Results } from "../api";
import { formatPercent } from "../lib/format";

/** Decimals: money to the cent, health outcomes to four places. */
export const MONEY_DIGITS = 2;
export const HEALTH_DIGITS = 4;

export const LABELS = {
  cost: "Cost per woman",
  qaly: "QALYs per woman",
  lifeYears: "Life-years per woman",
  deltaCost: "Extra cost per woman",
  deltaQaly: "QALYs gained per woman",
  deltaLifeYears: "Life-years gained per woman",
  nmb: "Net monetary benefit per woman",
  icer: "Cost per QALY gained (ICER)",
  wtp: "Willingness to pay per QALY",
  probabilityBest: "Chance of giving the most value",
  priceSamples: "Price samples",
} as const;

const money = new Intl.NumberFormat("en-US", {
  style: "currency",
  currency: "USD",
  minimumFractionDigits: MONEY_DIGITS,
  maximumFractionDigits: MONEY_DIGITS,
});

const finite = (v: unknown): v is number =>
  typeof v === "number" && Number.isFinite(v);

/** $1,234.56 — every per-woman amount, point estimates and intervals alike. */
export function formatMoney(v: unknown, signed = false) {
  if (!finite(v)) return "—";
  const text = money.format(Math.abs(v));
  if (!signed) return v < 0 ? `−${text}` : text;
  return `${v > 0 ? "+" : v < 0 ? "−" : ""}${text}`;
}

/** 12.3456 — QALYs and life-years, with trailing zeros kept for alignment. */
export function formatHealth(v: unknown, signed = false) {
  if (!finite(v)) return "—";
  const text = Math.abs(v).toLocaleString("en-US", {
    minimumFractionDigits: HEALTH_DIGITS,
    maximumFractionDigits: HEALTH_DIGITS,
  });
  if (!signed) return v < 0 ? `−${text}` : text;
  return `${v > 0 ? "+" : v < 0 ? "−" : ""}${text}`;
}

/** Event counts are shown per 1,000 women so cohorts of any size compare. */
export function per1000(value: unknown, women: unknown) {
  return finite(value) && finite(women) && women > 0
    ? (value / women) * 1000
    : null;
}

export function formatPer1000(v: unknown, signed = false) {
  if (!finite(v)) return "—";
  const text = Math.abs(v).toLocaleString("en-US", {
    minimumFractionDigits: 1,
    maximumFractionDigits: 1,
  });
  if (!signed) return v < 0 ? `−${text}` : text;
  return `${v > 0 ? "+" : v < 0 ? "−" : ""}${text}`;
}

/** Currency for axis titles; the price year stays in the run settings. */
export function priceUnit(result: Results) {
  const currency = (result.settings.economics as { currency?: string })
    .currency;
  return !currency || currency === "USD" ? "$" : currency;
}

/** The one discounting sentence, with the run's own rates. */
export function discountSentence(result: Results) {
  const e = result.settings.economics;
  const cost = formatPercent(e.cost_discount_rate);
  const health = formatPercent(e.health_discount_rate);
  const rates =
    cost === health
      ? `are discounted at ${cost} per year`
      : `are discounted at ${cost} (costs) and ${health} (life-years and QALYs) per year`;
  return `Averages per woman. Costs, life-years (LYs: years lived from entry until death or the end of follow-up) and quality-adjusted life-years (QALYs: life-years weighted by quality of life) ${rates} from entry.`;
}

export function intervalLabel(result: Results) {
  return `${formatPercent(result.settings.economics.confidence_level)} interval across replications`;
}
