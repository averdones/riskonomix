import type { ReactNode } from "react";
import type { Model } from "../api";
import { Fields } from "../fields";
import type { Method } from "../models";

type Schema = Record<string, unknown>;
type Defs = Record<string, Schema>;

const DEFINITION: Record<string, string> = {
  gaussian_cindex: "GaussianDefinition",
  gaussian_auc: "AUCDefinition",
  parametric_auc: "AUCDefinition",
  roc_curve: "ROCDefinition",
  empirical_scores: "EmpiricalDefinition",
};

function Section({
  title,
  intro,
  children,
}: {
  title: string;
  intro: ReactNode;
  children?: ReactNode;
}) {
  return (
    <section className="advanced-section">
      <h4>{title}</h4>
      <p className="muted small">{intro}</p>
      {children}
    </section>
  );
}

/**
 * Advanced risk-model settings grouped by the question each one answers.
 * Values are stored exactly as the engine expects; only grouping, labels and
 * explanations are added here.
 */
export function ModelAdvanced({
  value,
  method,
  definitions,
  change,
}: {
  value: Model;
  method: Method;
  definitions: Defs;
  change: (m: Model) => void;
}) {
  const definition = value.definition as unknown as Record<string, unknown>;
  const schema = definitions[DEFINITION[value.definition.generator]] ?? {};
  const properties = (schema.properties ?? {}) as Record<string, Schema>;
  const modelProperties = (definitions.ModelSpec?.properties ?? {}) as Record<
    string,
    Schema
  >;
  const setDefinition = (patch: Record<string, unknown>) => {
    const next = { ...definition, ...patch };
    // The engine names the AUC generator after the curve family.
    if (method === "auc" && "roc_family" in patch) {
      const kind = (patch.roc_family as { kind?: string } | null)?.kind;
      next.generator =
        kind === "binormal_equal" ? "gaussian_auc" : "parametric_auc";
    }
    change({ ...value, definition: next } as unknown as Model);
  };
  const field = (name: string) =>
    name in properties ? (
      <Fields
        key={name}
        value={definition[name]}
        schema={properties[name]}
        definitions={definitions}
        path={`model.definition.${name}`}
        change={(v) => setDefinition({ [name]: v })}
      />
    ) : null;
  const modelField = (name: keyof Model) => (
    <Fields
      key={name}
      value={value[name]}
      schema={modelProperties[name] ?? {}}
      definitions={definitions}
      path={`model.${name}`}
      change={(v) => change({ ...value, [name]: v } as Model)}
    />
  );
  const covariates = value.covariate_effects;
  return (
    <div className="advanced-model">
      <Section
        title="Scores of women without cancer"
        intro={
          method === "empirical"
            ? "Taken directly from the control rows of your file. Scores are used on the scale they were supplied in."
            : method === "roc"
              ? "The supplied curve fixes how women with and without cancer are ranked. This choice only sets the scale on which scores are reported, which matters when you use fixed score thresholds."
              : `Choose how risk scores are distributed among women who do not develop cancer within the prediction horizon. The target ${method === "cindex" ? "C-index" : "AUC"} then sets how much higher the scores of women who do develop cancer are. Rankings, and therefore percentile risk bands, do not depend on this choice; fixed score thresholds do.`
        }
      >
        {method !== "empirical" && field("score_scale")}
      </Section>

      {method === "auc" && (
        <Section
          title="Shape of the ROC curve"
          intro="The standard choice assumes normally distributed scores with equal spread for women with and without cancer. Other families reach the same AUC with a different trade-off between sensitivity and specificity."
        >
          {field("roc_family")}
        </Section>
      )}

      <Section
        title="Women who already have undetected cancer"
        intro={
          method === "auc"
            ? "Some women enter the simulation with a cancer that has not been found yet. They are neither typical cases nor controls, so their scores need an assumption. They are left out of discrimination measures but still count when percentile cutoffs are set."
            : method === "cindex"
              ? "Some women enter with a cancer that has not been found yet. Their scores contain noise only, with no onset-time signal. They are left out of discrimination measures but still count when percentile cutoffs are set."
              : method === "roc"
                ? "Some women enter with a cancer that has not been found yet. Their internal scores are spread evenly between 0 and 1 (a fixed assumption). They are left out of discrimination measures but still count when percentile cutoffs are set."
                : "Some women enter with a cancer that has not been found yet. Their scores are drawn from an equal mix of the case and control rows (a fixed assumption)."
        }
      >
        {method === "auc" && field("occult_scores")}
      </Section>

      <Section
        title="Time horizon"
        intro="The period over which the model predicts cancer, and over which its accuracy target is checked."
      >
        <div className="form-grid">
          {field("prediction_horizon_years")}
          {field("evaluation_horizon_years")}
        </div>
      </Section>

      {method === "cindex" && (
        <Section
          title="Fitting"
          intro="How the strength of the onset-time signal in each score is chosen to reach the target C-index."
        >
          {field("construction")}
        </Section>
      )}

      {method === "roc" && (
        <Section
          title="Checks on the supplied curve"
          intro="Warnings and tolerances applied when the curve is loaded. Points are joined by straight lines."
        >
          {field("published_auc_tolerance")}
          {field("sparse_warning_vertices")}
          {field("acknowledge_auc_discrepancy")}
          {field("auc_discrepancy_rationale")}
        </Section>
      )}

      <Section
        title="Where the target comes from"
        intro="Optional record of the published evidence. If the study defined cases, controls, deaths from other causes or incomplete follow-up differently from this simulation, you must confirm that the value still applies and say why."
      >
        {modelField("origin")}
        {field("source")}
        {field("acknowledge_transport")}
        {field("transport_rationale")}
      </Section>

      <Section
        title="Cost"
        intro="What one risk assessment costs with this model."
      >
        {modelField("prediction_cost")}
      </Section>

      <Section
        title="Age and breast-density adjustment"
        intro={
          covariates
            ? "This model adjusts scores for age and breast density using equations supplied with its model card (reference age 50 years). They are shown read-only."
            : "Not used. Age and density adjustment comes from model cards that supply their own covariate equations."
        }
      >
        {covariates && (
          <dl className="definition-list">
            {(["case", "control"] as const).map((group) => (
              <div key={group}>
                <dt>
                  {group === "case"
                    ? "Women with cancer"
                    : "Women without cancer"}
                </dt>
                <dd>
                  intercept {covariates[group].intercept}, age effect{" "}
                  {covariates[group].beta_age} per year, density effects{" "}
                  {covariates[group].density_effects.join(" / ")} (A–D)
                </dd>
              </div>
            ))}
          </dl>
        )}
      </Section>

      <details className="disclosure advanced-expert">
        <summary>
          Random numbers
          <span>For comparing models fairly; most users can leave these</span>
        </summary>
        {modelField("noise_identity")}
        {modelField("draw_group")}
        {modelField("residual_draw_group")}
      </details>
    </div>
  );
}
