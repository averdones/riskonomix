import { useCallback, useEffect, useState } from "react";
import {
  api,
  send,
  uid,
  explicitConfiguration,
  formatNumber,
  formatBytes,
  type Configuration,
  type Catalog,
  type Model,
  type Policy,
  type Run,
  type Results,
} from "./api";
import { ErrorNote, Field, Icon, Modal, Toggle } from "./components";
import { humanize } from "./fields";
import { methodLabel } from "./models";
import { ModelEditor, PolicyEditor, Advanced, InputsEditor } from "./editors";
import { ResultView } from "./results";

const active = (r: Run) => ["running", "cancelling"].includes(r.status);

export default function App() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [config, setConfig] = useState<Configuration | null>(null);
  const [page, setPage] = useState<"setup" | "runs" | "run">("setup");
  const [step, setStep] = useState(0);
  const [compare, setCompare] = useState(false);
  const [runs, setRuns] = useState<Run[]>([]);
  const [selected, setSelected] = useState<Run | null>(null);
  const [result, setResult] = useState<Results | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [modelEdit, setModelEdit] = useState<{
    id: string;
    model: Model;
    isNew: boolean;
  } | null>(null);
  const [policyEdit, setPolicyEdit] = useState<{
    policy: Policy;
    kind: "edit" | "add" | "custom";
    modelId?: string;
    strategyId?: string;
    conventional: boolean;
  } | null>(null);
  const [advanced, setAdvanced] = useState<string | null>(null);
  const [inputsOpen, setInputsOpen] = useState(false);
  const [storageOpen, setStorageOpen] = useState(false);
  const [storage, setStorage] = useState<{
    host_path: string;
    container_path: string;
    bytes: number;
    free_bytes: number;
    cache_bytes: number;
    input_bytes: number;
    retention: string;
  } | null>(null);
  const [deleteRun, setDeleteRun] = useState<Run | null>(null);
  const [singleConfirm, setSingleConfirm] = useState(false);
  const refreshRuns = useCallback(
    () =>
      api<Run[]>("/runs")
        .then(setRuns)
        .catch((e) => setError(e.message)),
    [],
  );
  useEffect(() => {
    void Promise.all([
      api<Catalog>("/catalog"),
      api<{ configuration: Configuration | null }>("/draft"),
    ])
      .then(([cat, draft]) => {
        setCatalog(cat);
        const c = explicitConfiguration(draft.configuration ?? cat.defaults);
        setConfig(c);
        setCompare(Object.keys(c.models).length > 1);
      })
      .catch((e) => setError(e.message));
    void refreshRuns();
  }, [refreshRuns]);
  useEffect(() => {
    if (!config) return;
    const timer = setTimeout(() => {
      void send("/draft", { configuration: config }, "PUT").catch((e) =>
        setError(`Draft could not be saved: ${e.message}`),
      );
    }, 650);
    return () => clearTimeout(timer);
  }, [config]);
  useEffect(() => {
    if (!selected || page !== "run") return;
    let disposed = false;
    const poll = async () => {
      try {
        const current = await api<Run>(`/runs/${selected.id}`);
        if (disposed) return;
        setSelected(current);
        if (!active(current) && current.has_results && !result) {
          const data = await api<Results>(`/runs/${current.id}/results`);
          if (!disposed) setResult(data);
        }
      } catch (e) {
        if (!disposed) setError((e as Error).message);
      }
    };
    void poll();
    const timer = setInterval(() => void poll(), 1500);
    return () => {
      disposed = true;
      clearInterval(timer);
    };
  }, [selected?.id, page, result]);
  const change = (fn: (c: Configuration) => void) =>
    setConfig((c) => {
      if (!c) return c;
      const next = structuredClone(c);
      fn(next);
      return next;
    });
  const openRun = (r: Run) => {
    setSelected(r);
    setResult(null);
    setPage("run");
    setError(null);
  };
  async function start() {
    if (!config) return;
    setBusy(true);
    setError(null);
    try {
      await send("/validate", { configuration: config });
      const run = await send<Run>("/runs", { configuration: config });
      openRun(run);
      void refreshRuns();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  async function duplicate(r: Run) {
    try {
      const c = await api<Configuration>(`/runs/${r.id}/configuration`);
      setConfig(explicitConfiguration(c));
      setCompare(Object.keys(c.models).length > 1);
      setStep(0);
      setPage("setup");
      setError(null);
    } catch (e) {
      setError((e as Error).message);
    }
  }
  async function showStorage() {
    setStorageOpen(true);
    try {
      setStorage(await api("/storage"));
    } catch (e) {
      setError((e as Error).message);
    }
  }
  function removeModel(id: string) {
    change((c) => {
      delete c.models[id];
      c.strategy_specs = c.strategy_specs?.filter((s) => s.model_id !== id);
      c.strategies = c.strategy_specs?.map((s) => s.id) ?? [];
      if (!c.strategies.includes(c.reference))
        c.reference = c.strategies[0] ?? "";
    });
  }
  function saveModel(model: Model) {
    if (!modelEdit) return;
    const { id, isNew } = modelEdit;
    change((c) => {
      c.models[id] = model;
      c.method = "mixed";
      if (isNew) {
        c.strategy_specs ??= [];
        c.strategy_specs.push({
          id,
          label: model.definition.label,
          model_id: id,
          policy_id: "shared",
        });
        c.strategies.push(id);
      } else
        c.strategy_specs = c.strategy_specs?.map((s) =>
          s.model_id === id
            ? {
                ...s,
                label: `${model.definition.label}${s.policy_id === "shared" ? "" : ` · ${c.policies?.find((p) => p.id === s.policy_id)?.label ?? ""}`}`,
              }
            : s,
        );
    });
    setModelEdit(null);
  }
  function savePolicy(policy: Policy) {
    if (!policyEdit) return;
    const edit = policyEdit;
    change((c) => {
      c.policies ??= [];
      if (edit.kind === "edit") {
        c.policies = c.policies.map((p) => (p.id === policy.id ? policy : p));
        c.strategy_specs = c.strategy_specs?.map((s) =>
          s.policy_id !== policy.id
            ? s
            : {
                ...s,
                label:
                  s.model_id == null
                    ? policy.label
                    : `${c.models[s.model_id].definition.label}${policy.id === "shared" ? "" : ` · ${policy.label}`}`,
              },
        );
      } else {
        c.policies.push(policy);
        if (edit.kind === "add") {
          const id = uid("strategy");
          c.strategy_specs?.push({
            id,
            label: `${c.models[edit.modelId!].definition.label} · ${policy.label}`,
            model_id: edit.modelId!,
            policy_id: policy.id,
          });
          c.strategies.push(id);
        } else
          c.strategy_specs = c.strategy_specs?.map((s) =>
            s.id === edit.strategyId
              ? {
                  ...s,
                  policy_id: policy.id,
                  label: `${c.models[edit.modelId!].definition.label} · ${policy.label}`,
                }
              : s,
          );
      }
    });
    setPolicyEdit(null);
  }
  if (!catalog || !config)
    return (
      <div className="loading-shell">
        <div className="brand">
          <span className="brand-mark">r</span>Riskonomix
        </div>
        {error ? (
          <ErrorNote message={error} />
        ) : (
          <p className="muted">Opening your workspace…</p>
        )}
      </div>
    );
  const models = Object.entries(config.models);
  const strategies = config.strategy_specs ?? [];
  const policies = config.policies ?? [];
  const usual = strategies.find((s) => s.model_id == null);
  const shared = policies.find((p) => p.id === "shared") ?? policies[0];
  const isActive = runs.some(active);
  const changeConventional = (enabled: boolean) =>
    change((c) => {
      if (enabled) {
        c.strategy_specs?.push({
          id: "conventional",
          label: "Conventional screening",
          model_id: null,
          policy_id: "usual",
        });
        c.strategies.push("conventional");
        if (!c.reference) c.reference = "conventional";
      } else {
        c.strategy_specs = c.strategy_specs?.filter((s) => s.model_id != null);
        c.strategies = c.strategy_specs?.map((s) => s.id) ?? [];
        if (!c.strategies.includes(c.reference))
          c.reference = c.strategies[0] ?? "";
      }
    });
  return (
    <>
      <header className="app-header">
        <button className="brand" onClick={() => setPage("setup")}>
          <svg
            className="brand-symbol"
            width="29"
            height="29"
            viewBox="0 0 32 32"
            fill="none"
            aria-hidden
          >
            <rect
              x="1"
              y="1"
              width="30"
              height="30"
              rx="9"
              fill="currentColor"
            />
            <path
              d="M7 22c7 0 2-12 10-12h8M7 17c7 0 5-5 10-5h8"
              stroke="white"
              strokeWidth="1.8"
              strokeLinecap="round"
            />
          </svg>
          Riskonomix
        </button>
        <nav aria-label="Main navigation">
          <button
            className={page === "setup" ? "active" : ""}
            onClick={() => {
              setPage("setup");
              setError(null);
            }}
          >
            New simulation
          </button>
          <button
            className={page === "runs" ? "active" : ""}
            onClick={() => {
              setPage("runs");
              void refreshRuns();
            }}
          >
            Runs{isActive && <span className="live-dot" />}
          </button>
        </nav>
        <div className="header-actions">
          <button
            className="icon-button"
            aria-label="Storage and application information"
            onClick={() => void showStorage()}
          >
            <Icon name="settings" />
          </button>
          <a
            className="icon-button"
            href="/api/guides/methods"
            target="_blank"
            rel="noreferrer"
            aria-label="Scientific methods"
          >
            <Icon name="help" />
          </a>
        </div>
      </header>
      <main className="workspace">
        <ErrorNote message={error} />
        {page === "setup" && (
          <>
            <div className="page-heading">
              <span className="eyebrow">EXPLORE SCREENING STRATEGIES</span>
              <h1>
                {
                  [
                    "Start with a prediction model.",
                    "Choose how screening works.",
                    "Ready to simulate.",
                  ][step]
                }
              </h1>
              <p>
                Compare clinical outcomes and cost effectiveness, with your
                assumptions.
              </p>
            </div>
            <div className="setup-navigation">
              <div className="steps">
                {["Models", "Screening", "Review"].map((label, i) => (
                  <button
                    className={step === i ? "current" : step > i ? "done" : ""}
                    key={label}
                    onClick={() => setStep(i)}
                  >
                    <span>
                      {step > i ? <Icon name="check" size={13} /> : i + 1}
                    </span>
                    {label}
                  </button>
                ))}
              </div>
              <button
                className="text-button"
                onClick={() => setAdvanced("population")}
              >
                <Icon name="settings" size={16} />
                Advanced settings
              </button>
            </div>
            {step === 0 && (
              <section className="panel setup-panel">
                <div className="section-title">
                  <div>
                    <h2>Prediction models</h2>
                    <p className="muted small">
                      Each model generates scores for the same simulated women.
                    </p>
                  </div>
                  <div className="segmented" aria-label="Comparison mode">
                    <button
                      className={!compare ? "active" : ""}
                      onClick={() => {
                        if (models.length > 1) setSingleConfirm(true);
                        else setCompare(false);
                      }}
                    >
                      Single model
                    </button>
                    <button
                      className={compare ? "active" : ""}
                      onClick={() => setCompare(true)}
                    >
                      Compare models
                    </button>
                  </div>
                </div>
                <div className="model-list">
                  {models.map(([id, model], index) => (
                    <div className="model-row" key={id}>
                      <div className={`model-symbol color-${index % 4}`}>
                        <Icon name="model" size={25} />
                      </div>
                      <button
                        className="model-description"
                        onClick={() =>
                          setModelEdit({ id, model, isNew: false })
                        }
                      >
                        <strong>{model.definition.label}</strong>
                        <span>
                          {methodLabel(model)} <span className="dot">·</span>{" "}
                          {model.origin === "illustrative"
                            ? "Illustrative assumption"
                            : "Supplied source"}
                        </span>
                      </button>
                      <button
                        className="button secondary compact"
                        onClick={() =>
                          setModelEdit({ id, model, isNew: false })
                        }
                      >
                        Edit
                      </button>
                      {compare && (
                        <button
                          className="icon-button subtle"
                          aria-label={`Remove ${model.definition.label}`}
                          onClick={() => removeModel(id)}
                        >
                          <Icon name="close" size={17} />
                        </button>
                      )}
                    </div>
                  ))}
                </div>
                {(compare || models.length === 0) && (
                  <button
                    className="add-model"
                    onClick={() => {
                      const id = uid("model");
                      const model = structuredClone(
                        catalog.model_templates.auc,
                      ) as Model;
                      model.noise_identity = id;
                      model.definition.label = `Prediction model ${models.length + 1}`;
                      model.definition.prediction_horizon_years =
                        config.prediction.horizon_years;
                      model.definition.evaluation_horizon_years =
                        config.prediction.horizon_years;
                      setModelEdit({ id, model, isNew: true });
                    }}
                  >
                    <Icon name="plus" size={18} />
                    Add prediction model
                  </button>
                )}
                <div className="horizon-row">
                  <div>
                    <strong>Prediction horizon</strong>
                    <p className="muted small">
                      A common horizon for every model in this comparison.
                    </p>
                  </div>
                  <div className="unit-input">
                    <input
                      aria-label="Prediction horizon in years"
                      type="number"
                      step="0.5"
                      value={config.prediction.horizon_years}
                      onChange={(e) =>
                        change((c) => {
                          const n = Number(e.target.value);
                          c.prediction.horizon_years = n;
                          Object.values(c.models).forEach((m) => {
                            m.definition.prediction_horizon_years = n;
                            m.definition.evaluation_horizon_years = n;
                          });
                        })
                      }
                    />
                    <span>years</span>
                  </div>
                </div>
              </section>
            )}
            {step === 1 && (
              <>
                <section className="panel setup-panel">
                  <div className="section-title">
                    <div>
                      <h2>Shared screening policy</h2>
                      <p className="muted small">
                        Start with one policy. Customize individual comparisons
                        below.
                      </p>
                    </div>
                    <button
                      className="button secondary compact"
                      onClick={() =>
                        setPolicyEdit({
                          policy: shared,
                          kind: "edit",
                          conventional: false,
                        })
                      }
                    >
                      Edit policy
                    </button>
                  </div>
                  <div className="schedule-summary">
                    <div>
                      <span>Screening ages</span>
                      <strong>
                        {shared.screening.start_age}–{shared.screening.stop_age}
                      </strong>
                    </div>
                    {["Lower score", "Intermediate score", "Higher score"].map(
                      (label, i) => (
                        <div key={label}>
                          <span>{label}</span>
                          <strong>
                            Every {shared.screening.intervals_years[i]}{" "}
                            {shared.screening.intervals_years[i] === 1
                              ? "year"
                              : "years"}
                          </strong>
                        </div>
                      ),
                    )}
                  </div>
                  <div className="policy-models">
                    {models.map(([id, model]) => (
                      <div className="policy-model" key={id}>
                        <div className="section-title">
                          <strong>{model.definition.label}</strong>
                          <button
                            className="text-button small"
                            onClick={() =>
                              setPolicyEdit({
                                policy: {
                                  ...structuredClone(shared),
                                  id: uid("policy"),
                                  label: "Additional policy",
                                },
                                kind: "add",
                                modelId: id,
                                conventional: false,
                              })
                            }
                          >
                            <Icon name="plus" size={15} />
                            Add policy
                          </button>
                        </div>
                        {strategies
                          .filter((s) => s.model_id === id)
                          .map((s) => {
                            const p = policies.find(
                              (p) => p.id === s.policy_id,
                            )!;
                            return (
                              <div className="strategy-row" key={s.id}>
                                <span className="policy-chip">{p.label}</span>
                                <span className="small muted">
                                  Ages {p.screening.start_age}–
                                  {p.screening.stop_age}
                                </span>
                                <button
                                  className="text-button small"
                                  onClick={() =>
                                    setPolicyEdit({
                                      policy:
                                        s.policy_id === "shared"
                                          ? {
                                              ...structuredClone(p),
                                              id: uid("policy"),
                                              label: "Custom policy",
                                            }
                                          : p,
                                      kind:
                                        s.policy_id === "shared"
                                          ? "custom"
                                          : "edit",
                                      modelId: id,
                                      strategyId: s.id,
                                      conventional: false,
                                    })
                                  }
                                >
                                  {s.policy_id === "shared"
                                    ? "Customize"
                                    : "Edit"}
                                </button>
                                {strategies.filter((x) => x.model_id === id)
                                  .length > 1 && (
                                  <button
                                    className="icon-button"
                                    aria-label={`Remove ${p.label} from ${model.definition.label}`}
                                    onClick={() =>
                                      change((c) => {
                                        c.strategy_specs =
                                          c.strategy_specs?.filter(
                                            (x) => x.id !== s.id,
                                          );
                                        c.strategies = c.strategies.filter(
                                          (x) => x !== s.id,
                                        );
                                        if (c.reference === s.id)
                                          c.reference = c.strategies[0];
                                      })
                                    }
                                  >
                                    <Icon name="close" size={14} />
                                  </button>
                                )}
                              </div>
                            );
                          })}
                      </div>
                    ))}
                  </div>
                </section>
                <section className="panel conventional">
                  <div>
                    <h3>Conventional screening</h3>
                    <p className="muted small">
                      An editable age-based comparator, without a prediction
                      model.
                    </p>
                  </div>
                  <div className="inline-actions">
                    {usual && (
                      <button
                        className="text-button"
                        onClick={() =>
                          setPolicyEdit({
                            policy: policies.find(
                              (p) => p.id === usual.policy_id,
                            )!,
                            kind: "edit",
                            conventional: true,
                          })
                        }
                      >
                        Edit schedule
                      </button>
                    )}
                    <Toggle
                      label="Include conventional screening"
                      checked={Boolean(usual)}
                      onChange={changeConventional}
                    />
                  </div>
                </section>
              </>
            )}
            {step === 2 && (
              <>
                <section className="panel setup-panel">
                  <div className="section-title">
                    <div>
                      <h2>Your comparison</h2>
                      <p className="muted small">
                        {strategies.length} strategies applied to the same{" "}
                        {formatNumber(
                          config.population.cohort_n *
                            config.population.replications,
                          0,
                        )}{" "}
                        women.
                      </p>
                    </div>
                    <button
                      className="text-button"
                      onClick={() => setAdvanced("population")}
                    >
                      Adjust population
                    </button>
                  </div>
                  <Field label="Simulation name">
                    <input
                      value={config.presentation.title}
                      onChange={(e) =>
                        change((c) => {
                          c.presentation.title = e.target.value;
                        })
                      }
                    />
                  </Field>
                  <div className="review-strategies">
                    {strategies.map((s) => (
                      <div key={s.id}>
                        <span className="review-dot" />
                        <div>
                          <strong>{s.label}</strong>
                          <span>
                            {policies.find((p) => p.id === s.policy_id)?.label}
                          </span>
                        </div>
                        {s.id === config.reference && (
                          <span className="badge">Reference</span>
                        )}
                      </div>
                    ))}
                  </div>
                  <Field label="Compare incremental outcomes against">
                    <select
                      value={config.reference}
                      onChange={(e) =>
                        change((c) => {
                          c.reference = e.target.value;
                        })
                      }
                    >
                      {strategies.map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.label}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <div className="settings-summary">
                    <div className="switch-field">
                      <div>
                        <strong>Price uncertainty & CEACs</strong>
                        <p className="small muted">
                          {config.psa.draws} shared price draws; clinical
                          outcomes stay fixed.
                        </p>
                      </div>
                      <Toggle
                        label="Enable price PSA"
                        checked={config.analyses.includes("valuation_psa")}
                        onChange={(v) =>
                          change((c) => {
                            c.analyses = v
                              ? [
                                  ...c.analyses.filter(
                                    (a) => a !== "valuation_psa",
                                  ),
                                  "valuation_psa",
                                ]
                              : c.analyses.filter((a) => a !== "valuation_psa");
                          })
                        }
                      />
                    </div>
                    <div className="switch-field">
                      <div>
                        <strong>General sensitivity analysis</strong>
                        <p className="small muted">
                          Additional simulations across selected scientific
                          assumptions. Takes longer.
                        </p>
                      </div>
                      <Toggle
                        label="Enable general sensitivity analysis"
                        checked={config.analyses.includes("sensitivity")}
                        onChange={(v) =>
                          change((c) => {
                            c.analyses = v
                              ? [
                                  ...c.analyses.filter(
                                    (a) => a !== "sensitivity",
                                  ),
                                  "sensitivity",
                                ]
                              : c.analyses.filter((a) => a !== "sensitivity");
                          })
                        }
                      />
                    </div>
                    <div className="switch-field">
                      <div>
                        <strong>Detailed research artifacts</strong>
                        <p className="small muted">
                          Save individual histories and ledgers. Can generate
                          gigabytes of files.
                        </p>
                      </div>
                      <Toggle
                        label="Save detailed research artifacts"
                        checked={config.execution.artifacts === "detailed"}
                        onChange={(v) =>
                          change((c) => {
                            c.execution.artifacts = v ? "detailed" : "standard";
                          })
                        }
                      />
                    </div>
                  </div>
                  <div className="input-summary">
                    <Icon name="file" />
                    <div>
                      <strong>
                        {config.inputs.directory === "packaged"
                          ? "Packaged scientific inputs"
                          : "Custom scientific inputs"}
                      </strong>
                      <p className="small muted">
                        View source tables and replace inputs where needed.
                      </p>
                    </div>
                    <button
                      className="text-button"
                      onClick={() => setInputsOpen(true)}
                    >
                      View inputs
                    </button>
                  </div>
                </section>
                <div className="quiet-note">
                  <Icon name="clock" size={18} />
                  <p>
                    Preparation includes independent clinical calibration and
                    prediction checks. Larger populations and additional
                    policies take longer. You can close the browser while the
                    container keeps running.
                  </p>
                </div>
              </>
            )}
            <div className="setup-footer">
              <span className="small muted">
                Saved on this computer <span className="dot">·</span>{" "}
                {formatNumber(
                  config.population.cohort_n * config.population.replications,
                  0,
                )}{" "}
                evaluation women
              </span>
              <div className="inline-actions">
                {step > 0 && (
                  <button
                    className="button secondary"
                    onClick={() => setStep(step - 1)}
                  >
                    Back
                  </button>
                )}
                {step < 2 ? (
                  <button
                    className="button primary"
                    onClick={() => setStep(step + 1)}
                  >
                    Continue
                    <Icon name="arrow" size={17} />
                  </button>
                ) : (
                  <button
                    className="button primary"
                    disabled={busy || !strategies.length}
                    onClick={() => void start()}
                  >
                    <Icon name="play" size={17} />
                    {busy ? "Checking settings…" : "Simulate"}
                  </button>
                )}
              </div>
            </div>
          </>
        )}
        {page === "runs" && (
          <>
            <div className="page-heading row-heading">
              <div>
                <span className="eyebrow">YOUR WORKSPACE</span>
                <h1>Previous runs.</h1>
                <p>Results and settings stay here until you remove them.</p>
              </div>
              <button
                className="button primary"
                onClick={() => setPage("setup")}
              >
                <Icon name="plus" size={17} />
                New simulation
              </button>
            </div>
            {runs.length === 0 ? (
              <section className="panel empty-state">
                <Icon name="model" size={42} />
                <h2>Your first comparison starts here.</h2>
                <p>
                  Run a simulation to explore its outcomes and save the results.
                </p>
              </section>
            ) : (
              <section className="panel run-list">
                {runs.map((r) => (
                  <div className="run-row" key={r.id}>
                    <button
                      className="run-description"
                      onClick={() => openRun(r)}
                    >
                      <strong>
                        {String(
                          (r.config as Configuration).presentation?.title ??
                            "Simulation",
                        )}
                      </strong>
                      <span>
                        {new Date(r.created_at).toLocaleString()}{" "}
                        <span className="dot">·</span> {formatBytes(r.bytes)}
                      </span>
                    </button>
                    <span className={`status ${r.status}`}>
                      {humanize(r.status)}
                    </span>
                    <button
                      className="text-button"
                      onClick={() => void duplicate(r)}
                    >
                      Use settings
                    </button>
                    <button
                      className="icon-button"
                      aria-label={`Delete run ${r.id}`}
                      disabled={active(r)}
                      onClick={() => setDeleteRun(r)}
                    >
                      <Icon name="delete" size={17} />
                    </button>
                    <button
                      className="icon-button"
                      aria-label="Open run"
                      onClick={() => openRun(r)}
                    >
                      <Icon name="arrow" size={18} />
                    </button>
                  </div>
                ))}
              </section>
            )}
            <button
              className="text-button storage-link"
              onClick={() => void showStorage()}
            >
              Storage location and usage
            </button>
          </>
        )}
        {page === "run" && selected && (
          <>
            <div className="page-heading row-heading">
              <div>
                <button
                  className="text-button breadcrumb"
                  onClick={() => {
                    setPage("runs");
                    void refreshRuns();
                  }}
                >
                  ‹ All runs
                </button>
                <h1>
                  {String(
                    (selected.config as Configuration).presentation?.title ??
                      "Simulation",
                  )}
                </h1>
                <p>
                  {humanize(selected.status)} <span className="dot">·</span>{" "}
                  {new Date(selected.created_at).toLocaleString()}
                </p>
              </div>
              <button
                className="button secondary"
                onClick={() => void duplicate(selected)}
              >
                Use these settings
              </button>
            </div>
            {active(selected) ? (
              <section className="panel progress-panel">
                <div className="progress-orbit">
                  <Icon name="model" size={36} />
                </div>
                <h2>
                  {String(
                    selected.progress.label ?? "Preparing your simulation",
                  )}
                </h2>
                <p className="muted">
                  Running locally. You can leave this page and return later.
                </p>
                {typeof selected.progress.total === "number" &&
                  selected.progress.total > 0 && (
                    <>
                      <progress
                        max={selected.progress.total}
                        value={
                          typeof selected.progress.completed === "number"
                            ? selected.progress.completed
                            : 0
                        }
                      />
                      <p className="small muted">
                        {formatNumber(selected.progress.completed, 0)} /{" "}
                        {formatNumber(selected.progress.total, 0)}{" "}
                        {String(selected.progress.unit ?? "")}
                      </p>
                    </>
                  )}
                <button
                  className="button secondary"
                  disabled={selected.status === "cancelling"}
                  onClick={() =>
                    void send<Run>(`/runs/${selected.id}/cancel`, {})
                      .then(setSelected)
                      .catch((e) => setError(e.message))
                  }
                >
                  {selected.status === "cancelling"
                    ? "Stopping…"
                    : "Cancel simulation"}
                </button>
              </section>
            ) : (
              <>
                <ErrorNote message={selected.error} />
                {result ? (
                  <ResultView
                    result={result}
                    run={selected}
                    reanalyze={openRun}
                  />
                ) : (
                  <section className="panel empty-state">
                    <Icon name="file" size={38} />
                    <h2>
                      {selected.has_results
                        ? "Loading saved results…"
                        : "Your settings have been saved."}
                    </h2>
                    <p className="muted">
                      {selected.has_results
                        ? "Reading numerical artifacts."
                        : "Use these settings to adjust the configuration and start again."}
                    </p>
                  </section>
                )}
              </>
            )}
          </>
        )}
      </main>
      <footer className="app-footer">
        <span>Riskonomix {catalog.version}</span>
        <span>
          Research simulation <span className="dot">·</span> Computation stays
          on this computer
        </span>
      </footer>
      {modelEdit && (
        <ModelEditor
          model={modelEdit.model}
          catalog={catalog}
          close={() => setModelEdit(null)}
          save={saveModel}
        />
      )}
      {policyEdit && (
        <PolicyEditor
          policy={policyEdit.policy}
          conventional={policyEdit.conventional}
          close={() => setPolicyEdit(null)}
          save={savePolicy}
        />
      )}
      {advanced && (
        <Advanced
          configuration={config}
          catalog={catalog}
          section={advanced}
          close={() => setAdvanced(null)}
          save={(v) => {
            setConfig(v);
            setAdvanced(null);
          }}
        />
      )}
      {inputsOpen && (
        <InputsEditor
          configuration={config}
          catalog={catalog}
          close={() => setInputsOpen(false)}
          save={(v) => {
            setConfig(v);
            setInputsOpen(false);
          }}
        />
      )}
      <Modal
        open={storageOpen}
        title="Your storage"
        description="Simulation files live in a persistent folder, outside the browser cache."
        close={() => setStorageOpen(false)}
      >
        <div className="dialog-body">
          {storage ? (
            <>
              <div className="detail-grid">
                <div>
                  <small>Space used</small>
                  <strong>{formatBytes(storage.bytes)}</strong>
                </div>
                <div>
                  <small>Space available</small>
                  <strong>{formatBytes(storage.free_bytes)}</strong>
                </div>
              </div>
              <Field label="Host folder">
                <code className="path-display">{storage.host_path}</code>
              </Field>
              <p className="muted small">{storage.retention}</p>
              <p className="muted small">
                Change the folder in the Compose environment configuration
                before starting the container. In the container, it is mounted
                at {storage.container_path}.
              </p>
              <button
                className="button secondary"
                onClick={() => {
                  setStorageOpen(false);
                  setPage("runs");
                  void refreshRuns();
                }}
              >
                Manage saved runs
              </button>
              <p className="small muted">
                Uploaded inputs: {formatBytes(storage.input_bytes)} · Scientific
                cache: {formatBytes(storage.cache_bytes)}
              </p>
              <button
                className="text-button"
                onClick={() =>
                  void send<{ freed_bytes: number }>("/storage/cleanup", {})
                    .then(() => showStorage())
                    .catch((e) => setError(e.message))
                }
              >
                Clear unused inputs and scientific cache
              </button>
            </>
          ) : (
            <p>Reading storage information…</p>
          )}
        </div>
      </Modal>
      <Modal
        open={Boolean(deleteRun)}
        title="Delete this run?"
        description="Its saved results and report will be removed from this computer. Downloaded copies are unaffected."
        close={() => setDeleteRun(null)}
      >
        <div className="dialog-footer">
          <button
            className="button secondary"
            onClick={() => setDeleteRun(null)}
          >
            Keep run
          </button>
          <button
            className="button danger"
            onClick={() => {
              if (deleteRun)
                void api(`/runs/${deleteRun.id}`, { method: "DELETE" })
                  .then(() => {
                    setDeleteRun(null);
                    void refreshRuns();
                  })
                  .catch((e) => setError(e.message));
            }}
          >
            Delete run
          </button>
        </div>
      </Modal>
      <Modal
        open={singleConfirm}
        title="Keep one prediction model?"
        description="The first model and its policies will remain. Other prediction models will be removed from this draft."
        close={() => setSingleConfirm(false)}
      >
        <div className="dialog-footer">
          <button
            className="button secondary"
            onClick={() => setSingleConfirm(false)}
          >
            Keep comparison
          </button>
          <button
            className="button primary"
            onClick={() => {
              models.slice(1).forEach(([id]) => removeModel(id));
              setCompare(false);
              setSingleConfirm(false);
            }}
          >
            Use single model
          </button>
        </div>
      </Modal>
    </>
  );
}
