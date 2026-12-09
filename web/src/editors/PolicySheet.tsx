import { Minus, Plus } from "lucide-react";
import { useState } from "react";
import type { Policy, Screening } from "../api";
import {
  MAX_BANDS,
  MIN_BANDS,
  bandCount,
  bandName,
  bandRanges,
  bandShares,
  bandStyle,
  normalizedCutoffs,
  withBandCount,
} from "../lib/bands";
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
  const count = bandCount(s);
  const cutoffs = count - 1;
  const shares = bandShares(s);
  const ranges = bandRanges(s);
  const setCount = (n: number) =>
    setValue({
      ...value,
      screening: withBandCount(normalizedCutoffs(s), n),
    });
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
            <div className="band-count">
              <Button
                size="sm"
                variant="ghost"
                icon={Minus}
                aria-label="Remove a risk band"
                disabled={count <= MIN_BANDS}
                onClick={() => setCount(count - 1)}
              />
              <span className="value-readout" aria-live="polite">
                {count} bands
              </span>
              <Button
                size="sm"
                variant="ghost"
                icon={Plus}
                aria-label="Add a risk band"
                disabled={count >= MAX_BANDS}
                onClick={() => setCount(count + 1)}
              />
            </div>
          </div>
          <Field label="Place women in bands by">
            <Segmented
              size="sm"
              label="Band assignment"
              value={s.cutoff_mode}
              onChange={(cutoff_mode) =>
                setValue({
                  ...value,
                  screening: normalizedCutoffs({ ...s, cutoff_mode }),
                })
              }
              options={[
                { value: "percentile", label: "Percentiles of scores" },
                { value: "hard", label: "Fixed score thresholds" },
              ]}
            />
          </Field>
          <p className="muted small">
            {s.cutoff_mode === "percentile"
              ? "Cutoffs are percentiles of the risk scores of the women simulated to calibrate the model. They are set once and stay fixed for the whole follow-up."
              : "Fixed values on the model's score scale. They do not imply that the scores are calibrated probabilities."}
          </p>
          <RiskLadder screening={s} />
          {s.cutoff_mode === "percentile" ? (
            <>
              <RangeSlider
                className="slider-ladder"
                value={s.percentiles.slice(0, cutoffs).map((p) => p * 100)}
                min={0}
                max={100}
                step={0.5}
                labels={Array.from(
                  { length: cutoffs },
                  (_, i) => `Cutoff ${i + 1} (percentile)`,
                )}
                onChange={(next) =>
                  update({ percentiles: next.map((p) => p / 100) })
                }
              />
              <div className="form-grid">
                {Array.from({ length: cutoffs }, (_, i) => (
                  <Field key={i} label={`Cutoff ${i + 1}`}>
                    <NumberField
                      value={s.percentiles[i]}
                      percent
                      unit="%"
                      onChange={(v) => {
                        if (v == null) return;
                        const next = s.percentiles.slice(0, cutoffs);
                        next[i] = v;
                        update({ percentiles: next });
                      }}
                    />
                  </Field>
                ))}
              </div>
            </>
          ) : (
            <div className="form-grid">
              {Array.from({ length: cutoffs }, (_, i) => (
                <Field key={i} label={`Score threshold ${i + 1}`}>
                  <NumberField
                    value={s.hard_cutoffs[i]}
                    onChange={(v) => {
                      if (v == null) return;
                      const next = s.hard_cutoffs.slice(0, cutoffs);
                      next[i] = v;
                      update({ hard_cutoffs: next });
                    }}
                  />
                </Field>
              ))}
            </div>
          )}
          <div className="band-list">
            {Array.from({ length: count }, (_, i) => (
              <div className="band-row" key={i}>
                <span className="band-label">
                  <span
                    className="band-dot"
                    style={bandStyle(i, count)}
                    aria-hidden
                  />
                  <span>
                    {bandName(i, count)}
                    <small className="muted">
                      {shares
                        ? `${formatNumber(shares[i] * 100, 1)}% of calibration scores (${ranges[i]})`
                        : `Scores ${ranges[i]}`}
                    </small>
                  </span>
                </span>
                <Stepper
                  label={`${bandName(i, count)} interval`}
                  value={s.intervals_years[i]}
                  step={0.5}
                  min={0.5}
                  unit="years"
                  onChange={(v) => {
                    const next = [...s.intervals_years];
                    next[i] = v;
                    update({ intervals_years: next });
                  }}
                />
              </div>
            ))}
          </div>
          <p className="muted small">
            Each woman keeps her starting score. A score exactly equal to a
            cutoff goes to the higher band. Use {MIN_BANDS}–{MAX_BANDS} bands.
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
