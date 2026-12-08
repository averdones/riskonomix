import { Field, Toggle } from "./components";

type Schema = Record<string, unknown>;
export const humanize = (value: string) =>
  value
    .replaceAll("_", " ")
    .replace(/\b(auc|roc|psa|qaly|wtp)\b/gi, (s) => s.toUpperCase())
    .replace(/^./, (s) => s.toUpperCase());
function resolve(schema: Schema, definitions: Record<string, Schema>): Schema {
  return typeof schema.$ref === "string"
    ? (definitions[schema.$ref.split("/").pop()!] ?? {})
    : schema;
}
function initial(schema: Schema, defs: Record<string, Schema>): unknown {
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
export function Fields({
  value,
  schema,
  definitions,
  change,
  path = "",
  notes = {},
  search = "",
}: {
  value: unknown;
  schema: Schema;
  definitions: Record<string, Schema>;
  change: (v: unknown) => void;
  path?: string;
  notes?: Record<string, string>;
  search?: string;
}) {
  let s = resolve(schema, definitions);
  const variants = (s.oneOf ?? s.anyOf) as Schema[] | undefined;
  if (variants) {
    const options = variants
      .map((v) => resolve(v, definitions))
      .filter((v) => v.type !== "null");
    const v = value as Record<string, unknown> | null;
    const selected =
      options.find((o) => {
        const p = (o.properties ?? {}) as Record<string, Schema>;
        return (
          (p.kind?.const !== undefined && p.kind.const === v?.kind) ||
          (p.generator?.const !== undefined &&
            p.generator.const === v?.generator) ||
          (o.type !== "object" && typeof value === o.type)
        );
      }) ??
      options[0] ??
      {};
    if (options.length > 1 && options.some((o) => o.type === "object"))
      return (
        <div className="fields-union">
          <Field label={humanize(path.split(".").pop() ?? "")}>
            <select
              value={options.indexOf(selected)}
              onChange={(e) =>
                change(initial(options[Number(e.target.value)], definitions))
              }
            >
              {options.map((o, i) => (
                <option key={i} value={i}>
                  {humanize(String(o.title ?? i))}
                </option>
              ))}
            </select>
          </Field>
          <Fields
            {...{ value, definitions, change, path, notes, search }}
            schema={selected}
          />
        </div>
      );
    s = selected;
  }
  const label = humanize(path.split(".").pop() ?? "Settings");
  const note =
    notes[path] ??
    (typeof s.description === "string" ? s.description : undefined);
  const fixed =
    "const" in s || (s.minimum !== undefined && s.minimum === s.maximum);
  if (s.type === "object" || s.properties) {
    const record = (value ?? {}) as Record<string, unknown>;
    return (
      <div className="schema-fields">
        {Object.entries((s.properties ?? {}) as Record<string, Schema>).map(
          ([key, child]) => {
            const p = `${path}.${key}`.replace(/^\./, "");
            if (
              search &&
              !`${p} ${notes[p] ?? ""} ${JSON.stringify(child)}`
                .toLowerCase()
                .includes(search.toLowerCase()) &&
              !child.$ref &&
              !child.properties
            )
              return null;
            return (
              <Fields
                key={key}
                value={record[key]}
                schema={child}
                definitions={definitions}
                path={p}
                notes={notes}
                search={search}
                change={(next) => change({ ...record, [key]: next })}
              />
            );
          },
        )}
      </div>
    );
  }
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
    return (
      <div className="array-field">
        <span className="field-label">{label}</span>
        {note && <small>{note}</small>}
        <div className="array-values">
          {values.map((entry, index) => (
            <div className="array-entry" key={index}>
              <Fields
                value={entry}
                schema={prefix?.[index] ?? items}
                definitions={definitions}
                path={`${path}.${index + 1}`}
                change={(next) =>
                  change(values.map((old, i) => (i === index ? next : old)))
                }
              />
              {!prefix && (
                <button
                  className="text-button"
                  type="button"
                  aria-label={`Remove ${label} ${index + 1}`}
                  onClick={() => change(values.filter((_, i) => i !== index))}
                >
                  Remove
                </button>
              )}
            </div>
          ))}
        </div>
        {!prefix && (
          <button
            type="button"
            className="text-button"
            onClick={() => change([...values, initial(items, definitions)])}
          >
            Add value
          </button>
        )}
      </div>
    );
  }
  if (fixed)
    return (
      <div className="fixed-field">
        <span>{label}</span>
        <span className="fixed-value">
          {String(s.const ?? value)} · Fixed assumption
        </span>
        {note && <small>{note}</small>}
      </div>
    );
  if (s.type === "boolean")
    return (
      <div className="switch-field">
        <div>
          <span>{label}</span>
          {note && <small>{note}</small>}
        </div>
        <Toggle label={label} checked={Boolean(value)} onChange={change} />
      </div>
    );
  if (Array.isArray(s.enum))
    return (
      <Field label={label} hint={note}>
        <select
          value={String(value ?? "")}
          onChange={(e) => change(e.target.value)}
        >
          {s.enum.map((v) => (
            <option key={String(v)} value={String(v)}>
              {humanize(String(v))}
            </option>
          ))}
        </select>
      </Field>
    );
  const numeric = s.type === "number" || s.type === "integer";
  return (
    <Field label={label} hint={note}>
      <input
        type={numeric ? "number" : "text"}
        value={value == null ? "" : String(value)}
        step={s.type === "integer" ? 1 : "any"}
        min={typeof s.minimum === "number" ? s.minimum : undefined}
        max={typeof s.maximum === "number" ? s.maximum : undefined}
        onChange={(e) =>
          change(
            numeric
              ? e.target.value === ""
                ? null
                : Number(e.target.value)
              : e.target.value,
          )
        }
      />
    </Field>
  );
}
