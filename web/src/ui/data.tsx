import { type ReactNode, useEffect, useRef, useState } from "react";
import type { VisualizationSpec } from "vega-embed";
import type { Row } from "../api";
import { chartConfig } from "../lib/chartTheme";
import { formatNumber, humanize } from "../lib/format";
import { useTheme } from "../lib/theme";
import { ErrorNote, Swatch } from "./controls";

export type Column = {
  key: string;
  label: ReactNode;
  align?: "left" | "right";
  render?: (row: Row) => ReactNode;
  digits?: number;
};

export function cellText(value: unknown, digits = 2): string {
  if (value == null) return "—";
  if (typeof value === "number") return formatNumber(value, digits);
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value))
    return value.map((v) => formatNumber(v, 4)).join(" – ");
  if (typeof value === "object") return JSON.stringify(value);
  return humanize(String(value));
}

export function StrategyName({
  label,
  color,
  badge,
}: {
  label: string;
  color?: string;
  badge?: ReactNode;
}) {
  return (
    <span className="strategy-name">
      {color && <Swatch color={color} />}
      <span>{label}</span>
      {badge}
    </span>
  );
}

export function DataTable({
  rows,
  columns,
  labels = {},
  colors = {},
  dense = false,
  caption,
  empty = "No rows saved.",
}: {
  rows: Row[];
  columns: Column[];
  labels?: Record<string, string>;
  colors?: Record<string, string>;
  dense?: boolean;
  caption?: string;
  empty?: string;
}) {
  if (!rows.length) return <p className="muted small">{empty}</p>;
  return (
    <div className="table-wrap">
      <table className={`table ${dense ? "table-dense" : ""}`}>
        {caption && <caption className="visually-hidden">{caption}</caption>}
        <thead>
          <tr>
            {columns.map((c) => (
              <th
                key={c.key}
                className={
                  (c.align ??
                    (typeof rows[0]?.[c.key] === "number" ? "right" : "left")) ===
                  "right"
                    ? "num"
                    : ""
                }
              >
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i}>
              {columns.map((c) => {
                const value = r[c.key];
                const right =
                  (c.align ?? (typeof value === "number" ? "right" : "left")) ===
                  "right";
                return (
                  <td key={c.key} className={right ? "num" : ""}>
                    {c.render ? (
                      c.render(r)
                    ) : c.key === "strategy" ? (
                      <StrategyName
                        label={labels[String(value)] ?? String(value)}
                        color={colors[String(value)]}
                      />
                    ) : (
                      cellText(value, c.digits ?? (c.key.includes("qaly") ? 4 : 2))
                    )}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Vega-Lite chart that follows the active theme. */
export function Chart({
  spec,
  label,
  height = 320,
}: {
  spec: VisualizationSpec;
  label: string;
  height?: number;
}) {
  const target = useRef<HTMLDivElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [theme] = useTheme();
  useEffect(() => {
    let disposed = false;
    let finalize: (() => void) | undefined;
    if (target.current)
      void import("vega-embed")
        .then(({ default: embed }) =>
          embed(
            target.current!,
            {
              ...spec,
              config: { ...chartConfig((target.current?.clientWidth ?? 800) < 560), ...(spec as { config?: object }).config },
            } as VisualizationSpec,
            {
              actions: {
                export: true,
                source: false,
                compiled: false,
                editor: false,
              },
              renderer: "svg",
              tooltip: { theme: theme === "dark" ? "dark" : "light" },
            },
          ),
        )
        .then((result) => {
          if (disposed) result.finalize();
          else finalize = result.finalize;
        })
        .catch((e) => {
          if (!disposed) setError(`Chart unavailable: ${String(e)}`);
        });
    return () => {
      disposed = true;
      finalize?.();
    };
  }, [spec, theme]);
  return (
    <figure className="chart" aria-label={label} style={{ minHeight: height }}>
      <ErrorNote message={error} />
      <div ref={target} className="chart-canvas" />
    </figure>
  );
}
