/**
 * Plain-language definitions shown when hovering or focusing a term. Keep each
 * to one or two sentences; the methods guide holds the full explanations.
 */
export const GLOSSARY = {
  strategy:
    "One way of screening the simulated women: an optional risk model paired with a screening schedule.",
  riskModel:
    "A simulated prediction model. It gives every woman a risk score once, at the start; the schedule turns that score into how often she is screened.",
  schedule:
    "When screening starts and stops, and how often each woman is screened. Risk-based schedules screen higher-score women more often.",
  ageOnly:
    "Screening without a risk model: every woman follows the same age-based schedule.",
  baseline:
    "The strategy the others are compared with, also called the reference. It only sets what differences are measured from: which strategy gives the most value, the efficient frontier and ICER statuses do not change when you compare with another strategy.",
  auc: "Area under the ROC curve: the chance that a woman whose cancer starts within the horizon scores higher than one whose cancer does not. 0.5 is chance, 1 is perfect.",
  cindex:
    "Concordance index: like the AUC, but it also rewards ranking earlier cancers above later ones.",
  horizon:
    "The time window, in years from the start, over which risk models predict cancer and their accuracy is measured.",
  population:
    "How many simulated women are followed under every strategy. More women give more precise results but take longer.",
  lifeYears:
    "Life-years (LYs): years lived from simulation entry until death or the end of follow-up, averaged over all simulated women. Future years are discounted at the rate shown.",
  qaly: "Quality-adjusted life-year (QALY): one year in full health. Years lived with illness or treatment count as less than one. Future years are discounted at the rate shown.",
  healthyDays:
    "The QALY difference expressed in days of full health (QALYs × 365.25), averaged over all women.",
  nmb: "Net monetary benefit: health gained valued at the selected price per QALY, minus extra cost. Higher means better value.",
  wtp: "Willingness to pay per QALY: the most a payer would spend for one year in full health. It is a policy choice, so results are shown for several values.",
  icer: "Incremental cost-effectiveness ratio: the extra cost for each QALY gained compared with the baseline.",
  dominant:
    "Costs less and gives more health than the baseline (a dominant strategy).",
  dominated:
    "Costs more and gives less health than the baseline (a dominated strategy).",
  psa: "Price uncertainty analysis, a probabilistic sensitivity analysis of prices: the same simulated women revalued under many random sets of prices to show how certain the ranking is.",
  ceac: "Cost-effectiveness acceptability curve: for each willingness to pay per QALY, the share of price samples in which each strategy gives the most value.",
  sensitivity:
    "Sensitivity analyses: extra simulations that change disease, treatment, quality-of-life and model-accuracy assumptions one group at a time, to see whether conclusions hold.",
  plane:
    "Cost-effectiveness plane: extra cost (up) against health gained (right) for each strategy compared with the baseline. The slope from the baseline to a point is its cost per QALY gained (ICER); the distance below the dashed willingness-to-pay line is its net monetary benefit.",
  frontier:
    "The strategies that give the most health for their cost. Strategies off the frontier are beaten by another strategy or a mix of two.",
} as const;

export type GlossaryKey = keyof typeof GLOSSARY;
