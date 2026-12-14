import { useState } from "react";
import {
  CornerDownRight,
  Download,
  ExternalLink,
  FlaskConical,
  Plus,
  RotateCw,
  Trash2,
} from "lucide-react";
import { api, exportAction, type Configuration, type Run } from "../api";
import { isActive } from "../App";
import { evaluationWomen } from "../lib/configuration";
import {
  formatBytes,
  formatDateTime,
  formatNumber,
  relativeTime,
} from "../lib/format";
import { href, navigate } from "../lib/router";
import {
  EmptyState,
  LinkButton,
  Menu,
  StatusPill,
  Tooltip,
} from "../ui/controls";
import { ConfirmDialog } from "../ui/overlays";

export const runTitle = (r: Run) =>
  String(
    (r.config as Configuration).presentation?.title || "Untitled simulation",
  );

const KIND: Record<string, string> = {
  reanalysis: "Reanalysis",
  report: "Report",
};

export function Runs({
  demo,
  runs,
  refresh,
  reuseSettings: reuse,
  setError,
}: {
  runs: Run[];
  demo: boolean;
  refresh: () => void;
  reuseSettings: (r: Run) => void;
  setError: (message: string) => void;
}) {
  const [deleting, setDeleting] = useState<Run | null>(null);
  const titles = Object.fromEntries(runs.map((r) => [r.id, runTitle(r)]));
  const withChildren = (r: Run): Run[] => [
    r,
    ...runs.filter((c) => c.parent_id === r.id).flatMap(withChildren),
  ];
  const ordered = runs
    .filter((r) => !r.parent_id || !titles[r.parent_id])
    .flatMap(withChildren);
  const active = runs.find(isActive);
  return (
    <div className="runs-page">
      <header className="page-header page-header-row">
        <div>
          <h1>Results</h1>
          <p className="page-subtitle">
            {demo
              ? "These results are temporary. Download any you want to keep."
              : "Every simulation you run, with its results and settings. Everything stays on this computer until you delete it."}
          </p>
        </div>
        <LinkButton
          variant="primary"
          icon={Plus}
          href={href({ name: "builder" })}
        >
          New experiment
        </LinkButton>
      </header>
      {runs.length === 0 ? (
        <div className="card">
          <EmptyState
            icon={FlaskConical}
            title="No results yet"
            action={
              <LinkButton
                variant="primary"
                icon={Plus}
                href={href({ name: "builder" })}
              >
                Set up an experiment
              </LinkButton>
            }
          >
            Simulations you run appear here with their status, results and
            settings.
          </EmptyState>
        </div>
      ) : (
        <div className="card card-flush">
          <div className="table-wrap">
            <table className="table runs-table">
              <thead>
                <tr>
                  <th>Name</th>
                  <th>Status</th>
                  <th className="num">Strategies</th>
                  <th className="num">Women</th>
                  <th>Created</th>
                  <th className="num">Size</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {ordered.map((r) => {
                  const c = r.config as Configuration;
                  const child = Boolean(r.parent_id && titles[r.parent_id]);
                  return (
                    <tr
                      key={r.id}
                      className="clickable"
                      onClick={(e) => {
                        if ((e.target as HTMLElement).closest("button, a"))
                          return;
                        navigate({ name: "run", id: r.id });
                      }}
                    >
                      <td>
                        <a
                          className={`run-name ${child ? "run-child" : ""}`}
                          href={href({ name: "run", id: r.id })}
                          aria-label={`Open run ${runTitle(r)}`}
                        >
                          {child && <CornerDownRight size={14} aria-hidden />}
                          <span>
                            <strong>{runTitle(r)}</strong>
                            {KIND[r.kind] && (
                              <span className="muted small">
                                {" "}
                                · {KIND[r.kind]}
                              </span>
                            )}
                          </span>
                        </a>
                      </td>
                      <td>
                        <StatusPill status={r.status} />
                      </td>
                      <td className="num">{c.strategies?.length ?? "—"}</td>
                      <td className="num">
                        {c.population
                          ? formatNumber(evaluationWomen(c), 0)
                          : "—"}
                      </td>
                      <td>
                        <Tooltip content={formatDateTime(r.created_at)}>
                          <span className="muted">
                            {relativeTime(r.created_at)}
                          </span>
                        </Tooltip>
                      </td>
                      <td className="num muted">{formatBytes(r.bytes)}</td>
                      <td className="row-actions">
                        <Menu
                          label={`Actions for ${runTitle(r)}`}
                          items={[
                            {
                              label: "Open",
                              icon: ExternalLink,
                              href: href({ name: "run", id: r.id }),
                            },
                            {
                              label: "Open as new experiment",
                              icon: RotateCw,
                              onSelect: () => reuse(r),
                            },
                            ...(r.has_report
                              ? [
                                  {
                                    label: "Download report",
                                    icon: Download,
                                    ...exportAction(r.id, "report", setError),
                                  },
                                ]
                              : []),
                            "separator" as const,
                            {
                              label: "Delete run",
                              icon: Trash2,
                              danger: true,
                              disabled: isActive(r),
                              onSelect: () => setDeleting(r),
                            },
                          ]}
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}
      {active && (
        <p className="muted small">
          {demo
            ? "Keep this page open to see when your results are ready. Download them before the session ends."
            : "One job runs at a time. Closing the browser does not stop it."}
        </p>
      )}
      <ConfirmDialog
        open={Boolean(deleting)}
        title="Delete this run?"
        description="This removes the saved run and its report. Independent reanalyses and downloaded copies are unaffected."
        confirm="Delete run"
        cancel="Keep run"
        danger
        onCancel={() => setDeleting(null)}
        onConfirm={() => {
          if (deleting)
            void api(`/runs/${deleting.id}`, { method: "DELETE" })
              .then(() => refresh())
              .catch((e) => setError(e.message));
          setDeleting(null);
        }}
      />
    </div>
  );
}
