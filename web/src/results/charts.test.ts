import { describe, expect, it } from "vitest";
import { stackedSpec } from "./charts";

const identity = {
  order: ["a", "b"],
  labels: { a: "Strategy A", b: "Strategy B" },
  colors: { a: "#111111", b: "#222222" },
};

describe("stacked share charts", () => {
  it("name every tooltip field and show shares as percentages", () => {
    const spec = stackedSpec(
      [
        { strategy: "a", part: "Localized", value: 30 },
        { strategy: "a", part: "Distant", value: 10 },
      ],
      ["Localized", "Distant"],
      identity,
      {
        measure: "Share of diagnosed cancers",
        part: "Stage",
        value: "Per 1,000 women",
      },
    ) as unknown as {
      encoding: {
        x: { field: string; axis: { format: string } };
        tooltip: { field: string; title: string; format?: string }[];
      };
    };
    expect(spec.encoding.x.field).toBe("share");
    expect(spec.encoding.x.axis.format).toBe(".0%");
    const titles = spec.encoding.tooltip.map((t) => t.title);
    expect(titles).toEqual([
      "Strategy",
      "Stage",
      "Share of diagnosed cancers",
      "Per 1,000 women",
    ]);
    expect(titles).not.toContain("Value");
    expect(spec.encoding.tooltip[2].format).toBe(".1%");
  });
});
