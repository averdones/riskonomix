import { useState } from "react";
import { FileCheck2, FileUp } from "lucide-react";
import { api, type Catalog, type Input, type Model } from "../api";
import { FileFormatHelp } from "./FileFormatHelp";
import { ModelAdvanced } from "./ModelAdvanced";
import { methodFor, type Method } from "../models";
import { humanize } from "../lib/format";
import {
  Button,
  ErrorNote,
  Field,
  NumberField,
  Segmented,
  Slider,
} from "../ui/controls";
import { DataTable } from "../ui/data";
import { Sheet } from "../ui/overlays";

const METHODS: { value: Method; label: string; help: string }[] = [
  {
    value: "auc",
    label: "AUC",
    help: "Scores reach a target area under the ROC curve for the prediction horizon.",
  },
  {
    value: "cindex",
    label: "C-index",
    help: "Scores reach a target C-index (concordance with the time to cancer onset). The strength of the signal is fitted on simulated women.",
  },
  {
    value: "roc",
    label: "ROC curve",
    help: "Scores follow a supplied ROC curve uploaded as a CSV file.",
  },
  {
    value: "empirical",
    label: "Empirical",
    help: "Scores are drawn from supplied scores of women with and without cancer, uploaded as a CSV file.",
  },
];

export function ModelSheet({
  model,
  catalog,
  isNew,
  close,
  save,
}: {
  model: Model;
  catalog: Catalog;
  isNew: boolean;
  close: () => void;
  save: (m: Model) => void;
}) {
  const [value, setValue] = useState(structuredClone(model));
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [dragging, setDragging] = useState(false);
  const [uploadPreview, setUploadPreview] = useState<Input | null>(null);
  const method = methodFor(value);
  const definitions = (
    catalog.capabilities as {
      schema: { $defs: Record<string, Record<string, unknown>> };
    }
  ).schema.$defs;
  function switchMethod(next: Method) {
    if (next === method) return;
    const m = structuredClone(catalog.model_templates[next]) as Model;
    m.definition.label = value.definition.label;
    m.noise_identity = value.noise_identity;
    m.prediction_cost = value.prediction_cost;
    m.definition.prediction_horizon_years =
      value.definition.prediction_horizon_years;
    m.definition.evaluation_horizon_years =
      value.definition.evaluation_horizon_years;
    setValue(m);
    setUploadPreview(null);
    setError(null);
  }
  async function upload(file?: File) {
    if (!file) return;
    setUploading(true);
    setError(null);
    try {
      const body = new FormData();
      body.append("file", file);
      const input = await api<Input>(`/inputs?kind=${method}`, {
        method: "POST",
        body,
      });
      setUploadPreview(input);
      const next = structuredClone(value);
      next.origin = "author_supplied";
      if (next.definition.generator === "roc_curve") {
        next.definition.curve_path = input.path;
        next.definition.source.origin = "author_supplied";
        next.definition.source.citation = "unknown";
        next.definition.source.population = "unknown";
      }
      if (next.definition.generator === "empirical_scores") {
        next.definition.scores_path = input.path;
        next.definition.sampling = input.columns.includes("density")
          ? "age_density"
          : "pooled";
        next.definition.age_bandwidth_years = null;
      }
      setValue(next);
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
    } finally {
      setUploading(false);
    }
  }
  const currentFile =
    value.definition.generator === "roc_curve"
      ? value.definition.curve_path.split("/").pop()
      : value.definition.generator === "empirical_scores"
        ? value.definition.scores_path.split("/").pop()
        : "";
  const isCindex = method === "cindex";
  return (
    <Sheet
      open
      close={close}
      width="lg"
      title={isNew ? "New risk model" : "Risk model"}
      description="How each simulated woman's risk score is constructed."
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button
            variant="primary"
            loading={uploading}
            disabled={!value.definition.label.trim() || uploading}
            onClick={() => save(value)}
          >
            Save model
          </Button>
        </>
      }
    >
      <p className="muted small">
        Strategies that use the same model share identical scores. For separate
        scores with the same accuracy, use an independent copy from the model
        menu.
      </p>
      <Field label="Model name">
        <input
          autoFocus
          value={value.definition.label}
          onChange={(e) =>
            setValue({
              ...value,
              definition: { ...value.definition, label: e.target.value },
            })
          }
        />
      </Field>
      <section className="sheet-section">
        <div className="sheet-section-heading">
          <h3>Score construction</h3>
        </div>
        <Segmented
          full
          label="Score construction"
          value={method}
          onChange={switchMethod}
          options={METHODS.filter(
            (m) => m.value in catalog.model_templates,
          ).map((m) => ({ value: m.value, label: m.label }))}
        />
        <p className="muted small">
          {catalog.demo && method === "roc"
            ? "Uses the packaged ROC curve."
            : METHODS.find((m) => m.value === method)?.help}
        </p>
      </section>
      {"target" in value.definition ? (
        <section className="sheet-section">
          <div className="sheet-section-heading">
            <h3>{isCindex ? "Target C-index" : "Target AUC"}</h3>
          </div>
          <div className="slider-with-input">
            <Slider
              label={isCindex ? "Target C-index" : "Target AUC"}
              value={value.definition.target}
              min={0.5}
              max={0.99}
              step={0.01}
              onChange={(target) =>
                setValue({
                  ...value,
                  definition: { ...value.definition, target },
                } as Model)
              }
            />
            <NumberField
              label={isCindex ? "Target C-index value" : "Target AUC value"}
              value={value.definition.target}
              onChange={(target) =>
                target != null &&
                setValue({
                  ...value,
                  definition: { ...value.definition, target },
                } as Model)
              }
            />
          </div>
          <div className="scale-labels" aria-hidden>
            <span>0.50 · chance</span>
            <span>0.99</span>
          </div>
          <p className="muted small">
            Discrimination is a scenario input. It does not establish clinical
            validity.
          </p>
        </section>
      ) : catalog.demo ? null : (
        <section className="sheet-section">
          <div className="sheet-section-heading">
            <h3>{method === "roc" ? "ROC curve" : "Score distributions"}</h3>
          </div>
          <label
            className={`dropzone ${dragging ? "dropzone-active" : ""}`}
            onDragOver={(e) => {
              e.preventDefault();
              setDragging(true);
            }}
            onDragLeave={() => setDragging(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragging(false);
              void upload(e.dataTransfer.files?.[0]);
            }}
          >
            {currentFile && !uploading ? (
              <FileCheck2 size={22} />
            ) : (
              <FileUp size={22} />
            )}
            <strong>
              {uploading
                ? "Checking file…"
                : currentFile
                  ? currentFile
                  : "Drop a CSV file or browse"}
            </strong>
            <span>
              {method === "roc"
                ? "CSV with columns fpr,tpr. See the file format below."
                : "CSV with columns outcome,score,count (and optionally age,density). See the file format below."}
            </span>
            <input
              className="visually-hidden"
              type="file"
              accept=".csv,text/csv"
              disabled={uploading}
              onChange={(e) => void upload(e.target.files?.[0])}
            />
          </label>
          <FileFormatHelp kind={method === "roc" ? "roc" : "empirical"} />
          {uploadPreview && (
            <details className="disclosure" open>
              <summary>File validated · {uploadPreview.filename}</summary>
              <DataTable
                dense
                rows={uploadPreview.preview}
                columns={uploadPreview.columns.map((c) => ({
                  key: c,
                  label: humanize(c),
                }))}
              />
              <p className="muted small">
                The file passed the format checks. Review the time horizon and
                where the data come from under advanced settings.
              </p>
            </details>
          )}
        </section>
      )}
      {value.definition.generator === "empirical_scores" &&
        value.definition.sampling === "age_density" && (
          <Field
            label="Age window"
            hint="Women are matched to supplied scores of the same density and an age within this many years. Required for age/density sampling."
          >
            <NumberField
              unit="years"
              value={value.definition.age_bandwidth_years}
              onChange={(v) =>
                setValue({
                  ...value,
                  definition: { ...value.definition, age_bandwidth_years: v },
                } as Model)
              }
            />
          </Field>
        )}
      <ErrorNote message={error} />
      <details className="disclosure">
        <summary>
          Advanced model settings
          <span>
            Score distribution, time horizon, evidence and random numbers
          </span>
        </summary>
        <ModelAdvanced
          value={value}
          method={method}
          definitions={definitions}
          change={setValue}
        />
      </details>
    </Sheet>
  );
}
