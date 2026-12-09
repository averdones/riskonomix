import { useState } from "react";
import { CalendarClock, Gauge, Scale, Users, type LucideIcon } from "lucide-react";
import { TEMPLATES, type TemplateId } from "../lib/configuration";
import { Button } from "../ui/controls";
import { ConfirmDialog, Sheet } from "../ui/overlays";

const STEPS: { icon: LucideIcon; title: string; text: string }[] = [
  {
    icon: Users,
    title: "Simulated women",
    text: "A population of women is simulated once: when cancers start, how they grow, and when women die of other causes.",
  },
  {
    icon: Gauge,
    title: "Risk model",
    text: "A strategy's risk model gives every woman a score at the start. Models are simulated to a chosen accuracy, such as an AUC, or from a supplied ROC curve or scores.",
  },
  {
    icon: CalendarClock,
    title: "Screening schedule",
    text: "The schedule turns scores into screening: women with higher scores can be screened more often. A strategy without a model screens by age only.",
  },
  {
    icon: Scale,
    title: "Outcomes and costs",
    text: "Every strategy is applied to the same women, so differences in cancers, deaths, quality-adjusted life-years and costs reflect the strategies rather than chance differences between women.",
  },
];

export function HowItWorksSheet({
  close,
  apply,
}: {
  close: () => void;
  apply: (template: TemplateId) => void;
}) {
  const [pending, setPending] = useState<TemplateId | null>(null);
  return (
    <Sheet
      open
      close={close}
      title="How Riskonomix works"
      description="Riskonomix estimates the health outcomes and costs of breast cancer screening strategies in a simulated population."
      footer={
        <Button variant="primary" onClick={close}>
          Got it
        </Button>
      }
    >
      <ol className="pipeline">
        {STEPS.map(({ icon: Icon, title, text }, i) => (
          <li key={title}>
            <span className="pipeline-icon" aria-hidden>
              <Icon size={18} />
            </span>
            <div>
              <strong>
                <span className="pipeline-step">{i + 1}</span>
                {title}
              </strong>
              <p>{text}</p>
            </div>
          </li>
        ))}
      </ol>

      <section className="sheet-section">
        <div className="sheet-section-heading">
          <h3>Start from an example</h3>
        </div>
        <p className="muted small">
          An experiment can be any set of strategies. These starting points
          only fill in the strategies; everything stays editable.
        </p>
        <div className="template-list">
          {TEMPLATES.map((t) => (
            <button
              key={t.id}
              type="button"
              className="template-card"
              onClick={() => setPending(t.id)}
            >
              <strong>{t.title}</strong>
              <span>{t.description}</span>
            </button>
          ))}
        </div>
      </section>
      <p className="muted small">
        A research simulation, not clinical advice or a validated reproduction
        of CISNET Model W.{" "}
        <a href="/api/guides/methods" target="_blank" rel="noreferrer">
          Methods and limitations
        </a>
      </p>
      <ConfirmDialog
        open={pending != null}
        title="Replace the current strategies?"
        description="The models and strategies in this draft are replaced by the example. Population, analyses and all other settings stay as they are."
        confirm="Use example"
        onCancel={() => setPending(null)}
        onConfirm={() => {
          if (pending) apply(pending);
          setPending(null);
        }}
      />
    </Sheet>
  );
}
