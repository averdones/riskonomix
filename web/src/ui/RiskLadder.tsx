import type { Screening } from "../api";
import { formatNumber } from "../lib/format";

const BANDS = ["Lower", "Intermediate", "Higher"];

/**
 * Visual summary of a risk-based policy: how the score distribution splits
 * into three bands and how often each band is screened.
 */
export function RiskLadder({
  screening,
  compact = false,
}: {
  screening: Screening;
  compact?: boolean;
}) {
  const percent = screening.cutoff_mode === "percentile";
  const [p1, p2] = screening.percentiles;
  const widths = percent ? [p1, p2 - p1, 1 - p2] : [1 / 3, 1 / 3, 1 / 3];
  const [h1, h2] = screening.hard_cutoffs;
  const ranges = percent
    ? [
        `0–${formatNumber(p1 * 100, 1)}%`,
        `${formatNumber(p1 * 100, 1)}–${formatNumber(p2 * 100, 1)}%`,
        `${formatNumber(p2 * 100, 1)}–100%`,
      ]
    : [`< ${h1}`, `${h1} – ${h2}`, `≥ ${h2}`];
  return (
    <div
      className={`risk-ladder ${compact ? "risk-ladder-compact" : ""}`}
      role="img"
      aria-label={BANDS.map(
        (b, i) =>
          `${b} scores ${ranges[i]}: every ${screening.intervals_years[i]} years`,
      ).join("; ")}
    >
      {BANDS.map((band, i) => (
        <div
          key={band}
          className={`risk-band risk-band-${i}`}
          style={{ flexGrow: Math.max(widths[i], 0.0001) }}
        >
          {!compact && <span className="risk-band-range">{ranges[i]}</span>}
          <strong>
            {compact ? "" : "Every "}
            {screening.intervals_years[i]} y
          </strong>
        </div>
      ))}
    </div>
  );
}
