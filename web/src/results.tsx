import { useMemo, useState } from "react";
import type { VisualizationSpec } from "vega-embed";
import { send, formatNumber, type Run, type Results } from "./api";
import { Chart, DataTable, ErrorNote, Field, Icon, Modal } from "./components";
import { humanize } from "./fields";

export function ResultView({
  result,
  run,
  reanalyze,
}: {
  result: Results;
  run: Run;
  reanalyze: (r: Run) => void;
}) {
  const [tab, setTab] = useState("overview");
  const [wtp, setWtp] = useState(
    result.settings.economics.willingness_to_pay[
      Math.floor(result.settings.economics.willingness_to_pay.length / 2)
    ],
  );
  const [reference, setReference] = useState(result.reference);
  const [thresholds, setThresholds] = useState(
    result.settings.economics.willingness_to_pay.join(", "),
  );
  const [confidence, setConfidence] = useState(
    result.settings.economics.confidence_level,
  );
  const [included, setIncluded] = useState(result.settings.strategies);
  const [analysisOpen, setAnalysisOpen] = useState(false);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const summary = result.tables.summary ?? [];
  const nmb = (result.tables.nmb ?? []).filter((r) => r.wtp === wtp);
  const ranked = [...nmb]
    .filter((r) => typeof r.incremental_nmb === "number")
    .sort((a, b) => Number(b.incremental_nmb) - Number(a.incremental_nmb));
  const best = ranked[0];
  const plotRows = (result.tables.ceac ?? []).map((row) => ({
    ...row,
    label: result.labels[String(row.strategy)],
  }));
  const ceac = useMemo<VisualizationSpec>(
    () => ({
      $schema: "https://vega.github.io/schema/vega-lite/v6.json",
      width: "container",
      height: 310,
      data: { values: plotRows },
      mark: { type: "line", strokeWidth: 2.5 },
      encoding: {
        x: {
          field: "wtp",
          type: "quantitative",
          title: "Willingness to pay per QALY (2018 USD)",
          axis: { format: "~s" },
        },
        y: {
          field: "probability_best",
          type: "quantitative",
          title: "Probability cost effective",
          scale: { domain: [0, 1] },
          axis: { format: ".0%" },
        },
        color: {
          field: "label",
          type: "nominal",
          title: null,
          legend: { orient: "bottom" },
        },
        tooltip: [
          { field: "label", title: "Strategy" },
          { field: "wtp", format: ",.0f", title: "WTP / QALY" },
          { field: "probability_best", format: ".1%", title: "Probability" },
        ],
      },
      config: {
        font: "system-ui",
        view: { stroke: null },
        axis: {
          gridColor: "#edf0f4",
          domain: false,
          labelColor: "#697586",
          titleFontWeight: 400,
        },
        range: {
          category: ["#23775f", "#5479bf", "#a96891", "#cf9a51", "#677285"],
        },
      },
    }),
    [result],
  );
  const plane = useMemo<VisualizationSpec>(
    () => ({
      $schema: "https://vega.github.io/schema/vega-lite/v6.json",
      width: "container",
      height: 310,
      data: {
        values: summary.map((row) => ({
          ...row,
          label: result.labels[String(row.strategy)],
        })),
      },
      mark: { type: "point", filled: true, size: 140 },
      encoding: {
        x: {
          field: "qaly",
          type: "quantitative",
          title: "QALYs per woman",
          scale: { zero: false },
        },
        y: {
          field: "cost",
          type: "quantitative",
          title: "Cost per woman (2018 USD)",
          scale: { zero: false },
        },
        color: {
          field: "label",
          type: "nominal",
          title: null,
          legend: { orient: "bottom" },
        },
        tooltip: [
          { field: "label", title: "Strategy" },
          { field: "qaly", format: ".4f", title: "QALYs" },
          { field: "cost", format: ",.2f", title: "Cost" },
        ],
      },
      config: {
        font: "system-ui",
        view: { stroke: null },
        axis: { gridColor: "#edf0f4", domain: false },
        range: { category: ["#23775f", "#5479bf", "#a96891", "#cf9a51"] },
      },
    }),
    [result],
  );
  async function updateComparison() {
    setAnalysisError(null);
    try {
      const values = thresholds.split(",").map((v) => Number(v.trim()));
      if (
        !values.length ||
        values.some((v) => !Number.isFinite(v) || v < 0) ||
        !included.includes(reference)
      )
        throw new Error(
          "Include the reference strategy and enter nonnegative willingness-to-pay thresholds separated by commas.",
        );
      const next = await send<Run>(`/runs/${run.id}/reanalyze`, {
        overrides: {
          reference,
          strategies: included,
          "economics.willingness_to_pay": values,
          "economics.confidence_level": confidence,
        },
      });
      setAnalysisOpen(false);
      reanalyze(next);
    } catch (e) {
      setAnalysisError((e as Error).message);
    }
  }
  return (
    <>
      {Object.entries(result.statuses).some(
        ([, stage]) => stage.status === "failed",
      ) && (
        <div className="error" role="alert">
          Some requested work failed. Completed numerical results are retained;
          see stage diagnostics in Details.
        </div>
      )}
      <div className="results-toolbar">
        <div className="tabs">
          {[
            ["overview", "Overview"],
            ["clinical", "Clinical outcomes"],
            ["economics", "Cost effectiveness"],
            ...(result.settings.analyses.includes("sensitivity")
              ? [["sensitivity", "Sensitivity"]]
              : []),
            ["details", "Details"],
          ].map(([id, label]) => (
            <button
              key={id}
              className={tab === id ? "active" : ""}
              onClick={() => setTab(id)}
            >
              {label}
            </button>
          ))}
        </div>
        <button className="text-button" onClick={() => setAnalysisOpen(true)}>
          Change comparisons
        </button>
      </div>
      {tab === "overview" && (
        <>
          <div className="finding">
            <span className="eyebrow">INCREMENTAL NET MONETARY BENEFIT</span>
            <div className="section-title">
              <h2>
                {best
                  ? result.labels[String(best.strategy)]
                  : "Your results are ready"}
              </h2>
              <Field label="Willingness to pay / QALY">
                <select
                  value={wtp}
                  onChange={(e) => setWtp(Number(e.target.value))}
                >
                  {result.settings.economics.willingness_to_pay.map((v) => (
                    <option key={v} value={v}>
                      ${formatNumber(v, 0)}
                    </option>
                  ))}
                </select>
              </Field>
            </div>
            {best && (
              <p className="finding-value">
                ${formatNumber(best.incremental_nmb)}{" "}
                <span>per woman versus {result.labels[result.reference]}</span>
              </p>
            )}
            <p className="small muted">
              Highest estimated NMB among the included strategies at this
              threshold. Results are conditional on the selected assumptions.
            </p>
          </div>
          <section className="panel">
            <h3>At a glance</h3>
            <DataTable
              rows={summary}
              labels={result.labels}
              columns={[
                ["strategy", "Strategy"],
                ["cost", "Cost / woman"],
                ["qaly", "QALYs / woman"],
                ["life_years", "Life-years / woman"],
              ]}
            />
          </section>
          {result.settings.strategies.length > 1 && plotRows.length > 0 && (
            <section className="panel">
              <h3>How certain is the comparison?</h3>
              <p className="muted small">
                Cost-effectiveness acceptability · screening and prediction
                price uncertainty only.
              </p>
              <Chart spec={ceac} />
            </section>
          )}
        </>
      )}
      {tab === "clinical" && (
        <section className="panel">
          <h3>Clinical outcomes</h3>
          <p className="muted small">
            Average counts per replication of{" "}
            {formatNumber(result.settings.population.cohort_n, 0)} women.
          </p>
          <DataTable
            rows={result.tables.clinical_summary ?? []}
            labels={result.labels}
            columns={[
              ["strategy", "Strategy"],
              ["screens", "Screens"],
              ["diagnoses", "Diagnoses"],
              ["screen_detected", "Screen detected"],
              ["false_positive", "False positives"],
              ["cancer_deaths", "Cancer deaths"],
            ]}
          />
        </section>
      )}
      {tab === "economics" && (
        <>
          <section className="panel">
            <h3>Cost effectiveness</h3>
            <Chart spec={plane} />
          </section>
          <section className="panel">
            <h3>Compared with {result.labels[result.reference]}</h3>
            <DataTable
              rows={result.tables.incremental_outcomes ?? []}
              labels={result.labels}
              columns={[
                ["strategy", "Strategy"],
                ["incremental_cost", "Δ Cost"],
                ["incremental_qaly", "Δ QALYs"],
                ["icer_status", "ICER status"],
                ["icer", "ICER"],
              ]}
            />
            <details className="disclosure">
              <summary>Efficiency frontier</summary>
              <DataTable
                rows={result.tables.frontier ?? []}
                labels={result.labels}
                columns={[
                  ["strategy", "Strategy"],
                  ["frontier_status", "Status"],
                  ["incremental_cost", "Δ Cost"],
                  ["incremental_qaly", "Δ QALYs"],
                  ["icer", "ICER"],
                ]}
              />
            </details>
          </section>
        </>
      )}
      {tab === "sensitivity" && (
        <>
          <section className="panel">
            <h3>Sensitivity scenarios</h3>
            <p className="small muted">
              Saved comparisons across the selected scientific assumptions. Each
              scenario uses paired strategies; these are conditional scenarios,
              not a probability distribution over clinical uncertainty.
            </p>
            <DataTable
              rows={result.tables.sensitivity ?? []}
              labels={result.labels}
              columns={[
                ["area", "Area"],
                ["label", "Scenario"],
                ["status", "Status"],
                ["strategy", "Strategy"],
                ["cost", "Cost / woman"],
                ["qaly", "QALYs / woman"],
                ["incremental_cost", "Δ Cost"],
                ["incremental_qaly", "Δ QALYs"],
              ]}
            />
          </section>
          <section className="panel">
            <h3>Net monetary benefit by scenario</h3>
            <Field label="Willingness to pay / QALY">
              <select
                value={wtp}
                onChange={(e) => setWtp(Number(e.target.value))}
              >
                {result.settings.economics.willingness_to_pay.map((v) => (
                  <option key={v} value={v}>
                    ${formatNumber(v, 0)}
                  </option>
                ))}
              </select>
            </Field>
            <DataTable
              rows={(result.tables.sensitivity_nmb ?? []).filter(
                (r) => r.wtp === wtp,
              )}
              labels={result.labels}
              columns={[
                ["label", "Scenario"],
                ["strategy", "Strategy"],
                ["incremental_nmb", "Incremental NMB"],
              ]}
            />
          </section>
        </>
      )}
      {tab === "details" && (
        <>
          <section className="panel">
            <h3>Reproducibility</h3>
            <div className="detail-grid">
              <div>
                <small>Seed</small>
                <strong>{result.settings.execution.seed}</strong>
              </div>
              <div>
                <small>Storage</small>
                <strong>{humanize(String(result.storage.mode))}</strong>
              </div>
              <div>
                <small>Prediction horizon</small>
                <strong>
                  {result.settings.prediction.horizon_years} years
                </strong>
              </div>
              <div>
                <small>Price draws</small>
                <strong>
                  {result.settings.analyses.includes("valuation_psa")
                    ? result.settings.psa.draws
                    : "Not requested"}
                </strong>
              </div>
            </div>
            <details className="disclosure">
              <summary>Resolved settings and provenance</summary>
              <pre>
                {JSON.stringify(
                  { settings: result.settings, provenance: result.provenance },
                  null,
                  2,
                )}
              </pre>
            </details>
            <details className="disclosure">
              <summary>Stage diagnostics</summary>
              {Object.entries(result.statuses).map(([name, status]) => (
                <p className="small" key={name}>
                  <strong>{humanize(name)}:</strong>{" "}
                  {status.status.replaceAll("_", " ")}
                  {status.reason ? ` · ${status.reason}` : ""}
                </p>
              ))}
            </details>
          </section>
          <section className="panel">
            <h3>Clinical calibration and independent checks</h3>
            {result.scientific_checks.map((check) => (
              <div key={check.table}>
                <p className="small muted">
                  <strong>{check.name}:</strong> {check.matched} / {check.total}{" "}
                  within reporting tolerance; {check.defined} calculations
                  defined.
                </p>
                <details className="disclosure">
                  <summary>{check.name} · inspect retained diagnostics</summary>
                  <DataTable
                    rows={result.tables[String(check.table)] ?? []}
                    columns={[
                      ["age_group", "Age"],
                      ["stage", "Stage"],
                      ["target_matched", "Target matched"],
                      ["calculation_defined", "Defined"],
                      ["reason", "Reason"],
                    ]}
                  />
                </details>
              </div>
            ))}
            <p className="small muted">
              A defined or converged fit need not match its target. These checks
              do not establish clinical validity.
            </p>
          </section>
          <section className="panel">
            <h3>Prediction checks</h3>
            <DataTable
              rows={result.tables.validation ?? []}
              columns={[
                ["model_id", "Model"],
                ["achieved", "Achieved discrimination"],
                ["confidence_interval", "Simulation interval"],
              ]}
            />
            <p className="muted small">
              Independent simulated checks do not establish clinical validity or
              retune score construction.
            </p>
          </section>
        </>
      )}
      <div className="download-row">
        {run.has_report ? (
          <a
            href={`/api/runs/${run.id}/download?kind=report`}
            className="button primary"
          >
            <Icon name="download" />
            Download report
          </a>
        ) : (
          <button
            className="button primary"
            onClick={() =>
              void send<Run>(`/runs/${run.id}/report`, {})
                .then(reanalyze)
                .catch((e) => setAnalysisError(e.message))
            }
          >
            Generate report
          </button>
        )}
        <ErrorNote message={analysisError} />
        <a
          href={`/api/runs/${run.id}/download?kind=tables`}
          className="button secondary"
        >
          Result tables
        </a>
        <a
          href={`/api/runs/${run.id}/download?kind=bundle`}
          className="text-button"
        >
          Reproducibility bundle
        </a>
      </div>
      <p className="small muted footnote">
        Research simulation. Not clinical advice or a validated reproduction of
        CISNET Model W.{" "}
        <a href="/api/guides/methods" target="_blank" rel="noreferrer">
          Methods and limitations
        </a>
      </p>
      <Modal
        open={analysisOpen}
        close={() => setAnalysisOpen(false)}
        title="Change comparisons"
        description="Reuse saved outcomes and price draws. No women are simulated again."
      >
        <div className="dialog-body">
          <Field label="Reference strategy">
            <select
              value={reference}
              onChange={(e) => setReference(e.target.value)}
            >
              {Object.entries(result.labels).map(([id, label]) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </Field>
          <Field
            label="Willingness to pay per QALY (2018 USD)"
            hint="Separate thresholds with commas. CEACs retain the full configured grid."
          >
            <input
              value={thresholds}
              onChange={(e) => setThresholds(e.target.value)}
            />
          </Field>
          <Field
            label="Confidence level"
            hint="Replication intervals describe simulation precision."
          >
            <input
              type="number"
              step="0.01"
              min="0"
              max="1"
              value={confidence}
              onChange={(e) => setConfidence(Number(e.target.value))}
            />
          </Field>
          <div className="field">
            <span>Included strategies</span>
            {Object.entries(result.labels).map(([id, label]) => (
              <label className="checkbox-row" key={id}>
                <input
                  type="checkbox"
                  checked={included.includes(id)}
                  disabled={id === reference}
                  onChange={(e) =>
                    setIncluded(
                      e.target.checked
                        ? [...included, id]
                        : included.filter((v) => v !== id),
                    )
                  }
                />
                {label}
              </label>
            ))}
          </div>
          <p className="muted small">
            This creates a derived result and preserves the original.
          </p>
          <ErrorNote message={analysisError} />
        </div>
        <div className="dialog-footer">
          <button
            className="button primary"
            onClick={() => void updateComparison()}
          >
            Recalculate comparisons
          </button>
        </div>
      </Modal>
    </>
  );
}
