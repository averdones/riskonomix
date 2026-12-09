import { describe, expect, it } from "vitest";
import type { Screening } from "../api";
import {
  bandRanges,
  bandShares,
  normalizedCutoffs,
  withBandCount,
} from "./bands";

const base = {
  start_age: 50,
  stop_age: 74,
  cutoff_mode: "percentile",
  percentiles: [0.8, 0.95],
  hard_cutoffs: [0.017, 0.03],
  intervals_years: [3, 2, 1],
  conventional_interval_years: 2,
  fixed_baseline_predictions: true,
  freeze_calibration_thresholds: true,
} as Screening;

describe("risk bands", () => {
  it("adds a band by splitting the highest band", () => {
    const four = withBandCount(base, 4);
    expect(four.intervals_years).toEqual([3, 2, 1, 1]);
    expect(four.percentiles).toEqual([0.8, 0.95, 0.975]);
    expect(four.hard_cutoffs).toHaveLength(3);
    expect(four.hard_cutoffs[2]).toBeGreaterThan(0.03);
  });

  it("removes a band keeping the most intensive merged interval", () => {
    const two = withBandCount(base, 2);
    expect(two.intervals_years).toEqual([3, 1]);
    expect(two.percentiles).toEqual([0.8]);
    expect(two.hard_cutoffs).toEqual([0.017]);
  });

  it("describes shares and ranges for any band count", () => {
    const shares = bandShares(withBandCount(base, 4))!;
    expect(shares.reduce((a, b) => a + b, 0)).toBeCloseTo(1);
    expect(bandRanges({ ...base, cutoff_mode: "hard" })).toEqual([
      "< 0.017",
      "0.017 – 0.03",
      "≥ 0.03",
    ]);
  });

  it("pads an inactive cutoff list when the mode changes", () => {
    const fixed = normalizedCutoffs({
      ...base,
      cutoff_mode: "hard",
      intervals_years: [3, 2, 1.5, 1],
    });
    expect(fixed.hard_cutoffs).toHaveLength(3);
    expect(fixed.percentiles).toHaveLength(3);
    expect([...fixed.hard_cutoffs].sort((a, b) => a - b)).toEqual(
      fixed.hard_cutoffs,
    );
  });
});
