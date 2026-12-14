import { useState } from "react";
import {
  ChevronDown,
  Copy,
  Flag,
  Pencil,
  Plus,
  Trash2,
  Type,
} from "lucide-react";
import type { Configuration, Model, Policy, Strategy } from "../api";
import {
  describeSchedule,
  modelUsage,
  policiesFor,
  strategyPolicy,
} from "../lib/configuration";
import { formatNumber, formatYears } from "../lib/format";
import { strategyColors } from "../lib/strategyColors";
import { methodLabel } from "../models";
import { Badge, Menu, Swatch, Term, type MenuItem } from "../ui/controls";

export type StrategyActions = {
  setModel: (strategyId: string, modelId: string | null) => void;
  setPolicy: (strategyId: string, policyId: string) => void;
  editModel: (modelId: string) => void;
  copyModel: (strategyId: string, modelId: string) => void;
  newModel: (strategyId: string | null) => void;
  editPolicy: (strategyId: string, policy: Policy) => void;
  newPolicy: (strategyId: string, base: Policy) => void;
  addStrategy: (modelId: string | null) => void;
  setBaseline: (strategyId: string) => void;
  rename: (strategyId: string, label: string) => void;
  duplicate: (strategyId: string) => void;
  remove: (strategyId: string) => void;
};

export function StrategyTable({
  config,
  actions,
}: {
  config: Configuration;
  actions: StrategyActions;
}) {
  const strategies = config.strategy_specs ?? [];
  const colors = strategyColors(config);
  const models = Object.entries(config.models);
  const single = strategies.length === 1;
  return (
    <div className="strategy-table-wrap">
      <div className="strategy-table" role="table" aria-label="Strategies">
        <div className="strategy-head" role="row">
          <span role="columnheader">Strategy</span>
          <span role="columnheader">
            <Term id="riskModel">Risk model</Term>
          </span>
          <span role="columnheader">
            <Term id="schedule">Screening schedule</Term>
          </span>
          <span role="columnheader" className="visually-hidden">
            Actions
          </span>
        </div>
        {strategies.map((s) => (
          <StrategyRow
            key={s.id}
            strategy={s}
            config={config}
            color={colors[s.id]}
            single={single}
            actions={actions}
          />
        ))}
      </div>
      <div className="strategy-table-footer">
        <Menu
          label="Add a strategy"
          align="start"
          className="menu-wide"
          trigger={
            <button type="button" className="add-strategy">
              <Plus size={16} />
              Add strategy
            </button>
          }
          items={[
            { heading: "Add a strategy using" },
            ...models.map(([id, m]) => ({
              label: m.definition.label,
              hint: methodLabel(m),
              onSelect: () => actions.addStrategy(id),
            })),
            {
              label: "No model: screen by age only",
              hint: "Everyone follows the same age-based schedule",
              onSelect: () => actions.addStrategy(null),
            },
            "separator",
            { label: "New risk model…", icon: Plus, onSelect: () => actions.newModel(null) },
          ]}
        />
        {single && (
          <p className="muted small">
            With one strategy, results show its own costs and outcomes. Add
            another to compare.
          </p>
        )}
      </div>
    </div>
  );
}

function scheduleLines({ screening: s }: Policy, ageOnly: boolean) {
  const ages = `Ages ${s.start_age}–${s.stop_age}`;
  if (ageOnly) return [`${ages} · every ${formatYears(s.conventional_interval_years)}`];
  const cutoffs = s.cutoff_mode === "percentile"
    ? `Percentiles ${s.percentiles.map((p) => formatNumber(p * 100)).join(" / ")}`
    : `Scores ${s.hard_cutoffs.join(" / ")}`;
  return [
    `${ages} · ${s.intervals_years.length} risk bands`,
    cutoffs,
    `Intervals ${s.intervals_years.join(" / ")} yr`,
  ];
}

function StrategyRow({
  strategy: s,
  config,
  color,
  single,
  actions,
}: {
  strategy: Strategy;
  config: Configuration;
  color: string;
  single: boolean;
  actions: StrategyActions;
}) {
  const [renaming, setRenaming] = useState(false);
  const policy = strategyPolicy(config, s);
  const model: Model | undefined = s.model_id ? config.models[s.model_id] : undefined;
  const ageOnly = s.model_id == null;
  const baseline = !single && s.id === config.reference;
  const models = Object.entries(config.models);
  const policies = policiesFor(config, ageOnly);
  const modelDetails = [model ? methodLabel(model) : "Age only"];
  if (model) {
    const price = model.prediction_cost ?? config.economics.prediction_cost;
    modelDetails.push(`$${formatNumber(price)} per assessment`);
  }
  const scheduleDetails = policy ? scheduleLines(policy, ageOnly) : [];

  const modelItems: MenuItem[] = [
    { heading: "Risk model" },
    ...models.map(([id, m]) => ({
      label: m.definition.label,
      hint: `${methodLabel(m)}${modelUsage(config, id).length ? "" : " · not used yet"}`,
      checked: id === s.model_id,
      onSelect: () => actions.setModel(s.id, id),
    })),
    {
      label: "None: screen by age only",
      hint: "No risk scores",
      checked: ageOnly,
      onSelect: () => actions.setModel(s.id, null),
    },
    "separator",
    ...(model && s.model_id
      ? ([
          {
            label: `Edit ${model.definition.label}…`,
            icon: Pencil,
            onSelect: () => actions.editModel(s.model_id!),
          },
          {
            label: `Independent copy of ${model.definition.label}`,
            hint: "Same accuracy, separate random scores",
            icon: Copy,
            onSelect: () => actions.copyModel(s.id, s.model_id!),
          },
        ] as MenuItem[])
      : []),
    { label: "New risk model…", icon: Plus, onSelect: () => actions.newModel(s.id) },
  ];

  const scheduleItems: MenuItem[] = [
    { heading: "Screening schedule" },
    ...policies.map((p) => ({
      label: p.label,
      hint: describeSchedule(p, ageOnly),
      checked: p.id === s.policy_id,
      onSelect: () => actions.setPolicy(s.id, p.id),
    })),
    "separator",
    ...(policy
      ? ([
          {
            label: `Edit ${policy.label}…`,
            icon: Pencil,
            onSelect: () => actions.editPolicy(s.id, policy),
          },
          {
            label: "New schedule…",
            icon: Plus,
            onSelect: () => actions.newPolicy(s.id, policy),
          },
        ] as MenuItem[])
      : []),
  ];

  return (
    <div className={`strategy-tr ${baseline ? "is-baseline" : ""}`} role="row">
      <div className="strategy-title" role="cell">
        <Swatch color={color} size={10} />
        {renaming ? (
          <input
            className="rename-input"
            autoFocus
            defaultValue={s.label}
            aria-label={`Name for ${s.label}`}
            onBlur={(e) => {
              actions.rename(s.id, e.target.value);
              setRenaming(false);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.currentTarget.blur();
              if (e.key === "Escape") setRenaming(false);
            }}
          />
        ) : (
          <strong>{s.label}</strong>
        )}
        {baseline && (
          <Badge tone="accent">
            <Term id="baseline">Baseline</Term>
          </Badge>
        )}
      </div>
      <div role="cell" className="strategy-cell">
        <span className="cell-label" aria-hidden>
          Risk model
        </span>
        <Menu
          label={`Risk model for ${s.label}`}
          align="start"
          className="menu-wide"
          items={modelItems}
          trigger={
            <button
              type="button"
              className="cell-button"
              aria-label={`Risk model for ${s.label}: ${model ? model.definition.label : "none, age only"}`}
              aria-description={modelDetails.join(", ")}
            >
              <span className="cell-button-text">
                <span>{model ? model.definition.label : "None"}</span>
                {modelDetails.map((line) => <small key={line}>{line}</small>)}
              </span>
              <ChevronDown size={15} aria-hidden />
            </button>
          }
        />
      </div>
      <div role="cell" className="strategy-cell">
        <span className="cell-label" aria-hidden>
          Screening schedule
        </span>
        <Menu
          label={`Screening schedule for ${s.label}`}
          align="start"
          className="menu-wide"
          items={scheduleItems}
          trigger={
            <button
              type="button"
              className="cell-button"
              aria-label={`Screening schedule for ${s.label}: ${policy?.label ?? "none"}`}
              aria-description={scheduleDetails.join(", ")}
            >
              <span className="cell-button-text">
                <span>{policy?.label ?? "Choose a schedule"}</span>
                {scheduleDetails.map((line) => <small key={line}>{line}</small>)}
              </span>
              <ChevronDown size={15} aria-hidden />
            </button>
          }
        />
      </div>
      <div role="cell" className="strategy-actions">
        <Menu
          label={`Actions for ${s.label}`}
          items={[
            ...(single || baseline
              ? []
              : [
                  {
                    label: "Use as baseline",
                    icon: Flag,
                    onSelect: () => actions.setBaseline(s.id),
                  },
                ]),
            {
              label: "Rename",
              icon: Type,
              // After the menu returns focus to its trigger.
              onSelect: () => void setTimeout(() => setRenaming(true), 30),
            },
            { label: "Duplicate", icon: Copy, onSelect: () => actions.duplicate(s.id) },
            "separator",
            {
              label: "Remove strategy",
              icon: Trash2,
              danger: true,
              disabled: single,
              onSelect: () => actions.remove(s.id),
            },
          ]}
        />
      </div>
    </div>
  );
}
