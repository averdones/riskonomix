import { useEffect, useState } from "react";
import {
  ArrowLeft,
  Download,
  FileArchive,
  FileText,
  ListChecks,
  RotateCw,
  SlidersHorizontal,
  Square,
  Table2,
} from "lucide-react";
import { api, send, type Run, type Results } from "../api";
import { Mascot, poseFor } from "../assets/mascot/Mascot";
import { isActive } from "../App";
import { formatDateTime, formatDuration, formatNumber } from "../lib/format";
import { stageCounter } from "../lib/progress";
import { href, navigate } from "../lib/router";
import {
  Button,
  Callout,
  EmptyState,
  ErrorNote,
  Menu,
  StatusPill,
} from "../ui/controls";
import { ResultDetails, ResultView } from "../results/ResultView";
import { Sheet } from "../ui/overlays";
import { ReanalyzeSheet } from "../results/ReanalyzeSheet";
import { runTitle } from "./Runs";

export function RunDetail({
  id,
  runs,
  refreshRuns,
  reuseSettings: reuse,
}: {
  id: string;
  runs: Run[];
  refreshRuns: () => void;
  reuseSettings: (r: Run) => void;
}) {
  const [run, setRun] = useState<Run | null>(
    runs.find((r) => r.id === id) ?? null,
  );
  const [result, setResult] = useState<Results | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reanalyzing, setReanalyzing] = useState(false);
  const [details, setDetails] = useState(false);
  const active = run ? isActive(run) : true;
  const done = Boolean(run && !active && (result || !run.has_results));
  useEffect(() => {
    if (done) return;
    let disposed = false;
    const poll = async () => {
      try {
        const current = await api<Run>(`/runs/${id}`);
        if (disposed) return;
        setRun(current);
        if (!isActive(current)) {
          refreshRuns();
          if (current.has_results) {
            const data = await api<Results>(`/runs/${id}/results`);
            if (!disposed) setResult(data);
          }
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
  }, [id, done, refreshRuns]);

  if (!run)
    return error ? (
      <ErrorNote message={error} />
    ) : (
      <p className="muted">Loading run…</p>
    );
  const parent = run.parent_id
    ? runs.find((r) => r.id === run.parent_id)
    : null;
  const start = async (path: string) => {
    try {
      const next = await send<Run>(path, {});
      refreshRuns();
      navigate({ name: "run", id: next.id });
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <div className="run-page">
      <header className="page-header page-header-row">
        <div>
          <a className="back-link" href={href({ name: "runs" })}>
            <ArrowLeft size={14} /> Results
          </a>
          <h1>{runTitle(run)}</h1>
          <div className="run-meta">
            <StatusPill status={run.status} />
            <span>{formatDateTime(run.created_at)}</span>
            {run.kind === "reanalysis" && (
              <span>
                Reanalysis
                {parent && (
                  <>
                    {" "}
                    of{" "}
                    <a href={href({ name: "run", id: parent.id })}>
                      {runTitle(parent)}
                    </a>
                  </>
                )}
              </span>
            )}
          </div>
        </div>
        <div className="inline-actions header-buttons">
          {!active && (
            <Button icon={ListChecks} onClick={() => setDetails(true)}>
              Run details
            </Button>
          )}
          {result && (
            <Button
              icon={SlidersHorizontal}
              onClick={() => setReanalyzing(true)}
            >
              Reanalyze
            </Button>
          )}
          {run.has_results && !active && (
            <Menu
              label="Export results"
              trigger={
                <Button variant="primary" icon={Download}>
                  Export
                </Button>
              }
              items={[
                run.has_report
                  ? {
                      label: "Download report",
                      icon: FileText,
                      href: `/api/runs/${run.id}/download?kind=report`,
                    }
                  : {
                      label: "Generate report",
                      icon: FileText,
                      onSelect: () => void start(`/runs/${run.id}/report`),
                    },
                {
                  label: "Result tables",
                  icon: Table2,
                  href: `/api/runs/${run.id}/download?kind=tables`,
                },
                {
                  label: "Reproducibility bundle",
                  icon: FileArchive,
                  href: `/api/runs/${run.id}/download?kind=bundle`,
                },
              ]}
            />
          )}
          <Menu
            label="More actions"
            items={[
              {
                label: "Open as new experiment",
                hint: "Copy these settings into the experiment page",
                icon: RotateCw,
                onSelect: () => reuse(run),
              },
            ]}
          />
        </div>
      </header>
      <ErrorNote message={error} onDismiss={() => setError(null)} />
      {!active &&
        run.progress.steps?.length > 0 &&
        (run.status === "completed" ? (
          <CompletedStrip run={run} />
        ) : (
          <Progress run={run} cancel={() => {}} />
        ))}
      {active ? (
        <Progress
          run={run}
          cancel={() =>
            void send<Run>(`/runs/${run.id}/cancel`, {})
              .then(setRun)
              .catch((e) => setError(e.message))
          }
        />
      ) : (
        <>
          {run.error && (
            <Callout
              tone={run.status === "failed" ? "danger" : "warning"}
              title={`Run ${run.status}`}
            >
              <span className="pre-line">{run.error}</span>
            </Callout>
          )}
          {result ? (
            <ResultView
              result={result}
              runId={run.id}
              showDetails={() => setDetails(true)}
            />
          ) : run.has_results ? (
            <p className="muted">Reading saved results…</p>
          ) : (
            <div className="card">
              <EmptyState icon={FileText} title="No results were saved">
                The settings are kept. Use them to adjust the configuration and
                start again.
              </EmptyState>
            </div>
          )}
        </>
      )}
      <Sheet
        open={details}
        close={() => setDetails(false)}
        title="Run details"
        description="Settings, every simulation stage and the model checks for this run."
        width="lg"
      >
        <div className="stack">
          {run.progress.steps?.length > 0 && (
            <section className="card">
              <div className="card-heading">
                <h2>Simulation stages</h2>
              </div>
              <StageList run={run} />
            </section>
          )}
          {result && <ResultDetails result={result} />}
        </div>
      </Sheet>
      {reanalyzing && result && (
        <ReanalyzeSheet
          result={result}
          close={() => setReanalyzing(false)}
          submit={async (overrides) => {
            const next = await send<Run>(`/runs/${run.id}/reanalyze`, {
              overrides,
            });
            setReanalyzing(false);
            refreshRuns();
            navigate({ name: "run", id: next.id });
          }}
        />
      )}
    </div>
  );
}

const STATES: Record<string, string> = {
  waiting: "Waiting",
  running: "Running",
  completed: "Completed",
  reused: "Reused",
  not_needed: "Not needed",
  failed: "Failed",
  cancelled: "Cancelled",
  interrupted: "Interrupted",
};

/** Every stage of a run, in order, with its state. */
export function StageList({ run }: { run: Run }) {
  const p = run.progress;
  return (
    <ol className="progress-steps" aria-label="Simulation stages">
      {p.steps.map((step) => (
        <li key={step.id} data-state={step.state}>
          <span className="progress-step-state">
            {STATES[step.state] ?? step.state}
          </span>
          <div>
            <strong>{step.label}</strong>
            {step.state === "running" && step.detail && (
              <p className="muted small">
                {step.detail}
                {step.total != null
                  ? `: ${formatNumber(step.completed ?? 0, 0)} of ${formatNumber(step.total, 0)} ${step.unit}`
                  : ""}
              </p>
            )}
          </div>
        </li>
      ))}
    </ol>
  );
}

/** A finished run: one line instead of the full stage card. */
function CompletedStrip({ run }: { run: Run }) {
  const took =
    new Date(run.updated_at).getTime() - new Date(run.created_at).getTime();
  const skipped = run.progress.steps.filter(
    (step) => step.state === "not_needed",
  ).length;
  return (
    <section className="completed-strip" aria-label="Run finished">
      <Mascot pose="done" scale={2} />
      <div>
        <strong>Finished</strong>
        <span className="muted small">
          {Number.isFinite(took) && took > 0
            ? `in ${formatDuration(took)} · `
            : ""}
          {run.progress.steps.length - skipped} stages completed
        </span>
      </div>
    </section>
  );
}

function Progress({ run, cancel }: { run: Run; cancel: () => void }) {
  const [now, setNow] = useState(Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  const p = run.progress;
  const active = run.status === "running" || run.status === "cancelling";
  const determinate = typeof p.total === "number" && p.total > 0;
  const fraction = determinate ? Math.min(1, (p.completed ?? 0) / p.total!) : 0;
  const pose = poseFor(run.status, p.steps ?? []);
  const counter = stageCounter(p.steps);
  return (
    <section className="card progress-card" aria-live="polite">
      <div className="progress-heading">
        <div className="progress-title">
          {pose && <Mascot pose={pose} />}
          <div>
            <span className="muted small">
              {active
                ? run.status === "cancelling"
                  ? "Stopping"
                  : "Running"
                : "Simulation stages"}
              {active && (
                <>
                  {" "}
                  · {formatDuration(
                    now - new Date(run.created_at).getTime(),
                  )}{" "}
                  elapsed
                </>
              )}
            </span>
            <h2>{String(p.label || "Preparing your simulation")}</h2>
          </div>
        </div>
        {active && (counter || determinate) && (
          <div className="progress-figures">
            {counter && (
              <span className="progress-stage muted small">
                Stage {counter.current} of {counter.total}
              </span>
            )}
            {determinate && (
              <span className="progress-percent">
                {Math.round(fraction * 100)}%
              </span>
            )}
          </div>
        )}
      </div>
      {active && (
        <div
          className={`progress-track ${determinate ? "" : "indeterminate"}`}
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={determinate ? p.total! : undefined}
          aria-valuenow={determinate ? (p.completed ?? 0) : undefined}
          aria-label="Progress of this stage"
        >
          <span
            style={determinate ? { width: `${fraction * 100}%` } : undefined}
          />
        </div>
      )}
      <StageList run={run} />
      {active && (
        <div className="progress-footer">
          <span className="muted small">
            {determinate
              ? `${formatNumber(p.completed, 0)} of ${formatNumber(p.total, 0)} ${p.unit ?? ""}`
              : "Running locally. You can leave this page and come back later."}
          </span>
          <Button
            icon={Square}
            size="sm"
            disabled={run.status === "cancelling"}
            onClick={cancel}
          >
            {run.status === "cancelling" ? "Stopping…" : "Cancel simulation"}
          </Button>
        </div>
      )}
    </section>
  );
}
