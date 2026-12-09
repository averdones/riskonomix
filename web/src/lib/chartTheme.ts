import type { Config } from "vega-lite";

/** Vega-Lite chrome built from the active theme's tokens. */
export function chartConfig(narrow = false): Config {
  const style = getComputedStyle(document.documentElement);
  const token = (name: string) => style.getPropertyValue(name).trim();
  const ink = token("--text-1");
  const muted = token("--text-2");
  const faint = token("--text-3");
  const font = token("--font-sans") || "system-ui";
  return {
    background: "transparent",
    font,
    padding: 4,
    view: { stroke: null },
    axis: {
      domain: true,
      domainColor: token("--chart-axis"),
      gridColor: token("--chart-grid"),
      tickColor: token("--chart-axis"),
      tickSize: 4,
      labelColor: muted,
      labelFontSize: 12,
      labelPadding: 6,
      titleColor: muted,
      titleFontSize: 12,
      titleFontWeight: 500,
      titlePadding: 10,
    },
    legend: {
      labelColor: ink,
      labelFontSize: 12,
      titleColor: muted,
      symbolSize: 90,
      symbolStrokeWidth: 2,
      orient: "bottom",
      direction: narrow ? "vertical" : "horizontal",
      labelLimit: narrow ? 260 : 220,
      columnPadding: 16,
    },
    text: { color: muted, fontSize: 12 },
    rule: { color: faint },
    title: { color: ink },
  };
}

export const chartTokens = () => {
  const style = getComputedStyle(document.documentElement);
  const token = (name: string) => style.getPropertyValue(name).trim();
  return {
    ink: token("--text-1"),
    muted: token("--text-2"),
    faint: token("--text-3"),
    surface: token("--surface-1"),
    accent: token("--accent"),
    grid: token("--chart-grid"),
  };
};
