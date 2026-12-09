import { useState } from "react";
import type { Policy, Screening } from "../api";
import { formatNumber } from "../lib/format";
import {
  Button,
  Callout,
  Field,
  NumberField,
  RangeSlider,
  Segmented,
  Stepper,
} from "../ui/controls";
import { Sheet } from "../ui/overlays";
import { RiskLadder } from "../ui/RiskLadder";

const AGE_MIN = 40;
const AGE_MAX = 90;
const BANDS = ["Lower scores", "Intermediate scores", "Higher scores"];

export function PolicySheet({
  policy,
  ageOnly: conventional,
  isNew,
  sharedWith,
  close,
  save,
}: {
  policy: Policy;
  /** Edit only the age-based interval, for strategies without a model. */
  ageOnly: boolean;
  isNew: boolean;
  /** Other strategies that use this schedule. */
  sharedWith: string[];
  close: () => void;
  save: (p: Policy, mode: "all" | "this") => void;
}) {
  const [value, setValue] = useState(structuredClone(policy));
  const s = value.screening;
  const update = (patch: Partial<Screening>) =>
    setValue({ ...value, screening: { ...s, ...patch } });
  return (
    <Sheet
      open
      close={close}
      title={isNew ? "New screening schedule" : "Screening schedule"}
      description={
        conventional
          ? "Without a risk model, every woman follows the same age-based schedule."
          : "Each woman's starting risk score places her in a band, and the band sets how often she is screened."
      }
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          {!isNew && sharedWith.length > 0 && (
            <Button
              disabled={!value.label.trim()}
              onClick={() => save(value, "this")}
            >
              Only this strategy
            </Button>
          )}
          <Button
            variant="primary"
            disabled={!value.label.trim()}
            onClick={() => save(value, "all")}
          >
            {isNew
              ? "Add schedule"
              : sharedWith.length > 0
                ? `Save for all ${sharedWith.length + 1}`
                : "Save schedule"}
          </Button>
        </>
      }
    >
      {!isNew && sharedWith.length > 0 && (
        <Callout tone="info" compact>
          Also used by {sharedWith.join(", ")}. Save for all of them, or keep
          this change for this strategy only.
        </Callout>
      )}
      <Field label="Schedule name">
        <input
          value={value.label}
          onChange={(e) => setValue({ ...value, label: e.target.value })}
        />
      </Field>

      <section className="sheet-section">
        <div className="sheet-section-heading">
          <h3>Screening ages</h3>
          <span className="value-readout">
            {s.start_age}–{s.stop_age} years
          </span>
        </div>
        <RangeSlider
          value={[s.start_age, s.stop_age]}
          min={AGE_MIN}
          max={AGE_MAX}
          step={0.5}
          labels={["Start age", "Stop age"]}
          onChange={([start_age, stop_age]) => update({ start_age, stop_age })}
        />
        <div className="form-grid">
          <Field label="Start age">
            <NumberField
              value={s.start_age}
              unit="years"
              onChange={(v) => v != null && update({ start_age: v })}
            />
          </Field>
          <Field label="Stop age">
            <NumberField
              value={s.stop_age}
              unit="years"
              onChange={(v) => v != null && update({ stop_age: v })}
            />
          </Field>
        </div>
      </section>

      {conventional ? (
        <section className="sheet-section">
          <div className="sheet-section-heading">
            <h3>Interval</h3>
          </div>
          <div className="band-row">
            <span>Screen every</span>
            <Stepper
              label="Screening interval"
              value={s.conventional_interval_years}
              step={0.5}
              min={0.5}
              unit="years"
              onChange={(v) => update({ conventional_interval_years: v })}
            />
          </div>
        </section>
      ) : (
        <section className="sheet-section">
          <div className="sheet-section-heading">
            <h3>Risk bands</h3>
            <Segmented
              size="sm"
              label="Band assignment"
              value={s.cutoff_mode}
              onChange={(cutoff_mode) => update({ cutoff_mode })}
              options={[
                { value: "percentile", label: "Percentiles" },
                { value: "hard", label: "Score thresholds" },
              ]}
            />
          </div>
          <p className="muted small">
            {s.cutoff_mode === "percentile"
              ? "Cutoffs are percentiles of the calibration women's scores, frozen for the whole follow-up."
              : "Fixed final-score thresholds in the model's score units. They do not imply calibration."}
          </p>
          <RiskLadder screening={s} />
          {s.cutoff_mode === "percentile" ? (
            <>
              <RangeSlider
                className="slider-ladder"
                value={[s.percentiles[0] * 100, s.percentiles[1] * 100]}
                min={0}
                max={100}
                step={0.5}
                labels={["Lower percentile cutoff", "Upper percentile cutoff"]}
                onChange={([a, b]) =>
                  update({ percentiles: [a / 100, b / 100] })
                }
              />
              <div className="form-grid">
                <Field label="Lower cutoff">
                  <NumberField
                    value={s.percentiles[0]}
                    percent
                    unit="%"
                    onChange={(v) =>
                      v != null && update({ percentiles: [v, s.percentiles[1]] })
                    }
                  />
                </Field>
                <Field label="Upper cutoff">
                  <NumberField
                    value={s.percentiles[1]}
                    percent
                    unit="%"
                    onChange={(v) =>
                      v != null && update({ percentiles: [s.percentiles[0], v] })
                    }
                  />
                </Field>
              </div>
            </>
          ) : (
            <div className="form-grid">
              {[0, 1].map((i) => (
                <Field
                  key={i}
                  label={`${i === 0 ? "Lower" : "Upper"} score threshold`}
                >
                  <NumberField
                    value={s.hard_cutoffs[i]}
                    onChange={(v) => {
                      if (v == null) return;
                      const next = [...s.hard_cutoffs] as [number, number];
                      next[i] = v;
                      update({ hard_cutoffs: next });
                    }}
                  />
                </Field>
              ))}
            </div>
          )}
          <div className="band-list">
            {BANDS.map((band, i) => (
              <div className="band-row" key={band}>
                <span className="band-label">
                  <span className={`band-dot risk-band-${i}`} aria-hidden />
                  <span>
                    {band}
                    <small className="muted">
                    {s.cutoff_mode === "percentile"
                      ? `${formatNumber(
                          ([s.percentiles[0], s.percentiles[1] - s.percentiles[0], 1 - s.percentiles[1]][i] ?? 0) * 100,
                          1,
                        )}% of calibration scores`
                      : ["Below the lower cutoff", "Between the cutoffs", "At or above the upper cutoff"][i]}
                    </small>
                  </span>
                </span>
                <Stepper
                  label={`${band} interval`}
                  value={s.intervals_years[i]}
                  step={0.5}
                  min={0.5}
                  unit="years"
                  onChange={(v) => {
                    const next = [...s.intervals_years] as [
                      number,
                      number,
                      number,
                    ];
                    next[i] = v;
                    update({ intervals_years: next });
                  }}
                />
              </div>
            ))}
          </div>
          <p className="muted small">
            Scores stay fixed at baseline. A score equal to a cutoff receives
            the more intensive band.
          </p>
        </section>
      )}
      <p className="muted small">
        Schedules use a six-month grid. Supported ages depend on the selected
        density and detection assumptions; the simulation checks them before it
        starts.
      </p>
    </Sheet>
  );
}
