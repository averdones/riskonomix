import type { Screening } from "../api";
import {
  bandCount,
  bandName,
  bandRanges,
  bandShares,
  bandStyle,
} from "../lib/bands";
import { formatNumber } from "../lib/format";

/**
 * Visual summary of a risk-based policy: how the score distribution splits
 * into bands and how often each band is screened.
 */
export function RiskLadder({ screening }: { screening: Screening }) {
  const count = bandCount(screening);
  const shares = bandShares(screening);
  const ranges = bandRanges(screening);
  return (
    <div
      className="risk-ladder"
      role="img"
      aria-label={Array.from(
        { length: count },
        (_, i) =>
          `${bandName(i, count)} ${ranges[i]}: every ${screening.intervals_years[i]} years`,
      ).join("; ")}
    >
      {Array.from({ length: count }, (_, i) => (
        <div
          key={i}
          className="risk-band"
          style={{
            ...bandStyle(i, count),
            flexGrow: Math.max(shares ? shares[i] : 1 / count, 0.0001),
          }}
          title={`${bandName(i, count)}: ${ranges[i]}`}
        >
          <span className="risk-band-range">{ranges[i]}</span>
          <strong>
            Every {formatNumber(screening.intervals_years[i], 1)} y
          </strong>
        </div>
      ))}
    </div>
  );
}
