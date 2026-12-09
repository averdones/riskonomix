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
