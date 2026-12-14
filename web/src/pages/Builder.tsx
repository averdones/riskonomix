import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Check, Loader2, Play } from "lucide-react";
import {
  send,
  type Catalog,
  type Configuration,
  type Model,
  type Policy,
  type Run,
} from "../api";
import type { SaveState } from "../App";
import {
  addModel,
  addStrategy,
  applyTemplate,
  duplicateModel,
  duplicateStrategy,
  evaluationWomen,
  newModel,
  newPolicy,
  policyUsage,
  populationPreset,
  POPULATION_PRESETS,
  pruneUnused,
  removeStrategy,
  renameStrategy,
  saveModel,
  savePolicy,
  setAnalysis,
  setHorizon,
  setStrategyModel,
  setStrategyPolicy,
} from "../lib/configuration";
import { formatNumber } from "../lib/format";
import { href, navigate } from "../lib/router";
import {
  Button,
  Callout,
  ErrorNote,
  ListGroup,
  ListRow,
  Segmented,
  Stepper,
  Switch,
  Term,
} from "../ui/controls";
import { StrategyTable, type StrategyActions } from "../builder/StrategyTable";
import { ModelSheet } from "../editors/ModelSheet";
import { PolicySheet } from "../editors/PolicySheet";
import { InputsSheet } from "../editors/InputsSheet";
import { PopulationSheet } from "../editors/PopulationSheet";
import { HowItWorksSheet } from "../editors/HowItWorksSheet";

const INTRO_KEY = "riskonomix-intro-seen";

type ModelEdit = {
  id: string;
  model: Model;
  isNew: boolean;
  /** Where a new model goes: an existing strategy, or a new strategy (null). */
  assignTo?: string | null;
};
type PolicyEdit = {
  policy: Policy;
  strategyId: string;
  isNew: boolean;
  ageOnly: boolean;
};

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
  onStarted: (run: Run) => void;
}) {
  const [modelEdit, setModelEdit] = useState<ModelEdit | null>(null);
  const [policyEdit, setPolicyEdit] = useState<PolicyEdit | null>(null);
  const [sheet, setSheet] = useState<"inputs" | "population" | "intro" | null>(
    null,
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (catalog.demo || localStorage.getItem(INTRO_KEY)) return;
    localStorage.setItem(INTRO_KEY, "1");
    setSheet("intro");
  }, []);

  const strategies = config.strategy_specs ?? [];
  const women = evaluationWomen(config);
  const preset = populationPreset(config);
  const psa = config.analyses.includes("valuation_psa");
  const sensitivity = config.analyses.includes("sensitivity");
  const detailed = config.execution.artifacts === "detailed";

  const actions: StrategyActions = {
    setModel: (id, modelId) => change((c) => setStrategyModel(c, id, modelId)),
    setPolicy: (id, policyId) =>
      change((c) => setStrategyPolicy(c, id, policyId)),
    editModel: (id) =>
      setModelEdit({ id, model: config.models[id], isNew: false }),
    copyModel: (strategyId, modelId) =>
      change((c) => {
        const copy = duplicateModel(c, modelId, false);
        setStrategyModel(c, strategyId, copy);
      }),
    newModel: (assignTo) =>
      setModelEdit({ ...newModel(catalog, config), isNew: true, assignTo }),
    editPolicy: (strategyId, policy) =>
      setPolicyEdit({
        policy,
        strategyId,
        isNew: false,
        ageOnly: strategies.find((s) => s.id === strategyId)?.model_id == null,
      }),
    newPolicy: (strategyId, base) =>
      setPolicyEdit({
        policy: newPolicy(config, base),
        strategyId,
        isNew: true,
        ageOnly: strategies.find((s) => s.id === strategyId)?.model_id == null,
      }),
    addStrategy: (modelId) => change((c) => void addStrategy(c, modelId)),
    setBaseline: (id) =>
      change((c) => {
        c.reference = id;
      }),
    rename: (id, label) => change((c) => renameStrategy(c, id, label)),
    duplicate: (id) => change((c) => void duplicateStrategy(c, id)),
    remove: (id) => change((c) => removeStrategy(c, id)),
  };

  async function simulate() {
    setBusy(true);
    setError(null);
    try {
      const configuration = pruneUnused(config);
      await send("/validate", { configuration });
      const run = await send<Run>("/runs", { configuration });
      onStarted(run);
      navigate({ name: "run", id: run.id });
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const summary = [
    `${strategies.length} ${strategies.length === 1 ? "strategy" : "strategies"}`,
    `${formatNumber(women, 0)} women`,
    psa && "price uncertainty",
    sensitivity && "sensitivity analyses",
  ].filter(Boolean);

  return (
    <div className="experiment">
      <header className="experiment-header">
        <span className="experiment-kicker">Experiment</span>
        <TitleInput
          value={config.presentation.title}
          onChange={(title) =>
            change((c) => {
              c.presentation.title = title;
            })
          }
        />
        <p className="experiment-intro">
          Riskonomix follows the same simulated women under each screening
          strategy and compares cancers, deaths, quality-adjusted life-years and
          costs.{" "}
          <button
            type="button"
            className="link-button"
            onClick={() => setSheet("intro")}
          >
            How it works
          </button>
        </p>
        {catalog.demo && (
          <p className="muted small">
            This demo runs one job at a time. Download results before leaving.
            Select <strong>Demo</strong> for limits and session controls.
          </p>
        )}
      </header>

      <section className="block" aria-labelledby="strategies-heading">
        <div className="block-heading">
          <h2 id="strategies-heading">Strategies</h2>
          <p>
            Each strategy pairs a <Term id="riskModel">risk model</Term> with a{" "}
            <Term id="schedule">screening schedule</Term>. Select a cell to
            change it.
          </p>
        </div>
        <StrategyTable config={config} actions={actions} />
      </section>

      <section className="block" aria-labelledby="simulation-heading">
        <div className="block-heading">
          <h2 id="simulation-heading">Simulation</h2>
        </div>
        <ListGroup label="Simulation settings">
          <ListRow
            title="Population"
            description="Simulated women followed under every strategy"
            value={`${formatNumber(women, 0)} women${preset === "custom" ? "" : ` · ${POPULATION_PRESETS.find((p) => p.id === preset)?.label}`}`}
            onClick={() => setSheet("population")}
          />
          <ListRow
            title="Prediction horizon"
            description="Years over which risk models predict cancer"
          >
            <Stepper
              label="Prediction horizon in years"
              value={config.prediction.horizon_years}
              step={0.5}
              min={0.5}
              unit="years"
              onChange={(v) => change((c) => setHorizon(c, v))}
            />
          </ListRow>
          <ListRow
            title="Price uncertainty"
            description={
              psa
                ? `${formatNumber(config.psa.draws, 0)} random price samples, a probabilistic sensitivity analysis of prices; shows how certain the ranking is`
                : "Off: results use one set of prices"
            }
          >
            <Switch
              label="Price uncertainty"
              checked={psa}
              onChange={(v) =>
                change((c) => setAnalysis(c, "valuation_psa", v))
              }
            />
          </ListRow>
          {!catalog.demo && (
            <>
              <ListRow
                title="Sensitivity analyses"
                description="Repeats the simulation with changed disease, treatment, quality-of-life and accuracy assumptions, one group at a time"
                below={
                  sensitivity && (
                    <Callout tone="warning" compact>
                      Runs several additional simulations and takes
                      substantially longer.
                    </Callout>
                  )
                }
              >
                <Switch
                  label="Sensitivity analyses"
                  checked={sensitivity}
                  onChange={(v) =>
                    change((c) => setAnalysis(c, "sensitivity", v))
                  }
                />
              </ListRow>
              <ListRow
                title="Saved output"
                description={
                  detailed
                    ? "Results plus every woman's history and ledger"
                    : "Results and the data needed to reanalyze them"
                }
                below={
                  detailed && (
                    <Callout tone="warning" compact>
                      Detailed output can use gigabytes of storage in your data
                      folder.
                    </Callout>
                  )
                }
              >
                <Segmented
                  size="sm"
                  label="Saved output"
                  value={detailed ? "detailed" : "standard"}
                  onChange={(v) =>
                    change((c) => {
                      c.execution.artifacts = v;
                    })
                  }
                  options={[
                    { value: "standard", label: "Standard" },
                    { value: "detailed", label: "Detailed" },
                  ]}
                />
              </ListRow>
            </>
          )}
          <ListRow
            title="Scientific inputs"
            description="Disease, detection, survival and cost tables"
            value={
              config.inputs.directory === "packaged" ? "Packaged" : "Custom"
            }
            onClick={() => setSheet("inputs")}
          />
          <ListRow
            title="Advanced settings"
            description="Costs, quality of life, disease, detection and treatment"
            href={href({ name: "settings", group: "population" })}
          />
        </ListGroup>
      </section>

      <div className="action-bar" role="region" aria-label="Run simulation">
        <div className="action-bar-inner">
          <div className="action-bar-text">
            {activeRun ? (
              <span>
                A simulation is running.{" "}
                <a href={href({ name: "run", id: activeRun.id })}>
                  View progress
                </a>
              </span>
            ) : (
              <span className="action-bar-summary">{summary.join(" · ")}</span>
            )}
            <SaveIndicator state={saveState} />
          </div>
          <Button
            variant="primary"
            size="lg"
            icon={Play}
            loading={busy}
            disabled={busy || !strategies.length || Boolean(activeRun)}
            onClick={() => void simulate()}
          >
            {busy ? "Checking settings…" : "Run simulation"}
          </Button>
        </div>
        {error && (
          <div className="action-bar-error">
            <ErrorNote message={error} onDismiss={() => setError(null)} />
          </div>
        )}
      </div>

      {modelEdit && (
        <ModelSheet
          model={modelEdit.model}
          isNew={modelEdit.isNew}
          catalog={catalog}
          close={() => setModelEdit(null)}
          save={(model) => {
            change((c) => {
              if (!modelEdit.isNew) saveModel(c, modelEdit.id, model, false);
              else if (modelEdit.assignTo == null)
                saveModel(c, modelEdit.id, model, true);
              else {
                addModel(c, modelEdit.id, model);
                setStrategyModel(c, modelEdit.assignTo, modelEdit.id);
              }
            });
            setModelEdit(null);
          }}
        />
      )}
      {policyEdit && (
        <PolicySheet
          policy={policyEdit.policy}
          ageOnly={policyEdit.ageOnly}
          isNew={policyEdit.isNew}
          sharedWith={policyUsage(config, policyEdit.policy.id)
            .filter((s) => s.id !== policyEdit.strategyId)
            .map((s) => s.label)}
          close={() => setPolicyEdit(null)}
          save={(policy, mode) => {
            change(
              (c) =>
                void savePolicy(c, policy, {
                  mode,
                  strategyId: policyEdit.strategyId,
                }),
            );
            setPolicyEdit(null);
          }}
        />
      )}
      {sheet === "inputs" && (
        <InputsSheet
          configuration={config}
          catalog={catalog}
          close={() => setSheet(null)}
          save={(v) => {
            setConfig(v);
            setSheet(null);
          }}
        />
      )}
      {sheet === "population" && (
        <PopulationSheet
          config={config}
          demo={catalog.demo}
          change={change}
          close={() => setSheet(null)}
        />
      )}
      {sheet === "intro" && (
        <HowItWorksSheet
          close={() => setSheet(null)}
          apply={(template) => {
            change((c) => applyTemplate(c, catalog, template));
            setSheet(null);
          }}
        />
      )}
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

/** Experiment name as a heading-sized field that wraps instead of clipping. */
function TitleInput({
  value,
  onChange,
}: {
  value: string;
  onChange: (value: string) => void;
}) {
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
      aria-label="Experiment name"
      placeholder="Untitled experiment"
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
