import { useCallback, useEffect, useState } from "react";
import { Eraser, FolderOpen } from "lucide-react";
import { api, send, type Storage } from "../api";
import { formatBytes } from "../lib/format";
import { href } from "../lib/router";
import { Button, Callout, CopyButton, ErrorNote, LinkButton } from "../ui/controls";
import { ConfirmDialog } from "../ui/overlays";

export function StoragePage({
  version,
  refreshRuns,
}: {
  version: string;
  refreshRuns: () => void;
}) {
  const [storage, setStorage] = useState<Storage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [freed, setFreed] = useState<number | null>(null);
  const load = useCallback(
    () =>
      api<Storage>("/storage")
        .then(setStorage)
        .catch((e) => setError(e.message)),
    [],
  );
  useEffect(() => void load(), [load]);
  const runsBytes = storage
    ? Math.max(0, storage.bytes - storage.input_bytes - storage.cache_bytes)
    : 0;
  const total = storage ? storage.bytes + storage.free_bytes : 1;
  const segments = storage
    ? [
        { label: "Runs", bytes: runsBytes, className: "usage-runs" },
        { label: "Uploaded inputs", bytes: storage.input_bytes, className: "usage-inputs" },
        { label: "Scientific cache", bytes: storage.cache_bytes, className: "usage-cache" },
      ]
    : [];
  return (
    <div className="storage-page">
      <header className="page-header">
        <h1>Storage</h1>
        <p className="page-subtitle">
          Runs, drafts and uploaded inputs live in a folder on your computer,
          outside the browser.
        </p>
      </header>
      <ErrorNote message={error} />
      {!storage ? (
        <p className="muted">Reading storage information…</p>
      ) : (
        <>
          <section className="card">
            <div className="card-heading">
              <FolderOpen size={18} aria-hidden />
              <h2>Data folder</h2>
            </div>
            <div className="path-field">
              <code>{storage.host_path}</code>
              <CopyButton text={storage.host_path} label="Copy path" />
            </div>
            {storage.host_path_resolved ? (
              <p className="muted small">
                Mounted in the container at <code>{storage.container_path}</code>.
                To use another folder, set <code>RISKONOMIX_DATA_DIR</code> before
                starting Compose; existing runs are not moved.
              </p>
            ) : (
              <Callout tone="info" compact>
                This path is relative to the folder containing compose.yaml. Start
                Compose from a shell that provides its working directory to see
                the absolute path.
              </Callout>
            )}
          </section>
          <section className="card">
            <div className="card-heading">
              <h2>Usage</h2>
              <span className="muted small">
                {formatBytes(storage.bytes)} used ·{" "}
                {formatBytes(storage.free_bytes)} available
              </span>
            </div>
            <div className="usage-bar" role="img" aria-label="Storage usage">
              {segments.map((s) => (
                <span
                  key={s.label}
                  className={s.className}
                  style={{ width: `${Math.max((s.bytes / total) * 100, s.bytes ? 0.6 : 0)}%` }}
                />
              ))}
            </div>
            <dl className="usage-legend">
              {segments.map((s) => (
                <div key={s.label}>
                  <dt>
                    <span className={`usage-key ${s.className}`} aria-hidden />
                    {s.label}
                  </dt>
                  <dd>{formatBytes(s.bytes)}</dd>
                </div>
              ))}
              <div>
                <dt>
                  <span className="usage-key usage-free" aria-hidden />
                  Available
                </dt>
                <dd>{formatBytes(storage.free_bytes)}</dd>
              </div>
            </dl>
            <p className="muted small">{storage.retention}</p>
            <div className="inline-actions">
              <LinkButton href={href({ name: "runs" })} size="sm">
                Manage saved runs
              </LinkButton>
              <Button size="sm" variant="ghost" icon={Eraser} onClick={() => setConfirming(true)}>
                Clear unused inputs and cache
              </Button>
            </div>
            {freed != null && (
              <Callout tone="success" compact>
                Freed {formatBytes(freed)}.
              </Callout>
            )}
          </section>
          <p className="muted small about-line">
            Riskonomix {version} · Research simulation · Computation stays on
            this computer.
          </p>
        </>
      )}
      <ConfirmDialog
        open={confirming}
        title="Clear unused files?"
        description="Uploaded inputs that no saved run or draft references, and the scientific cache, are removed. Saved runs are kept."
        confirm="Clear files"
        onCancel={() => setConfirming(false)}
        onConfirm={() => {
          setConfirming(false);
          void send<{ freed_bytes: number }>("/storage/cleanup", {})
            .then((r) => {
              setFreed(r.freed_bytes);
              void load();
              refreshRuns();
            })
            .catch((e) => setError(e.message));
        }}
      />
    </div>
  );
}
