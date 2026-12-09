import { act, cleanup, render } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ALL_FRAMES, Mascot, POSES, composeFrame, poseFor } from "./Mascot";
import * as S from "./sprites";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

const running = (id: string) => [
  { id: "inputs", state: "completed" },
  { id, state: "running" },
];

describe("pose for a run", () => {
  it.each([
    ["inputs", "xray"],
    ["clinical_calibration", "xray"],
    ["mammography_calibration", "xray"],
    ["mammography_validation", "xray"],
    ["model:model_a", "xray"],
    ["validation:model_a", "xray"],
    ["scores", "xray"],
    ["cutoffs", "xray"],
    ["population_calibration", "typing"],
    ["population_validation", "typing"],
    ["population_evaluation", "typing"],
    ["clinical", "typing"],
    ["valuation", "coins"],
    ["valuation_psa", "coins"],
    ["sensitivity", "coins"],
    ["reanalysis", "coins"],
    ["diagnostics", "coins"],
    ["presentation", "coins"],
    ["finalization", "coins"],
    ["something_new", "typing"],
  ])("stage %s shows %s", (id, pose) => {
    expect(poseFor("running", running(id))).toBe(pose);
  });

  it("shows how a run ended, and nothing for unknown statuses", () => {
    expect(poseFor("completed")).toBe("done");
    expect(poseFor("failed")).toBe("oops");
    expect(poseFor("interrupted")).toBe("oops");
    expect(poseFor("cancelling")).toBe("asleep");
    expect(poseFor("cancelled")).toBe("asleep");
    expect(poseFor("archived")).toBeNull();
  });
});

describe("sprites", () => {
  it("compose every frame on the full canvas with known colours", () => {
    expect(ALL_FRAMES.length).toBeGreaterThan(POSES.length);
    for (const { pose, index, frame } of ALL_FRAMES) {
      const rows = composeFrame(frame);
      expect(rows, `${pose} ${index}`).toHaveLength(S.HEIGHT);
      for (const row of rows) {
        expect(row).toHaveLength(S.WIDTH);
        for (const pixel of row) {
          if (pixel !== ".")
            expect(S.PALETTE, `${pose} ${pixel}`).toHaveProperty(pixel);
        }
      }
    }
  });

  it("keep every sprite rectangular", () => {
    const sprites = [
      S.CAT,
      S.CURLED,
      ...Object.values(S.TAIL).filter(Array.isArray),
    ];
    for (const sprite of sprites as string[][]) {
      expect(new Set(sprite.map((row) => row.length)).size).toBe(1);
    }
  });

  it("keeps the sitting cat in the same place in every working pose", () => {
    const head = (pose: string) =>
      composeFrame(ALL_FRAMES.find((f) => f.pose === pose)!.frame)
        .slice(S.CAT_Y, S.CAT_Y + 3)
        .map((row) => row.slice(S.CAT_X, S.CAT_X + 20));
    expect(head("typing")).toEqual(head("xray"));
    expect(head("coins")).toEqual(head("xray"));
  });
});

describe("Mascot", () => {
  it.each(POSES)("renders the %s pose as decorative pixel art", (pose) => {
    const { container } = render(<Mascot pose={pose} />);
    const svg = container.querySelector("svg")!;
    expect(svg.getAttribute("aria-hidden")).toBe("true");
    expect(svg.dataset.pose).toBe(pose);
    expect(svg.querySelectorAll("rect").length).toBeGreaterThan(20);
  });
});

describe("motion", () => {
  const frames = (reduce: boolean, pose: "typing" | "done") => {
    vi.useFakeTimers();
    vi.stubGlobal("matchMedia", () => ({
      matches: reduce,
      addEventListener: () => {},
      removeEventListener: () => {},
    }));
    const { container } = render(<Mascot pose={pose} />);
    const seen: string[] = [];
    for (let i = 0; i < 12; i++) {
      seen.push(container.querySelector("svg")!.innerHTML);
      act(() => vi.advanceTimersByTime(250));
    }
    return seen;
  };

  it("keeps animating when reduced motion is requested", () => {
    expect(new Set(frames(true, "typing")).size).toBeGreaterThan(1);
  });

  it("drops the hop when reduced motion is requested", () => {
    // Anything drawn above the resting ears, over the cat's head, is a hop.
    const hops = (html: string) =>
      [...html.matchAll(/<rect x="(\d+)" y="(\d+)"/g)].some(
        ([, x, y]) =>
          Number(x) >= S.CAT_X &&
          Number(x) < S.CAT_X + 15 &&
          Number(y) < S.CAT_Y,
      );
    expect(frames(false, "done").some(hops)).toBe(true);
    expect(frames(true, "done").some(hops)).toBe(false);
  });
});
