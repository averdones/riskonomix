import { Download } from "lucide-react";

type Column = {
  name: string;
  meaning: string;
  values: string;
  required: string;
};

const ROC: { columns: Column[]; rules: string[]; example: string } = {
  columns: [
    {
      name: "fpr",
      meaning:
        "False-positive rate: share of women without cancer above the threshold (1 − specificity)",
      values: "Proportion from 0 to 1",
      required: "Yes",
    },
    {
      name: "tpr",
      meaning:
        "True-positive rate: share of women with cancer above the threshold (sensitivity)",
      values: "Proportion from 0 to 1",
      required: "Yes",
    },
  ],
  rules: [
    "Exactly two columns, with the header row fpr,tpr.",
    "One row per point on the curve, ordered from the strictest threshold to the most lenient.",
    "The first row must be 0,0 and the last row 1,1.",
    "Both columns must never decrease from one row to the next. Use proportions, not percentages.",
    "At least two points. Points are joined with straight lines; few points give a coarse curve.",
  ],
  example: "fpr,tpr\n0,0\n0.1,0.4\n0.2,0.6\n1,1",
};

const EMPIRICAL_COLUMNS: Column[] = [
  {
    name: "outcome",
    meaning:
      "Whether the scores belong to women who developed cancer within the horizon",
    values: "case or control",
    required: "Yes",
  },
  {
    name: "score",
    meaning: "Risk score",
    values: "Number from 0 to 1",
    required: "Yes",
  },
  {
    name: "age",
    meaning: "Age at scoring",
    values: "Number, 18 or older",
    required: "Only for age/density sampling",
  },
  {
    name: "density",
    meaning: "BI-RADS breast density",
    values: "A, B, C or D",
    required: "Only for age/density sampling",
  },
  {
    name: "count",
    meaning: "Number of women with this combination",
    values: "Whole number, 1 or more",
    required: "Yes",
  },
];

const EMPIRICAL_RULES = [
  "Header row outcome,score,count to sample from all women together, or outcome,score,age,density,count to sample women with a similar age and the same density. Columns must be in this order.",
  "One row per combination: add up the counts instead of repeating a row.",
  "At least one case row and one control row.",
];

const EMPIRICAL_EXAMPLE =
  "outcome,score,count\ncontrol,0.010,3100\ncontrol,0.020,1800\ncase,0.010,35\ncase,0.020,45";

/** Exact upload format for supplied ROC curves and score distributions. */
export function FileFormatHelp({ kind }: { kind: "roc" | "empirical" }) {
  const columns = kind === "roc" ? ROC.columns : EMPIRICAL_COLUMNS;
  const rules = kind === "roc" ? ROC.rules : EMPIRICAL_RULES;
  const example = kind === "roc" ? ROC.example : EMPIRICAL_EXAMPLE;
  const templates =
    kind === "roc"
      ? [{ name: "roc_curve", label: "ROC curve template" }]
      : [
          { name: "empirical_pooled", label: "Pooled template" },
          { name: "empirical_age_density", label: "Age/density template" },
        ];
  return (
    <details className="disclosure file-format">
      <summary>
        File format
        <span>
          {kind === "roc"
            ? "CSV with columns fpr,tpr"
            : "CSV with columns outcome,score,count (optionally age,density)"}
        </span>
      </summary>
      <div className="table-wrap">
        <table className="table table-dense">
          <caption className="visually-hidden">Required columns</caption>
          <thead>
            <tr>
              <th scope="col">Column</th>
              <th scope="col">Meaning</th>
              <th scope="col">Allowed values</th>
              <th scope="col">Required</th>
            </tr>
          </thead>
          <tbody>
            {columns.map((c) => (
              <tr key={c.name}>
                <td>
                  <code>{c.name}</code>
                </td>
                <td>{c.meaning}</td>
                <td>{c.values}</td>
                <td>{c.required}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <ul className="format-rules">
        {rules.map((rule) => (
          <li key={rule}>{rule}</li>
        ))}
      </ul>
      <div className="format-example">
        <span className="field-label">Example</span>
        <pre>
          <code>{example}</code>
        </pre>
      </div>
      <div className="inline-actions">
        {templates.map((t) => (
          <a
            key={t.name}
            className="btn btn-secondary btn-sm"
            href={`/api/input-templates/${t.name}`}
            download={`${t.name}.csv`}
          >
            <Download size={14} />
            {t.label}
          </a>
        ))}
      </div>
    </details>
  );
}
