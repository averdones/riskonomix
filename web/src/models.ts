import type { Model } from "./api";
export type Method = "auc" | "cindex" | "roc" | "empirical";
export const methodFor = (m: Model): Method =>
  m.definition.generator === "gaussian_cindex"
    ? "cindex"
    : m.definition.generator === "roc_curve"
      ? "roc"
      : m.definition.generator === "empirical_scores"
        ? "empirical"
        : "auc";
export const methodLabel = (m: Model) =>
  "target" in m.definition
    ? `${methodFor(m) === "auc" ? "AUC" : "C-index"} ${m.definition.target.toFixed(2)}`
    : methodFor(m) === "roc"
      ? "Supplied ROC curve"
      : "Empirical scores";
