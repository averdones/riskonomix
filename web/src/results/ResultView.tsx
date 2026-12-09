import { useMemo, useState, type ReactNode } from "react";
import { Tabs } from "radix-ui";
import type { Results, Row } from "../api";
import {
  formatCompactCurrency,
  formatCostChange,
  formatCurrency,
  formatHealthyDays,
  formatNumber,
  formatPercent,
  formatSigned,
  humanize,
  icerPhrase,
} from "../lib/format";
import {
  resolvedStrategyColors,
  strategyColors,
  strategyOrder,
} from "../lib/strategyColors";
import { useTheme } from "../lib/theme";
import {
  Badge,
  Callout,
  CopyButton,
  Segmented,
  StatusPill,
  Term,
  Tooltip,
} from "../ui/controls";
import { Chart, DataTable, StrategyName, type Column } from "../ui/data";
import { ceacSpec, planeSpec } from "./charts";

type Context = {
  result: Results;
  labels: Record<string, string>;
  colors: Record<string, string>;
  reference: string;
  included: string[];
  wtp: number;
  setWtp: (v: number) => void;
};

const byStrategy = (rows: Row[] | undefined) =>
  Object.fromEntries((rows ?? []).map((r) => [String(r.strategy), r]));

function Icer({ row }: { row?: Row }) {
  if (!row) return <>—</>;
  const phrase = icerPhrase(row);
  if (typeof row.icer === "number") return <>{phrase}</>;
  const status = humanize(String(row.icer_status ?? "unavailable"));
  const reason = row.icer_null_reason ? ` ${String(row.icer_null_reason)}` : "";
  return (
    <Tooltip content={`ICER status: ${status}.${reason}`}>
      <span className="with-tooltip">{phrase}</span>
    </Tooltip>
  );
}

function Interval({
  low,
  high,
  money = false,
  digits = 4,
}: {
  low: unknown;
  high: unknown;
  money?: boolean;
  digits?: number;
}) {
  if (typeof low !== "number" || typeof high !== "number") return null;
  const f = (v: number) =>
    money ? formatCurrency(v, { signed: true }) : formatSigned(v, digits);
  return (
    <span className="interval">
      {f(low)} to {f(high)}
    </span>
  );
}

function WtpControl({ ctx }: { ctx: Context }) {
  const thresholds = ctx.result.settings.economics.willingness_to_pay;
  if (thresholds.length > 8)
    return (
      <label className="inline-select">
        <span>
          Value of a <Term id="wtp">QALY</Term>
        </span>
        <select
          aria-label="Willingness to pay / QALY"
          value={ctx.wtp}
          onChange={(e) => ctx.setWtp(Number(e.target.value))}
        >
          {thresholds.map((v) => (
            <option key={v} value={v}>
              {formatCurrency(v)}
            </option>
          ))}
        </select>
      </label>
    );
  return (
    <div className="wtp-control">
      <span>
        Value of a <Term id="wtp">QALY</Term>
      </span>
      <Segmented
        size="sm"
        label="Willingness to pay / QALY"
        value={String(ctx.wtp)}
        onChange={(v) => ctx.setWtp(Number(v))}
        options={thresholds.map((v) => ({
          value: String(v),
          label: formatCompactCurrency(v),
          title: `${formatCurrency(v)} per QALY`,
        }))}
      />
    </div>
  );
}

export function ResultView({ result }: { result: Results }) {
  const thresholds = result.settings.economics.willingness_to_pay;
  const [wtp, setWtp] = useState(
    thresholds.find((v) => v === 100000) ??
      thresholds[Math.floor(thresholds.length / 2)] ??
      0,
  );
  const [tab, setTab] = useState("overview");
  const [theme] = useTheme();
  const ctx: Context = {
    result,
    labels: result.labels,
    colors: strategyColors(result.settings),
    reference: result.reference,
    included: strategyOrder(result.settings).filter((s) =>
      result.settings.strategies.includes(s),
    ),
    wtp,
    setWtp,
  };
  const failed = Object.values(result.statuses).some(
    (s) => s.status === "failed",
  );
  const sensitivity = result.settings.analyses.includes("sensitivity");
  const identity = useMemo(
    () => ({
      order: strategyOrder(result.settings),
      labels: result.labels,
      colors: resolvedStrategyColors(result.settings),
    }),
    // Colors are resolved from the active theme's tokens.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result, theme],
  );
  return (
    <>
      {failed && (
        <Callout tone="warning" title="Some requested work failed">
          Completed numerical results are retained. See stage statuses under
          Technical details.
        </Callout>
      )}
      <Tabs.Root value={tab} onValueChange={setTab} className="result-tabs">
        <Tabs.List className="tabs" aria-label="Result sections">
          <Tabs.Trigger value="overview">Summary</Tabs.Trigger>
          <Tabs.Trigger value="clinical">Health outcomes</Tabs.Trigger>
          <Tabs.Trigger value="economics">Costs and value</Tabs.Trigger>
          {sensitivity && (
            <Tabs.Trigger value="sensitivity">Sensitivity</Tabs.Trigger>
          )}
          <Tabs.Trigger value="diagnostics">Technical details</Tabs.Trigger>
        </Tabs.List>
        <Tabs.Content value="overview" className="tab-panel">
          <Overview ctx={ctx} identity={identity} />
        </Tabs.Content>
        <Tabs.Content value="clinical" className="tab-panel">
          <Clinical ctx={ctx} />
        </Tabs.Content>
        <Tabs.Content value="economics" className="tab-panel">
          <Economics ctx={ctx} identity={identity} />
        </Tabs.Content>
        {sensitivity && (
          <Tabs.Content value="sensitivity" className="tab-panel">
            <Sensitivity ctx={ctx} />
          </Tabs.Content>
        )}
        <Tabs.Content value="diagnostics" className="tab-panel">
          <Diagnostics ctx={ctx} />
        </Tabs.Content>
      </Tabs.Root>
    </>
  );
}

type Identity = Parameters<typeof ceacSpec>[1];

function Overview({ ctx, identity }: { ctx: Context; identity: Identity }) {
  const { result, labels, colors, reference, wtp } = ctx;
  const [view, setView] = useState<"cards" | "table">("cards");
  const nmb = (result.tables.nmb ?? []).filter(
    (r) => r.wtp === wtp && ctx.included.includes(String(r.strategy)),
  );
  const ranked = nmb
    .filter((r) => typeof r.incremental_nmb === "number")
    .sort((a, b) => Number(b.incremental_nmb) - Number(a.incremental_nmb));
  const best = ranked[0];
  const bestBeatsReference =
    best && best.strategy !== reference && Number(best.incremental_nmb) > 0;
  const incremental = byStrategy(result.tables.incremental_outcomes);
  const nmbBy = byStrategy(nmb);
  const summary = byStrategy(result.tables.summary);
  const clinical = byStrategy(result.tables.clinical_summary);
  const ceac = result.tables.ceac ?? [];
  const others = ctx.included.filter((s) => s !== reference);
  const ceacChart = useMemo(
    () =>
      ceacSpec(
        ceac.filter((r) => ctx.included.includes(String(r.strategy))),
        identity,
        wtp,
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result, identity, wtp],
  );
  const confidence = formatPercent(result.settings.economics.confidence_level);
  const threshold = `${formatCurrency(wtp)} per QALY`;
  const name = (s: string) => (
    <StrategyName label={labels[s] ?? s} color={colors[s]} />
  );

  if (others.length === 0) {
    const row = summary[reference];
    const clin = clinical[reference];
    return (
      <div className="stack">
        <section className="headline-card">
          <p className="headline">Results for {name(reference)}</p>
          <p className="muted small">
            Average per woman. Costs are discounted at{" "}
            {formatPercent(result.settings.economics.cost_discount_rate)} per
            year; <Term id="lifeYears">life-years</Term> and{" "}
            <Term id="qaly">quality-adjusted life-years (QALYs)</Term> at{" "}
            {formatPercent(result.settings.economics.health_discount_rate)} per
            year, from simulation entry. Add strategies to an experiment to
            compare them.
          </p>
          <div className="single-stats">
            <Stat
              label="Cost per woman"
              value={formatCurrency(row?.cost, { digits: 2 })}
            />
            <Stat
              label={<Term id="qaly">QALYs per woman</Term>}
              value={formatNumber(row?.qaly, 4)}
            />
            <Stat
              label={<Term id="lifeYears">Life-years per woman</Term>}
              value={formatNumber(row?.life_years, 4)}
            />
            <Stat
              label="Breast cancer deaths"
              value={formatNumber(clin?.cancer_deaths, 1)}
              hint={`Average per group of ${formatNumber(result.settings.population.cohort_n, 0)} women`}
            />
          </div>
        </section>
        <p className="muted small">
          Clinical outcomes, costs and diagnostics are in the other tabs.
        </p>
      </div>
    );
  }

  return (
    <div className="stack">
      <section className="headline-card">
        <div className="headline-top">
          <WtpControl ctx={ctx} />
        </div>
        {nmb.length === 0 ? (
          <p className="headline">
            Net monetary benefit is unavailable for this run.
          </p>
        ) : bestBeatsReference ? (
          <>
            <p className="headline">
              At {threshold}, {name(String(best.strategy))} gives the most
              value.
            </p>
            <p className="headline-figure">
              {formatCurrency(best.incremental_nmb, { signed: true })}
              <span>
                {" "}
                per woman in <Term id="nmb">net monetary benefit</Term>,
                compared with {labels[reference]}
              </span>
            </p>
            <p className="muted small">
              {typeof best.incremental_nmb_ci_lower === "number" && (
                <>
                  {confidence} replication interval{" "}
                  <Interval
                    low={best.incremental_nmb_ci_lower}
                    high={best.incremental_nmb_ci_upper}
                    money
                  />
                  . Intervals describe simulation precision.{" "}
                </>
              )}
              Results depend on the selected assumptions.
            </p>
          </>
        ) : (
          <>
            <p className="headline">
              At {threshold}, no strategy gives more value than the baseline,{" "}
              {name(reference)}.
            </p>
            <p className="muted small">
              Every alternative has a lower{" "}
              <Term id="nmb">net monetary benefit</Term>. Results depend on the
              selected assumptions.
            </p>
          </>
        )}
      </section>

      <section className="stack-tight">
        <div className="section-bar">
          <h2>
            Each strategy compared with the <Term id="baseline">baseline</Term>,{" "}
            {labels[reference]}
          </h2>
          <Segmented
            size="sm"
            label="Comparison view"
            value={view}
            onChange={setView}
            options={[
              { value: "cards", label: "Cards" },
              { value: "table", label: "Table" },
            ]}
          />
        </div>
        {view === "cards" ? (
          <div className="stat-grid">
            {others.map((s) => {
              const inc = incremental[s];
              const value = nmbBy[s]?.incremental_nmb;
              return (
                <article className="stat-card" key={s}>
                  {name(s)}
                  <div className="stat-value">
                    <span
                      className={
                        typeof value === "number" && value < 0 ? "negative" : ""
                      }
                    >
                      {formatCurrency(value, { signed: true })}
                    </span>
                    <small>
                      <Term id="nmb">value</Term> per woman at{" "}
                      {formatCompactCurrency(wtp)} per QALY
                    </small>
                  </div>
                  <dl className="stat-details">
                    <div>
                      <dt>Cost</dt>
                      <dd>{formatCostChange(inc?.incremental_cost, 2)}</dd>
                    </div>
                    <div>
                      <dt>Health</dt>
                      <dd>
                        {formatHealthyDays(inc?.incremental_qaly)} in full
                        health
                        <small className="muted">
                          {" "}
                          {formatSigned(inc?.incremental_qaly, 5)} QALYs
                        </small>
                      </dd>
                    </div>
                    <div>
                      <dt>Verdict</dt>
                      <dd>
                        <Icer row={inc} />
                      </dd>
                    </div>
                  </dl>
                </article>
              );
            })}
          </div>
        ) : (
          <div className="card">
            <p className="muted small table-note">
              Per woman. Costs discounted at{" "}
              {formatPercent(result.settings.economics.cost_discount_rate)} per
              year; life-years and quality-adjusted life-years (QALYs) at{" "}
              {formatPercent(result.settings.economics.health_discount_rate)}{" "}
              per year, from simulation entry.
            </p>
            <DataTable
              rows={ctx.included.map((s) => ({ strategy: s }))}
              caption="Per-woman outcomes by strategy"
              columns={
                [
                  {
                    key: "strategy",
                    label: "Strategy",
                    render: (r) => (
                      <StrategyName
                        label={labels[String(r.strategy)]}
                        color={colors[String(r.strategy)]}
                        badge={
                          r.strategy === reference ? (
                            <Badge>Baseline</Badge>
                          ) : undefined
                        }
                      />
                    ),
                  },
                  {
                    key: "cost",
                    label: "Cost",
                    align: "right",
                    render: (r) =>
                      formatCurrency(summary[String(r.strategy)]?.cost, {
                        digits: 2,
                      }),
                  },
                  {
                    key: "qaly",
                    label: "QALYs",
                    align: "right",
                    render: (r) =>
                      formatNumber(summary[String(r.strategy)]?.qaly, 4),
                  },
                  {
                    key: "life_years",
                    label: <Term id="lifeYears">Life-years</Term>,
                    align: "right",
                    render: (r) =>
                      formatNumber(summary[String(r.strategy)]?.life_years, 4),
                  },
                  {
                    key: "dc",
                    label: "Δ Cost",
                    align: "right",
                    render: (r) =>
                      r.strategy === reference
                        ? "—"
                        : formatCurrency(
                            incremental[String(r.strategy)]?.incremental_cost,
                            { signed: true, digits: 2 },
                          ),
                  },
                  {
                    key: "dq",
                    label: "Δ QALYs",
                    align: "right",
                    render: (r) =>
                      r.strategy === reference
                        ? "—"
                        : formatSigned(
                            incremental[String(r.strategy)]?.incremental_qaly,
                            5,
                          ),
                  },
                  {
                    key: "icer",
                    label: "ICER",
                    align: "right",
                    render: (r) =>
                      r.strategy === reference ? (
                        "Baseline"
                      ) : (
                        <Icer row={incremental[String(r.strategy)]} />
                      ),
                  },
                ] satisfies Column[]
              }
            />
          </div>
        )}
      </section>

      {ceac.length > 0 && (
        <section className="card">
          <div className="card-heading">
            <h2>How sure is the ranking?</h2>
          </div>
          <p className="muted small chart-intro">
            For each value of a QALY, the share of{" "}
            <Term id="psa">price scenarios</Term> in which each strategy gives
            the most value. Only screening and prediction prices vary; clinical
            results stay fixed.
          </p>
          <Chart
            label="Cost-effectiveness acceptability curves"
            spec={ceacChart}
          />
        </section>
      )}
    </div>
  );
}

function Stat({
  label,
  value,
  hint,
}: {
  label: ReactNode;
  value: ReactNode;
  hint?: string;
}) {
  return (
    <div className="single-stat">
      <span className="single-stat-label">{label}</span>
      <strong>{value}</strong>
      {hint && <small className="muted">{hint}</small>}
    </div>
  );
}

const CLINICAL: [string, string][] = [
  ["screens", "Screens"],
  ["false_positive", "False positives"],
  ["diagnoses", "Diagnoses"],
  ["screen_detected", "Screen detected"],
  ["symptomatic", "Symptomatic"],
  ["diagnosed_in_situ", "Diagnosed in situ"],
  ["diagnosed_localized", "Diagnosed localized"],
  ["diagnosed_regional", "Diagnosed regional"],
  ["diagnosed_distant", "Diagnosed distant"],
  ["cured", "Cured"],
  ["cancer_deaths", "Breast cancer deaths"],
  ["other_deaths", "Other-cause deaths"],
];

function Clinical({ ctx }: { ctx: Context }) {
  const { result, labels, colors, reference } = ctx;
  const rows = byStrategy(result.tables.clinical_summary);
  const strategies = ctx.included.filter((s) => rows[s]);
  const outcomes = CLINICAL.filter(([key]) =>
    strategies.some((s) => typeof rows[s]?.[key] === "number"),
  );
  if (!strategies.length)
    return (
      <p className="muted">Clinical summaries were not saved for this run.</p>
    );
  return (
    <section className="card">
      <div className="card-heading">
        <h2>Health outcomes</h2>
        <span className="muted small">
          Average counts per replication of{" "}
          {formatNumber(result.settings.population.cohort_n, 0)} women ·
          differences versus {labels[reference]}
        </span>
      </div>
      <div className="table-wrap">
        <table className="table clinical-table">
          <thead>
            <tr>
              <th>Outcome</th>
              {strategies.map((s) => (
                <th key={s} className="num">
                  <StrategyName label={labels[s] ?? s} color={colors[s]} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {outcomes.map(([key, label]) => (
              <tr key={key}>
                <td>{label}</td>
                {strategies.map((s) => {
                  const v = rows[s]?.[key];
                  const base = rows[reference]?.[key];
                  const delta =
                    typeof v === "number" &&
                    typeof base === "number" &&
                    s !== reference
                      ? v - base
                      : null;
                  return (
                    <td key={s} className="num">
                      {formatNumber(v, 1)}
                      {delta != null && (
                        <span
                          className={`delta ${delta === 0 ? "" : delta > 0 ? "up" : "down"}`}
                        >
                          {formatSigned(delta, 1)}
                        </span>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Economics({ ctx, identity }: { ctx: Context; identity: Identity }) {
  const { result, labels, colors, reference, wtp } = ctx;
  const frontier = (result.tables.frontier ?? []).filter((r) =>
    ctx.included.includes(String(r.strategy)),
  );
  const incremental = (result.tables.incremental_outcomes ?? []).filter((r) =>
    ctx.included.includes(String(r.strategy)),
  );
  const confidence = formatPercent(result.settings.economics.confidence_level);
  const planeChart = useMemo(
    () => planeSpec(frontier, reference, identity, wtp),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result, reference, identity, wtp],
  );
  return (
    <div className="stack">
      <section className="card">
        <div className="card-heading">
          <h2>Cost-effectiveness plane</h2>
          <WtpControl ctx={ctx} />
        </div>
        <p className="muted small">
          {labels[reference]} sits at the origin (◆). The solid line joins
          efficient strategies; the dashed line marks {formatCurrency(wtp)} per
          QALY — points below it are cost effective at that threshold.
        </p>
        {frontier.length ? (
          <Chart
            label="Incremental cost-effectiveness plane"
            spec={planeChart}
          />
        ) : (
          <p className="muted">Frontier results were not saved.</p>
        )}
      </section>
      <section className="card">
        <div className="card-heading">
          <h2>Compared with {labels[reference]}</h2>
          <span className="muted small">
            {confidence} paired replication intervals
          </span>
        </div>
        <DataTable
          rows={incremental.filter((r) => r.strategy !== reference)}
          labels={labels}
          colors={colors}
          empty="Only the reference strategy is included."
          columns={[
            { key: "strategy", label: "Strategy" },
            {
              key: "incremental_cost",
              label: "Δ Cost / woman",
              align: "right",
              render: (r) => (
                <span className="cell-stack">
                  {formatCurrency(r.incremental_cost, {
                    signed: true,
                    digits: 2,
                  })}
                  <Interval
                    low={r.cost_ci_lower}
                    high={r.cost_ci_upper}
                    money
                  />
                </span>
              ),
            },
            {
              key: "incremental_qaly",
              label: "Δ QALYs / woman",
              align: "right",
              render: (r) => (
                <span className="cell-stack">
                  {formatSigned(r.incremental_qaly, 5)}
                  <Interval
                    low={r.qaly_ci_lower}
                    high={r.qaly_ci_upper}
                    digits={5}
                  />
                </span>
              ),
            },
            {
              key: "icer",
              label: "ICER",
              align: "right",
              render: (r) => <Icer row={r} />,
            },
          ]}
        />
      </section>
      <section className="card">
        <div className="card-heading">
          <h2>Efficiency frontier</h2>
          <span className="muted small">
            Strategies ordered by cost; dominated strategies are excluded from
            sequential ICERs
          </span>
        </div>
        <DataTable
          rows={[...frontier].sort((a, b) => Number(a.cost) - Number(b.cost))}
          labels={labels}
          colors={colors}
          columns={[
            { key: "strategy", label: "Strategy" },
            {
              key: "frontier_status",
              label: "Status",
              render: (r) => humanize(String(r.frontier_status ?? "—")),
            },
            {
              key: "cost",
              label: "Cost / woman",
              align: "right",
              render: (r) => formatCurrency(r.cost, { digits: 2 }),
            },
            {
              key: "qaly",
              label: "QALYs / woman",
              align: "right",
              render: (r) => formatNumber(r.qaly, 4),
            },
            {
              key: "icer",
              label: "Sequential ICER",
              align: "right",
              render: (r) => <Icer row={r} />,
            },
          ]}
        />
      </section>
    </div>
  );
}

function Sensitivity({ ctx }: { ctx: Context }) {
  const { result, labels, colors, wtp } = ctx;
  return (
    <div className="stack">
      <Callout tone="info" compact>
        Each scenario uses paired strategies. These are conditional scenarios,
        not a probability distribution over clinical uncertainty.
      </Callout>
      <section className="card">
        <div className="card-heading">
          <h2>Net monetary benefit by scenario</h2>
          <WtpControl ctx={ctx} />
        </div>
        <DataTable
          rows={(result.tables.sensitivity_nmb ?? []).filter(
            (r) => r.wtp === wtp,
          )}
          labels={labels}
          colors={colors}
          columns={[
            {
              key: "label",
              label: "Scenario",
              render: (r) => String(r.label ?? "—"),
            },
            { key: "strategy", label: "Strategy" },
            {
              key: "incremental_nmb",
              label: "Incremental NMB / woman",
              align: "right",
              render: (r) =>
                formatCurrency(r.incremental_nmb, { signed: true, digits: 2 }),
            },
          ]}
        />
      </section>
      <section className="card">
        <div className="card-heading">
          <h2>Scenario outcomes</h2>
        </div>
        <DataTable
          rows={result.tables.sensitivity ?? []}
          labels={labels}
          colors={colors}
          columns={[
            { key: "area", label: "Area" },
            {
              key: "label",
              label: "Scenario",
              render: (r) => String(r.label ?? "—"),
            },
            {
              key: "status",
              label: "Status",
              render: (r) => <StatusPill status={String(r.status)} />,
            },
            { key: "strategy", label: "Strategy" },
            {
              key: "cost",
              label: "Cost / woman",
              align: "right",
              render: (r) => formatCurrency(r.cost, { digits: 2 }),
            },
            {
              key: "qaly",
              label: "QALYs / woman",
              align: "right",
              render: (r) => formatNumber(r.qaly, 4),
            },
            {
              key: "incremental_cost",
              label: "Δ Cost",
              align: "right",
              render: (r) =>
                formatCurrency(r.incremental_cost, { signed: true, digits: 2 }),
            },
            {
              key: "incremental_qaly",
              label: "Δ QALYs",
              align: "right",
              render: (r) => formatSigned(r.incremental_qaly, 5),
            },
          ]}
        />
      </section>
    </div>
  );
}

function Diagnostics({ ctx }: { ctx: Context }) {
  const { result } = ctx;
  const s = result.settings;
  const modelLabels = Object.fromEntries(
    Object.entries(s.models).map(([id, m]) => [id, m.definition.label]),
  );
  const json = JSON.stringify(
    { settings: s, provenance: result.provenance },
    null,
    2,
  );
  return (
    <div className="stack">
      <section className="card">
        <div className="card-heading">
          <h2>Reproducibility</h2>
        </div>
        <dl className="detail-grid">
          <div>
            <dt>Seed</dt>
            <dd>{s.execution.seed}</dd>
          </div>
          <div>
            <dt>Storage</dt>
            <dd>{humanize(String(result.storage.mode ?? "—"))}</dd>
          </div>
          <div>
            <dt>Evaluation women</dt>
            <dd>
              {formatNumber(
                s.population.cohort_n * s.population.replications,
                0,
              )}
            </dd>
          </div>
          <div>
            <dt>Replications</dt>
            <dd>{s.population.replications}</dd>
          </div>
          <div>
            <dt>Prediction horizon</dt>
            <dd>{s.prediction.horizon_years} years</dd>
          </div>
          <div>
            <dt>Price draws</dt>
            <dd>
              {s.analyses.includes("valuation_psa")
                ? s.psa.draws
                : "Not requested"}
            </dd>
          </div>
        </dl>
        <details className="disclosure">
          <summary>Resolved settings and provenance</summary>
          <div className="code-block">
            <CopyButton text={json} />
            <pre>{json}</pre>
          </div>
        </details>
      </section>
      <section className="card">
        <div className="card-heading">
          <h2>Stages</h2>
        </div>
        <ul className="stage-list">
          {Object.entries(result.statuses).map(([name, status]) => (
            <li key={name}>
              <span>{humanize(name)}</span>
              <StatusPill status={status.status} />
              {status.reason && (
                <small className="muted">{status.reason}</small>
              )}
            </li>
          ))}
        </ul>
      </section>
      <section className="card">
        <div className="card-heading">
          <h2>Clinical calibration and validation</h2>
        </div>
        <div className="check-list">
          {result.scientific_checks.map((check) => {
            const matched = Number(check.matched);
            const total = Number(check.total) || 1;
            return (
              <details className="check" key={String(check.table)}>
                <summary>
                  <span className="check-name">{check.name}</span>
                  <span className="meter" aria-hidden>
                    <span style={{ width: `${(matched / total) * 100}%` }} />
                  </span>
                  <span className="check-count">
                    {check.matched} / {check.total} matched · {check.defined}{" "}
                    defined
                  </span>
                </summary>
                <DataTable
                  dense
                  rows={result.tables[String(check.table)] ?? []}
                  columns={[
                    { key: "age_group", label: "Age" },
                    { key: "stage", label: "Stage" },
                    { key: "density", label: "Density" },
                    { key: "interval", label: "Screening interval" },
                    { key: "cancer_type", label: "Cancer type" },
                    {
                      key: "target",
                      label: "Published / derived target",
                      render: (r) =>
                        formatPercent(r.target ?? r.treated_target),
                    },
                    {
                      key: "achieved",
                      label: "Simulated",
                      render: (r) =>
                        formatPercent(r.achieved ?? r.achieved_survival),
                    },
                    {
                      key: "difference_pp",
                      label: "Difference (percentage points)",
                      render: (r) =>
                        formatNumber(r.difference_pp ?? r.residual_pp, 3),
                    },
                    { key: "target_matched", label: "Target matched" },
                    { key: "calculation_defined", label: "Defined" },
                    { key: "reason", label: "Reason" },
                  ]}
                />
              </details>
            );
          })}
        </div>
        <p className="muted small">
          Mammography targets match within{" "}
          {formatNumber(
            result.settings.detection_calibration.match_tolerance * 100,
            2,
          )}{" "}
          percentage points. “Defined” means a result could be calculated. These
          simulated checks do not establish clinical validity.
        </p>
      </section>
      <section className="card">
        <div className="card-heading">
          <h2>Prediction validation</h2>
          <span className="muted small">
            Independent simulated validation women
          </span>
        </div>
        <p className="muted small">
          Validation is not needed for supplied AUC, supplied ROC or empirical
          scores. C-index models use separate validation women.
        </p>
        <DataTable
          rows={result.tables.validation ?? []}
          columns={[
            {
              key: "model_id",
              label: "Model",
              render: (r) =>
                modelLabels[String(r.model_id)] ?? String(r.model_id),
            },
            {
              key: "target",
              label: "Target",
              align: "right",
              render: (r) => formatNumber(r.target, 3),
            },
            {
              key: "achieved",
              label: "Achieved",
              align: "right",
              render: (r) => formatNumber(r.achieved, 3),
            },
            {
              key: "confidence_interval",
              label: "Simulation interval",
              align: "right",
              render: (r) =>
                Array.isArray(r.confidence_interval)
                  ? (r.confidence_interval as number[])
                      .map((v) => formatNumber(v, 3))
                      .join(" – ")
                  : "—",
            },
          ]}
        />
        <p className="muted small">
          Independent simulated checks do not establish clinical validity or
          retune score construction.
        </p>
      </section>
    </div>
  );
}
