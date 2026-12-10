import { describe, expect, it } from "vitest";
import { stageCounter } from "./progress";

describe("stage counter", () => {
  it("counts only stages that apply and points at the running one", () => {
    expect(
      stageCounter([
        { state: "completed" },
        { state: "not_needed" },
        { state: "reused" },
        { state: "running" },
        { state: "waiting" },
      ]),
    ).toEqual({ current: 3, total: 4 });
  });
  it("moves to the next stage between stages", () => {
    expect(
      stageCounter([{ state: "completed" }, { state: "waiting" }]),
    ).toEqual({ current: 2, total: 2 });
    expect(stageCounter([{ state: "completed" }])).toEqual({
      current: 1,
      total: 1,
    });
  });
  it("has nothing to count without stages", () => {
    expect(stageCounter([])).toBeNull();
    expect(stageCounter(undefined)).toBeNull();
    expect(stageCounter([{ state: "not_needed" }])).toBeNull();
  });
});
