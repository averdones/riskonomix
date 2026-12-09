import { Plus, RotateCcw, Trash2 } from "lucide-react";
import {
  ARRAY_TABLES,
  metaFor,
  optionLabel,
  type ArrayTable,
} from "./lib/fieldMeta";
import { humanize } from "./lib/format";
import { Callout, Field, NumberField, Switch, Tooltip } from "./ui/controls";

export { humanize };

type Schema = Record<string, unknown>;
type Defs = Record<string, Schema>;

export function resolve(schema: Schema, definitions: Defs): Schema {
  return typeof schema.$ref === "string"
    ? (definitions[schema.$ref.split("/").pop()!] ?? {})
    : schema;
}

function initial(schema: Schema, defs: Defs): unknown {
  const s = resolve(schema, defs);
  if ("const" in s) return s.const;
  if ("default" in s) return s.default;
  if (s.type === "object")
    return Object.fromEntries(
      Object.entries((s.properties ?? {}) as Record<string, Schema>)
        .filter(([, v]) => "const" in v || "default" in v)
        .map(([k, v]) => [k, initial(v, defs)]),
    );
  return s.type === "array" ? [] : null;
}

export function sameValue(a: unknown, b: unknown) {
  return JSON.stringify(a) === JSON.stringify(b);
}

/** Number of leaf values that differ between two settings objects. */
export function changedCount(value: unknown, reference: unknown): number {
  if (
    value &&
    reference &&
    typeof value === "object" &&
    typeof reference === "object" &&
    !Array.isArray(value) &&
    !Array.isArray(reference)
  ) {
    const keys = new Set([...Object.keys(value), ...Object.keys(reference)]);
    let n = 0;
    for (const k of keys)
      n += changedCount(
        (value as Record<string, unknown>)[k],
        (reference as Record<string, unknown>)[k],
      );
    return n;
  }
  return sameValue(value, reference) ? 0 : 1;
}

function ResetButton({
  modified,
  reset,
  label,
}: {
  modified: boolean;
  reset?: () => void;
  label: string;
}) {
  if (!modified || !reset) return null;
  return (
    <Tooltip content="Reset to default">
      <button
        type="button"
        className="field-reset"
        aria-label={`Reset ${label} to default`}
        onClick={(e) => {
          e.preventDefault();
          reset();
        }}
      >
        <span className="modified-dot" aria-hidden />
        <RotateCcw size={12} />
      </button>
    </Tooltip>
  );
}

type FieldsProps = {
  value: unknown;
  schema: Schema;
  definitions: Defs;
  change: (v: unknown) => void;
  path?: string;
  notes?: Record<string, string>;
  search?: string;
  /** Default value for modified markers and per-field reset. */
  defaultValue?: unknown;
  hasDefault?: boolean;
  /** Property names not to render, such as a union's discriminator. */
  hidden?: string[];
};

/** Whether a variant schema's discriminator admits the given value. */
function admits(property: Schema | undefined, value: unknown) {
  if (!property || value === undefined) return false;
  if ("const" in property) return property.const === value;
  return Array.isArray(property.enum) && property.enum.includes(value);
}

function matches(path: string, notes: Record<string, string>, search: string) {
  const term = search.trim().toLowerCase();
  if (!term) return true;
  const meta = metaFor(path);
  return `${path} ${humanize(path.split(".").pop() ?? "")} ${meta.label ?? ""} ${notes[path] ?? ""}`
    .toLowerCase()
    .includes(term);
}

export function Fields({
  value,
  schema,
  definitions,
  change,
  path = "",
  notes = {},
  search = "",
  defaultValue,
  hasDefault = defaultValue !== undefined,
  hidden = [],
}: FieldsProps) {
  let s = resolve(schema, definitions);
  const key = path.split(".").pop() ?? "";
  const meta = metaFor(path);
  const discriminator = s.discriminator as
    | { propertyName: string; mapping?: Record<string, string> }
    | undefined;
  if (discriminator?.mapping) {
    // One choice per discriminator value, even when several values share a
    // schema class (e.g. ROC families with no shape parameter).
    const name = discriminator.propertyName;
    const label = meta.label ?? humanize(key);
    const record = (value ?? {}) as Record<string, unknown>;
    const current = String(record[name] ?? "");
    const choices = Object.keys(discriminator.mapping);
    const selectedSchema = resolve(
      { $ref: discriminator.mapping[current] ?? discriminator.mapping[choices[0]] },
      definitions,
    );
    const modified = hasDefault && !sameValue(value, defaultValue);
    const defaults = defaultValue as Record<string, unknown> | undefined;
    return (
      <div className="fields-union">
        <Field
          label={label}
          hint={meta.hint}
          aside={
            <ResetButton
              modified={modified}
              label={label}
              reset={
                hasDefault ? () => change(structuredClone(defaultValue)) : undefined
              }
            />
          }
        >
          <select
            value={current}
            onChange={(e) => {
              const next = e.target.value;
              change({
                ...(initial(
                  { $ref: discriminator.mapping![next] },
                  definitions,
                ) as Record<string, unknown>),
                [name]: next,
              });
            }}
          >
            {choices.map((choice) => (
              <option key={choice} value={choice}>
                {optionLabel(choice)}
              </option>
            ))}
          </select>
        </Field>
        <Fields
          {...{ value, definitions, change, path, notes, search }}
          schema={selectedSchema}
          hidden={[...hidden, name]}
          defaultValue={defaults?.[name] === current ? defaultValue : undefined}
        />
      </div>
    );
  }
  const label = meta.label ?? humanize(key || "Settings");
  const modified = hasDefault && !sameValue(value, defaultValue);
  const reset = hasDefault ? () => change(structuredClone(defaultValue)) : undefined;
  const variants = (s.oneOf ?? s.anyOf) as Schema[] | undefined;
  const optional = Boolean(
    variants?.some((x) => resolve(x, definitions).type === "null"),
  );
  if (variants) {
    const options = variants
      .map((v) => resolve(v, definitions))
      .filter((v) => v.type !== "null");
    const v = value as Record<string, unknown> | null;
    const selected =
      options.find((o) => {
        const p = (o.properties ?? {}) as Record<string, Schema>;
        return (
          admits(p.kind, v?.kind) ||
          admits(p.generator, v?.generator) ||
          (o.type !== "object" && typeof value === o.type)
        );
      }) ??
      options[0] ??
      {};
    if (options.length > 1 && options.some((o) => o.type === "object"))
      return (
        <div className="fields-union">
          <Field
            label={label}
            aside={<ResetButton modified={modified} reset={reset} label={label} />}
          >
            <select
              value={options.indexOf(selected)}
              onChange={(e) =>
                change(initial(options[Number(e.target.value)], definitions))
              }
            >
              {options.map((o, i) => (
                <option key={i} value={i}>
                  {optionLabel(String(o.title ?? i))}
                </option>
              ))}
            </select>
          </Field>
          <Fields
            {...{ value, definitions, change, path, notes, search }}
            schema={selected}
            hidden={[...hidden, "kind", "generator"]}
            defaultValue={
              (defaultValue as Record<string, unknown> | undefined)?.kind ===
                v?.kind ||
              (defaultValue as Record<string, unknown> | undefined)
                ?.generator === v?.generator
                ? defaultValue
                : undefined
            }
          />
        </div>
      );
    const nullable = variants.some((x) => resolve(x, definitions).type === "null");
    if (nullable && (selected.type === "object" || selected.properties))
      // An optional group is either absent or complete; never an empty object.
      return (
        <div className="fields-optional">
          <div className="switch-row switch-row-field">
            <div className="switch-row-text">
              <span className="field-label">
                <span>{label}</span>
                <ResetButton modified={modified} reset={reset} label={label} />
              </span>
              {(notes[path] || meta.hint) && (
                <small className="field-hint">{notes[path] || meta.hint}</small>
              )}
            </div>
            <Switch
              label={label}
              checked={value != null}
              onChange={(on) => change(on ? initial(selected, definitions) : null)}
            />
          </div>
          {value != null && (
            <Fields
              {...{ value, definitions, change, path, notes, search, hidden }}
              schema={selected}
            />
          )}
        </div>
      );
    s = selected;
  }
  const note =
    notes[path] ||
    meta.hint ||
    (typeof s.description === "string" ? s.description : undefined);
  const fixed =
    "const" in s || (s.minimum !== undefined && s.minimum === s.maximum);
  if (s.type === "object" || s.properties) {
    const record = (value ?? {}) as Record<string, unknown>;
    const defaults = (defaultValue ?? undefined) as
      | Record<string, unknown>
      | undefined;
    const tables = ARRAY_TABLES[path] ?? [];
    const tabled = new Set(
      tables.flatMap((t) => [
        ...(t.boundaries ? [t.boundaries] : []),
        ...t.columns.map((c) => c.key),
      ]),
    );
    const showTables = tables.filter((t) =>
      [t.title, ...t.columns.map((c) => `${path}.${c.key}`)].some((p) =>
        matches(p, notes, search),
      ),
    );
    return (
      <div className="schema-fields">
        {Object.entries((s.properties ?? {}) as Record<string, Schema>).map(
          ([name, child]) => {
            if (tabled.has(name) || hidden.includes(name)) return null;
            const p = `${path}.${name}`.replace(/^\./, "");
            const nested = resolve(child, definitions);
            if (
              search &&
              !matches(p, notes, search) &&
              !(nested.properties || nested.oneOf || nested.anyOf)
            )
              return null;
            return (
              <Fields
                key={name}
                value={record[name]}
                schema={child}
                definitions={definitions}
                path={p}
                notes={notes}
                search={search}
                defaultValue={defaults?.[name]}
                hasDefault={defaults !== undefined && name in defaults}
                change={(next) => change({ ...record, [name]: next })}
              />
            );
          },
        )}
        {showTables.map((table) => (
          <ArrayTableEditor
            key={table.title}
            table={table}
            record={record}
            defaults={defaults}
            change={change}
          />
        ))}
      </div>
    );
  }
  const aside = <ResetButton modified={modified} reset={reset} label={label} />;
  if (s.type === "array") {
    const prefix = s.prefixItems as Schema[] | undefined;
    const values = Array.isArray(value)
      ? value
      : prefix
        ? prefix.map((item) => initial(item, definitions))
        : [];
    const items = (
      s.items && typeof s.items === "object" ? s.items : {}
    ) as Schema;
    const numeric = ["number", "integer"].includes(
      String(resolve(items, definitions).type),
    );
    return (
      <div className="field array-field">
        <span className="field-label">
          <span>{label}</span>
          {aside}
        </span>
        {note && <small className="field-hint">{note}</small>}
        <div className="array-values">
          {values.map((entry, index) => (
            <div className="array-entry" key={index}>
              {numeric && !prefix ? (
                <NumberField
                  value={entry as number}
                  label={`${label} ${index + 1}`}
                  unit={meta.unit}
                  onChange={(next) =>
                    change(values.map((old, i) => (i === index ? next : old)))
                  }
                />
              ) : (
                <Fields
                  value={entry}
                  schema={prefix?.[index] ?? items}
                  definitions={definitions}
                  path={`${path}.${index + 1}`}
                  change={(next) =>
                    change(values.map((old, i) => (i === index ? next : old)))
                  }
                />
              )}
              {!prefix && (
                <button
                  className="icon-btn icon-btn-sm"
                  type="button"
                  aria-label={`Remove ${label} ${index + 1}`}
                  onClick={() => change(values.filter((_, i) => i !== index))}
                >
                  <Trash2 size={14} />
                </button>
              )}
            </div>
          ))}
          {!prefix && (
            <button
              type="button"
              className="array-add"
              onClick={() => change([...values, initial(items, definitions)])}
            >
              <Plus size={14} />
              Add value
            </button>
          )}
        </div>
      </div>
    );
  }
  if (fixed)
    return (
      <div className="fixed-field">
        <span className="field-label">{label}</span>
        <span className="fixed-value">
          {`${optionLabel(String(s.const ?? value ?? s.default ?? s.minimum ?? ""))}${meta.unit ? ` ${meta.unit}` : ""} · Fixed assumption`}
        </span>
        {note && <small className="field-hint">{note}</small>}
      </div>
    );
  if (s.type === "boolean")
    return (
      <div className="switch-row switch-row-field">
        <div className="switch-row-text">
          <span className="field-label">
            <span>{label}</span>
            {aside}
          </span>
          {note && <small className="field-hint">{note}</small>}
          {Boolean(value) && meta.warning && (
            <Callout tone="warning" compact>
              {meta.warning}
            </Callout>
          )}
        </div>
        <Switch label={label} checked={Boolean(value)} onChange={change} />
      </div>
    );
  if (Array.isArray(s.enum))
    return (
      <Field label={label} hint={note} aside={aside}>
        <select
          value={String(value ?? "")}
          onChange={(e) => {
            const raw = e.target.value;
            const option = (s.enum as unknown[]).find((v) => String(v) === raw);
            change(option ?? raw);
          }}
        >
          {(s.enum as unknown[]).map((v) => (
            <option key={String(v)} value={String(v)}>
              {optionLabel(String(v))}
            </option>
          ))}
        </select>
        {meta.warning && value === "detailed" && (
          <Callout tone="warning" compact>
            {meta.warning}
          </Callout>
        )}
      </Field>
    );
  const numeric = s.type === "number" || s.type === "integer";
  return (
    <Field label={label} hint={note} aside={aside}>
      {numeric ? (
        <NumberField
          value={value as number | null}
          label={label}
          unit={meta.unit}
          percent={meta.percent}
          integer={s.type === "integer"}
          nullable
          onChange={change}
        />
      ) : (
        <input
          type="text"
          value={value == null ? "" : String(value)}
          onChange={(e) =>
            change(optional && e.target.value === "" ? null : e.target.value)
          }
        />
      )}
    </Field>
  );
}

/** Parallel arrays edited as one table, keeping their lengths aligned. */
function ArrayTableEditor({
  table,
  record,
  defaults,
  change,
}: {
  table: ArrayTable;
  record: Record<string, unknown>;
  defaults?: Record<string, unknown>;
  change: (v: unknown) => void;
}) {
  const keys = [
    ...(table.boundaries ? [table.boundaries] : []),
    ...table.columns.map((c) => c.key),
  ];
  const columns = table.columns.map((c) => ({
    ...c,
    values: (record[c.key] as number[] | undefined) ?? [],
  }));
  const rows = Math.max(...columns.map((c) => c.values.length));
  const labels = table.rowLabels?.(record) ?? [];
  const bounds = table.boundaries
    ? ((record[table.boundaries] as number[] | undefined) ?? [])
    : [];
  const modified =
    defaults !== undefined && keys.some((k) => !sameValue(record[k], defaults[k]));
  const set = (key: string, index: number, v: number | null) =>
    change({
      ...record,
      [key]: ((record[key] as number[]) ?? []).map((old, i) =>
        i === index ? v : old,
      ),
    });
  const addRow = () => {
    const next = { ...record };
    if (table.boundaries)
      next[table.boundaries] = [...bounds, (bounds.at(-1) ?? 0) + 10];
    for (const c of columns) next[c.key] = [...c.values, c.values.at(-1) ?? 0];
    change(next);
  };
  const removeRow = () => {
    const next = { ...record };
    if (table.boundaries) next[table.boundaries] = bounds.slice(0, -1);
    for (const c of columns) next[c.key] = c.values.slice(0, -1);
    change(next);
  };
  return (
    <div className="array-table">
      <div className="array-table-heading">
        <div>
          <span className="field-label">
            <span>{table.title}</span>
            <ResetButton
              modified={modified}
              label={table.title}
              reset={
                defaults
                  ? () =>
                      change({
                        ...record,
                        ...Object.fromEntries(
                          keys.map((k) => [k, structuredClone(defaults[k])]),
                        ),
                      })
                  : undefined
              }
            />
          </span>
          {table.description && (
            <small className="field-hint">{table.description}</small>
          )}
        </div>
        {table.resizable && (
          <div className="inline-actions">
            <button
              type="button"
              className="array-add"
              disabled={rows <= 1}
              onClick={removeRow}
            >
              <Trash2 size={14} />
              Remove last row
            </button>
            <button type="button" className="array-add" onClick={addRow}>
              <Plus size={14} />
              Add row
            </button>
          </div>
        )}
      </div>
      <div className="table-wrap">
        <table className="table table-dense table-edit">
          <thead>
            <tr>
              {labels.length > 0 && <th>{table.boundaries ? "Age" : "Stage"}</th>}
              {table.boundaries && <th className="num">Lower boundary</th>}
              {columns.map((c) => (
                <th key={c.key} className="num">
                  {c.label}
                  {c.unit ? ` (${c.unit})` : ""}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Array.from({ length: rows }, (_, i) => (
              <tr key={i}>
                {labels.length > 0 && <td>{labels[i]}</td>}
                {table.boundaries && (
                  <td className="num">
                    {i === 0 ? (
                      <span className="muted">—</span>
                    ) : (
                      <NumberField
                        value={bounds[i - 1]}
                        label={`${table.title} boundary ${i}`}
                        onChange={(v) => set(table.boundaries!, i - 1, v)}
                      />
                    )}
                  </td>
                )}
                {columns.map((c) => (
                  <td key={c.key} className="num">
                    <NumberField
                      value={c.values[i]}
                      label={`${c.label} ${labels[i] ?? i + 1}`}
                      onChange={(v) => set(c.key, i, v)}
                    />
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
