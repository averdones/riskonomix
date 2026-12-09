import type { VisualizationSpec } from "vega-embed";
import type { Row } from "../api";
import { chartTokens } from "../lib/chartTheme";
import { LABELS } from "./vocabulary";

const SCHEMA = "https://vega.github.io/schema/vega-lite/v6.json";
const WTP_AXIS =
  "datum.value === 0 ? '$0' : '$' + format(datum.value / 1000, ',') + 'k'";

type Cloud = { strategy: string; dq: number; dc: number }[];

export type Identity = {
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
export function ceacSpec(
  rows: Row[],
  identity: Identity,
  wtp: number,
  unit: string,
): VisualizationSpec {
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
            title: `${LABELS.wtp} (${unit})`,
            axis: { grid: false, labelExpr: WTP_AXIS },
          },
          y: {
            field: "probability_best",
            type: "quantitative",
            title: LABELS.probabilityBest,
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
            { field: "wtp", format: "$,.0f", title: LABELS.wtp },
            {
              field: "probability_best",
              format: ".1%",
              title: LABELS.probabilityBest,
            },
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
  unit: string,
  cloud: Cloud = [],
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
  const clouded = cloud.map((c) => ({
    ...c,
    label: identity.labels[c.strategy] ?? c.strategy,
  }));
  const xs = [...points, ...clouded].map((p) => p.dq);
  const span = Math.max(...xs.map(Math.abs), 1e-9);
  const line = [-span, span].map((dq) => ({ dq, dc: dq * wtp }));
  const ys = [...points, ...clouded].map((p) => p.dc);
  const yMin = Math.min(0, ...ys);
  const yMax = Math.max(0, ...ys);
  const pad = Math.max((yMax - yMin) * 0.15, 1);
  const present = points.map((p) => p.strategy);
  const x = {
    field: "dq",
    type: "quantitative",
    title: LABELS.deltaQaly,
    scale: { domain: [-span * 1.15, span * 1.15], nice: false },
    axis: { format: "~g", tickCount: 6 },
  };
  const y = {
    field: "dc",
    type: "quantitative",
    title: `${LABELS.deltaCost} (${unit})`,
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
        data: { values: clouded },
        mark: {
          type: "point",
          filled: false,
          size: 30,
          opacity: 0.45,
          strokeWidth: 1,
        },
        encoding: {
          x,
          y,
          color: {
            field: "label",
            type: "nominal",
            title: null,
            scale: colorScale(identity, present),
            legend: null,
          },
          tooltip: [
            { field: "label", title: "Strategy" },
            { field: "dq", format: "+.4f", title: LABELS.deltaQaly },
            { field: "dc", format: "+$,.2f", title: LABELS.deltaCost },
          ],
        },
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
            scale: {
              domain: ["Reference", "Strategy"],
              range: ["diamond", "circle"],
            },
          },
          tooltip: [
            { field: "label", title: "Strategy" },
            { field: "dq", format: "+.4f", title: LABELS.deltaQaly },
            { field: "dc", format: "+$,.2f", title: LABELS.deltaCost },
          ],
        },
      },
      ...[
        {
          side: "left" as const,
          keep: (p: { dq: number }) => p.dq <= span * 0.4,
        },
        {
          side: "right" as const,
          keep: (p: { dq: number }) => p.dq > span * 0.4,
        },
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

/** Incremental net monetary benefit as the value of a QALY changes. */
export function nmbSpec(
  rows: { strategy: string; dq: number; dc: number }[],
  identity: Identity,
  range: [number, number],
  wtp: number,
  unit: string,
): VisualizationSpec {
  const t = chartTokens();
  const steps = 60;
  const data = rows.flatMap((r) =>
    Array.from({ length: steps + 1 }, (_, i) => {
      const value = range[0] + ((range[1] - range[0]) * i) / steps;
      return {
        label: identity.labels[r.strategy] ?? r.strategy,
        wtp: value,
        nmb: value * r.dq - r.dc,
      };
    }),
  );
  const present = rows.map((r) => r.strategy);
  return {
    $schema: SCHEMA,
    width: "container",
    height: 280,
    layer: [
      {
        data: { values: [{ nmb: 0 }] },
        mark: { type: "rule", color: t.faint },
        encoding: { y: { field: "nmb", type: "quantitative" } },
      },
      {
        data: { values: data },
        mark: { type: "line", strokeWidth: 2 },
        encoding: {
          x: {
            field: "wtp",
            type: "quantitative",
            title: `${LABELS.wtp} (${unit})`,
            axis: { grid: false, labelExpr: WTP_AXIS },
          },
          y: {
            field: "nmb",
            type: "quantitative",
            title: `${LABELS.nmb} (${unit})`,
            axis: { format: "$,.0f" },
          },
          color: {
            field: "label",
            type: "nominal",
            title: null,
            scale: colorScale(identity, present),
          },
          tooltip: [
            { field: "label", title: "Strategy" },
            { field: "wtp", format: "$,.0f", title: LABELS.wtp },
            { field: "nmb", format: "+$,.2f", title: LABELS.nmb },
          ],
        },
      },
      {
        data: { values: [{ wtp }] },
        mark: { type: "rule", strokeDash: [4, 4], color: t.faint },
        encoding: { x: { field: "wtp", type: "quantitative" } },
      },
    ],
  } as VisualizationSpec;
}

/** Price samples on the incremental plane, with the selected threshold. */
export function psaSpec(
  cloud: Cloud,
  identity: Identity,
  wtp: number,
  unit: string,
): VisualizationSpec {
  const t = chartTokens();
  const data = cloud.map((c) => ({
    ...c,
    label: identity.labels[c.strategy] ?? c.strategy,
  }));
  const qs = data.map((d) => d.dq);
  const span = Math.max(...qs.map(Math.abs), 1e-9) * 1.15;
  const pad = (Math.max(...qs, 0) - Math.min(...qs, 0)) * 0.08 || span * 0.1;
  const present = [...new Set(cloud.map((c) => c.strategy))];
  const x = {
    field: "dq",
    type: "quantitative",
    title: LABELS.deltaQaly,
    scale: {
      domain: [Math.min(0, ...qs) - pad, Math.max(0, ...qs) + pad],
      nice: false,
    },
    axis: { format: "~g", tickCount: 6 },
  };
  const y = {
    field: "dc",
    type: "quantitative",
    title: `${LABELS.deltaCost} (${unit})`,
    axis: { format: "$,.0f" },
  };
  return {
    $schema: SCHEMA,
    width: "container",
    height: 300,
    layer: [
      {
        data: {
          values: [-span, span].map((dq) => ({ dq, dc: dq * wtp })),
        },
        mark: { type: "line", strokeDash: [5, 4], color: t.faint, clip: true },
        encoding: { x, y },
      },
      {
        data: { values: data },
        mark: { type: "point", filled: true, size: 18, opacity: 0.5 },
        encoding: {
          x,
          y,
          color: {
            field: "label",
            type: "nominal",
            title: null,
            scale: colorScale(identity, present),
          },
          tooltip: [
            { field: "label", title: "Strategy" },
            { field: "dq", format: "+.4f", title: LABELS.deltaQaly },
            { field: "dc", format: "+$,.2f", title: LABELS.deltaCost },
          ],
        },
      },
    ],
  } as VisualizationSpec;
}

/** Change in one outcome versus the baseline per 1,000 women. */
export function changeSpec(
  rows: { strategy: string; value: number }[],
  identity: Identity,
): VisualizationSpec {
  const t = chartTokens();
  const data = rows.map((r) => ({
    ...r,
    label: identity.labels[r.strategy] ?? r.strategy,
  }));
  const present = [...new Set(rows.map((r) => r.strategy))];
  const scale = colorScale(identity, present);
  const extent = Math.max(...rows.map((r) => Math.abs(r.value)), 0.5) * 1.15;
  return {
    $schema: SCHEMA,
    width: "container",
    height: { step: 22 },
    layer: [
      {
        data: { values: data },
        mark: { type: "bar", cornerRadiusEnd: 3, height: { band: 0.7 } },
        encoding: {
          y: {
            field: "label",
            type: "nominal",
            sort: scale.domain,
            title: null,
            axis: null,
          },
          x: {
            field: "value",
            type: "quantitative",
            title: null,
            scale: { domain: [-extent, extent] },
            axis: { format: "+,.1~f", tickCount: 5 },
          },
          color: { field: "label", type: "nominal", legend: null, scale },
          tooltip: [
            { field: "label", title: "Strategy" },
            {
              field: "value",
              format: "+,.1f",
              title: "Change per 1,000 women",
            },
          ],
        },
      },
      {
        data: { values: [{ value: 0 }] },
        mark: { type: "rule", color: t.faint },
        encoding: { x: { field: "value", type: "quantitative" } },
      },
    ],
  } as VisualizationSpec;
}

/** Composition of each strategy, 100% stacked, shaded from the accent colour. */
export function stackedSpec(
  rows: { strategy: string; part: string; value: number; detail?: string }[],
  parts: string[],
  identity: Identity,
  title: string,
  format: string,
): VisualizationSpec {
  const t = chartTokens();
  const order = identity.order.filter((id) =>
    rows.some((r) => r.strategy === id),
  );
  const data = rows.map((r) => ({
    ...r,
    label: identity.labels[r.strategy] ?? r.strategy,
    order: parts.indexOf(r.part),
  }));
  return {
    $schema: SCHEMA,
    width: "container",
    height: { step: 34 },
    data: { values: data },
    mark: { type: "bar", stroke: t.surface, strokeWidth: 1 },
    encoding: {
      y: {
        field: "label",
        type: "nominal",
        sort: order.map((id) => identity.labels[id] ?? id),
        title: null,
        axis: { labelLimit: 200, ticks: false, domain: false },
      },
      x: {
        field: "value",
        type: "quantitative",
        stack: "normalize",
        title,
        axis: { format: ".0%" },
      },
      color: {
        field: "part",
        type: "ordinal",
        title: null,
        sort: parts,
        scale: {
          domain: parts,
          scheme: { name: "purples", extent: [0.3, 0.95] },
        },
      },
      order: { field: "order" },
      tooltip: [
        { field: "label", title: "Strategy" },
        { field: "part", title: "Group" },
        { field: "value", format, title: "Value" },
        ...(rows.some((r) => r.detail)
          ? [{ field: "detail", title: "Detail" }]
          : []),
      ],
    },
  } as VisualizationSpec;
}

/** Incremental net monetary benefit in each scenario at the selected threshold. */
export function scenarioSpec(
  rows: { scenario: string; strategy: string; value: number }[],
  identity: Identity,
  unit: string,
): VisualizationSpec {
  const t = chartTokens();
  const data = rows.map((r) => ({
    ...r,
    label: identity.labels[r.strategy] ?? r.strategy,
  }));
  const present = [...new Set(rows.map((r) => r.strategy))];
  return {
    $schema: SCHEMA,
    width: "container",
    height: { step: Math.max(14, 6 * present.length) },
    layer: [
      {
        data: { values: data },
        mark: { type: "bar", cornerRadiusEnd: 3, height: { band: 0.8 } },
        encoding: {
          y: {
            field: "scenario",
            type: "nominal",
            title: null,
            sort: null,
            axis: { labelLimit: 260, ticks: false, domain: false },
          },
          yOffset: {
            field: "label",
            scale: { domain: colorScale(identity, present).domain },
          },
          x: {
            field: "value",
            type: "quantitative",
            title: `${LABELS.nmb} compared with the baseline (${unit})`,
            axis: { format: "$,.0f" },
          },
          color: {
            field: "label",
            type: "nominal",
            title: null,
            scale: colorScale(identity, present),
          },
          tooltip: [
            { field: "scenario", title: "Scenario" },
            { field: "label", title: "Strategy" },
            { field: "value", format: "+$,.2f", title: LABELS.nmb },
          ],
        },
      },
      {
        data: { values: [{ value: 0 }] },
        mark: { type: "rule", color: t.faint },
        encoding: { x: { field: "value", type: "quantitative" } },
      },
    ],
  } as VisualizationSpec;
}
