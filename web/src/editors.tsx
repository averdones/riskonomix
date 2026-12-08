import { useEffect, useState } from "react";
import {
  api,
  type Configuration,
  type Catalog,
  type Model,
  type Policy,
  type Input,
  type Row,
} from "./api";
import { DataTable, ErrorNote, Field, Icon, Modal } from "./components";
import { Fields, humanize } from "./fields";
import { methodFor, type Method } from "./models";
import { formatNumber } from "./api";

export function ModelEditor({
  model,
  catalog,
  close,
  save,
}: {
  model: Model;
  catalog: Catalog;
  close: () => void;
  save: (m: Model) => void;
}) {
  const [value, setValue] = useState(structuredClone(model));
  const [error, setError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [uploadPreview, setUploadPreview] = useState<Input | null>(null);
  const method = methodFor(value);
  const capabilities = catalog.capabilities as {
    schema: { $defs: Record<string, Record<string, unknown>> };
  };
  const definitions = capabilities.schema.$defs;
  function switchMethod(method: Method) {
    const next = structuredClone(catalog.model_templates[method]) as Model;
    next.definition.label = value.definition.label;
    next.noise_identity = value.noise_identity;
    next.definition.prediction_horizon_years =
      value.definition.prediction_horizon_years;
    next.definition.evaluation_horizon_years =
      value.definition.evaluation_horizon_years;
    setValue(next);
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
  return (
    <Modal
      open
      title="Prediction model"
      description="Define how scores are constructed. The same scores can drive several screening policies."
      close={close}
    >
      <div className="dialog-body">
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
        <div className="field">
          <span>Score construction</span>
          <div className="method-options">
            {(["auc", "cindex", "roc", "empirical"] as Method[]).map((m) => (
              <button
                key={m}
                className={m === method ? "selected" : ""}
                onClick={() => switchMethod(m)}
              >
                {m === "cindex"
                  ? "C-index"
                  : m === "empirical"
                    ? "Empirical"
                    : m.toUpperCase()}
              </button>
            ))}
          </div>
        </div>
        {"target" in value.definition ? (
          <Field
            label={method === "auc" ? "Target AUC" : "Target C-index"}
            hint="Discrimination is a scenario input. It does not establish clinical validity."
          >
            <input
              type="number"
              step="0.01"
              min="0"
              max="1"
              value={value.definition.target}
              onChange={(e) =>
                setValue({
                  ...value,
                  definition: {
                    ...value.definition,
                    target: Number(e.target.value),
                  },
                } as Model)
              }
            />
          </Field>
        ) : (
          <div className="upload-card">
            <Icon name="file" size={28} />
            <div>
              <strong>
                {method === "roc"
                  ? "Upload a ROC curve"
                  : "Upload score distributions"}
              </strong>
              <p>
                {method === "roc"
                  ? "CSV with fpr,tpr columns and complete curve endpoints."
                  : "CSV with outcome,score,count; conditional sampling also includes age,density."}
              </p>
              <label className="button secondary compact">
                {uploading ? "Checking file…" : "Choose CSV"}
                <input
                  className="visually-hidden"
                  type="file"
                  accept=".csv,text/csv"
                  disabled={uploading}
                  onChange={(e) => void upload(e.target.files?.[0])}
                />
              </label>
              <small>
                {value.definition.generator === "roc_curve"
                  ? value.definition.curve_path.split("/").pop()
                  : value.definition.generator === "empirical_scores"
                    ? value.definition.scores_path.split("/").pop()
                    : ""}
              </small>
            </div>
          </div>
        )}
        {value.definition.generator === "empirical_scores" &&
          value.definition.sampling === "age_density" && (
            <Field
              label="Age bandwidth (years)"
              hint="Required for conditional empirical sampling; choose and document this assumption."
            >
              <input
                type="number"
                step="any"
                min="0"
                value={value.definition.age_bandwidth_years ?? ""}
                onChange={(e) =>
                  setValue({
                    ...value,
                    definition: {
                      ...value.definition,
                      age_bandwidth_years: Number(e.target.value),
                    },
                  } as Model)
                }
              />
            </Field>
          )}
        {uploadPreview && (
          <details className="disclosure">
            <summary>File validated · {uploadPreview.filename}</summary>
            <DataTable
              rows={uploadPreview.preview}
              columns={uploadPreview.columns.map((c) => [c, humanize(c)])}
            />
            <p className="small muted">
              File structure passed validation. Review source, horizon and
              endpoint assumptions below.
            </p>
          </details>
        )}
        <details className="disclosure">
          <summary>
            Advanced model settings{" "}
            <span>Source, score distribution and construction assumptions</span>
          </summary>
          <Fields
            value={value}
            schema={{ $ref: "#/$defs/ModelSpec" }}
            definitions={definitions}
            change={(v) => setValue(v as Model)}
            path="model"
          />
        </details>
        <ErrorNote message={error} />
      </div>
      <div className="dialog-footer">
        <button className="button secondary" onClick={close}>
          Cancel
        </button>
        <button
          className="button primary"
          disabled={!value.definition.label.trim() || uploading}
          onClick={() => save(value)}
        >
          Save model
        </button>
      </div>
    </Modal>
  );
}

export function PolicyEditor({
  policy,
  conventional,
  close,
  save,
}: {
  policy: Policy;
  conventional: boolean;
  close: () => void;
  save: (p: Policy) => void;
}) {
  const [value, setValue] = useState(structuredClone(policy));
  const s = value.screening;
  const update = (patch: Partial<typeof s>) =>
    setValue({ ...value, screening: { ...s, ...patch } });
  return (
    <Modal
      title={conventional ? "Conventional screening" : "Screening policy"}
      description={
        conventional
          ? "Set the age-based screening schedule used by this comparator."
          : "Use fixed score cutoffs to choose the screening interval for each woman."
      }
      open
      close={close}
    >
      <div className="dialog-body">
        <Field label="Policy name">
          <input
            value={value.label}
            onChange={(e) => setValue({ ...value, label: e.target.value })}
          />
        </Field>
        <div className="form-grid">
          <Field label="Start age (years)">
            <input
              type="number"
              step="0.5"
              value={s.start_age}
              onChange={(e) => update({ start_age: Number(e.target.value) })}
            />
          </Field>
          <Field label="Stop age (years)">
            <input
              type="number"
              step="0.5"
              value={s.stop_age}
              onChange={(e) => update({ stop_age: Number(e.target.value) })}
            />
          </Field>
        </div>
        {conventional ? (
          <Field label="Screen every (years)">
            <input
              type="number"
              step="0.5"
              value={s.conventional_interval_years}
              onChange={(e) =>
                update({ conventional_interval_years: Number(e.target.value) })
              }
            />
          </Field>
        ) : (
          <>
            <Field label="Assign screening bands using">
              <select
                value={s.cutoff_mode}
                onChange={(e) =>
                  update({
                    cutoff_mode: e.target.value as typeof s.cutoff_mode,
                  })
                }
              >
                <option value="percentile">
                  Calibration score percentiles
                </option>
                <option value="hard">Fixed score thresholds</option>
              </select>
            </Field>
            <div className="form-grid">
              {[0, 1].map((i) => (
                <Field
                  key={i}
                  label={`${i === 0 ? "Lower" : "Upper"} ${s.cutoff_mode === "percentile" ? "percentile (0–1)" : "score threshold"}`}
                >
                  <input
                    type="number"
                    step="any"
                    value={
                      (s.cutoff_mode === "percentile"
                        ? s.percentiles
                        : s.hard_cutoffs)[i]
                    }
                    onChange={(e) => {
                      const key =
                        s.cutoff_mode === "percentile"
                          ? "percentiles"
                          : "hard_cutoffs";
                      const values = [...s[key]] as [number, number];
                      values[i] = Number(e.target.value);
                      update({ [key]: values });
                    }}
                  />
                </Field>
              ))}
            </div>
            <div className="policy-bands">
              {["Lower score", "Intermediate score", "Higher score"].map(
                (label, i) => (
                  <Field label={label} hint="Screen every (years)" key={label}>
                    <input
                      type="number"
                      step="0.5"
                      value={s.intervals_years[i]}
                      onChange={(e) => {
                        const values = [...s.intervals_years] as [
                          number,
                          number,
                          number,
                        ];
                        values[i] = Number(e.target.value);
                        update({ intervals_years: values });
                      }}
                    />
                  </Field>
                ),
              )}
            </div>
            <p className="muted small">
              Scores remain fixed at baseline. Percentile thresholds are frozen
              from calibration; equality receives the more intensive band.
            </p>
          </>
        )}
        <p className="muted small">
          Schedules use a six-month grid. Supported ages depend on the selected
          density and detection assumptions.
        </p>
      </div>
      <div className="dialog-footer">
        <button className="button secondary" onClick={close}>
          Cancel
        </button>
        <button className="button primary" onClick={() => save(value)}>
          Save policy
        </button>
      </div>
    </Modal>
  );
}

export function Advanced({
  configuration,
  catalog,
  close,
  save,
  section,
}: {
  configuration: Configuration;
  catalog: Catalog;
  close: () => void;
  save: (c: Configuration) => void;
  section?: string;
}) {
  const [value, setValue] = useState(structuredClone(configuration));
  const [group, setGroup] = useState(section ?? "population");
  const [search, setSearch] = useState("");
  const c = catalog.capabilities as {
    schema: {
      properties: Record<string, Record<string, unknown>>;
      $defs: Record<string, Record<string, unknown>>;
    };
    notes: Record<string, string>;
    limitations: string[];
    derived: string[];
  };
  const groups = [
    "population",
    "prediction",
    "density",
    "disease",
    "detection",
    "clinical_calibration",
    "detection_calibration",
    "treatment",
    "economics",
    "psa",
    "sensitivity",
    "execution",
    "presentation",
  ];
  const record = value as unknown as Record<string, unknown>;
  let groupValue = record[group];
  let groupSchema = c.schema.properties[group];
  if (group === "execution") {
    const definition = c.schema.$defs.Execution;
    const properties = {
      ...(definition.properties as Record<string, unknown>),
    };
    for (const name of ["output_root", "cache_root", "progress"])
      delete properties[name];
    groupSchema = { ...definition, properties };
    groupValue = Object.fromEntries(
      Object.entries(record.execution as Record<string, unknown>).filter(
        ([key]) => key in properties,
      ),
    );
  }
  return (
    <Modal
      title="Advanced settings"
      description="All supported model controls, with their current values and scientific limits."
      open
      close={close}
      wide
    >
      <div className="advanced-layout">
        <aside>
          <input
            className="search"
            type="search"
            placeholder="Find a setting"
            aria-label="Find a setting"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          {groups.map((g) => (
            <button
              key={g}
              onClick={() => {
                setGroup(g);
                setSearch("");
              }}
              className={g === group ? "active" : ""}
            >
              {humanize(g)}
            </button>
          ))}
        </aside>
        <div className="advanced-content">
          <div className="section-title">
            <h3>{humanize(group)}</h3>
            <button
              className="text-button"
              onClick={() =>
                setValue({
                  ...value,
                  [group]: (
                    catalog.defaults as unknown as Record<string, unknown>
                  )[group],
                })
              }
            >
              Reset section
            </button>
          </div>
          <Fields
            value={groupValue}
            schema={groupSchema}
            definitions={c.schema.$defs}
            notes={c.notes}
            path={group}
            search={search}
            change={(v) =>
              setValue({
                ...value,
                [group]:
                  group === "execution"
                    ? { ...value.execution, ...(v as object) }
                    : v,
              })
            }
          />
          <details className="disclosure">
            <summary>Scientific boundaries</summary>
            {c.limitations.map((s) => (
              <p key={s} className="small muted">
                {s}
              </p>
            ))}
            <p className="small muted">
              Derived during preparation: {c.derived.join(", ")}.
            </p>
          </details>
        </div>
      </div>
      <div className="dialog-footer">
        <button className="button secondary" onClick={close}>
          Cancel
        </button>
        <button className="button primary" onClick={() => save(value)}>
          Apply settings
        </button>
      </div>
    </Modal>
  );
}

export function InputsEditor({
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
  const [preview, setPreview] = useState<{
    columns: string[];
    rows: number;
    preview: Row[];
    provenance: unknown;
    replacements: unknown;
  } | null>(null);
  const [directory, setDirectory] = useState(configuration.inputs.directory);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    void api<typeof preview>(
      `/input-tables/${name}?directory=${encodeURIComponent(directory)}`,
    )
      .then(setPreview)
      .catch((e) => setError(e.message));
  }, [name, directory]);
  async function upload(files: FileList | null) {
    if (!files?.length) return;
    setError(null);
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
    }
  }
  return (
    <Modal
      open
      title="Scientific inputs"
      description="Packaged processed tables are the defaults. Replacements must preserve their schemas and internal consistency."
      close={close}
      wide
    >
      <div className="dialog-body">
        <div className="section-title">
          <Field label="Input table">
            <select value={name} onChange={(e) => setName(e.target.value)}>
              {catalog.input_tables.map((n) => (
                <option key={n} value={n}>
                  {humanize(n)}
                </option>
              ))}
            </select>
          </Field>
          <a
            className="button secondary compact"
            href={`/api/input-tables/${name}?download=true&directory=${encodeURIComponent(directory)}`}
          >
            <Icon name="download" />
            Download CSV
          </a>
        </div>
        {preview && (
          <>
            <p className="small muted">
              Showing up to 25 of {formatNumber(preview.rows, 0)} rows ·{" "}
              {directory === "packaged"
                ? "Packaged defaults"
                : "Custom input set"}
            </p>
            <DataTable
              rows={preview.preview}
              columns={preview.columns.map((c) => [c, humanize(c)])}
            />
            <details className="disclosure">
              <summary>Source and provenance</summary>
              <pre>
                {JSON.stringify(
                  {
                    original_source: preview.provenance,
                    replacements: preview.replacements,
                  },
                  null,
                  2,
                )}
              </pre>
            </details>
          </>
        )}
        <div className="input-replace">
          <label className="button secondary">
            Replace tables with CSVs
            <input
              type="file"
              multiple
              className="visually-hidden"
              accept=".csv"
              onChange={(e) => void upload(e.target.files)}
            />
          </label>
          <p className="small muted">
            Use the original filenames. Upload related tables together when
            their values depend on each other. Schema checks do not establish
            scientific validity.
          </p>
        </div>
        <ErrorNote message={error} />
      </div>
      <div className="dialog-footer">
        <button
          className="text-button"
          onClick={() => setDirectory("packaged")}
        >
          Restore packaged inputs
        </button>
        <button
          className="button primary"
          onClick={() =>
            save({
              ...configuration,
              inputs: { ...configuration.inputs, directory },
            })
          }
        >
          Use these inputs
        </button>
      </div>
    </Modal>
  );
}
