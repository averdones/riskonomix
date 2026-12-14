import { useEffect, useState } from "react";
import { Download, FileUp, RotateCcw } from "lucide-react";
import { api, type Catalog, type Configuration, type Row } from "../api";
import { formatNumber, humanize } from "../lib/format";
import {
  Badge,
  Button,
  CopyButton,
  ErrorNote,
  LinkButton,
} from "../ui/controls";
import { DataTable } from "../ui/data";
import { Sheet } from "../ui/overlays";

type Preview = {
  columns: string[];
  rows: number;
  preview: Row[];
  provenance: unknown;
  replacements: unknown;
};

export function InputsSheet({
  configuration,
  catalog,
  close,
  save,
}: {
  configuration: Configuration;
  catalog: Catalog;
  close: () => void;
  save: (c: Configuration) => void;
}) {
  const [name, setName] = useState(catalog.input_tables[0]);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [directory, setDirectory] = useState(configuration.inputs.directory);
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  useEffect(() => {
    setPreview(null);
    void api<Preview>(
      `/input-tables/${name}?directory=${encodeURIComponent(directory)}`,
    )
      .then(setPreview)
      .catch((e) => setError(e.message));
  }, [name, directory]);
  async function upload(files: FileList | null) {
    if (!files?.length) return;
    setError(null);
    setUploading(true);
    const body = new FormData();
    Array.from(files).forEach((f) => body.append("files", f));
    try {
      const result = await api<{ directory: string }>(
        `/input-tables?directory=${encodeURIComponent(directory)}`,
        { method: "POST", body },
      );
      setDirectory(result.directory);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setUploading(false);
    }
  }
  const packaged = directory === "packaged";
  const provenance = JSON.stringify(
    {
      original_source: preview?.provenance,
      replacements: preview?.replacements,
    },
    null,
    2,
  );
  return (
    <Sheet
      open
      close={close}
      width="lg"
      title="Scientific inputs"
      description={
        catalog.demo
          ? "The demo uses the packaged tables shown here."
          : "Packaged processed tables are the defaults. Replacements must keep their schemas and internal consistency."
      }
      footer={
        catalog.demo ? (
          <Button onClick={close}>Done</Button>
        ) : (
          <>
            <Button
              variant="ghost"
              icon={RotateCcw}
              disabled={packaged}
              onClick={() => setDirectory("packaged")}
            >
              Restore packaged inputs
            </Button>
            <span className="spacer" />
            <Button variant="ghost" onClick={close}>
              Cancel
            </Button>
            <Button
              variant="primary"
              onClick={() =>
                save({
                  ...configuration,
                  inputs: { ...configuration.inputs, directory },
                })
              }
            >
              Use these inputs
            </Button>
          </>
        )
      }
    >
      <div className="inputs-layout">
        <nav className="inputs-nav" aria-label="Input tables">
          {catalog.input_tables.map((n) => (
            <button
              key={n}
              className={n === name ? "active" : ""}
              aria-current={n === name ? "true" : undefined}
              onClick={() => setName(n)}
            >
              {humanize(n)}
            </button>
          ))}
        </nav>
        <div className="inputs-content">
          <div className="sheet-section-heading">
            <div>
              <h3>{humanize(name)}</h3>
              <p className="muted small">
                {preview
                  ? `Showing up to 25 of ${formatNumber(preview.rows, 0)} rows`
                  : "Loading…"}
              </p>
            </div>
            <div className="inline-actions">
              <Badge tone={packaged ? "neutral" : "accent"}>
                {packaged ? "Packaged" : "Custom set"}
              </Badge>
              <LinkButton
                size="sm"
                icon={Download}
                href={`/api/input-tables/${name}?download=true&directory=${encodeURIComponent(directory)}`}
              >
                CSV
              </LinkButton>
            </div>
          </div>
          {preview && (
            <>
              <DataTable
                dense
                rows={preview.preview}
                columns={preview.columns.map((c) => ({
                  key: c,
                  label: humanize(c),
                  digits: 6,
                }))}
              />
              <details className="disclosure">
                <summary>Source and provenance</summary>
                <div className="code-block">
                  <CopyButton text={provenance} />
                  <pre>{provenance}</pre>
                </div>
              </details>
            </>
          )}
          {!catalog.demo && (
            <label className="dropzone dropzone-inline">
              <FileUp size={20} />
              <strong>
                {uploading
                  ? "Checking files…"
                  : "Replace tables with CSV files"}
              </strong>
              <span>
                Use the original filenames and upload related tables together.
                Schema checks do not establish scientific validity.
              </span>
              <input
                type="file"
                multiple
                className="visually-hidden"
                accept=".csv"
                disabled={uploading}
                onChange={(e) => void upload(e.target.files)}
              />
            </label>
          )}
          <ErrorNote message={error} />
        </div>
      </div>
    </Sheet>
  );
}
