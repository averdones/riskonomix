import { useEffect, useState } from "react";
import { Checkbox, RadioGroup } from "radix-ui";
import { Check, X } from "lucide-react";
import { api, type Catalog, type Results } from "../api";
import { formatCompactCurrency, formatCurrency } from "../lib/format";
import { strategyColors, strategyOrder } from "../lib/strategyColors";
import { Button, ErrorNote, Field, NumberField, Segmented } from "../ui/controls";
import { StrategyName } from "../ui/data";
import { Sheet } from "../ui/overlays";

const LEVELS = [0.9, 0.95, 0.99];

export function ReanalyzeSheet({
  result,
  close,
  submit,
}: {
  result: Results;
  close: () => void;
  submit: (overrides: Record<string, unknown>) => Promise<void>;
}) {
  const settings = result.settings;
  const all = strategyOrder(settings).filter((id) => id in result.labels);
  const colors = strategyColors(settings);
  const [reference, setReference] = useState(result.reference);
  const [included, setIncluded] = useState(settings.strategies);
  const [thresholds, setThresholds] = useState<number[]>(
    settings.economics.willingness_to_pay,
  );
  const [draft, setDraft] = useState("");
  const [confidence, setConfidence] = useState(settings.economics.confidence_level);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [custom, setCustom] = useState(!LEVELS.includes(confidence));
  // Thresholds recommended by this version, offered for runs saved with older ones.
  const [recommended, setRecommended] = useState<number[]>([]);
  useEffect(() => {
    api<Catalog>("/catalog")
      .then((c) => setRecommended(c.defaults.economics.willingness_to_pay))
      .catch(() => setRecommended([]));
  }, []);
  const missing = recommended.filter((v) => !thresholds.includes(v));
  const addThreshold = () => {
    const n = Number(draft.replace(/[$,\s]/g, ""));
    if (!draft.trim()) return;
    if (!Number.isFinite(n) || n < 0) {
      setError("Thresholds must be nonnegative numbers.");
      return;
    }
    setError(null);
    setThresholds([...new Set([...thresholds, n])].sort((a, b) => a - b));
    setDraft("");
  };
  async function run() {
    setError(null);
    if (!thresholds.length)
      return setError("Add at least one willingness-to-pay threshold.");
    if (!included.includes(reference))
      return setError("Include the reference strategy.");
    if (!(confidence > 0 && confidence < 1))
      return setError("The confidence level must be between 0% and 100%.");
    setBusy(true);
    try {
      await submit({
        reference,
        strategies: all.filter((id) => included.includes(id)),
        "economics.willingness_to_pay": thresholds,
        "economics.confidence_level": confidence,
      });
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }
  const preset = custom ? "custom" : String(confidence);
  return (
    <Sheet
      open
      close={close}
      title="Reanalyze"
      description="Reuse saved outcomes and price samples to change comparisons. No women are simulated again, and the original result is preserved."
      footer={
        <>
          <Button variant="ghost" onClick={close}>
            Cancel
          </Button>
          <Button variant="primary" loading={busy} disabled={busy} onClick={() => void run()}>
            Recalculate comparisons
          </Button>
        </>
      }
    >
      <section className="sheet-section">
        <div className="sheet-section-heading">
          <h3>Strategies</h3>
        </div>
        <p className="muted small">
          Choose which strategies to compare and which one is the reference.
        </p>
        <RadioGroup.Root
          className="choice-list"
          aria-label="Reference strategy"
          value={reference}
          onValueChange={(v) => {
            setReference(v);
            if (!included.includes(v)) setIncluded([...included, v]);
          }}
        >
          {all.map((id) => (
            <div className="choice-row" key={id}>
              <Checkbox.Root
                className="checkbox"
                checked={included.includes(id)}
                disabled={id === reference}
                aria-label={`Include ${result.labels[id]}`}
                onCheckedChange={(v) =>
                  setIncluded(v ? [...included, id] : included.filter((x) => x !== id))
                }
              >
                <Checkbox.Indicator>
                  <Check size={12} />
                </Checkbox.Indicator>
              </Checkbox.Root>
              <StrategyName label={result.labels[id]} color={colors[id]} />
              <label className="reference-choice">
                <RadioGroup.Item
                  value={id}
                  className="radio"
                  aria-label={`Use ${result.labels[id]} as reference`}
                >
                  <RadioGroup.Indicator className="radio-indicator" />
                </RadioGroup.Item>
                <span>{id === reference ? "Reference" : "Set reference"}</span>
              </label>
            </div>
          ))}
        </RadioGroup.Root>
      </section>
      <section className="sheet-section">
        <div className="sheet-section-heading">
          <h3>Willingness-to-pay thresholds</h3>
        </div>
        <div className="tag-list" aria-label="Willingness-to-pay thresholds">
          {thresholds.map((t) => (
            <span className="tag" key={t}>
              {formatCurrency(t)}
              <button
                type="button"
                aria-label={`Remove ${formatCurrency(t)}`}
                onClick={() => setThresholds(thresholds.filter((x) => x !== t))}
              >
                <X size={12} />
              </button>
            </span>
          ))}
        </div>
        <div className="tag-input">
          <Field label="Add a threshold (USD per QALY)">
            <input
              inputMode="numeric"
              placeholder="e.g. 75000"
              value={draft}
              onChange={(e) => setDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === ",") {
                  e.preventDefault();
                  addThreshold();
                }
              }}
            />
          </Field>
          <Button onClick={addThreshold} disabled={!draft.trim()}>
            Add
          </Button>
        </div>
        {missing.length > 0 && (
          <Button
            size="sm"
            variant="ghost"
            onClick={() =>
              setThresholds(
                [...new Set([...thresholds, ...recommended])].sort((a, b) => a - b),
              )
            }
          >
            Add recommended values ({missing.map((v) => formatCompactCurrency(v)).join(", ")})
          </Button>
        )}
        <p className="muted small">
          Summary tables use these values. Acceptability curves keep every value they were saved with.
        </p>
      </section>
      <section className="sheet-section">
        <div className="sheet-section-heading">
          <h3>Confidence level</h3>
          <Segmented
            size="sm"
            label="Confidence level"
            value={preset}
            onChange={(v) => {
              setCustom(v === "custom");
              if (v !== "custom") setConfidence(Number(v));
            }}
            options={[
              ...LEVELS.map((l) => ({ value: String(l), label: `${l * 100}%` })),
              { value: "custom", label: "Custom" },
            ]}
          />
        </div>
        {preset === "custom" && (
          <NumberField
            label="Custom confidence level"
            value={confidence}
            percent
            unit="%"
            onChange={(v) => v != null && setConfidence(v)}
          />
        )}
        <p className="muted small">Replication intervals describe simulation precision.</p>
      </section>
      <ErrorNote message={error} />
    </Sheet>
  );
}
