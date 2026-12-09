export const humanize = (value: string) =>
  value
    .replaceAll("_", " ")
    .replace(/\b(auc|roc|psa|qaly|wtp|ceac|icer|nmb|lmp|apc|dpi)\b/gi, (s) =>
      s.toUpperCase(),
    )
    .replace(/\bcindex\b/gi, "C-index")
    .replace(/^./, (s) => s.toUpperCase());

export const formatNumber = (value: unknown, digits = 2) =>
  typeof value === "number" && Number.isFinite(value)
    ? value.toLocaleString(undefined, { maximumFractionDigits: digits })
    : "—";

export function formatCurrency(
  value: unknown,
  { signed = false, digits = 0 }: { signed?: boolean; digits?: number } = {},
) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  const text = Math.abs(value).toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
  const sign = value < 0 ? "−" : signed && value > 0 ? "+" : "";
  return `${sign}$${text}`;
}

export function formatSigned(value: unknown, digits = 4) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  const text = Math.abs(value).toLocaleString(undefined, {
    maximumFractionDigits: digits,
  });
  return `${value < 0 ? "−" : value > 0 ? "+" : ""}${text}`;
}

export const formatPercent = (value: unknown, digits = 0) =>
  typeof value === "number" && Number.isFinite(value)
    ? `${(value * 100).toLocaleString(undefined, { maximumFractionDigits: digits })}%`
    : "—";

export const formatCompactCurrency = (value: number) =>
  value >= 1000
    ? `$${(value / 1000).toLocaleString(undefined, { maximumFractionDigits: 1 })}k`
    : `$${value.toLocaleString()}`;

export const formatBytes = (bytes: number) =>
  bytes < 1024 ** 2
    ? `${formatNumber(bytes / 1024, 1)} KB`
    : bytes < 1024 ** 3
      ? `${formatNumber(bytes / 1024 ** 2, 1)} MB`
      : `${formatNumber(bytes / 1024 ** 3, 1)} GB`;

export const formatYears = (value: number) =>
  `${formatNumber(value, 1)} ${value === 1 ? "year" : "years"}`;

export function relativeTime(iso: string, now = Date.now()) {
  const seconds = Math.round((new Date(iso).getTime() - now) / 1000);
  const units: [Intl.RelativeTimeFormatUnit, number][] = [
    ["year", 31536000],
    ["month", 2592000],
    ["week", 604800],
    ["day", 86400],
    ["hour", 3600],
    ["minute", 60],
  ];
  const format = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  for (const [unit, size] of units)
    if (Math.abs(seconds) >= size)
      return format.format(Math.round(seconds / size), unit);
  return "just now";
}

export const formatDateTime = (iso: string) =>
  new Date(iso).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });

export function formatDuration(milliseconds: number) {
  const total = Math.max(0, Math.floor(milliseconds / 1000));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h
    ? `${h}h ${String(m).padStart(2, "0")}m`
    : `${m}:${String(s).padStart(2, "0")}`;
}

/** A QALY difference as days in full health, averaged per woman. */
export function formatHealthyDays(qaly: unknown) {
  if (typeof qaly !== "number" || !Number.isFinite(qaly)) return "—";
  const days = qaly * 365.25;
  const digits = Math.abs(days) < 1 ? 2 : 1;
  return `${formatSigned(days, digits)} ${Math.abs(days) === 1 ? "day" : "days"}`;
}

/** A cost difference in words: "$726 less" or "$726 more". */
export function formatCostChange(value: unknown, digits = 0) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  if (value === 0) return "No change";
  return `${formatCurrency(Math.abs(value), { digits })} ${value < 0 ? "less" : "more"}`;
}

const ICER_PHRASES: Record<string, string> = {
  dominant: "More health, no extra cost",
  dominated: "Less health, no savings",
  equivalent: "Same cost and health",
  same_effect_more_costly: "Same health, costs more",
  same_effect_less_costly: "Same health, costs less",
  extendedly_dominated: "Beaten by a mix of other strategies",
  strongly_dominated: "Costs more for less health",
  frontier_origin: "Cheapest strategy on the frontier",
  reference: "Baseline",
};

/** Plain-language cost-effectiveness verdict for one ICER row. */
export function icerPhrase(row: { icer?: unknown; icer_status?: unknown } | undefined) {
  if (!row) return "—";
  if (typeof row.icer === "number")
    return row.icer_status === "less_effective_less_costly"
      ? `Saves ${formatCurrency(row.icer)} per QALY lost`
      : `${formatCurrency(row.icer)} per QALY gained`;
  const status = String(row.icer_status ?? "unavailable");
  return ICER_PHRASES[status] ?? humanize(status);
}
