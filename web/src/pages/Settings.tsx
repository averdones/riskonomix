import { useMemo, useState } from "react";
import { ArrowLeft, RotateCcw, Search } from "lucide-react";
import type { Catalog, Configuration } from "../api";
import { Fields, changedCount } from "../fields";
import { metaFor } from "../lib/fieldMeta";
import { humanize } from "../lib/format";
import { href, navigate } from "../lib/router";
import { Badge, Button } from "../ui/controls";
import { ConfirmDialog } from "../ui/overlays";

type Capabilities = {
  schema: {
    properties: Record<string, Record<string, unknown>>;
    $defs: Record<string, Record<string, unknown>>;
  };
  notes: Record<string, string>;
  limitations: string[];
  derived: string[];
};

export const CATEGORIES: { label: string; groups: string[] }[] = [
  { label: "Population and prediction", groups: ["population", "prediction"] },
  {
    label: "Disease and detection",
    groups: ["density", "disease", "detection", "treatment"],
  },
  {
    label: "Calibration",
    groups: ["clinical_calibration", "detection_calibration"],
  },
  { label: "Economics", groups: ["economics", "psa"] },
  { label: "Analyses", groups: ["sensitivity"] },
  { label: "Execution and output", groups: ["execution", "presentation"] },
];

export const GROUPS: Record<string, { title: string; description: string }> = {
  population: {
    title: "Population",
    description:
      "Entry ages, follow-up and the sizes of the calibration, validation and evaluation populations.",
  },
  prediction: {
    title: "Prediction",
    description:
      "Horizon, score noise, fitting and bootstrap settings shared by every model.",
  },
  density: {
    title: "Breast density",
    description: "Density distribution and its effects on risk and detection.",
  },
  disease: {
    title: "Natural history",
    description: "Tumor onset, growth, progression and regression.",
  },
  detection: {
    title: "Detection",
    description: "Mammography performance and attendance.",
  },
  treatment: {
    title: "Treatment",
    description: "Treatment effects and cure assumptions.",
  },
  clinical_calibration: {
    title: "Clinical cure calibration",
    description:
      "Independent unscreened reference tumors used to calibrate cure probabilities.",
  },
  detection_calibration: {
    title: "Mammography calibration",
    description:
      "Reference histories for detection calibration and validation.",
  },
  economics: {
    title: "Costs and utilities",
    description:
      "Discounting, unit costs, utilities and summary willingness-to-pay thresholds.",
  },
  psa: {
    title: "Price uncertainty",
    description:
      "Random price samples shared by all strategies, and the points of the acceptability curve.",
  },
  sensitivity: {
    title: "Sensitivity analyses",
    description:
      "What-if scenarios run when sensitivity analyses are turned on.",
  },
  execution: {
    title: "Execution",
    description: "Seed, parallel workers, caching and saved artifacts.",
  },
  presentation: {
    title: "Report",
    description: "Title and figure settings for the saved report.",
  },
};

const HIDDEN_EXECUTION = ["output_root", "cache_root", "progress"];

function leafPaths(value: unknown, path: string): string[] {
  if (value && typeof value === "object" && !Array.isArray(value))
    return Object.entries(value as Record<string, unknown>).flatMap(([k, v]) =>
      leafPaths(v, `${path}.${k}`),
    );
  return [path];
}

export function Settings({
  catalog,
  config,
  setConfig,
  group,
}: {
  catalog: Catalog;
  config: Configuration;
  setConfig: (c: Configuration) => void;
  group: string;
}) {
  const [search, setSearch] = useState("");
  const [resetting, setResetting] = useState<string | null>(null);
  const c = catalog.capabilities as Capabilities;
  const record = config as unknown as Record<string, unknown>;
  const defaults = catalog.defaults as unknown as Record<string, unknown>;
  const groups = Object.keys(GROUPS).filter(
    (g) => !catalog.demo || g !== "sensitivity",
  );
  const active = groups.includes(group) ? group : "population";

  function view(name: string) {
    let schema = c.schema.properties[name];
    let value = record[name];
    let reference = defaults[name];
    if (name === "execution") {
      const definition = c.schema.$defs.Execution;
      const properties = {
        ...(definition.properties as Record<string, unknown>),
      };
      for (const key of HIDDEN_EXECUTION) delete properties[key];
      if (catalog.demo) {
        for (const key of ["artifacts", "use_cache", "workers", "chunk_size"])
          delete properties[key];
      }
      schema = { ...definition, properties };
      const visible = (v: unknown) =>
        Object.fromEntries(
          Object.entries(v as Record<string, unknown>).filter(
            ([key]) => key in properties,
          ),
        );
      value = visible(value);
      reference = visible(reference);
    }
    return { schema, value, reference };
  }
  function update(name: string, next: unknown) {
    setConfig({
      ...config,
      [name]:
        name === "execution"
          ? { ...config.execution, ...(next as object) }
          : next,
    } as Configuration);
  }
  const counts = useMemo(
    () =>
      Object.fromEntries(
        Object.keys(GROUPS).map((g) => {
          const { value, reference } = view(g);
          return [g, changedCount(value, reference)];
        }),
      ),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [config, catalog],
  );
  const term = search.trim().toLowerCase();
  const shown = term
    ? groups.filter((g) =>
        [GROUPS[g].title, ...leafPaths(view(g).value, g)].some((p) =>
          `${p} ${metaFor(p).label ?? ""} ${c.notes[p] ?? ""} ${humanize(p.split(".").pop() ?? "")}`
            .toLowerCase()
            .includes(term),
        ),
      )
    : [active];

  return (
    <div className="settings-page">
      <header className="page-header page-header-row">
        <div>
          <a className="back-link" href={href({ name: "builder" })}>
            <ArrowLeft size={14} /> Simulation
          </a>
          <h1>Advanced settings</h1>
          <p className="page-subtitle">
            Every supported control, with its current value and scientific
            limits. Changes save to your draft automatically.
          </p>
        </div>
      </header>
      <div className="settings-layout">
        <nav className="settings-nav" aria-label="Settings sections">
          <label className="search-field">
            <Search size={15} aria-hidden />
            <input
              type="search"
              placeholder="Find a setting"
              aria-label="Find a setting"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </label>
          {CATEGORIES.filter((category) =>
            category.groups.some((g) => groups.includes(g)),
          ).map((category) => (
            <div className="settings-nav-group" key={category.label}>
              <span className="settings-nav-label">{category.label}</span>
              {category.groups.map((g) => (
                <a
                  key={g}
                  href={href({ name: "settings", group: g })}
                  className={!term && g === active ? "active" : ""}
                  aria-current={!term && g === active ? "page" : undefined}
                  onClick={() => setSearch("")}
                >
                  <span>{GROUPS[g].title}</span>
                  {counts[g] > 0 && (
                    <span
                      className="nav-count"
                      title={`${counts[g]} changed from defaults`}
                    >
                      {counts[g]}
                    </span>
                  )}
                </a>
              ))}
            </div>
          ))}
        </nav>
        <div className="settings-content">
          {shown.length === 0 && (
            <p className="muted">No settings match “{search}”.</p>
          )}
          {shown.map((g) => {
            const { schema, value, reference } = view(g);
            return (
              <section className="settings-section" key={g}>
                <div className="settings-section-heading">
                  <div>
                    <h2>{GROUPS[g].title}</h2>
                    <p>
                      {catalog.demo && g === "execution"
                        ? "Random seed for this demo."
                        : GROUPS[g].description}
                    </p>
                  </div>
                  <div className="inline-actions">
                    {counts[g] > 0 && (
                      <Badge tone="accent">{counts[g]} changed</Badge>
                    )}
                    <Button
                      size="sm"
                      variant="ghost"
                      icon={RotateCcw}
                      disabled={counts[g] === 0}
                      onClick={() => setResetting(g)}
                    >
                      Reset section
                    </Button>
                  </div>
                </div>
                <Fields
                  value={value}
                  schema={schema}
                  definitions={c.schema.$defs}
                  notes={c.notes}
                  path={g}
                  search={search}
                  defaultValue={reference}
                  change={(next) => update(g, next)}
                />
              </section>
            );
          })}
          <details className="disclosure">
            <summary>Scientific boundaries</summary>
            <ul className="plain-list">
              {c.limitations.map((s) => (
                <li key={s}>{s}</li>
              ))}
            </ul>
            <p className="muted small">
              Derived during preparation: {c.derived.join(", ")}.
            </p>
          </details>
          <div className="settings-footer">
            <Button
              onClick={() => navigate({ name: "builder" })}
              icon={ArrowLeft}
            >
              Back to simulation
            </Button>
          </div>
        </div>
      </div>
      <ConfirmDialog
        open={Boolean(resetting)}
        title={`Reset ${resetting ? GROUPS[resetting].title.toLowerCase() : ""}?`}
        description="Every setting in this section returns to its default value."
        confirm="Reset section"
        onCancel={() => setResetting(null)}
        onConfirm={() => {
          if (resetting)
            update(resetting, structuredClone(view(resetting).reference));
          setResetting(null);
        }}
      />
    </div>
  );
}
