import type { Screening } from "../api";
import { formatNumber } from "./format";

/** Risk bands per policy; the engine accepts the same range. */
export const MIN_BANDS = 2;
export const MAX_BANDS = 6;

export function bandCount(s: Screening): number {
  return s.intervals_years.length;
}

/** Band 1 always holds the lowest scores. */
export function bandName(i: number, count: number): string {
  if (i === 0) return "Lowest scores";
  if (i === count - 1) return "Highest scores";
  return `Band ${i + 1}`;
}

/** Background/text pair on a ramp from muted to the accent colour. */
export function bandStyle(i: number, count: number): React.CSSProperties {
  if (i === count - 1)
    return { background: "var(--accent)", color: "var(--on-accent)" };
  const share = Math.round(14 + (i / Math.max(count - 1, 1)) * 60);
  return {
    background: `color-mix(in srgb, var(--accent) ${share}%, var(--surface-2))`,
    color: "var(--text-1)",
  };
}

const round = (v: number, digits = 4) => Number(v.toFixed(digits));

/** Evenly spread percentile cutoffs, keeping existing ones where possible. */
export function withBandCount(s: Screening, count: number): Screening {
  const current = bandCount(s);
  if (count === current) return s;
  const intervals = [...s.intervals_years];
  const percentiles = [...s.percentiles];
  const hard = [...s.hard_cutoffs];
  if (count > current) {
    // Split the highest band: a new cutoff halfway between the last cutoff and
    // the top, and the new top band screened as often as the current top one.
    const lastP = percentiles[percentiles.length - 1] ?? 0.5;
    percentiles.push(round(lastP + (1 - lastP) / 2));
    const lastH = hard[hard.length - 1] ?? 0.02;
    const prevH = hard[hard.length - 2] ?? lastH / 2;
    hard.push(
      round(lastH + Math.max(lastH - prevH, Math.abs(lastH) * 0.5, 0.001), 6),
    );
    intervals.push(intervals[intervals.length - 1] ?? 1);
  } else {
    percentiles.splice(count - 1);
    hard.splice(count - 1);
    // Merging the top bands keeps the most intensive interval.
    const top = Math.min(...intervals.slice(count - 1));
    intervals.splice(count - 1, intervals.length, top);
  }
  return {
    ...s,
    percentiles,
    hard_cutoffs: hard,
    intervals_years: intervals,
  };
}

/** Human-readable score range of each band. */
export function bandRanges(s: Screening): string[] {
  const count = bandCount(s);
  if (s.cutoff_mode === "percentile") {
    const edges = [0, ...s.percentiles.slice(0, count - 1), 1].map((p) =>
      formatNumber(p * 100, 1),
    );
    return Array.from(
      { length: count },
      (_, i) => `${edges[i]}–${edges[i + 1]}%`,
    );
  }
  const h = s.hard_cutoffs.slice(0, count - 1);
  return Array.from({ length: count }, (_, i) =>
    i === 0
      ? `< ${h[0]}`
      : i === count - 1
        ? `≥ ${h[i - 1]}`
        : `${h[i - 1]} – ${h[i]}`,
  );
}

/** Share of calibration women per band (percentile mode only). */
export function bandShares(s: Screening): number[] | null {
  if (s.cutoff_mode !== "percentile") return null;
  const count = bandCount(s);
  const edges = [0, ...s.percentiles.slice(0, count - 1), 1];
  return Array.from({ length: count }, (_, i) => edges[i + 1] - edges[i]);
}

/** Pad or trim both cutoff lists so each defines the current band count. */
export function normalizedCutoffs(s: Screening): Screening {
  const n = bandCount(s) - 1;
  const percentiles = s.percentiles.slice(0, n);
  while (percentiles.length < n) {
    const last = percentiles[percentiles.length - 1] ?? 0;
    percentiles.push(round(last + (1 - last) / 2));
  }
  const hard = s.hard_cutoffs.slice(0, n);
  while (hard.length < n) {
    const last = hard[hard.length - 1] ?? 0.01;
    hard.push(round(last + Math.max(Math.abs(last), 0.001), 6));
  }
  return { ...s, percentiles, hard_cutoffs: hard };
}
