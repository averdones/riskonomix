import { useLayoutEffect, useRef, useState } from "react";
import { RadioGroup } from "radix-ui";
import {
  Activity,
  Check,
  Copy,
  FileSpreadsheet,
  Loader2,
  Pencil,
  Play,
  Plus,
  SlidersHorizontal,
  Trash2,
  Users,
} from "lucide-react";
import { send, uid, type Catalog, type Configuration, type Model, type Run } from "../api";
import type { SaveState } from "../App";
import {
  POPULATION_PRESETS,
  SHARED_POLICY,
  describeSchedule,
  duplicateModel,
  evaluationWomen,
  newModel,
  populationPreset,
  removeModel,
  removeStrategy,
  saveModel,
  savePolicy,
  setAnalysis,
  setConventional,
  setHorizon,
  strategyPolicy,
  type PolicyEdit,
} from "../lib/configuration";
import { formatNumber } from "../lib/format";
import { href, navigate } from "../lib/router";
import { strategyColors } from "../lib/strategyColors";
import { methodLabel } from "../models";
import {
  Badge,
  Button,
  Callout,
  ErrorNote,
  Menu,
  Segmented,
  Stepper,
  Swatch,
  Switch,
  SwitchRow,
} from "../ui/controls";
import { ConfirmDialog } from "../ui/overlays";
import { RiskLadder } from "../ui/RiskLadder";
import { ModelSheet } from "../editors/ModelSheet";
import { PolicySheet } from "../editors/PolicySheet";
import { InputsSheet } from "../editors/InputsSheet";

export function Builder({
  catalog,
  config,
  change,
  setConfig,
  saveState,
  activeRun,
  onStarted,
}: {
  catalog: Catalog;
  config: Configuration;
  change: (fn: (c: Configuration) => void) => void;
  setConfig: (c: Configuration) => void;
  saveState: SaveState;
  activeRun?: Run;
  onStarted: () => void;
}) {
  const [modelEdit, setModelEdit] = useState<{
    id: string;
    model: Model;
    isNew: boolean;
  } | null>(null);
  const [policyEdit, setPolicyEdit] = useState<PolicyEdit | null>(null);
  const [inputsOpen, setInputsOpen] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const models = Object.entries(config.models);
  const strategies = config.strategy_specs ?? [];
  const policies = config.policies ?? [];
  const shared = policies.find((p) => p.id === SHARED_POLICY) ?? policies[0];
  const conventional = strategies.find((s) => s.model_id == null);
  const colors = strategyColors(config);
  const women = evaluationWomen(config);
  const preset = populationPreset(config);
  const analyses = [
    config.analyses.includes("valuation_psa") && "Price PSA",
    config.analyses.includes("sensitivity") && "General sensitivity",
  ].filter(Boolean) as string[];

  async function simulate() {
    setBusy(true);
    setError(null);
    try {
      await send("/validate", { configuration: config });
      const run = await send<Run>("/runs", { configuration: config });
      onStarted();
      navigate({ name: "run", id: run.id });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="builder">
      <div className="builder-main">
        <header className="page-header">
          <TitleInput
            value={config.presentation.title}
            onChange={(title) =>
              change((c) => {
                c.presentation.title = title;
              })
            }
          />
          <p className="page-subtitle">
            Compare clinical outcomes and cost effectiveness of screening
            strategies applied to the same simulated women.
          </p>
        </header>

        <section className="section" aria-labelledby="models-heading">
          <div className="section-heading">
            <div>
              <h2 id="models-heading">Prediction models</h2>
              <p>Each model assigns a risk score to every simulated woman.</p>
            </div>
            <div className="horizon-control">
              <span>Prediction horizon</span>
              <Stepper
                label="Prediction horizon in years"
                value={config.prediction.horizon_years}
                step={0.5}
                min={0.5}
                unit="years"
                onChange={(v) => change((c) => setHorizon(c, v))}
              />
            </div>
          </div>
          <div className="model-grid">
            {models.map(([id, model]) => (
              <article className="model-card" key={id}>
                <button
                  className="model-card-main"
                  onClick={() => setModelEdit({ id, model, isNew: false })}
                  aria-label={`Edit ${model.definition.label}`}
                >
                  <span className="model-icon" aria-hidden>
                    <Activity size={18} />
                  </span>
                  <span className="model-card-text">
                    <strong>{model.definition.label}</strong>
                    <span>
                      {methodLabel(model)}
                      <span className="dot">·</span>
                      {model.origin === "illustrative"
                        ? "Illustrative"
                        : "Supplied source"}
                    </span>
                  </span>
                </button>
                <Menu
                  label={`Actions for ${model.definition.label}`}
                  items={[
                    {
                      label: "Edit model",
                      icon: Pencil,
                      onSelect: () => setModelEdit({ id, model, isNew: false }),
                    },
                    {
                      label: "Duplicate",
                      icon: Copy,
                      onSelect: () => change((c) => void duplicateModel(c, id)),
                    },
                    "separator",
                    {
                      label: "Remove model",
                      icon: Trash2,
                      danger: true,
                      disabled: models.length < 2,
                      onSelect: () => setRemoving(id),
                    },
                  ]}
                />
              </article>
            ))}
            <button
              className="model-card model-card-add"
              onClick={() => setModelEdit({ ...newModel(catalog, config), isNew: true })}
            >
              <Plus size={18} />
              Add prediction model
            </button>
          </div>
        </section>

        <section className="section" aria-labelledby="strategies-heading">
          <div className="section-heading">
            <div>
              <h2 id="strategies-heading">Strategies</h2>
              <p>
                A strategy pairs a model's scores with a screening policy. All
                strategies follow the same women; the reference is the baseline
                for incremental results.
              </p>
            </div>
          </div>
          {shared && (
            <div className="policy-card">
              <div className="policy-card-text">
                <strong>{shared.label}</strong>
                <span>Applied to every model unless customized</span>
                <span className="muted small">
                  {describeSchedule(shared, false)}
                </span>
              </div>
              <div className="policy-card-ladder">
                <RiskLadder screening={shared.screening} />
              </div>
              <Button
                size="sm"
                icon={Pencil}
                onClick={() =>
                  setPolicyEdit({ policy: shared, kind: "edit", conventional: false })
                }
              >
                Edit policy
              </Button>
            </div>
          )}
          <RadioGroup.Root
            className="strategy-list"
            aria-label="Reference strategy"
            value={config.reference}
            onValueChange={(v) =>
              change((c) => {
                c.reference = v;
              })
            }
          >
            {strategies.map((s) => {
              const p = strategyPolicy(config, s);
              const isConventional = s.model_id == null;
              const siblings = strategies.filter(
                (x) => x.model_id === s.model_id,
              ).length;
              const reference = s.id === config.reference;
              return (
                <div className={`strategy-row ${reference ? "is-reference" : ""}`} key={s.id}>
                  <Swatch color={colors[s.id]} size={10} />
                  <div className="strategy-text">
                    <strong>{s.label}</strong>
                    <span>
                      {p ? describeSchedule(p, isConventional) : "No policy"}
                    </span>
                  </div>
                  {p && !isConventional && (
                    <div className="strategy-ladder">
                      <RiskLadder screening={p.screening} compact />
                    </div>
                  )}
                  <label className="reference-choice">
                    <RadioGroup.Item
                      value={s.id}
                      className="radio"
                      aria-label={`Use ${s.label} as reference`}
                    >
                      <RadioGroup.Indicator className="radio-indicator" />
                    </RadioGroup.Item>
                    <span>{reference ? "Reference" : "Set reference"}</span>
                  </label>
                  <Menu
                    label={`Actions for ${s.label}`}
                    items={
                      isConventional
                        ? [
                            {
                              label: "Edit schedule",
                              icon: Pencil,
                              onSelect: () =>
                                p &&
                                setPolicyEdit({
                                  policy: p,
                                  kind: "edit",
                                  conventional: true,
                                }),
                            },
                            "separator",
                            {
                              label: "Remove comparator",
                              icon: Trash2,
                              danger: true,
                              onSelect: () =>
                                change((c) => setConventional(c, false)),
                            },
                          ]
                        : [
                            {
                              label:
                                s.policy_id === SHARED_POLICY
                                  ? "Customize policy"
                                  : "Edit policy",
                              icon: Pencil,
                              onSelect: () =>
                                p &&
                                setPolicyEdit({
                                  policy:
                                    s.policy_id === SHARED_POLICY
                                      ? {
                                          ...structuredClone(p),
                                          id: uid("policy"),
                                          label: "Custom policy",
                                        }
                                      : p,
                                  kind:
                                    s.policy_id === SHARED_POLICY
                                      ? "custom"
                                      : "edit",
                                  modelId: s.model_id!,
                                  strategyId: s.id,
                                  conventional: false,
                                }),
                            },
                            {
                              label: "Add policy variant",
                              icon: Plus,
                              onSelect: () =>
                                shared &&
                                setPolicyEdit({
                                  policy: {
                                    ...structuredClone(shared),
                                    id: uid("policy"),
                                    label: "Alternative policy",
                                  },
                                  kind: "add",
                                  modelId: s.model_id!,
                                  conventional: false,
                                }),
                            },
                            "separator",
                            {
                              label: "Remove strategy",
                              icon: Trash2,
                              danger: true,
                              disabled: siblings < 2,
                              onSelect: () =>
                                change((c) => removeStrategy(c, s.id)),
                            },
                          ]
                    }
                  />
                </div>
              );
            })}
          </RadioGroup.Root>
          {!conventional && (
            <div className="comparator-row">
              <div>
                <strong>Conventional screening</strong>
                <span>An age-based comparator without a prediction model.</span>
              </div>
              <Switch
                label="Include conventional screening"
                checked={false}
                onChange={(v) => change((c) => setConventional(c, v))}
              />
            </div>
          )}
        </section>

        <section className="section" aria-labelledby="analysis-heading">
          <div className="section-heading">
            <div>
              <h2 id="analysis-heading">Analysis and output</h2>
              <p>Population size, uncertainty analyses and what is saved.</p>
            </div>
          </div>
          <div className="card">
            <div className="population-row">
              <div>
                <strong>Evaluation population</strong>
                <span>
                  {formatNumber(women, 0)} women ({config.population.replications}{" "}
                  × {formatNumber(config.population.cohort_n, 0)}), plus{" "}
                  {formatNumber(config.population.calibration_n, 0)} calibration
                  and {formatNumber(config.population.validation_n, 0)} validation
                  women
                </span>
              </div>
              <Segmented
                label="Population size"
                value={preset}
                onChange={(id) => {
                  if (id === "custom") {
                    navigate({ name: "settings", group: "population" });
                    return;
                  }
                  const p = POPULATION_PRESETS.find((x) => x.id === id)!;
                  change((c) => {
                    c.population.cohort_n = p.cohort_n;
                    c.population.replications = p.replications;
                  });
                }}
                options={[
                  ...POPULATION_PRESETS.map((p) => ({
                    value: p.id as string,
                    label: `${p.label} · ${formatNumber((p.cohort_n * p.replications) / 1000, 0)}k`,
                    title: `${formatNumber(p.cohort_n * p.replications, 0)} evaluation women`,
                  })),
                  { value: "custom", label: "Custom" },
                ]}
              />
            </div>
            <SwitchRow
              title="Price uncertainty and CEACs"
              description={`${formatNumber(config.psa.draws, 0)} shared price draws; clinical outcomes stay fixed.`}
              label="Enable price PSA"
              checked={config.analyses.includes("valuation_psa")}
              onChange={(v) => change((c) => setAnalysis(c, "valuation_psa", v))}
            />
            <SwitchRow
              title="General sensitivity analysis"
              description="Additional simulations across disease, treatment, quality-of-life and model-accuracy assumptions."
              label="Enable general sensitivity analysis"
              warning="Runs several additional simulations and takes substantially longer."
              checked={config.analyses.includes("sensitivity")}
              onChange={(v) => change((c) => setAnalysis(c, "sensitivity", v))}
            />
            <SwitchRow
              title="Detailed research artifacts"
              description="Save individual histories and ordered ledgers with the results."
              label="Save detailed research artifacts"
              warning="Detailed output can use gigabytes of storage in your data folder."
              checked={config.execution.artifacts === "detailed"}
              onChange={(v) =>
                change((c) => {
                  c.execution.artifacts = v ? "detailed" : "standard";
                })
              }
            />
            <div className="inputs-row">
              <FileSpreadsheet size={18} aria-hidden />
              <div>
                <strong>
                  {config.inputs.directory === "packaged"
                    ? "Packaged scientific inputs"
                    : "Custom scientific inputs"}
                </strong>
                <span>Source tables for disease, detection, survival and costs.</span>
              </div>
              <Button size="sm" variant="ghost" onClick={() => setInputsOpen(true)}>
                View inputs
              </Button>
            </div>
          </div>
        </section>
      </div>

      <aside className="builder-rail" aria-label="Simulation summary">
        <div className="rail-card">
          <div className="rail-heading">
            <h2>Summary</h2>
            <SaveIndicator state={saveState} />
          </div>
          <dl className="rail-list">
            <div>
              <dt>Models</dt>
              <dd>{models.length}</dd>
            </div>
            <div>
              <dt>Strategies</dt>
              <dd>{strategies.length}</dd>
            </div>
            <div>
              <dt>Reference</dt>
              <dd className="rail-reference">
                {config.reference && <Swatch color={colors[config.reference]} />}
                {strategies.find((s) => s.id === config.reference)?.label ?? "—"}
              </dd>
            </div>
            <div>
              <dt>Women</dt>
              <dd>
                <Users size={13} aria-hidden /> {formatNumber(women, 0)}
              </dd>
            </div>
            <div>
              <dt>Analyses</dt>
              <dd>{analyses.length ? analyses.join(", ") : "Base case only"}</dd>
            </div>
            {config.execution.artifacts === "detailed" && (
              <div>
                <dt>Output</dt>
                <dd>
                  <Badge tone="warning">Detailed</Badge>
                </dd>
              </div>
            )}
          </dl>
          <Button
            variant="primary"
            size="lg"
            className="rail-simulate"
            icon={Play}
            loading={busy}
            disabled={busy || !strategies.length || Boolean(activeRun)}
            onClick={() => void simulate()}
          >
            {busy ? "Checking settings…" : "Simulate"}
          </Button>
          {activeRun && (
            <Callout tone="info" compact>
              One job runs at a time.{" "}
              <a href={href({ name: "run", id: activeRun.id })}>View the running job</a>
            </Callout>
          )}
          <ErrorNote message={error} />
          <a className="rail-link" href={href({ name: "settings", group: "population" })}>
            <SlidersHorizontal size={15} />
            Advanced settings
          </a>
          <p className="rail-note">
            Runs locally in the container. Closing the browser does not stop
            the simulation.
          </p>
        </div>
      </aside>

      {modelEdit && (
        <ModelSheet
          model={modelEdit.model}
          isNew={modelEdit.isNew}
          catalog={catalog}
          close={() => setModelEdit(null)}
          save={(model) => {
            change((c) => saveModel(c, modelEdit.id, model, modelEdit.isNew));
            setModelEdit(null);
          }}
        />
      )}
      {policyEdit && (
        <PolicySheet
          policy={policyEdit.policy}
          conventional={policyEdit.conventional}
          close={() => setPolicyEdit(null)}
          save={(policy) => {
            change((c) => savePolicy(c, policyEdit, policy));
            setPolicyEdit(null);
          }}
        />
      )}
      {inputsOpen && (
        <InputsSheet
          configuration={config}
          catalog={catalog}
          close={() => setInputsOpen(false)}
          save={(v) => {
            setConfig(v);
            setInputsOpen(false);
          }}
        />
      )}
      <ConfirmDialog
        open={Boolean(removing)}
        title="Remove this model?"
        description={`${removing ? config.models[removing]?.definition.label : ""} and its strategies will be removed from this draft.`}
        confirm="Remove model"
        danger
        onCancel={() => setRemoving(null)}
        onConfirm={() => {
          if (removing) change((c) => removeModel(c, removing));
          setRemoving(null);
        }}
      />
    </div>
  );
}

function SaveIndicator({ state }: { state: SaveState }) {
  if (state === "saving")
    return (
      <span className="save-state">
        <Loader2 size={12} className="spin" /> Saving
      </span>
    );
  if (state === "error")
    return <span className="save-state save-error">Not saved</span>;
  return (
    <span className="save-state">
      <Check size={12} /> Draft saved
    </span>
  );
}

/** Simulation name as a heading-sized field that wraps instead of clipping. */
function TitleInput({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const fit = () => {
      el.style.height = "auto";
      el.style.height = `${el.scrollHeight}px`;
    };
    fit();
    const observer = new ResizeObserver(fit);
    observer.observe(el);
    return () => observer.disconnect();
  }, [value]);
  return (
    <textarea
      ref={ref}
      rows={1}
      className="title-input"
      aria-label="Simulation name"
      placeholder="Untitled simulation"
      value={value}
      onChange={(e) => onChange(e.target.value.replace(/\s*\n\s*/g, " "))}
      onKeyDown={(e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          e.currentTarget.blur();
        }
      }}
    />
  );
}
