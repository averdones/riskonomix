import type { VisualizationSpec } from "vega-embed";
import type { Row } from "../api";
import { chartTokens } from "../lib/chartTheme";

const SCHEMA = "https://vega.github.io/schema/vega-lite/v6.json";

type Identity = {
  order: string[];
  labels: Record<string, string>;
  colors: Record<string, string>;
};

const colorScale = ({ order, labels, colors }: Identity, present: string[]) => {
  const ids = order.filter((id) => present.includes(id));
  return {
    domain: ids.map((id) => labels[id] ?? id),
    range: ids.map((id) => colors[id]),
  };
};

/** Cost-effectiveness acceptability curves with a rule at the selected WTP. */
export function ceacSpec(rows: Row[], identity: Identity, wtp: number): VisualizationSpec {
  const t = chartTokens();
  const data = rows.map((r) => ({
    ...r,
    label: identity.labels[String(r.strategy)] ?? String(r.strategy),
  }));
  const present = [...new Set(rows.map((r) => String(r.strategy)))];
  return {
    $schema: SCHEMA,
    width: "container",
    height: 300,
    layer: [
      {
        data: { values: data },
        mark: { type: "line", strokeWidth: 2, interpolate: "step-after" },
        encoding: {
          x: {
            field: "wtp",
            type: "quantitative",
            title: "Value of a QALY (2018 USD)",
            axis: {
              grid: false,
              labelExpr:
                "datum.value === 0 ? '$0' : '$' + format(datum.value / 1000, ',') + 'k'",
            },
          },
          y: {
            field: "probability_best",
            type: "quantitative",
            title: "Chance of giving the most value",
            scale: { domain: [0, 1] },
            axis: { format: ".0%", tickCount: 5 },
          },
          color: {
            field: "label",
            type: "nominal",
            title: null,
            scale: colorScale(identity, present),
          },
          tooltip: [
            { field: "label", title: "Strategy" },
            { field: "wtp", format: "$,.0f", title: "Value of a QALY" },
            { field: "probability_best", format: ".1%", title: "Chance of most value" },
          ],
        },
      },
      {
        data: { values: [{ wtp }] },
        mark: { type: "rule", strokeDash: [4, 4], color: t.faint },
        encoding: { x: { field: "wtp", type: "quantitative" } },
      },
      {
        data: { values: [{ wtp }] },
        mark: {
          type: "text",
          align: "left",
          baseline: "top",
          dx: 6,
          y: 4,
          color: t.muted,
          fontSize: 12,
        },
        encoding: {
          x: { field: "wtp", type: "quantitative" },
          text: { value: "Selected threshold" },
        },
      },
    ],
  } as VisualizationSpec;
}

/**
 * Incremental cost-effectiveness plane: the reference sits at the origin, the
 * frontier connects efficient strategies, and the dashed line is the selected
 * willingness-to-pay threshold.
 */
export function planeSpec(
  frontier: Row[],
  reference: string,
  identity: Identity,
  wtp: number,
): VisualizationSpec {
  const t = chartTokens();
  const base = frontier.find((r) => r.strategy === reference);
  const refCost = Number(base?.cost ?? 0);
  const refQaly = Number(base?.qaly ?? 0);
  const points = frontier
    .filter((r) => typeof r.cost === "number" && typeof r.qaly === "number")
    .map((r) => ({
      strategy: String(r.strategy),
      label: identity.labels[String(r.strategy)] ?? String(r.strategy),
      dq: Number(r.qaly) - refQaly,
      dc: Number(r.cost) - refCost,
      status: String(r.frontier_status ?? ""),
      role: r.strategy === reference ? "Reference" : "Strategy",
    }));
  const efficient = points
    .filter((p) => p.status === "efficient")
    .sort((a, b) => a.dc - b.dc);
  const xs = points.map((p) => p.dq);
  const span = Math.max(...xs.map(Math.abs), 1e-9);
  const line = [-span, span].map((dq) => ({ dq, dc: dq * wtp }));
  const ys = points.map((p) => p.dc);
  const yMin = Math.min(0, ...ys);
  const yMax = Math.max(0, ...ys);
  const pad = Math.max((yMax - yMin) * 0.15, 1);
  const present = points.map((p) => p.strategy);
  const x = {
    field: "dq",
    type: "quantitative",
    title: "Incremental QALYs per woman",
    scale: { domain: [-span * 1.15, span * 1.15], nice: false },
    axis: { format: "~g", tickCount: 6 },
  };
  const y = {
    field: "dc",
    type: "quantitative",
    title: "Incremental cost per woman (2018 USD)",
    scale: { domain: [yMin - pad, yMax + pad], nice: true },
    axis: { format: "$,.0f", tickCount: 6 },
  };
  return {
    $schema: SCHEMA,
    width: "container",
    height: 320,
    layer: [
      {
        data: {
          values: [
            { dq: -span * 1.15, dc: 0, axis: "x" },
            { dq: span * 1.15, dc: 0, axis: "x" },
            { dq: 0, dc: yMin - pad, axis: "y" },
            { dq: 0, dc: yMax + pad, axis: "y" },
          ],
        },
        mark: { type: "line", color: t.faint, strokeWidth: 1 },
        encoding: { x, y, detail: { field: "axis" } },
      },
      {
        data: { values: line },
        mark: { type: "line", strokeDash: [5, 4], color: t.faint, clip: true },
        encoding: { x, y },
      },
      {
        data: { values: efficient },
        mark: { type: "line", color: t.muted, strokeWidth: 1.5 },
        encoding: { x, y },
      },
      {
        data: { values: points },
        mark: {
          type: "point",
          filled: true,
          size: 150,
          opacity: 1,
          stroke: t.surface,
          strokeWidth: 2,
        },
        encoding: {
          x,
          y,
          color: {
            field: "label",
            type: "nominal",
            title: null,
            scale: colorScale(identity, present),
          },
          shape: {
            field: "role",
            type: "nominal",
            legend: null,
            scale: { domain: ["Reference", "Strategy"], range: ["diamond", "circle"] },
          },
          tooltip: [
            { field: "label", title: "Strategy" },
            { field: "dq", format: "+.5f", title: "Δ QALYs" },
            { field: "dc", format: "+$,.2f", title: "Δ Cost" },
            { field: "status", title: "Frontier" },
          ],
        },
      },
      ...[
        { side: "left" as const, keep: (p: { dq: number }) => p.dq <= span * 0.4 },
        { side: "right" as const, keep: (p: { dq: number }) => p.dq > span * 0.4 },
      ].map(({ side, keep }) => ({
        data: { values: points.length <= 6 ? points.filter(keep) : [] },
        mark: {
          type: "text",
          align: side,
          dx: side === "left" ? 10 : -10,
          dy: -10,
          fontSize: 12,
          color: t.ink,
        },
        encoding: { x, y, text: { field: "label" } },
      })),
    ],
  } as VisualizationSpec;
}
