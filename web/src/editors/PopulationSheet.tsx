import { useEffect, useState } from "react";
import { send, type Configuration, type Demo } from "../api";
import type { components } from "../generated/api";
import {
  POPULATION_PRESETS,
  evaluationWomen,
  populationPreset,
} from "../lib/configuration";
import { formatNumber } from "../lib/format";
import { href } from "../lib/router";
import { Button, Field, NumberField, Segmented } from "../ui/controls";
import { Sheet } from "../ui/overlays";

/** Population size. Edits apply to the draft immediately. */
export function PopulationSheet({
  config,
  demo,
  change,
  close,
}: {
  config: Configuration;
  demo?: Demo | null;
  change: (fn: (c: Configuration) => void) => void;
  close: () => void;
}) {
  const [preparation, setPreparation] = useState<
    components["schemas"]["PreparationResponse"] | null
  >(null);
  useEffect(() => {
    let current = true;
    setPreparation(null);
    send<components["schemas"]["PreparationResponse"]>("/preparation", {
      configuration: config,
    })
      .then((value) => {
        if (current) setPreparation(value);
      })
      .catch(() => {
        if (current) setPreparation(null);
      });
    return () => {
      current = false;
    };
  }, [config]);
  const preset = populationPreset(config);
  const p = config.population;
  return (
    <Sheet
      open
      close={close}
      title="Population"
      description="How many simulated women every strategy is applied to. More women give more precise results and take longer."
      footer={
        <Button variant="primary" onClick={close}>
          Done
        </Button>
      }
    >
      <Segmented
        full
        label="Population size"
        value={preset}
        onChange={(id) => {
          const choice = POPULATION_PRESETS.find((x) => x.id === id);
          change((c) => {
            if (choice) {
              c.population.cohort_n = choice.cohort_n;
              c.population.replications = choice.replications;
            }
          });
        }}
        options={[
          ...POPULATION_PRESETS.filter(
            (x) =>
              !demo ||
              (x.cohort_n * x.replications <= demo.evaluation &&
                x.replications <= demo.replications),
          ).map((x) => ({
            value: x.id as string,
            label: (
              <span className="preset-option">
                {x.label}
                <small>{formatNumber(x.cohort_n * x.replications, 0)}</small>
              </span>
            ),
          })),
          {
            value: "custom",
            label: (
              <span className="preset-option">
                Custom
                <small>
                  {preset === "custom"
                    ? formatNumber(evaluationWomen(config), 0)
                    : demo
                      ? `Up to ${formatNumber(demo.evaluation, 0)}`
                      : "Any size"}
                </small>
              </span>
            ),
          },
        ]}
      />
      <section className="sheet-section">
        <p className="muted small">
          Women are simulated in independent groups (replications). Intervals in
          the results describe how much results vary between groups.
        </p>
        <div className="form-grid">
          <Field label="Groups (replications)">
            <NumberField
              integer
              min={1}
              max={demo?.replications}
              value={p.replications}
              onChange={(v) =>
                v != null && change((c) => void (c.population.replications = v))
              }
            />
          </Field>
          <Field label="Women per group">
            <NumberField
              integer
              min={1}
              max={demo?.evaluation}
              value={p.cohort_n}
              onChange={(v) =>
                v != null && change((c) => void (c.population.cohort_n = v))
              }
            />
          </Field>
        </div>
        <p className="population-total">
          <strong>{formatNumber(evaluationWomen(config), 0)}</strong> women in
          total, followed under every strategy.
          {demo &&
            ` The demo allows up to ${formatNumber(demo.evaluation, 0)} women across all groups.`}
        </p>
      </section>
      <section className="sheet-section">
        <div className="sheet-section-heading">
          <h3>Preparing the risk models</h3>
        </div>
        <p className="muted small">
          {preparation ? (
            <>
              Calibration:{" "}
              {preparation.calibration_n
                ? `${formatNumber(preparation.calibration_n, 0)} women to tune C-index models or set percentile risk-band cutoffs.`
                : "Not needed for these models and cutoffs."}{" "}
              Validation:{" "}
              {preparation.validation_n
                ? `${formatNumber(preparation.validation_n, 0)} women to check C-index models.`
                : "Not needed for these prediction methods."}{" "}
              The screened women supply the reported costs and health
              outcomes.{" "}
            </>
          ) : (
            "Calibration women are used only to tune C-index models or set percentile risk-band cutoffs. Validation women are used only to check C-index models. "
          )}
          <a
            href={href({ name: "settings", group: "population" })}
            onClick={close}
          >
            Change in advanced settings
          </a>
        </p>
      </section>
    </Sheet>
  );
}
