import { useEffect, useMemo, useState, type ReactNode } from "react";
import { Tabs } from "radix-ui";
import { api, type Results, type Row } from "../api";
import {
  formatCompactCurrency,
  formatCurrency,
  formatHealthyDays,
  formatNumber,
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
import {
  ceacSpec,
  changeSpec,
  nmbSpec,
  planeSpec,
  scenarioSpec,
  stackedSpec,
  type Identity,
} from "./charts";
import {
  LABELS,
  discountSentence,
  formatHealth,
  formatMoney,
  formatPer1000,
  intervalLabel,
  per1000,
  priceUnit,
} from "./vocabulary";

type Context = {
  result: Results;
  labels: Record<string, string>;
  colors: Record<string, string>;
  identity: Identity;
  reference: string;
  included: string[];
  others: string[];
  wtp: number;
  setWtp: (v: number) => void;
  unit: string;
  /** The experiment's own baseline; sensitivity results are saved against it. */
  savedReference: string;
  setReference: (v: string) => void;
};

const byStrategy = (rows: Row[] | undefined) =>
  Object.fromEntries((rows ?? []).map((r) => [String(r.strategy), r]));

const num = (v: unknown) =>
  typeof v === "number" && Number.isFinite(v) ? v : null;

function Icer({ row }: { row?: Row }) {
  if (!row) return <>—</>;
  const phrase = icerPhrase(row);
  if (typeof row.icer === "number") return <>{phrase}</>;
  const reason = row.icer_null_reason ? String(row.icer_null_reason) : "";
  if (!reason) return <>{phrase}</>;
  return (
    <Tooltip content={reason}>
      <span className="with-tooltip">{phrase}</span>
    </Tooltip>
  );
}

function Interval({
  low,
  high,
  money = false,
}: {
  low: unknown;
  high: unknown;
  money?: boolean;
}) {
  if (num(low) == null || num(high) == null) return null;
  const f = (v: unknown) =>
    money ? formatMoney(v, true) : formatHealth(v, true);
  return (
    <span className="interval">
      {f(low)} to {f(high)}
    </span>
  );
}

function Card({
  title,
  aside,
  intro,
  children,
}: {
  title: ReactNode;
  aside?: ReactNode;
  intro?: ReactNode;
  children?: ReactNode;
}) {
  return (
    <section className="card">
      <div className="card-heading">
        <h2>{title}</h2>
        {aside}
      </div>
      {intro && <p className="muted small chart-intro">{intro}</p>}
      {children}
    </section>
  );
}

function Empty({ children }: { children: ReactNode }) {
  return <p className="empty-note muted">{children}</p>;
}

/**
 * A control that keeps its place on every tab. Where it does not affect the
 * tab it stays visible but disabled, with the reason.
 */
function ControlSlot({
  disabledReason,
  children,
}: {
  disabledReason?: string;
  children: ReactNode;
}) {
  return (
    <div
      className="control-slot"
      data-disabled={disabledReason ? "" : undefined}
      title={disabledReason}
    >
      {children}
      {disabledReason && (
        <span className="visually-hidden">{disabledReason}</span>
      )}
    </div>
  );
}

function WtpControl({
  ctx,
  disabled = false,
}: {
  ctx: Context;
  disabled?: boolean;
}) {
  const thresholds = ctx.result.settings.economics.willingness_to_pay;
  const label = (
    <span>
      <Term id="wtp">{LABELS.wtp}</Term>
    </span>
  );
  if (thresholds.length > 10)
    return (
      <label className="inline-select">
        {label}
        <select
          aria-label={LABELS.wtp}
          disabled={disabled}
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
      {label}
      <Segmented
        size="sm"
        disabled={disabled}
        label={LABELS.wtp}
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

function CompareControl({
  ctx,
  disabled = false,
}: {
  ctx: Context;
  disabled?: boolean;
}) {
  return (
    <label className="inline-select">
      <span>
        Compare with (<Term id="baseline">baseline</Term>)
      </span>
      <select
        aria-label="Compare with"
        disabled={disabled}
        value={ctx.reference}
        onChange={(e) => ctx.setReference(e.target.value)}
      >
        {ctx.included.map((s) => (
          <option key={s} value={s}>
            {ctx.labels[s] ?? s}
            {s === ctx.savedReference ? " (experiment baseline)" : ""}
          </option>
        ))}
      </select>
    </label>
  );
}

/** Tables that depend on the comparator; recomputed by the engine on request. */
const COMPARISON_TABLES = [
  "incremental_outcomes",
  "nmb",
  "frontier",
  "replication_outcomes",
] as const;

type Comparison = {
  reference: string;
  tables: Record<string, Row[]>;
};

export function ResultView({
  result: saved,
  runId,
  showDetails,
}: {
  result: Results;
  runId: string;
  showDetails: () => void;
}) {
  const [reference, setReference] = useState(saved.reference);
  const [comparison, setComparison] = useState<Comparison | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);
  useEffect(() => {
    setComparison(null);
    setCompareError(null);
    if (reference === saved.reference) return;
    let current = true;
    api<Comparison>(
      `/runs/${runId}/compare?reference=${encodeURIComponent(reference)}`,
    )
      .then((data) => current && setComparison(data))
      .catch((e: Error) => current && setCompareError(e.message));
    return () => {
      current = false;
    };
  }, [reference, saved.reference, runId]);
  const result = useMemo<Results>(
    () =>
      comparison && comparison.reference === reference
        ? {
            ...saved,
            reference,
            tables: {
              ...saved.tables,
              ...Object.fromEntries(
                COMPARISON_TABLES.map((name) => [
                  name,
                  comparison.tables[name] ?? [],
                ]),
              ),
            },
          }
        : saved,
    [saved, comparison, reference],
  );
  const thresholds = result.settings.economics.willingness_to_pay;

  const [wtp, setWtp] = useState(
    thresholds.find((v) => v === 100000) ??
      thresholds[Math.floor(thresholds.length / 2)] ??
      0,
  );
  const [tab, setTab] = useState("overview");
  const [theme] = useTheme();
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
  const included = strategyOrder(result.settings).filter((s) =>
    result.settings.strategies.includes(s),
  );
  const ctx: Context = {
    result,
    labels: result.labels,
    colors: strategyColors(result.settings),
    identity,
    reference: result.reference,
    included,
    others: included.filter((s) => s !== result.reference),
    wtp,
    setWtp,
    unit: priceUnit(result),
    savedReference: saved.reference,
    setReference,
  };
  const failed = Object.values(result.statuses).some(
    (s) => s.status === "failed",
  );
  return (
    <>
      {failed && (
        <Callout tone="warning" title="Some requested work failed">
          Completed numerical results are kept.{" "}
          <button type="button" className="link-button" onClick={showDetails}>
            See Run details
          </button>
          .
        </Callout>
      )}
      <Tabs.Root value={tab} onValueChange={setTab} className="result-tabs">
        <div className="results-toolbar">
          <Tabs.List className="tabs" aria-label="Result sections">
            <Tabs.Trigger value="overview">Summary</Tabs.Trigger>
            <Tabs.Trigger value="clinical">Health</Tabs.Trigger>
            <Tabs.Trigger value="economics">Costs and value</Tabs.Trigger>
            <Tabs.Trigger value="uncertainty">Uncertainty</Tabs.Trigger>
          </Tabs.List>
          {ctx.included.length > 1 && (
            <div className="results-controls">
              <ControlSlot
                disabledReason={
                  tab === "uncertainty"
                    ? "Acceptability curves don't depend on the baseline; sensitivity analyses use the experiment's baseline."
                    : undefined
                }
              >
                <CompareControl ctx={ctx} disabled={tab === "uncertainty"} />
              </ControlSlot>
              <ControlSlot
                disabledReason={
                  tab === "clinical"
                    ? "Health results don't depend on willingness to pay."
                    : undefined
                }
              >
                <WtpControl ctx={ctx} disabled={tab === "clinical"} />
              </ControlSlot>
            </div>
          )}
        </div>
        <p className="muted small results-note">{discountSentence(result)}</p>
        {compareError && (
          <Callout tone="warning" compact>
            Could not compare with {ctx.labels[reference] ?? reference}:{" "}
            {compareError}
          </Callout>
        )}
        {reference !== saved.reference && !comparison && !compareError && (
          <p className="muted small">
            Comparing with {ctx.labels[reference] ?? reference}…
          </p>
        )}
        <Tabs.Content value="overview" className="tab-panel">
          <Overview ctx={ctx} />
        </Tabs.Content>
        <Tabs.Content value="clinical" className="tab-panel">
          <Clinical ctx={ctx} />
        </Tabs.Content>
        <Tabs.Content value="economics" className="tab-panel">
          <Economics ctx={ctx} />
        </Tabs.Content>
        <Tabs.Content value="uncertainty" className="tab-panel">
          <Uncertainty ctx={ctx} />
        </Tabs.Content>
      </Tabs.Root>
    </>
  );
}

/** Technical details for the Run details panel: settings, checks, provenance. */
export function ResultDetails({ result }: { result: Results }) {
  const included = strategyOrder(result.settings).filter((s) =>
    result.settings.strategies.includes(s),
  );
  const ctx: Context = {
    result,
    labels: result.labels,
    colors: strategyColors(result.settings),
    identity: {
      order: strategyOrder(result.settings),
      labels: result.labels,
      colors: resolvedStrategyColors(result.settings),
    },
    reference: result.reference,
    included,
    others: included.filter((s) => s !== result.reference),
    wtp: 0,
    setWtp: () => {},
    unit: priceUnit(result),
    savedReference: result.reference,
    setReference: () => {},
  };
  return <Diagnostics ctx={ctx} />;
}

function Stat({
  label,
  value,
  hint,
}: {
  label: ReactNode;
  value: ReactNode;
  hint?: ReactNode;
}) {
  return (
    <div className="single-stat">
      <span className="single-stat-label">{label}</span>
      <strong>{value}</strong>
      {hint && <small className="muted">{hint}</small>}
    </div>
  );
}

function Overview({ ctx }: { ctx: Context }) {
  const { result, labels, colors, reference, wtp, others, identity, unit } =
    ctx;
  const [view, setView] = useState<"cards" | "table">("table");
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
  const frontier = (result.tables.frontier ?? []).filter((r) =>
    ctx.included.includes(String(r.strategy)),
  );
  const cloud = useMemo(
    () =>
      (result.tables.replication_outcomes ?? [])
        .filter(
          (r) =>
            r.strategy !== reference &&
            ctx.included.includes(String(r.strategy)) &&
            num(r.incremental_qaly) != null &&
            num(r.incremental_cost) != null,
        )
        .map((r) => ({
          strategy: String(r.strategy),
          dq: Number(r.incremental_qaly),
          dc: Number(r.incremental_cost),
        })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result, reference],
  );
  const planeChart = useMemo(
    () => planeSpec(frontier, reference, identity, wtp, unit, cloud),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result, reference, identity, wtp, cloud],
  );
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
          <div className="single-stats">
            <Stat label={LABELS.cost} value={formatMoney(row?.cost)} />
            <Stat
              label={<Term id="qaly">{LABELS.qaly}</Term>}
              value={formatHealth(row?.qaly)}
            />
            <Stat
              label={<Term id="lifeYears">{LABELS.lifeYears}</Term>}
              value={formatHealth(row?.life_years)}
            />
            <Stat
              label="Breast cancer deaths"
              value={formatPer1000(per1000(clin?.cancer_deaths, clin?.women))}
              hint="per 1,000 women"
            />
          </div>
          <p className="muted small">
            Add more strategies to an experiment to compare them.
          </p>
        </section>
      </div>
    );
  }

  return (
    <div className="stack">
      <section className="headline-card">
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
              {formatMoney(best.incremental_nmb, true)}
              <span>
                {" "}
                per woman in <Term id="nmb">net monetary benefit</Term>,
                compared with {labels[reference]}
              </span>
            </p>
            {typeof best.incremental_nmb_ci_lower === "number" && (
              <p className="muted small">
                {intervalLabel(result)}:{" "}
                <Interval
                  low={best.incremental_nmb_ci_lower}
                  high={best.incremental_nmb_ci_upper}
                  money
                />
                . This describes simulation precision, not uncertainty in the
                assumptions.
              </p>
            )}
          </>
        ) : (
          <>
            <p className="headline">
              At {threshold}, no strategy gives more value than the baseline,{" "}
              {name(reference)}.
            </p>
            <p className="muted small">
              Every alternative has a lower{" "}
              <Term id="nmb">net monetary benefit</Term>.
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
              { value: "table", label: "Table" },
              { value: "cards", label: "Cards" },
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
                      {formatMoney(value, true)}
                    </span>
                    <small>
                      <Term id="nmb">net monetary benefit</Term> per woman at{" "}
                      {formatCompactCurrency(wtp)} per QALY
                    </small>
                  </div>
                  <dl className="stat-details">
                    <div>
                      <dt>{LABELS.deltaCost}</dt>
                      <dd>{formatMoney(inc?.incremental_cost, true)}</dd>
                    </div>
                    <div>
                      <dt>
                        <Term id="qaly">{LABELS.deltaQaly}</Term>
                      </dt>
                      <dd>
                        {formatHealth(inc?.incremental_qaly, true)}
                        <small className="muted">
                          {" "}
                          ({formatHealthyDays(inc?.incremental_qaly)} in full
                          health)
                        </small>
                      </dd>
                    </div>
                    <div>
                      <dt>
                        <Term id="icer">Cost per QALY gained</Term>
                      </dt>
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
            <OutcomeTable ctx={ctx} />
          </div>
        )}
      </section>

      <Card
        title="Extra cost and health gained"
        intro={
          <>
            The <Term id="plane">cost-effectiveness plane</Term>. Each point is
            a strategy compared with {labels[reference]} at the centre: further
            right means more QALYs, higher means more cost. Strategies below the
            dashed line are worth their cost at {threshold}.
          </>
        }
      >
        {frontier.length ? (
          <>
            <Chart label="Cost-effectiveness plane" spec={planeChart} />
            <ul className="plane-legend" aria-label="Plane legend">
              <li>
                <span className="key key-diamond" /> {labels[reference]}{" "}
                (baseline)
              </li>
              <li>
                <span className="key key-dot" /> Strategy average
              </li>
              <li>
                <span className="key key-ring" /> Each replication
              </li>
              <li>
                <span className="key key-solid" /> Efficient strategies
              </li>
              <li>
                <span className="key key-dashed" /> {threshold}
              </li>
            </ul>
          </>
        ) : (
          <Empty>Cost-effectiveness results were not saved for this run.</Empty>
        )}
      </Card>
    </div>
  );
}

/** Per-woman costs and health for every strategy, with differences. */
function OutcomeTable({ ctx }: { ctx: Context }) {
  const { result, labels, colors, reference } = ctx;
  const summary = byStrategy(result.tables.summary);
  const incremental = byStrategy(result.tables.incremental_outcomes);
  const columns: Column[] = [
    {
      key: "strategy",
      label: "Strategy",
      render: (r) => (
        <StrategyName
          label={labels[String(r.strategy)]}
          color={colors[String(r.strategy)]}
          badge={r.strategy === reference ? <Badge>Baseline</Badge> : undefined}
        />
      ),
    },
    {
      key: "cost",
      label: LABELS.cost,
      align: "right",
      render: (r) => formatMoney(summary[String(r.strategy)]?.cost),
    },
    {
      key: "qaly",
      label: <Term id="qaly">{LABELS.qaly}</Term>,
      align: "right",
      render: (r) => formatHealth(summary[String(r.strategy)]?.qaly),
    },
    {
      key: "life_years",
      label: <Term id="lifeYears">{LABELS.lifeYears}</Term>,
      align: "right",
      render: (r) => formatHealth(summary[String(r.strategy)]?.life_years),
    },
    {
      key: "dc",
      label: LABELS.deltaCost,
      align: "right",
      render: (r) =>
        r.strategy === reference
          ? "—"
          : formatMoney(
              incremental[String(r.strategy)]?.incremental_cost,
              true,
            ),
    },
    {
      key: "dq",
      label: LABELS.deltaQaly,
      align: "right",
      render: (r) =>
        r.strategy === reference
          ? "—"
          : formatHealth(
              incremental[String(r.strategy)]?.incremental_qaly,
              true,
            ),
    },
    {
      key: "icer",
      label: <Term id="icer">{LABELS.icer}</Term>,
      align: "right",
      render: (r) =>
        r.strategy === reference ? (
          "Baseline"
        ) : (
          <Icer row={incremental[String(r.strategy)]} />
        ),
    },
  ];
  return (
    <DataTable
      rows={ctx.included.map((s) => ({ strategy: s }))}
      caption="Costs and health per woman by strategy"
      columns={columns}
    />
  );
}

const CLINICAL: [string, string][] = [
  ["screens", "Screening mammograms"],
  ["false_positive", "False-positive screens"],
  ["diagnoses", "Breast cancers diagnosed"],
  ["screen_detected", "Found by screening"],
  ["symptomatic", "Found by symptoms"],
  ["diagnosed_in_situ", "Diagnosed in situ"],
  ["diagnosed_localized", "Diagnosed localized"],
  ["diagnosed_regional", "Diagnosed regional"],
  ["diagnosed_distant", "Diagnosed distant"],
  ["cured", "Cured by treatment"],
  ["cancer_deaths", "Breast cancer deaths"],
  ["other_deaths", "Deaths from other causes"],
];

const CHANGES = [
  "screens",
  "false_positive",
  "screen_detected",
  "diagnosed_distant",
  "cancer_deaths",
];

const STAGES: [string, string][] = [
  ["diagnosed_in_situ", "In situ"],
  ["diagnosed_localized", "Localized"],
  ["diagnosed_regional", "Regional"],
  ["diagnosed_distant", "Distant"],
];

function Clinical({ ctx }: { ctx: Context }) {
  const { result, labels, colors, reference, identity, others } = ctx;
  const rows = byStrategy(result.tables.clinical_summary);
  const strategies = ctx.included.filter((s) => rows[s]);
  const rate = (s: string, key: string) =>
    per1000(rows[s]?.[key], rows[s]?.women);
  const outcomes = CLINICAL.filter(([key]) =>
    strategies.some((s) => typeof rows[s]?.[key] === "number"),
  );
  const label = Object.fromEntries(CLINICAL);
  const changes = useMemo(
    () =>
      others.flatMap((s) =>
        CHANGES.flatMap((key) => {
          const a = rate(s, key);
          const b = rate(reference, key);
          return a != null && b != null
            ? [{ strategy: s, outcome: label[key], value: a - b }]
            : [];
        }),
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result, identity],
  );
  const stages = useMemo(
    () =>
      strategies.flatMap((s) =>
        STAGES.flatMap(([key, part]) => {
          const v = rate(s, key);
          return v != null ? [{ strategy: s, part, value: v }] : [];
        }),
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result, identity],
  );
  const bands = useMemo(() => {
    const saved = (result.tables.risk_bands ?? []).filter(
      (r) => r.scenario_id === "baseline" && r.role === "evaluation",
    );
    const count = Math.max(0, ...saved.map((r) => Number(r.band)));
    const parts = Array.from({ length: count }, (_, i) => `Band ${i + 1}`);
    return {
      parts,
      rows: saved.map((r) => ({
        strategy: String(r.strategy),
        part: `Band ${r.band}`,
        value: Number(r.fraction),
        detail: `Every ${formatNumber(r.interval_years, 1)} years`,
      })),
    };
  }, [result]);
  if (!strategies.length)
    return <Empty>Health outcomes were not saved for this run.</Empty>;
  return (
    <div className="stack">
      {changes.length > 0 && (
        <Card
          title="What changes compared with the baseline"
          intro={`Differences per 1,000 women compared with ${labels[reference]}. Each outcome has its own scale.`}
        >
          <div className="change-grid">
            {CHANGES.map((key) => {
              const rows = changes.filter((c) => c.outcome === label[key]);
              return rows.length ? (
                <div key={key} className="change-cell">
                  <h3 className="subheading">{label[key]}</h3>
                  <Chart
                    label={`${label[key]}: change per 1,000 women`}
                    height={60}
                    spec={changeSpec(rows, identity)}
                  />
                </div>
              ) : null;
            })}
          </div>
          <div className="chart-legend">
            {others.map((s) => (
              <StrategyName key={s} label={labels[s] ?? s} color={colors[s]} />
            ))}
          </div>
        </Card>
      )}
      <div className="chart-pair">
        {stages.length > 0 && (
          <Card
            title="Stage at diagnosis"
            intro="Share of diagnosed breast cancers by stage. Earlier stages are lighter."
          >
            <Chart
              label="Stage at diagnosis by strategy"
              height={120}
              spec={stackedSpec(
                stages,
                STAGES.map(([, p]) => p),
                identity,
                {
                  measure: "Share of diagnosed cancers",
                  part: "Stage",
                  value: "Per 1,000 women",
                },
              )}
            />
          </Card>
        )}
        {bands.rows.length > 0 && (
          <Card
            title="Women in each risk band"
            intro="Share of screened women placed in each band. Band 1 holds the lowest risk scores; darker bands are screened more often."
          >
            <Chart
              label="Share of women in each risk band"
              height={120}
              spec={stackedSpec(bands.rows, bands.parts, identity, {
                measure: "Share of women",
                part: "Risk band",
                detail: "Screening",
              })}
            />
          </Card>
        )}
      </div>
      <Card
        title="Health outcomes"
        aside={<span className="muted small">Per 1,000 women</span>}
      >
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
              {outcomes.map(([key, name]) => (
                <tr key={key}>
                  <td>{name}</td>
                  {strategies.map((s) => {
                    const v = rate(s, key);
                    const base = rate(reference, key);
                    const delta =
                      v != null && base != null && s !== reference
                        ? v - base
                        : null;
                    return (
                      <td key={s} className="num">
                        {formatPer1000(v)}
                        {delta != null && (
                          <span
                            className={`delta ${Math.abs(delta) < 0.05 ? "" : delta > 0 ? "up" : "down"}`}
                          >
                            {formatPer1000(delta, true)}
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
        <p className="muted small">
          Small grey figures are differences from {labels[reference]}. Screens
          count examinations, not women.
        </p>
      </Card>
    </div>
  );
}

const FRONTIER_PHRASES: Record<string, string> = {
  efficient: "On the frontier",
  strongly_dominated: "Costs more for less health",
  extendedly_dominated: "Beaten by a mix of other strategies",
  equivalent: "Same cost and health as another strategy",
};

function Economics({ ctx }: { ctx: Context }) {
  const { result, labels, colors, reference, wtp, others, identity, unit } =
    ctx;
  const frontier = (result.tables.frontier ?? []).filter((r) =>
    ctx.included.includes(String(r.strategy)),
  );
  const incremental = (result.tables.incremental_outcomes ?? []).filter(
    (r) =>
      ctx.included.includes(String(r.strategy)) && r.strategy !== reference,
  );
  const thresholds = result.settings.economics.willingness_to_pay;
  const nmbChart = useMemo(
    () =>
      nmbSpec(
        incremental
          .filter(
            (r) =>
              num(r.incremental_qaly) != null &&
              num(r.incremental_cost) != null,
          )
          .map((r) => ({
            strategy: String(r.strategy),
            dq: Number(r.incremental_qaly),
            dc: Number(r.incremental_cost),
          })),
        identity,
        [0, Math.max(...thresholds, 1)],
        wtp,
        unit,
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result, identity, wtp],
  );
  if (others.length === 0)
    return (
      <div className="stack">
        <Card title="Costs and health">
          <OutcomeTable ctx={ctx} />
        </Card>
      </div>
    );
  return (
    <div className="stack">
      <Card
        title={<Term id="nmb">Net monetary benefit by willingness to pay</Term>}
        intro={`Health gained valued at each price per QALY, minus extra cost, compared with ${labels[reference]}. Above zero, a strategy is worth its cost at that value. The dashed line marks ${formatCurrency(wtp)} per QALY.`}
      >
        <Chart
          label="Net monetary benefit by willingness to pay"
          spec={nmbChart}
        />
      </Card>
      <Card
        title={`Compared with ${labels[reference]}`}
        aside={<span className="muted small">{intervalLabel(result)}</span>}
      >
        <DataTable
          rows={incremental}
          labels={labels}
          colors={colors}
          empty="Only the baseline strategy is included."
          columns={[
            { key: "strategy", label: "Strategy" },
            {
              key: "incremental_cost",
              label: LABELS.deltaCost,
              align: "right",
              render: (r) => (
                <span className="cell-stack">
                  {formatMoney(r.incremental_cost, true)}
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
              label: LABELS.deltaQaly,
              align: "right",
              render: (r) => (
                <span className="cell-stack">
                  {formatHealth(r.incremental_qaly, true)}
                  <Interval low={r.qaly_ci_lower} high={r.qaly_ci_upper} />
                </span>
              ),
            },
            {
              key: "incremental_life_years",
              label: LABELS.deltaLifeYears,
              align: "right",
              render: (r) => (
                <span className="cell-stack">
                  {formatHealth(r.incremental_life_years, true)}
                  <Interval
                    low={r.life_years_ci_lower}
                    high={r.life_years_ci_upper}
                  />
                </span>
              ),
            },
            {
              key: "icer",
              label: <Term id="icer">{LABELS.icer}</Term>,
              align: "right",
              render: (r) => <Icer row={r} />,
            },
          ]}
        />
      </Card>
      <Card
        title={<Term id="frontier">Efficiency frontier</Term>}
        intro="Strategies from cheapest to most expensive. Each strategy on the frontier is compared with the next cheaper one on the frontier; strategies off the frontier are not."
      >
        <DataTable
          rows={[...frontier].sort((a, b) => Number(a.cost) - Number(b.cost))}
          labels={labels}
          colors={colors}
          columns={[
            { key: "strategy", label: "Strategy" },
            {
              key: "frontier_status",
              label: "Status",
              render: (r) =>
                FRONTIER_PHRASES[String(r.frontier_status)] ??
                humanize(String(r.frontier_status ?? "—")),
            },
            {
              key: "cost",
              label: LABELS.cost,
              align: "right",
              render: (r) => formatMoney(r.cost),
            },
            {
              key: "qaly",
              label: LABELS.qaly,
              align: "right",
              render: (r) => formatHealth(r.qaly),
            },
            {
              key: "icer",
              label: "Cost per QALY gained, next cheaper on the frontier",
              align: "right",
              render: (r) => <Icer row={r} />,
            },
          ]}
        />
      </Card>
    </div>
  );
}

function Uncertainty({ ctx }: { ctx: Context }) {
  const { result, labels, colors, wtp, others, identity, unit, reference } =
    ctx;
  const s = result.settings;
  const psaStatus = result.statuses.valuation_psa;
  const ceac = (result.tables.ceac ?? []).filter((r) =>
    ctx.included.includes(String(r.strategy)),
  );
  const ceacChart = useMemo(
    () => ceacSpec(ceac, identity, wtp, unit),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result, identity, wtp],
  );
  const scenarioNmb = (result.tables.sensitivity_nmb ?? []).filter(
    (r) => r.wtp === wtp,
  );
  const scenarioChart = useMemo(
    () =>
      scenarioSpec(
        scenarioNmb
          .filter((r) => num(r.incremental_nmb) != null)
          .map((r) => ({
            scenario: String(r.label ?? r.scenario_id ?? "—"),
            strategy: String(r.strategy),
            value: Number(r.incremental_nmb),
          })),
        identity,
        unit,
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [result, identity, wtp],
  );
  const psaOn = s.analyses.includes("valuation_psa");
  const scenariosOn = s.analyses.includes("sensitivity");
  return (
    <div className="stack">
      <Card
        title="Price uncertainty"
        intro={
          psaOn
            ? `The same simulated women are revalued under ${formatNumber(s.psa.draws, 0)} random sets of screening and risk-assessment prices, shared by all strategies. Clinical results do not change. This is a probabilistic sensitivity analysis of prices only.`
            : undefined
        }
      >
        {!psaOn ? (
          <Empty>
            Price uncertainty was turned off for this run, so there are no{" "}
            <Term id="ceac">acceptability curves</Term>. Turn it on under the
            experiment's analyses to see how certain the ranking is.
          </Empty>
        ) : psaStatus?.status === "failed" ? (
          <Callout tone="warning" compact>
            Price uncertainty failed: {psaStatus.reason}
          </Callout>
        ) : others.length === 0 ? (
          <Empty>Acceptability curves need at least two strategies.</Empty>
        ) : ceac.length === 0 ? (
          <Empty>No acceptability curves were saved for this run.</Empty>
        ) : (
          <>
            <h3 className="subheading">
              <Term id="ceac">Cost-effectiveness acceptability curves</Term>
            </h3>
            <p className="muted small chart-intro">
              For each willingness to pay per QALY, the share of price samples
              in which each strategy gives the most value.
            </p>
            <Chart
              label="Cost-effectiveness acceptability curves"
              spec={ceacChart}
            />
          </>
        )}
      </Card>
      <Card
        title={<Term id="sensitivity">Sensitivity analyses</Term>}
        intro={
          scenariosOn
            ? `Each analysis changes one group of assumptions (disease, treatment, quality of life or model accuracy) and reruns every strategy on the same women. Results are compared with ${labels[ctx.savedReference]}, the experiment's baseline. These are what-if checks, not probabilities.`
            : undefined
        }
      >
        {!scenariosOn ? (
          <Empty>
            Sensitivity analyses were turned off for this run. Turn them on
            under the experiment's analyses to see how results change when
            assumptions change.
          </Empty>
        ) : scenarioNmb.length === 0 ? (
          <Empty>
            No sensitivity analysis results were saved for this run.
          </Empty>
        ) : (
          <>
            <Chart
              label="Net monetary benefit in each sensitivity analysis"
              spec={scenarioChart}
            />
            <details className="disclosure">
              <summary>
                Sensitivity analysis table
                <span>Costs and QALYs per woman in every analysis</span>
              </summary>
              <DataTable
                rows={result.tables.sensitivity ?? []}
                labels={labels}
                colors={colors}
                columns={[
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
                    label: LABELS.cost,
                    align: "right",
                    render: (r) => formatMoney(r.cost),
                  },
                  {
                    key: "qaly",
                    label: LABELS.qaly,
                    align: "right",
                    render: (r) => formatHealth(r.qaly),
                  },
                  {
                    key: "incremental_cost",
                    label: LABELS.deltaCost,
                    align: "right",
                    render: (r) => formatMoney(r.incremental_cost, true),
                  },
                  {
                    key: "incremental_qaly",
                    label: LABELS.deltaQaly,
                    align: "right",
                    render: (r) => formatHealth(r.incremental_qaly, true),
                  },
                ]}
              />
            </details>
          </>
        )}
      </Card>
    </div>
  );
}

function largestDifference(rows: Row[]) {
  const values = rows
    .map((r) => num(r.difference_pp ?? r.residual_pp))
    .filter((v): v is number => v != null)
    .map(Math.abs);
  return values.length ? Math.max(...values) : null;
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
  const validation = result.tables.validation ?? [];
  return (
    <div className="stack">
      <Card title="Run settings">
        <dl className="detail-grid">
          <div>
            <dt>Seed</dt>
            <dd>{s.execution.seed}</dd>
          </div>
          <div>
            <dt>Saved detail</dt>
            <dd>{humanize(String(result.storage.mode ?? "—"))}</dd>
          </div>
          <div>
            <dt>Women screened</dt>
            <dd>
              {formatNumber(
                s.population.cohort_n * s.population.replications,
                0,
              )}{" "}
              ({s.population.replications} replications of{" "}
              {formatNumber(s.population.cohort_n, 0)})
            </dd>
          </div>
          <div>
            <dt>Prediction horizon</dt>
            <dd>{s.prediction.horizon_years} years</dd>
          </div>
          <div>
            <dt>Price uncertainty</dt>
            <dd>
              {s.analyses.includes("valuation_psa")
                ? `${formatNumber(s.psa.draws, 0)} ${LABELS.priceSamples.toLowerCase()}`
                : "Off"}
            </dd>
          </div>
          <div>
            <dt>Sensitivity analyses</dt>
            <dd>{s.analyses.includes("sensitivity") ? "On" : "Off"}</dd>
          </div>
        </dl>
        <details className="disclosure">
          <summary>All settings and provenance</summary>
          <div className="code-block">
            <CopyButton text={json} />
            <pre>{json}</pre>
          </div>
        </details>
      </Card>
      {result.scientific_checks.length > 0 && (
        <Card
          title="Model tuning checks"
          intro="Before screening is simulated, treatment cure rates and mammography sensitivity are tuned so that simulated women reproduce published reference values. Each table compares a reference value with the simulated one. Simulated agreement does not establish clinical validity."
        >
          <div className="check-list">
            {result.scientific_checks.map((check) => {
              const rows = result.tables[String(check.table)] ?? [];
              const largest = largestDifference(rows);
              return (
                <details className="disclosure" key={String(check.table)}>
                  <summary>
                    {check.name}
                    <span>
                      {formatNumber(check.total, 0)} reference values
                      {largest != null
                        ? ` · largest difference ${formatNumber(largest, 2)} percentage points`
                        : ""}
                    </span>
                  </summary>
                  <DataTable
                    dense
                    rows={rows}
                    columns={[
                      { key: "age_group", label: "Age" },
                      { key: "stage", label: "Stage" },
                      { key: "density", label: "Density" },
                      { key: "interval", label: "Screening interval" },
                      { key: "cancer_type", label: "Cancer type" },
                      {
                        key: "target",
                        label: "Reference",
                        render: (r) =>
                          formatPercentValue(r.target ?? r.treated_target),
                      },
                      {
                        key: "achieved",
                        label: "Simulated",
                        render: (r) =>
                          formatPercentValue(r.achieved ?? r.achieved_survival),
                      },
                      {
                        key: "difference_pp",
                        label: "Difference (percentage points)",
                        render: (r) =>
                          formatNumber(r.difference_pp ?? r.residual_pp, 2),
                      },
                      { key: "target_matched", label: "Within tolerance" },
                      { key: "reason", label: "Note" },
                    ]}
                  />
                </details>
              );
            })}
          </div>
          <p className="muted small">
            Mammography values count as within tolerance when they differ by at
            most{" "}
            {formatNumber(s.detection_calibration.match_tolerance * 100, 2)}{" "}
            percentage points. Values outside it are kept and reported as they
            are.
          </p>
        </Card>
      )}
      {validation.length > 0 && (
        <Card
          title="Risk score checks"
          intro="C-index models are checked on separate simulated women. Supplied AUC, ROC curve and empirical models need no such check."
        >
          <DataTable
            rows={validation}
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
                label: "Simulated",
                align: "right",
                render: (r) => formatNumber(r.achieved, 3),
              },
              {
                key: "confidence_interval",
                label: "Interval",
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
        </Card>
      )}
    </div>
  );
}

function formatPercentValue(v: unknown) {
  return typeof v === "number" && Number.isFinite(v)
    ? `${formatNumber(v * 100, 1)}%`
    : "—";
}
