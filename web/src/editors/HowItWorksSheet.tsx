import { useState } from "react";
import { CalendarClock, Gauge, Scale, Users, type LucideIcon } from "lucide-react";
import { TEMPLATES, type TemplateId } from "../lib/configuration";
import { Button } from "../ui/controls";
import { ConfirmDialog, Sheet } from "../ui/overlays";

const STEPS: { icon: LucideIcon; title: string; text: string }[] = [
  {
    icon: Users,
    title: "Simulated women",
    text: "Each woman has one underlying history, including when tumors appear, how they grow and when she would die of other causes. Every strategy starts from that same history.",
  },
  {
    icon: Gauge,
    title: "Risk model",
    text: "Riskonomix gives each woman a score at the start, using the accuracy, ROC curve or score distribution you supply. Strategies that share a model use the same scores.",
  },
  {
    icon: CalendarClock,
    title: "Screening schedule",
    text: "The schedule sets the time between mammograms for each score band. With age-based screening, everyone follows the same schedule.",
  },
  {
    icon: Scale,
    title: "Outcomes and costs",
    text: "Compare mammograms, false positives and breast cancer deaths per 1,000 women. Lifetime costs and quality-adjusted life-years are averages per woman.",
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
      description="How would the same women fare under different breast cancer screening schedules?"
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
          Choose a set of strategies to edit. Your population and analysis
          settings stay the same.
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
        <a href="/methods.html" target="_blank" rel="noreferrer">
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
