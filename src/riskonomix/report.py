"""Offline presentation built exclusively from a saved, movable run bundle.

Rendering reads canonical numerical tables and never runs clinical simulation,
fits predictions, reprices ledgers, or consumes scientific random streams.
"""

from __future__ import annotations

import base64
import io
import json
from collections.abc import Mapping, Sequence
from numbers import Real
from pathlib import Path
from textwrap import fill
from typing import Any, TypeGuard

import numpy as np
import polars as pl
from jinja2 import Environment, PackageLoader, StrictUndefined
from markupsafe import Markup, escape
from matplotlib import rc_context
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from matplotlib.ticker import FuncFormatter, MaxNLocator, PercentFormatter

from riskonomix import _progress as progress

TABLE_NAMES = (
    "summary",
    "incremental_outcomes",
    "replication_outcomes",
    "nmb",
    "frontier",
    "calibration",
    "validation",
    "clinical_outcomes",
    "clinical_calibration",
    "detection_calibration",
    "detection_validation",
    "density_diagnostics",
    "psa_draws",
    "ceac",
    "psa_summary",
    "sensitivity",
    "sensitivity_catalog",
    "sensitivity_nmb",
    "sensitivity_performance",
    "sensitivity_clinical_diagnostics",
    "sensitivity_roc",
    "roc_vertices",
    "auc_operating_points",
    "roc_intervals",
    "roc_operating_points",
    "roc_empirical",
    "roc_summary",
    "predictions",
    "allocation_diagnostics",
    "allocation_traces",
    "allocation_subgroups",
    "score_distributions",
    "score_scale_operating_points",
    "cutoff_audit",
    "sampling_support",
)


def _sampling_support_view(frame: pl.DataFrame) -> pl.DataFrame:
    if frame.is_empty():
        return frame
    keys = [c for c in frame.columns if c not in {"replication", "sampled_women"}]
    return (
        frame.group_by(keys, maintain_order=True)
        .agg(
            pl.col("replication").n_unique().alias("replications"),
            pl.col("sampled_women").sum(),
        )
        .sort("model_id", "role", "outcome", "age", "density")
    )


def strategy_styles(keys) -> dict[str, dict[str, str]]:
    colors = (
        "#116A88",
        "#A85D32",
        "#7866A6",
        "#486F53",
        "#C05A73",
        "#86721E",
        "#357D79",
        "#785348",
    )
    markers = ("o", "s", "^", "D", "v", "P", "X", "<")
    symbols = ("●", "■", "▲", "◆", "▼", "✚", "✕", "◀")
    lines = ("-", "--", "-.", ":")
    return {
        key: {
            "color": colors[i % len(colors)],
            "marker": markers[i % len(markers)],
            "symbol": symbols[i % len(symbols)],
            "line": lines[(i + i // len(colors)) % len(lines)],
        }
        for i, key in enumerate(sorted(keys))
    }


DEFAULT_TITLE = "Cost-effectiveness analysis"
STATUS_LABELS = {
    "undefined_metric_no_comparable_pairs": "Performance cannot be calculated because there are no comparable pairs of women.",
    "target_below_bracket": "The target is below the performance attainable within the configured signal multiplier range.",
    "target_above_bracket": "The target is above the performance attainable within the configured signal multiplier range.",
    "coefficient_width_exhausted_without_target_tolerance": "The search range became too narrow before performance reached the target tolerance.",
    "max_iterations_without_target_tolerance": "The maximum number of fitting search steps was reached without meeting the target tolerance.",
    "patient_bootstrap_percentile": "Patient bootstrap percentile interval",
    "insufficient_replications": "Too few replications to estimate simulation precision",
    "unavailable_fewer_than_two_replications": "At least two replications are needed to estimate simulation precision",
    "paired_replication_t_interval": "Student's t interval from paired replication differences",
    "complete": "Complete",
    "failed": "Failed",
    "not_requested": "Not requested",
    "not_applicable": "Not applicable",
    "unavailable": "Unavailable",
}


def _explanation(value: Any) -> str:
    if value is None or (isinstance(value, Real) and not np.isfinite(value)):
        return ""
    text = str(value)
    for code, label in STATUS_LABELS.items():
        if text == code:
            return label
        if code in text and "_" in code:
            text = text.replace(code, label)
    return text.replace("_", " ")


def _json(path: Path, default: Any = None) -> Any:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def _auc_family_label(family: Mapping[str, Any]) -> str:
    kind = family["kind"]
    if kind == "binormal_unequal":
        return f"unequal binormal (SD ratio {family['sd_ratio']:g})"
    if kind == "proper_binormal":
        branch = "wider" if family["branch"] == "case_wider" else "narrower"
        return f"proper binormal ({branch} cases, θ={family['noncentrality']:g})"
    if kind == "beta":
        return f"beta (c={family['concentration']:g})"
    return {
        "binormal_equal": "equal binormal",
        "lehmann_reverse": "reverse Lehmann",
        "lehmann": "Lehmann",
        "bilogistic": "bilogistic",
    }[kind]


def _model_labels(config: Mapping[str, Any]) -> dict[str, str]:
    labels = {}
    for model_id in config["strategies"]:
        if model_id == "conventional":
            labels[model_id] = "Conventional age-based screening"
            continue
        model = config["models"][model_id]["definition"]
        if model["generator"] == "roc_curve":
            labels[model_id] = f"{model['label']} (ROC curve)"
        elif model["generator"] == "empirical_scores":
            labels[model_id] = f"{model['label']} (observed scores)"
        elif model["generator"] == "parametric_auc":
            details = _auc_family_label(model["roc_family"])
            labels[model_id] = (
                f"{model['label']} (target AUC {model['target']:.2f}, {details})"
            )
        else:
            metric = "AUC" if model["generator"] == "gaussian_auc" else "C-index"
            labels[model_id] = (
                f"{model['label']} (target {metric} {model['target']:.2f})"
            )
    return labels


def _strategy_marker(key: str, styles: Mapping[str, Mapping[str, str]]) -> Markup:
    style = styles[key]
    return Markup(
        f'<span class="strategy-marker strategy-{escape(key)}" aria-hidden="true">{style["symbol"]}</span>'
    )


def _number(value: Any, decimals: int = 3, *, money: bool = False) -> str:
    if value is None or not isinstance(value, Real) or not np.isfinite(value):
        return "—"
    rounded = round(float(value), decimals)
    sign = "−" if rounded < 0 else ""
    return f"{sign}{'$' if money else ''}{abs(rounded):,.{decimals}f}"


def _format(value: Any, column: str) -> str:
    """Format display values only; never round the saved numerical table."""
    if isinstance(value, (list, tuple, np.ndarray)):
        if column in {
            "maximizing_policies",
            "empirical_maximizing_policies",
            "shared_maximizers",
        }:
            return ", ".join(str(part).replace("_", " ") for part in value) or "None"
        return " to ".join(_format(part, column) for part in value)
    if value is None or (isinstance(value, Real) and np.isnan(value)):
        return "—"
    if isinstance(value, (bool, np.bool_)):
        return "Yes" if value else "No"
    if not isinstance(value, Real):
        return (
            _explanation(value)
            if column in {"reason", "status", "uncertainty_method"}
            or column.endswith("_status")
            else str(value)
        )
    if "threshold" in column or column == "atom_score":
        return repr(float(value))
    if column == "wtp" or column == "icer" or "total_cost" in column:
        return _number(value, 0, money=True)
    if (
        "cost" in column
        or "nmb" in column
        or "premium" in column
        or column == "decision_loss"
    ) and "multiplier" not in column:
        return _number(value, 2, money=True)
    if column in {"probability_best", "confidence", "confidence_level"}:
        return f"{_number(value * 100, 1)}%"
    if column in {
        "replications",
        "replication",
        "draws",
        "iterations",
        "n_comparable",
        "bootstrap_samples",
        "bootstrap_successes",
        "average_cohort_size",
        "computational_sample_size",
    }:
        return _number(value, 0)
    return _number(value)


def _bounds(row: Mapping[str, Any], metric: str) -> tuple[Any, Any]:
    if metric == "achieved":
        interval = row.get("confidence_interval")
        if isinstance(interval, (list, tuple, np.ndarray)) and len(interval) == 2:
            return interval[0], interval[1]
        return None, None
    return row.get(f"{metric}_ci_lower"), row.get(f"{metric}_ci_upper")


def _estimate(row: Mapping[str, Any], metric: str, value_key: str) -> str:
    estimate = _format(row.get(value_key), metric)
    lower, upper = _bounds(row, metric)
    interval = f"{_format(lower, metric)} to {_format(upper, metric)}"
    return (
        f"{estimate}\n({interval})"
        if _finite(lower) or _finite(upper)
        else f"{estimate}\n(CI unavailable)"
    )


def _ci_label(frame: pl.DataFrame, field: str = "confidence_level") -> str:
    levels = (
        [value for value in frame[field].unique() if _finite(value)]
        if field in frame.columns
        else []
    )
    if len(levels) == 1:
        return f"{float(levels[0]) * 100:g}% CI"
    return "CI"


def _economic_notes(
    frame: pl.DataFrame, labels: Mapping[str, str], reference: str
) -> list[str]:
    notes = []
    for row in frame.to_dicts():
        key = str(row.get("strategy", ""))
        if key == reference:
            continue
        name = labels.get(key, key)
        missing_intervals: dict[str, list[str]] = {}
        for metric, label in (
            ("cost", "incremental cost"),
            ("qaly", "incremental QALYs"),
        ):
            if not _finite(row.get(f"incremental_{metric}")):
                notes.append(f"{name}: {label} is unavailable in the saved results.")
            if not all(_finite(value) for value in _bounds(row, metric)):
                reason = _explanation(row.get(f"{metric}_precision_status"))
                reason = (
                    reason or "No complete interval or further explanation is saved."
                )
                missing_intervals.setdefault(reason, []).append(label)
        if row.get("replications") == 2:
            notes.append(
                f"{name}: only two paired replications are available; the precision estimate is particularly unstable."
            )
        for reason, outcomes in missing_intervals.items():
            subject = " and ".join(outcomes)
            explanation = (
                f"the {subject} confidence interval is unavailable"
                if len(outcomes) == 1
                else f"confidence intervals for {subject} are unavailable"
            )
            notes.append(f"{name}: {explanation}. {reason.rstrip('.')}.")
        if not _finite(row.get("confidence_level")):
            notes.append(f"{name}: the economic confidence level is not recorded.")
    return notes


HEADINGS = {
    "strategy": "Strategy",
    "model_id": "Model",
    "qaly": "QALYs",
    "life_years": "Life-years",
    "cost": "Cost",
    "target": "Target",
    "achieved": "Achieved",
    "coefficient": "Signal multiplier",
    "n_comparable": "Comparable pairs of women",
    "iterations": "Fitting search steps",
    "wtp": "Willingness to pay ($/QALY)",
    "nmb": "NMB",
    "icer": "ICER ($/QALY)",
    "incremental_nmb": "Incremental NMB",
    "incremental_qaly": "Incremental QALYs",
    "average_cohort_size": "Women",
    "average_cohort_total_cost": "Total cost",
    "average_cohort_total_qaly": "Total QALYs",
    "average_cohort_total_life_years": "Discounted years lived per average cohort",
    "cost_undiscounted": "Cost",
    "life_years_undiscounted": "Years lived per woman (undiscounted)",
    "qaly_undiscounted": "QALYs",
    "probability_best": "Probability of being best",
    "highest_expected_nmb": "Highest expected NMB",
    "highest_probability_best": "Highest probability of being best",
    "cost_se": "Cost standard error",
    "qaly_se": "QALY standard error",
    "information_level": "Information used",
    "selected_label": "Selected model",
    "decision_agreement": "Agrees with real scores",
    "decision_loss": "Decision loss",
    "tied_families": "Tied choices",
}


def _table(
    frame: pl.DataFrame,
    labels: Mapping[str, str],
    columns: tuple[str, ...] | None = None,
    limit: int = 100,
    *,
    markers: bool = True,
    row_classes: Sequence[str] = (),
) -> dict[str, Any]:
    selected = (
        frame
        if columns is None
        else frame.select([column for column in columns if column in frame.columns])
    )
    headings = [
        HEADINGS.get(
            column,
            column if column[:1].isupper() else column.replace("_", " ").capitalize(),
        )
        for column in selected.columns
    ]

    def formatted_rows():
        for row in selected.head(limit).iter_rows(named=True):
            yield [
                _format(
                    labels.get(str(value), value)
                    if column
                    in (
                        "strategy",
                        "reference",
                        "comparator",
                        "model_id",
                        "varied_model_id",
                    )
                    else value,
                    column,
                )
                for column, value in row.items()
            ]

    # Escape every label and cell before marking the table as trusted HTML.
    # Constructing cells directly preserves real newlines in estimate/CI cells.
    identities = {name: key for key in labels for name in (key, labels[key])}

    def cell(value: Any) -> Markup:
        key = identities.get(str(value), "")
        if key and markers:
            return (
                Markup('<span class="strategy-label">')
                + _strategy_marker(key, strategy_styles(labels))
                + escape(value)
                + Markup("</span>")
            )
        return escape(value)

    heading = "".join(f'<th scope="col">{cell(column)}</th>' for column in headings)
    rows = "".join(
        (f'<tr class="{escape(row_classes[index])}">' if row_classes else "<tr>")
        + "".join(
            f'<td data-label="{escape(column)}">{cell(value)}</td>'
            for column, value in zip(headings, row, strict=True)
        )
        + "</tr>"
        for index, row in enumerate(formatted_rows())
    )
    stack = len(selected.columns) > 4 or any(
        "CI" in str(column) or "draw range" in str(column) for column in headings
    )
    classes = "data-table stack-table" if stack else "data-table"
    html = Markup(
        f'<table class="{classes}"><thead><tr>{heading}</tr></thead><tbody>{rows}</tbody></table>'
    )
    return {"html": html, "rows": len(frame), "shown": min(limit, len(frame))}


def _icer(row: Mapping[str, Any]) -> str:
    status = str(row.get("icer_status", "unavailable"))
    value = _format(row.get("icer"), "icer")
    if value != "—":
        return value
    descriptions = {
        "dominant": "Dominant (point estimate)",
        "dominated": "Dominated (point estimate)",
        "strongly_dominated": "Strongly dominated (point estimate)",
        "extendedly_dominated": "Extendedly dominated (point estimate)",
        "reference": "Reference",
        "frontier_origin": "Frontier origin",
    }
    description = descriptions.get(status, status.replace("_", " ").capitalize())
    reason = row.get("icer_null_reason")
    return (
        f"{description}\n{reason}"
        if isinstance(reason, str) and reason
        else description
    )


LEVEL_LABELS = {
    "empirical": "Level 1 — Real scores",
    "roc": "Level 2 — ROC reconstruction",
    "auc": "Level 3 — AUC reconstruction",
}


def _finite(value: Any) -> TypeGuard[Real]:
    return isinstance(value, Real) and bool(np.isfinite(value))


def _prediction_support(record: Mapping[str, Any], *, binary: bool) -> str:
    counts = record.get("sample_counts") or {}
    if not counts:
        return "Not recorded"
    events = _number(counts.get("incident"), 0)
    if binary:
        controls = sum(counts.get(key, 0) for key in ("event_free", "competing_death"))
        return f"{events} cases; {_number(controls, 0)} controls"
    return f"{events} events; {_number(record.get('n_comparable'), 0)} comparable pairs"


def _roc_prediction_view(
    keys, records, tables, labels, metric="ROC AUC"
) -> dict[str, Any]:
    summaries = {
        row["model_id"]: row
        for row in tables.get("roc_summary", pl.DataFrame()).to_dicts()
    }
    rows, measurements, notes = [], [], []
    for key in keys:
        calibration = records["calibration"].get(key, {})
        check = records["validation"].get(key, {})
        summary = summaries.get(key, {})
        independent = _number(check.get("achieved"))
        lower, upper = _bounds(check, "achieved")
        if _finite(lower) and _finite(upper):
            independent += f" ({_number(float(check['confidence']) * 100, 0)}% CI {_number(lower)}–{_number(upper)})"
        else:
            independent += " (CI unavailable)"
        rows.append(
            {
                "Model": labels.get(key, key),
                (
                    "Pooled source AUC"
                    if metric == "Empirical AUC"
                    else "Theoretical AUC"
                ): _number(calibration.get("theoretical_auc")),
                "AUC in calibration sample": _number(calibration.get("achieved")),
                "AUC in independent sample": independent,
                "Independent support": _prediction_support(check, binary=True),
                "Published AUC": _number(summary.get("published_auc")),
                "Harrell C-index (not targeted)": _number(
                    summary.get("secondary_cindex")
                ),
                "Published C-index (comparison only)": _number(
                    summary.get("published_cindex")
                ),
                "Construction completed?": _format(
                    calibration.get("success"), "success"
                ),
            }
        )
        measurements.append(
            {
                "model_id": key,
                "sample_counts": check.get("sample_counts"),
                "n_comparable": check.get("n_comparable"),
                "bootstrap_samples": check.get("bootstrap_samples"),
                "bootstrap_successes": check.get("bootstrap_successes"),
                "AUC reason": check.get("reason"),
                "C-index reason": summary.get("secondary_cindex_reason"),
            }
        )
        if check.get("reason"):
            notes.append(f"{labels.get(key, key)}: {_explanation(check['reason'])}")
    frame = pl.DataFrame(rows, infer_schema_length=None)
    if metric != "ROC AUC":
        frame = frame.drop(
            "Published AUC",
            "Harrell C-index (not targeted)",
            "Published C-index (comparison only)",
        )
    return {
        "metric": metric,
        "table": _table(frame, labels),
        "fitting": _table(pl.DataFrame(), labels),
        "independent": _table(
            pl.DataFrame(measurements, infer_schema_length=None), labels
        ),
        "notes": notes,
        "failures": [],
    }


def _prediction_views(
    tables: Mapping[str, pl.DataFrame],
    config: Mapping[str, Any],
    labels: Mapping[str, str],
) -> list[dict[str, Any]]:
    """Join saved fitting and independent results without inferring fit success."""
    records = {}
    for name in ("calibration", "validation"):
        records[name] = {
            row["model_id"]: row
            for row in tables.get(name, pl.DataFrame()).to_dicts()
            if "model_id" in row
        }
    models = {key: slot["definition"] for key, slot in config.get("models", {}).items()}
    selected = config.get("strategies", list(records["calibration"]))
    groups: dict[str, list[str]] = {}
    for key in selected:
        if key == "conventional":
            continue
        saved = records["calibration"].get(key, records["validation"].get(key, {}))
        generator = saved.get("generator", models.get(key, {}).get("generator"))
        metric = (
            "Empirical AUC"
            if generator == "empirical_scores"
            else "Constructed AUC"
            if generator in {"gaussian_auc", "parametric_auc"}
            and saved.get("preparation_kind") == "construction"
            else "ROC AUC"
            if generator == "roc_curve"
            else "AUC"
            if generator in {"gaussian_auc", "parametric_auc"}
            else "C-index"
        )
        groups.setdefault(metric, []).append(key)
    output = []
    for metric, keys in groups.items():
        if metric in {"ROC AUC", "Constructed AUC", "Empirical AUC"}:
            output.append(_roc_prediction_view(keys, records, tables, labels, metric))
            continue
        rows, fitting, independent, notes, failures = [], [], [], [], []
        validation = pl.DataFrame(
            [
                records["validation"][key]
                for key in keys
                if key in records["validation"]
            ],
            infer_schema_length=None,
        )
        ci = (
            _ci_label(validation, "confidence")
            if len(validation) == len(keys)
            and "confidence" in validation.columns
            and all(_finite(value) for value in validation["confidence"])
            else "CI"
        )
        for key in keys:
            fit = records["calibration"].get(key, {})
            check = records["validation"].get(key, {})
            name = labels.get(key, key)
            fit_success = fit.get("success")
            reached = _format(fit_success, "success")
            reason = _explanation(fit.get("reason"))
            if not fit:
                reason = "No fitting result is saved."
            elif reached == "No" and not reason:
                reason = "The fitting target was not reached; no further explanation is saved."
            if reason:
                note = f"{name} — fitting: {reason}"
                notes.append(note)
                if reached == "No":
                    failures.append(note)
            available = _finite(check.get("achieved"))
            independent_value = _number(check.get("achieved"))
            measurement_reason = _explanation(check.get("reason"))
            if not available:
                independent_value = "Unavailable"
                if not measurement_reason:
                    measurement_reason = (
                        "Independent performance was not measured because the fitting target was not reached."
                        if not check and reached == "No"
                        else "No calculable independent performance measurement is saved."
                    )
            if measurement_reason:
                notes.append(
                    f"{name} — independent sample: {measurement_reason}"
                    + (
                        " Its confidence interval is also unavailable."
                        if not available
                        else ""
                    )
                )
            lower, upper = _bounds(check, "achieved")
            level = check.get("confidence")
            interval_reason = ""
            if _finite(lower) and _finite(upper):
                prefix = (
                    ""
                    if ci != "CI"
                    else (f"{float(level) * 100:g}% CI: " if _finite(level) else "CI: ")
                )
                independent_value += f"\n({prefix}{_number(lower)} to {_number(upper)})"
                if not _finite(level):
                    interval_reason = "The interval is saved, but its confidence level is not recorded."
            else:
                independent_value += "\n(CI unavailable)"
                if not available:
                    interval_reason = "A confidence interval is unavailable because independent performance is unavailable."
                elif check.get("bootstrap_samples") == 0:
                    interval_reason = "No bootstrap samples were requested."
                elif (
                    _finite(check.get("bootstrap_successes"))
                    and check["bootstrap_successes"] < 2
                ):
                    interval_reason = (
                        "Fewer than two bootstrap samples produced a calculable result."
                    )
                else:
                    interval_reason = "No complete confidence interval is saved; no further explanation is recorded."
            if interval_reason and available:
                notes.append(f"{name} — confidence interval: {interval_reason}")
            rows.append(
                {
                    "Model": name,
                    f"Target {metric}": _number(
                        fit.get("target", models.get(key, {}).get("target"))
                    ),
                    f"{metric} in fitting sample": _number(fit.get("achieved")),
                    f"{metric} in independent sample ({ci})": independent_value,
                    "Independent support": _prediction_support(
                        check, binary=metric == "AUC"
                    ),
                    "Fitting target reached?": reached
                    if reached != "—"
                    else "Not recorded",
                }
            )
            fitting.append(
                {
                    "model_id": key,
                    "coefficient": fit.get("coefficient"),
                    "Explanation if fitting failed": reason or "—",
                    "n_comparable": fit.get("n_comparable"),
                    "iterations": fit.get("iterations"),
                }
            )
            independent.append(
                {
                    "model_id": key,
                    "Independent performance calculable?": "Yes" if available else "No",
                    "Explanation": measurement_reason or "—",
                    "n_comparable": check.get("n_comparable"),
                    "bootstrap_successes": check.get("bootstrap_successes"),
                    "bootstrap_samples": check.get("bootstrap_samples"),
                    "Confidence interval note": interval_reason or "—",
                }
            )
        output.append(
            {
                "metric": metric,
                "table": _table(pl.DataFrame(rows, infer_schema_length=None), labels),
                "fitting": _table(
                    pl.DataFrame(fitting, infer_schema_length=None), labels
                ),
                "independent": _table(
                    pl.DataFrame(independent, infer_schema_length=None), labels
                ),
                "notes": notes,
                "failures": failures,
            }
        )
    return output


def _report_views(
    tables: Mapping[str, pl.DataFrame],
    labels: Mapping[str, str],
    reference: str,
    *,
    wtp_values: Sequence[float] | None = None,
    headline_wtp: float | None = None,
) -> dict[str, Any]:
    views = {}
    columns = {
        "summary": ("strategy", "cost", "qaly"),
        "calibration": (
            "model_id",
            "target",
            "achieved",
            "coefficient",
            "success",
            "reason",
        ),
        "ceac": (
            "strategy",
            "wtp",
            "probability_best",
            "highest_expected_nmb",
            "highest_probability_best",
        ),
        "sensitivity": (
            "label",
            "strategy",
            "cost",
            "qaly",
            "incremental_cost",
            "incremental_qaly",
            "icer_status",
            "icer",
            "status",
            "reason",
        ),
    }
    for name, frame in tables.items():
        if name not in {"clinical_outcomes", "psa_draws"}:
            if name == "ceac" and wtp_values is not None and "wtp" in frame.columns:
                frame = frame.filter(
                    pl.col("wtp").cast(pl.Float64).is_in([float(v) for v in wtp_values])
                )
            views[name] = _table(frame, labels, columns.get(name))
    summary = tables.get("summary", pl.DataFrame())
    if not summary.is_empty():
        views["cohort"] = _table(
            summary,
            labels,
            (
                "strategy",
                "average_cohort_size",
                "average_cohort_total_cost",
                "average_cohort_total_life_years",
                "average_cohort_total_qaly",
            ),
        )
        views["undiscounted"] = _table(
            summary,
            labels,
            (
                "strategy",
                "cost_undiscounted",
                "life_years_undiscounted",
                "qaly_undiscounted",
            ),
        )
    nmb = tables.get("nmb", pl.DataFrame())
    headline_nmb = {}
    if _finite(headline_wtp) and {"strategy", "wtp", "incremental_nmb"}.issubset(
        nmb.columns
    ):
        selected_nmb = nmb.filter(pl.col("wtp") == headline_wtp)
        if "reference" in selected_nmb.columns:
            selected_nmb = selected_nmb.filter(pl.col("reference") == reference)
        for (strategy,), rows_at_wtp in selected_nmb.group_by("strategy"):
            if len(rows_at_wtp) == 1:
                headline_nmb[strategy] = rows_at_wtp.row(0, named=True)
    incremental = tables.get("incremental_outcomes", pl.DataFrame())
    if not incremental.is_empty() and "strategy" in incremental.columns:
        rows = []
        ci = _ci_label(incremental)
        for row in incremental.to_dicts():
            if row["strategy"] == reference:
                continue
            rows.append(
                {
                    "Strategy": labels.get(str(row["strategy"]), str(row["strategy"])),
                    f"Incremental cost ({ci})": _estimate(
                        row, "cost", "incremental_cost"
                    ),
                    f"Incremental QALYs ({ci})": _estimate(
                        row, "qaly", "incremental_qaly"
                    ),
                    "ICER ($/QALY) or interpretation": _icer(row),
                }
            )
        if _finite(headline_wtp):
            for display, saved in zip(
                rows,
                incremental.filter(pl.col("strategy") != reference).to_dicts(),
                strict=True,
            ):
                display[f"Incremental NMB per woman ({ci})"] = _estimate(
                    headline_nmb.get(saved["strategy"], {}),
                    "incremental_nmb",
                    "incremental_nmb",
                )
        views["incremental_outcomes"] = _table(
            pl.DataFrame(rows, infer_schema_length=None), labels
        )
        precision_columns = (
            "strategy",
            "replications",
            "cost_se",
            "qaly_se",
            "cost_precision_status",
            "qaly_precision_status",
        )
        views["precision"] = _table(incremental, labels, precision_columns)
    frontier = tables.get("frontier", pl.DataFrame())
    if not frontier.is_empty():
        display = frontier.clone()
        display = display.with_columns(
            pl.Series("Interpretation", [_icer(row) for row in frontier.to_dicts()])
        )
        views["frontier"] = _table(
            display,
            labels,
            ("strategy", "comparator", "cost", "qaly", "Interpretation"),
        )
    nmb = tables.get("nmb", pl.DataFrame())
    if not nmb.is_empty():
        display = nmb.clone()
        heading = f"Incremental NMB ({_ci_label(incremental)})"
        display = display.with_columns(
            pl.Series(
                heading,
                [
                    _estimate(row, "incremental_nmb", "incremental_nmb")
                    for row in nmb.to_dicts()
                ],
            )
        )
        views["nmb"] = _table(display, labels, ("strategy", "wtp", "nmb", heading))
    psa = tables.get("psa_summary", pl.DataFrame())
    if not psa.is_empty():
        display = psa.clone()
        heading = "Incremental cost: mean (95% draw range)"
        display = display.with_columns(
            pl.Series(
                heading,
                [
                    f"{_format(row.get('mean_incremental_cost'), 'cost')}\n({_format(row.get('incremental_cost_p025'), 'cost')} to {_format(row.get('incremental_cost_p975'), 'cost')})"
                    for row in psa.to_dicts()
                ],
            )
        )
        views["psa_summary"] = _table(
            display, labels, ("strategy", "draws", "mean_cost", heading)
        )
    return views


def _clinical_groups(
    frame: pl.DataFrame, labels: Mapping[str, str]
) -> list[dict[str, Any]]:
    summary = _clinical_summary(frame)
    if summary.is_empty():
        return []
    groups = {
        "Screening": {
            "screens": "Screening examinations",
            "true_positive": "True-positive examinations",
            "false_positive": "False-positive examinations",
            "false_negative": "False-negative examinations",
            "true_negative": "True-negative examinations",
            "nonattendance": "Missed appointments",
        },
        "Diagnosis": {
            "diagnoses": "All diagnoses",
            "screen_detected": "Screen-detected",
            "symptomatic": "Symptomatic",
            "diagnosed_in_situ": "In situ",
            "diagnosed_localized": "Localized",
            "diagnosed_regional": "Regional",
            "diagnosed_distant": "Distant",
            "cured": "Cured",
        },
        "Mortality and follow-up": {
            "cancer_deaths": "Breast cancer deaths",
            "other_deaths": "Other-cause deaths",
            "administratively_censored": "Alive at end of follow-up",
        },
    }
    output = []
    for title, metrics in groups.items():
        rows = []
        for metric, label in metrics.items():
            if metric not in summary.columns:
                continue
            row = {"Outcome": label}
            for record in summary.to_dicts():
                row[labels.get(record["strategy"], record["strategy"])] = _number(
                    record[metric], 1
                )
            rows.append(row)
        if rows:
            output.append(
                {
                    "title": title,
                    "table": _table(
                        pl.DataFrame(rows, infer_schema_length=None), labels
                    ),
                }
            )
    return output


def _clinical_summary(frame: pl.DataFrame) -> pl.DataFrame:
    if frame.is_empty() or not {"strategy", "replication"}.issubset(frame.columns):
        return pl.DataFrame()
    expressions = [pl.len().cast(pl.Int64).alias("women")]
    for name in (
        "screens",
        "true_positive",
        "false_positive",
        "true_negative",
        "false_negative",
        "nonattendance",
    ):
        if name in frame.columns:
            expressions.append(pl.col(name).sum())
    if "diagnosis_time" in frame.columns:
        diagnosed = (
            pl.col("diagnosis_time").is_not_null()
            & pl.col("diagnosis_time").cast(pl.Float64).is_finite()
        )
        expressions.append(diagnosed.sum().alias("diagnoses"))
        if "diagnosis_mode" in frame.columns:
            expressions.extend(
                (diagnosed & (pl.col("diagnosis_mode") == mode)).sum().alias(label)
                for mode, label in (
                    ("screen", "screen_detected"),
                    ("symptom", "symptomatic"),
                )
            )
        if "diagnosis_stage" in frame.columns:
            expressions.extend(
                (diagnosed & (pl.col("diagnosis_stage") == stage))
                .sum()
                .alias(f"diagnosed_{stage}")
                for stage in ("in_situ", "localized", "regional", "distant")
            )
    if "death_cause" in frame.columns:
        expressions.extend(
            (pl.col("death_cause") == cause).sum().alias(label)
            for cause, label in (
                ("cancer", "cancer_deaths"),
                ("other", "other_deaths"),
                ("censored", "administratively_censored"),
            )
        )
    if "cured" in frame.columns:
        expressions.append(pl.col("cured").fill_null(False).sum())
    return (
        frame.group_by(["replication", "strategy"])
        .agg(expressions)
        .drop("replication")
        .group_by("strategy")
        .mean()
        .sort("strategy")
    )


def _figure(
    bundle: Path, figure: Figure, filename: str, title: str, caption: str, dpi: int
) -> dict[str, str]:
    image = io.BytesIO()
    FigureCanvasAgg(figure)
    figure.savefig(image, format="png", dpi=dpi, bbox_inches="tight", facecolor="white")
    raw = image.getvalue()
    destination = bundle / "figures" / filename
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(raw)
    mobile = ""
    is_ceac = filename == "ceac.png" or filename.startswith(
        ("experiment_ceac_", "ceac_detail_")
    )
    if is_ceac or filename in {
        "economic_plane.png",
        "economic_plane_replications.png",
        "ceac.png",
        "discrimination.png",
        "replication_outcomes.png",
        "experiment_information_cost.png",
        "experiment_information_qaly.png",
    }:
        figure.set_size_inches(
            4.6,
            max(5.5, 3.0 + 0.65 * len(figure.axes[0].get_legend_handles_labels()[1])),
        )
        axis = figure.axes[0]
        if filename.startswith("experiment_information_"):
            figure.set_size_inches(4.6, 4.8)
            axis.set_xlabel(axis.get_xlabel().replace(" (", "\n("))
        axis.xaxis.set_major_locator(MaxNLocator(nbins=3, steps=[1, 2, 5, 10]))
        if filename != "discrimination.png" and not filename.startswith(
            "experiment_information_"
        ):
            axis.yaxis.set_major_locator(MaxNLocator(nbins=4))
        if filename in {"economic_plane.png", "economic_plane_replications.png"}:
            axis.legend(
                frameon=False,
                loc="lower center",
                bbox_to_anchor=(0.5, 1.04),
                fontsize=10.5,
            )
        elif is_ceac:
            axis.set_yticks([0, 0.25, 0.5, 0.75, 1])
            axis.set_title("")
            axis.legend(
                frameon=False,
                loc="lower center",
                bbox_to_anchor=(0.5, 1.04),
                ncol=1,
                fontsize=9,
            )
            axis.set_xlabel(axis.get_xlabel().replace(" (", "\n("))
            if len(figure.axes) > 1:
                figure.set_size_inches(4.6, 9)
                detail = figure.axes[1]
                detail.set_yticks([0, 0.25, 0.5, 0.75, 1])
                detail.xaxis.set_major_locator(MaxNLocator(nbins=3))
                detail.set_xlabel(detail.get_xlabel().replace(" (", "\n("))
        elif filename == "discrimination.png":
            figure.set_size_inches(4.6, max(5.5, 2 + 1.1 * len(axis.get_yticklabels())))
            axis.set_yticks(
                axis.get_yticks(),
                [
                    fill(label.get_text().replace("\n", " "), width=18)
                    for label in axis.get_yticklabels()
                ],
                fontsize=9,
            )
            axis.set_xlabel("Discrimination (C-index or AUC)")
            axis.legend(
                frameon=False,
                loc="upper center",
                bbox_to_anchor=(0.5, 1.3),
                ncol=1,
                fontsize=10.5,
            )
        elif filename == "replication_outcomes.png":
            figure.set_size_inches(4.6, 7.5)
            grid = figure.add_gridspec(2, 1)
            for index, panel in enumerate(figure.axes):
                panel.set_subplotspec(grid[index])
                panel.xaxis.set_major_locator(MaxNLocator(nbins=4, integer=True))
                panel.yaxis.set_major_locator(MaxNLocator(nbins=4))
        buffer = io.BytesIO()
        figure.savefig(
            buffer, format="png", dpi=dpi, bbox_inches="tight", facecolor="white"
        )
        mobile = base64.b64encode(buffer.getvalue()).decode("ascii")
        destination.with_stem(destination.stem + "_mobile").write_bytes(
            buffer.getvalue()
        )
    if filename.startswith("policy_"):
        count = len(figure.axes)
        height = 4.2 if "allocation_" in filename else 3.5
        if filename == "policy_agreement.png":
            height = 2.4
        figure.set_size_inches(4.8, max(4.4, count * height + 0.8))
        grid = figure.add_gridspec(count, 1)
        for index, axis in enumerate(figure.axes):
            axis.set_subplotspec(grid[index])
            axis.tick_params(labelbottom=True, labelsize=11)
            axis.set_title(axis.get_title(), fontsize=12)
            if filename == "policy_preferences.png":
                axis.set_xticks(
                    range(3),
                    ["Real\nscores", "ROC\nreconstruction", "AUC\nreconstruction"],
                )
            if "allocation_" in filename:
                axis.set_yticks(
                    axis.get_yticks(),
                    [
                        label.get_text().replace(" · ", "\n")
                        for label in axis.get_yticklabels()
                    ],
                    fontsize=11,
                )
            for label in axis.texts:
                label.set_fontsize(11)
                if filename == "policy_preferences.png":
                    label.set_text(
                        label.get_text().replace(" intensive", "\nintensive")
                    )
            axis.set_xlabel(axis.get_xlabel().replace(" (", "\n("), fontsize=11)
        for legend in list(figure.legends):
            entries = [
                (handle, label.get_text())
                for handle, label in zip(
                    legend.legend_handles, legend.get_texts(), strict=True
                )
                if handle is not None
            ]
            legend.remove()
            figure.legend(
                [entry[0] for entry in entries],
                [entry[1] for entry in entries],
                loc="outside upper center",
                ncol=1,
                frameon=False,
                fontsize=11,
            )
        buffer = io.BytesIO()
        figure.savefig(
            buffer, format="png", dpi=dpi, bbox_inches="tight", facecolor="white"
        )
        mobile = base64.b64encode(buffer.getvalue()).decode("ascii")
        destination.with_stem(destination.stem + "_mobile").write_bytes(
            buffer.getvalue()
        )
    figure.clear()
    return {
        "title": title,
        "caption": caption,
        "data": base64.b64encode(raw).decode("ascii"),
        "filename": str(destination.relative_to(bundle)),
        "mobile_data": mobile,
    }


def _paired_replications(frame: pl.DataFrame, reference: str) -> pl.DataFrame:
    required = {"strategy", "replication", "cost", "qaly"}
    if frame.is_empty() or not required.issubset(frame.columns):
        return pl.DataFrame()
    baseline = frame.filter(pl.col("strategy") == reference).select(
        "replication", "cost", "qaly"
    )
    paired = frame.filter(pl.col("strategy") != reference).join(
        baseline,
        on="replication",
        suffix="_reference",
        validate="m:1",
        maintain_order="left",
    )
    return paired.with_columns(
        [
            (pl.col(metric) - pl.col(f"{metric}_reference")).alias(metric)
            for metric in ("cost", "qaly")
        ]
    )


def _ceac_zoom(ceac: pl.DataFrame) -> tuple[float, float] | None:
    changing = []
    for _, group in ceac.group_by("strategy"):
        ordered = group.sort("wtp")
        wtp = ordered["wtp"].to_numpy()
        changes = np.flatnonzero(np.diff(ordered["probability_best"]))
        if len(changes):
            changing.extend((wtp[changes[0]], wtp[changes[-1] + 1]))
    thresholds = ceac["wtp"].to_numpy()
    lower, upper = float(thresholds.min()), float(thresholds.max())
    zoom = None
    if changing and max(changing) - min(changing) < (upper - lower) / 3:
        padding = max((max(changing) - min(changing)) * 0.15, (upper - lower) / 200)
        zoom = (
            max(lower, min(changing) - padding),
            min(upper, max(changing) + padding),
        )
    return zoom


def _figures(
    bundle: Path,
    tables: Mapping[str, pl.DataFrame],
    dpi: int,
    reference: str,
    labels: Mapping[str, str],
    price_unit: str,
    *,
    means_only: bool = False,
) -> list[dict[str, str]]:
    figures = []
    styles = strategy_styles(labels)
    default_style = next(iter(styles.values()))
    money_ticks = FuncFormatter(lambda value, _: _number(value, 0, money=True))
    health_ticks = FuncFormatter(lambda value, _: _number(value, 3))
    reference_label = labels.get(reference, reference)
    paired = _paired_replications(
        tables.get("replication_outcomes", pl.DataFrame()), reference
    )
    summary = tables.get("summary", pl.DataFrame())
    calibration = tables.get("calibration", pl.DataFrame())
    validation = tables.get("validation", pl.DataFrame())
    ceac = tables.get("ceac", pl.DataFrame())
    available = {
        "economics": not summary.is_empty()
        and {"strategy", "cost", "qaly"}.issubset(summary.columns),
        "prediction": not calibration.is_empty()
        and {"model_id", "target", "achieved"}.issubset(calibration.columns),
        "ceac": not ceac.is_empty()
        and {"strategy", "wtp", "probability_best"}.issubset(ceac.columns),
        "precision": not paired.is_empty(),
    }
    with (
        progress.task(
            "Generate figures", sum(available.values()), "figures", eta=False
        ) as active,
        rc_context(
            {
                "font.family": "DejaVu Sans",
                "font.size": 11,
                "axes.spines.top": False,
                "axes.spines.right": False,
                "text.color": "#183449",
                "axes.labelcolor": "#183449",
                "xtick.color": "#526575",
                "ytick.color": "#526575",
                "axes.edgecolor": "#D8E2E8",
                "axes.titleweight": "bold",
                "axes.labelpad": 12,
            }
        ),
    ):
        if available["economics"]:
            active.update(detail="Cost-effectiveness plane · desktop and mobile")
            for show_replications in (
                [False, True] if not paired.is_empty() and not means_only else [False]
            ):
                figure = Figure(figsize=(8.5, 4.8), layout="constrained")
                axis = figure.subplots()
                baseline = summary.filter(pl.col("strategy") == reference)
                is_incremental = (
                    len(baseline) == 1 and len(summary) > 1 and not means_only
                )
                if is_incremental:
                    axis.axhline(0, color="#94a3b8", linewidth=0.8)
                    axis.axvline(0, color="#94a3b8", linewidth=0.8)
                increments = tables.get("incremental_outcomes", pl.DataFrame())
                for row in summary.to_dicts():
                    strategy = str(row["strategy"])
                    style = styles.get(strategy, default_style)
                    if is_incremental and strategy == reference:
                        continue
                    cost, qaly = row["cost"], row["qaly"]
                    if is_incremental:
                        saved = (
                            increments.filter(pl.col("strategy") == strategy)
                            if "strategy" in increments.columns
                            else pl.DataFrame()
                        )
                        if len(saved) == 1:
                            cost, qaly = (
                                saved[0, "incremental_cost"],
                                saved[0, "incremental_qaly"],
                            )
                        else:
                            cost -= baseline[0, "cost"]
                            qaly -= baseline[0, "qaly"]
                        if show_replications and not paired.is_empty():
                            points = paired.filter(pl.col("strategy") == strategy)
                            if not points.is_empty():
                                axis.scatter(
                                    points["qaly"].to_numpy(),
                                    points["cost"].to_numpy(),
                                    s=55,
                                    marker=style["marker"],
                                    facecolors="none",
                                    edgecolors=style["color"],
                                    linewidths=1.5,
                                    label=fill(
                                        f"{labels.get(strategy, strategy)}: paired replications",
                                        width=32,
                                    ),
                                )
                    axis.scatter(
                        qaly,
                        cost,
                        s=110,
                        marker=style["marker"],
                        color=style["color"],
                        edgecolors="white",
                        zorder=3,
                        label=fill(f"{labels.get(strategy, strategy)}: mean", width=32),
                    )
                    if len(summary) <= 4:
                        axis.annotate(
                            fill(labels.get(strategy, strategy), width=26),
                            (qaly, cost),
                            xytext=(10, 12),
                            textcoords="offset points",
                            fontsize=11,
                            fontweight="bold",
                        )
                axis.legend(
                    frameon=False,
                    loc="lower center",
                    bbox_to_anchor=(0.5, 1.04),
                    ncol=2,
                    fontsize=10.5,
                )
                prefix = "Incremental" if is_incremental else "Discounted"
                axis.set_xlabel(f"{prefix} QALYs per woman")
                axis.set_ylabel(f"{prefix} cost per woman ({price_unit})")
                axis.yaxis.set_major_formatter(money_ticks)
                axis.margins(x=0.25, y=0.3)
                span = axis.get_xlim()[1] - axis.get_xlim()[0]
                decimals = max(3, 1 - int(np.floor(np.log10(span)))) if span > 0 else 3
                axis.xaxis.set_major_formatter(
                    FuncFormatter(
                        lambda value, _, digits=decimals: _number(value, digits)
                    )
                )
                axis.xaxis.set_major_locator(MaxNLocator(nbins=5))
                axis.grid(alpha=0.15)
                caption = (
                    (
                        f"Relative to {reference_label}: filled markers show averages; each hollow marker compares the same simulated cohort under both strategies. Differences between cohorts show simulation variation."
                        if show_replications
                        else f"Average cost and QALY differences per woman relative to {reference_label}."
                    )
                    if is_incremental
                    else "Discounted strategy means per woman from the saved results."
                    if means_only
                    else "Discounted strategy means from the saved results. An incremental comparison is unavailable."
                )
                figures.append(
                    _figure(
                        bundle,
                        figure,
                        "economic_plane_replications.png"
                        if show_replications
                        else "economic_plane.png",
                        (
                            "Paired cohort differences"
                            if show_replications
                            else "Incremental cost-effectiveness"
                        )
                        if is_incremental
                        else "Costs and health outcomes",
                        caption,
                        dpi,
                    )
                )
            active.update(1)

        if available["prediction"]:
            active.update(detail="Prediction quality · desktop and mobile")
            figure = Figure(
                figsize=(8.5, max(3.8, 1.8 + 0.8 * len(calibration))),
                layout="constrained",
            )
            axis = figure.subplots()
            for i, row in enumerate(calibration.to_dicts()):
                style = styles.get(str(row["model_id"]), default_style)
                color = style["color"]
                target_value = (
                    row.get("theoretical_auc")
                    if row.get("preparation_kind") == "construction"
                    or row.get("generator") in {"roc_curve", "empirical_scores"}
                    else row["target"]
                )
                axis.scatter(
                    float(target_value) if _finite(target_value) else np.nan,
                    i - 0.18,
                    marker="x",
                    s=60,
                    color=color,
                    label="Target / pooled source" if i == 0 else None,
                )
                axis.scatter(
                    row["achieved"],
                    i,
                    s=45,
                    marker=style["marker"],
                    facecolors="none",
                    edgecolors=color,
                    linewidths=1.5,
                    label="Calibration sample" if i == 0 else None,
                )
                independent = (
                    validation.filter(pl.col("model_id") == row["model_id"])
                    if "model_id" in validation.columns
                    else pl.DataFrame()
                )
                if not independent.is_empty():
                    record = independent.row(0, named=True)
                    lower, upper = _bounds(record, "achieved")
                    if all(
                        isinstance(x, Real) and np.isfinite(x) for x in (lower, upper)
                    ):
                        axis.hlines(i + 0.18, lower, upper, color=color, linewidth=2)
                        axis.vlines([lower, upper], i + 0.14, i + 0.22, color=color)
                    axis.scatter(
                        record["achieved"],
                        i + 0.18,
                        marker=style["marker"],
                        s=45,
                        color=color,
                        label="Independent sample" if i == 0 else None,
                    )
            axis.set_yticks(
                range(len(calibration)),
                [
                    fill(labels.get(key, key), width=24)
                    for key in calibration["model_id"]
                ],
            )
            axis.set_ylim(len(calibration) - 0.5, -0.5)
            axis.set_xlim(
                0.0
                if "theoretical_auc" in calibration.columns
                and calibration["theoretical_auc"].is_not_null().any()
                else 0.45,
                1.01,
            )
            axis.set_xlabel(
                "Discrimination (C-index or AUC, as defined for each model)"
            )
            axis.grid(axis="x", alpha=0.15)
            axis.legend(
                loc="upper center",
                bbox_to_anchor=(0.5, 1.22),
                ncol=3,
                frameon=False,
                fontsize=10.5,
            )
            figures.append(
                _figure(
                    bundle,
                    figure,
                    "discrimination.png",
                    "Prediction quality in calibration and independent samples",
                    f"Crosses mark requested or theoretical discrimination; hollow markers show preparation-sample measurements; filled markers show independent estimates. Bars show saved patient-bootstrap {_ci_label(validation, 'confidence')} when available.",
                    dpi,
                )
            )
            active.update(1)

        if available["ceac"]:
            active.update(
                detail="Cost-effectiveness acceptability curves · desktop and mobile"
            )
            # A full-range plot can hide a real transition near zero even with
            # many saved points. Add a second view of the same data when useful.
            zoom = _ceac_zoom(ceac)
            figure = Figure(figsize=(8.5, 7.5 if zoom else 4.5), layout="constrained")
            axes = figure.subplots(2 if zoom else 1, 1, squeeze=False).ravel()
            axis = axes[0]
            constant_probabilities = []
            for (strategy,), group in ceac.sort("strategy").group_by(
                "strategy", maintain_order=True
            ):
                group = group.sort("wtp")
                style = styles.get(str(strategy), default_style)
                for panel in axes:
                    panel.plot(
                        group["wtp"].to_numpy(),
                        group["probability_best"].to_numpy(),
                        marker=style["marker"] if len(group) <= 25 else None,
                        linestyle=style["line"],
                        linewidth=2,
                        color=style["color"],
                        label=fill(labels.get(str(strategy), str(strategy)), width=26),
                    )
                probability = group[0, "probability_best"]
                if (
                    group["wtp"].n_unique() > 1
                    and group["probability_best"].n_unique() == 1
                    and _finite(probability)
                ):
                    constant_probabilities.append(
                        f"{labels.get(str(strategy), str(strategy))} {_format(probability, 'probability_best')}"
                    )
            for panel in axes:
                panel.set_xlabel(f"Willingness to pay ({price_unit} per QALY)")
                panel.set_ylabel("Probability of being cost-effective")
                panel.xaxis.set_major_formatter(money_ticks)
                panel.xaxis.set_major_locator(MaxNLocator(nbins=4, steps=[1, 2, 5, 10]))
                panel.yaxis.set_major_formatter(PercentFormatter(1, decimals=0))
                panel.set_ylim(-0.03, 1.03)
                panel.grid(alpha=0.15)
            if zoom:
                axis.set_title("Full willingness-to-pay range")
                axes[1].set_title("Detail: where probabilities change")
                axes[1].set_xlim(*zoom)
            axis.legend(frameon=False, loc="center left", bbox_to_anchor=(1, 0.5))
            caption = (
                "Probability of the highest net monetary benefit among the selected strategies. "
                f"Lines join saved probabilities at {ceac['wtp'].n_unique():,} evaluated willingness-to-pay values; "
                "crossings between points are approximate. "
                "Each price draw is shared across strategies and replications; tied winners share probability equally. "
                "More evaluated values improve curve resolution without adding PSA draws."
            )
            if zoom:
                caption += " The detail panel enlarges the same saved values where probabilities change."
            if len(constant_probabilities) == ceac["strategy"].n_unique():
                caption += (
                    " The curves are flat because the saved probabilities are unchanged at every evaluated threshold: "
                    + "; ".join(constant_probabilities)
                    + "."
                )
            figures.append(
                _figure(
                    bundle,
                    figure,
                    "ceac.png",
                    "Cost-effectiveness acceptability curves (CEAC)",
                    caption,
                    dpi,
                )
            )
            active.update(1)

        if available["precision"]:
            active.update(detail="Paired simulation precision · desktop and mobile")
            figure = Figure(figsize=(8.5, 4), layout="constrained")
            axes = figure.subplots(1, 2)
            for (strategy,), group in paired.sort("strategy").group_by(
                "strategy", maintain_order=True
            ):
                style = styles.get(str(strategy), default_style)
                for axis, metric in zip(axes, ("cost", "qaly"), strict=True):
                    axis.scatter(
                        group["replication"].to_numpy() + 1,
                        group[metric].to_numpy(),
                        s=55,
                        color=style["color"],
                        marker=style["marker"],
                        label=fill(labels.get(str(strategy), str(strategy)), width=26),
                    )
                    axis.axhline(0, color="#94a3b8", linewidth=0.8)
                    axis.set_xticks(sorted(paired["replication"].unique() + 1))
                    axis.set_xlabel("Paired replication")
                    axis.margins(x=0.3, y=0.25)
                    axis.grid(alpha=0.15)
            axes[0].set_ylabel(f"Incremental cost ({price_unit})")
            axes[0].yaxis.set_major_formatter(money_ticks)
            axes[1].set_ylabel("Incremental QALYs")
            axes[1].yaxis.set_major_formatter(health_ticks)
            axes[0].legend(frameon=False, fontsize=10.5)
            figures.append(
                _figure(
                    bundle,
                    figure,
                    "replication_outcomes.png",
                    "Paired simulation differences",
                    f"Per-woman differences relative to {reference_label}. Replications describe simulation precision, not uncertainty in model parameters.",
                    dpi,
                )
            )
            active.update(1)
        active.update(detail="")
    return figures


@progress.activity("Prepare report content")
def _roc_figures(
    bundle: Path,
    tables: Mapping[str, pl.DataFrame],
    dpi: int,
    labels: Mapping[str, str],
    models: Mapping[str, Any],
) -> list[dict[str, str]]:
    vertices = tables.get("roc_vertices", pl.DataFrame())
    assumed = tables.get("auc_operating_points", pl.DataFrame())
    if vertices.is_empty() and assumed.is_empty():
        return []
    empirical = tables.get("roc_empirical", pl.DataFrame())
    intervals = tables.get("roc_intervals", pl.DataFrame())
    predictions = tables.get("predictions", pl.DataFrame())
    supplied = (
        vertices["model_id"].unique(maintain_order=True).to_list()
        if not vertices.is_empty()
        else []
    )
    families = (
        assumed["model_id"].unique(maintain_order=True).to_list()
        if not assumed.is_empty()
        else []
    )
    keys = supplied + families
    figure = Figure(
        figsize=(7, 5 + 0.28 * len(keys) if families else 5), layout="constrained"
    )
    axis = figure.subplots()
    axis.plot([0, 1], [0, 1], color="#94a3b8", linestyle=":", label="Chance")
    for key in keys:
        color = strategy_styles(labels)[key]["color"]
        metadata = _json(bundle / "metadata/roc" / key / "metadata.json", {})
        transformation = metadata.get("transformation")
        is_family = key in families
        points = (
            (assumed if is_family else vertices)
            .filter(pl.col("model_id") == key)
            .sort("point_index")
        )
        source_label = (
            _auc_family_label(models[key]["definition"]["roc_family"])
            if is_family
            else ("derived path" if transformation else "supplied path")
        )
        axis.plot(
            points["fpr"],
            points["tpr"],
            color=color,
            marker=None if is_family else "o",
            label=f"{labels.get(key, key)} · {source_label}",
        )
        if transformation:
            original = np.asarray(transformation["original_vertices"])
            axis.plot(
                original[:, 0],
                original[:, 1],
                color=color,
                linestyle=":",
                label=None if families else f"{labels.get(key, key)} original source",
            )
        measured = (
            empirical.filter(pl.col("model_id") == key).sort("point_index")
            if not empirical.is_empty()
            else empirical
        )
        if not measured.is_empty():
            axis.step(
                measured["fpr"],
                measured["tpr"],
                where="post",
                color=color,
                linestyle="--",
                alpha=0.7,
                label=None
                if families
                else f"{labels.get(key, key)} independent sample",
            )
    axis.set(
        xlim=(0, 1),
        ylim=(0, 1),
        xlabel="False-positive rate",
        ylabel="Sensitivity (true-positive rate)",
    )
    if families:
        axis.plot([], [], color="#465467", linestyle="--", label="Independent sample")
        axis.legend(
            loc="upper center",
            bbox_to_anchor=(0.5, -0.16),
            ncols=2,
            frameon=False,
            fontsize=8,
        )
    else:
        axis.legend(fontsize=9)
    figures = [
        _figure(
            bundle,
            figure,
            "roc_comparison.png",
            "Population and independent ROC curves",
            "Solid lines show supplied ROC paths or population curves implied by the selected AUC family. Dashed lines show the empirical ROC in independent women. Dotted lines identify original source paths when supplied curves were varied.",
            dpi,
        )
    ]
    if intervals.is_empty():
        return figures
    distributions = tables.get("score_distributions", pl.DataFrame())
    scaled = (
        set(distributions["model_id"].to_list())
        if not distributions.is_empty()
        else set()
    )
    keys = [key for key in supplied if key not in scaled]
    if not keys:
        return figures
    figure = Figure(figsize=(7, 3.2 * len(keys)), layout="constrained")
    axes = np.asarray(figure.subplots(len(keys), 1, squeeze=False)).ravel()
    for axis, key in zip(axes, keys, strict=True):
        pieces = intervals.filter(pl.col("model_id") == key).sort("score_lower")
        if pieces.is_empty():
            continue
        bins = [*pieces["score_lower"].to_list(), pieces["score_upper"][-1]]
        for group, field, statuses, color in (
            ("Controls", "control_mass", ["event_free", "competing_death"], "#116A88"),
            ("Cases", "case_mass", ["incident"], "#A85D32"),
        ):
            for index, piece in enumerate(pieces.to_dicts()):
                axis.plot(
                    [piece["score_lower"], piece["score_upper"]],
                    [piece[field] / (piece["score_upper"] - piece["score_lower"])] * 2,
                    color=color,
                    linewidth=2,
                    label=f"{group}: theoretical density" if index == 0 else None,
                )
            if not predictions.is_empty():
                sample = predictions.filter(
                    (pl.col("model_id") == key)
                    & (pl.col("role") == "validation")
                    & pl.col("endpoint_status").is_in(statuses)
                )
                if len(sample):
                    axis.hist(
                        sample["score"].to_numpy(),
                        bins=bins,
                        density=True,
                        histtype="step",
                        linestyle="--",
                        color=color,
                        label=f"{group}: independent sample",
                    )
        axis.set(
            title=labels.get(key, key),
            xlim=(0, 1),
            xlabel="Native construction score",
            ylabel="Conditional density",
        )
        axis.legend(fontsize=8)
    figures.append(
        _figure(
            bundle,
            figure,
            "roc_score_distributions.png",
            "Class-conditional score distributions",
            "Each class density integrates to one independently of incidence. Scores are rankings, not cancer probabilities. Histograms use the constructed score intervals.",
            dpi,
        )
    )
    return figures


def _score_operating_table(tables) -> pl.DataFrame:
    native = tables.get("roc_operating_points", pl.DataFrame())
    selected = tables.get("score_scale_operating_points", pl.DataFrame())
    if native.is_empty() or selected.is_empty():
        return native
    return native.rename({"threshold": "native_threshold"}).join(
        selected,
        on=[
            "model_id",
            "point_kind",
            "point_index",
            "native_threshold",
            "target_fpr",
            "target_tpr",
        ],
        how="left",
    )


def _screening_policy_table(tables):
    predictions = tables.get("predictions", pl.DataFrame())
    if predictions.is_empty():
        return pl.DataFrame()
    score, lower, upper = (
        pl.col(name) for name in ("score", "threshold_lower", "threshold_upper")
    )
    return predictions.group_by("model_id", "role", maintain_order=True).agg(
        pl.col("threshold_lower").first(),
        pl.col("threshold_upper").first(),
        pl.len().alias("n_women"),
        (score < lower).sum().alias("n_lower_band"),
        ((score >= lower) & (score < upper)).sum().alias("n_middle_band"),
        (score >= upper).sum().alias("n_upper_band"),
    )


def _sensitivity_sections(bundle, tables, dpi, labels):
    from riskonomix.sensitivity import AREA_LABELS

    catalog = _json(bundle / "metadata/sensitivity_catalog.json", [])
    sections, figures = [], []
    for area, title in AREA_LABELS.items():
        selected = [row for row in catalog if row["area"] == area]
        if not selected or area == "baseline":
            continue
        details = []
        for row in selected:
            scenario_id = row["scenario_id"]
            detail = {**row, "path": None, "tables": []}
            if row["bundle"] and (bundle / row["bundle"] / "report.html").is_file():
                detail["path"] = row["bundle"] + "/report.html"
            if row["changes"]:
                detail["tables"].append(
                    {
                        "title": "Scenario settings",
                        **_table(
                            pl.from_dicts(
                                [
                                    {
                                        "Parameter": c["parameter"],
                                        "Baseline": str(c["baseline"]),
                                        "Scenario": str(c["scenario"]),
                                    }
                                    for c in row["changes"]
                                ]
                            ),
                            labels,
                        ),
                    }
                )
            for name, heading, columns in (
                (
                    "sensitivity",
                    "Costs and health per woman",
                    (
                        "strategy",
                        "cost",
                        "qaly",
                        "incremental_cost",
                        "incremental_qaly",
                        "icer_status",
                        "icer",
                    ),
                ),
                (
                    "sensitivity_nmb",
                    "Net monetary benefit at configured thresholds",
                    ("strategy", "wtp", "nmb", "incremental_nmb"),
                ),
                (
                    "sensitivity_performance",
                    "Requested and achieved prediction performance",
                    (
                        "model_id",
                        "requested",
                        "theoretical_auc",
                        "calibration_achieved",
                        "validation_achieved",
                        "calibration_reason",
                        "validation_reason",
                    ),
                ),
            ):
                data = tables.get(name, pl.DataFrame())
                if not data.is_empty():
                    data = data.filter(pl.col("scenario_id") == scenario_id)
                    if not data.is_empty():
                        detail["tables"].append(
                            {
                                "title": heading,
                                **_table(data, labels, columns, limit=len(data)),
                            }
                        )
            diagnostic_rows = []
            diagnostics = tables.get("sensitivity_clinical_diagnostics", pl.DataFrame())
            if not diagnostics.is_empty():
                for fit in diagnostics.filter(
                    pl.col("scenario_id") == scenario_id
                ).to_dicts():
                    diagnostic_rows.extend(
                        {
                            "Fit": fit["fit"].replace("_", " "),
                            "Diagnostic": key.replace("_", " "),
                            "Value": str(value),
                        }
                        for key, value in json.loads(fit["diagnostics"]).items()
                        if isinstance(value, (int, float, bool)) or key == "reason"
                    )
            if diagnostic_rows:
                detail["tables"].append(
                    {
                        "title": "Clinical fitting diagnostics",
                        **_table(pl.from_dicts(diagnostic_rows), labels),
                    }
                )
            details.append(detail)
        overlays = []
        curves = tables.get("sensitivity_roc", pl.DataFrame())
        if not curves.is_empty() and area in ("accuracy", "combined"):
            for model_id in sorted(
                {m for row in selected for m in row["affected_models"]}
                & set(curves["model_id"].unique())
            ):
                figure = Figure(figsize=(7, 5), layout="constrained")
                axis = figure.subplots()
                used = set()
                for row in [catalog[0], *selected]:
                    if row["run_id"] in used or (
                        row["area"] != "baseline"
                        and model_id not in row["affected_models"]
                    ):
                        continue
                    points = curves.filter(
                        (pl.col("scenario_id") == row["scenario_id"])
                        & (pl.col("model_id") == model_id)
                    ).sort("point_index")
                    if points.is_empty():
                        continue
                    used.add(row["run_id"])
                    axis.plot(
                        points["fpr"],
                        points["tpr"],
                        label=fill(row["label"], 48),
                        linestyle="--" if row["area"] == "baseline" else "-",
                    )
                axis.set(
                    xlabel="False-positive rate",
                    ylabel="True-positive rate",
                    xlim=(0, 1),
                    ylim=(0, 1),
                )
                axis.legend(fontsize=8, loc="lower right")
                filename = f"sensitivity_{area}_{model_id}.png"
                figures.append(
                    _figure(
                        bundle,
                        figure,
                        filename,
                        f"{labels.get(model_id, model_id)}: ROC sensitivity scenarios",
                        "Saved curves show how the selected accuracy scenarios change sensitivity across false-positive rates.",
                        dpi,
                    )
                )
                overlays.append(filename)
        sections.append(
            {"title": title, "area": area, "scenarios": details, "overlays": overlays}
        )
    return sections, figures


def _score_scale_figures(bundle, tables, dpi, labels) -> list[dict[str, str]]:
    rows = tables.get("score_distributions", pl.DataFrame())
    if rows.is_empty():
        return []
    metadata = {
        item["model_id"]: item for item in _json(bundle / "metadata/score_scales.json")
    }
    figures = []
    for key in rows["model_id"].unique(maintain_order=True):
        figure = Figure(figsize=(8, 6), layout="constrained")
        axes = figure.subplots(2, 1)
        for axis, kind in zip(axes, ("original", "final"), strict=True):
            for group, color in (
                ("control", "#116A88"),
                ("case", "#A85D32"),
                ("excluded", "#777777"),
            ):
                selected = rows.filter(
                    (pl.col("model_id") == key)
                    & (pl.col("score_kind") == kind)
                    & (pl.col("group") == group)
                ).sort("bin_index")
                if selected.is_empty():
                    continue
                edges = [*selected["lower"].to_list(), selected["upper"][-1]]
                axis.stairs(
                    selected["density"].to_numpy(),
                    edges,
                    label=(
                        {
                            "control": "Non-cases",
                            "case": "Cases",
                            "excluded": "Excluded from discrimination",
                        }[group]
                        + (
                            f" (n={selected[0, 'n_group']:,})"
                            if "n_group" in selected.columns
                            else ""
                        )
                    ),
                    color=color,
                )
                if group == "control" and kind == "original":
                    axis.plot(
                        (selected["lower"] + selected["upper"]) / 2,
                        selected["theoretical_control_density"],
                        color=color,
                        linestyle=":",
                        label="Specified non-case density",
                    )
            axis.set(
                xlabel="Selected score scale",
                ylabel="Density (each group has area 1)",
                title="Before allocation"
                if kind == "original"
                else "Final screening scores",
            )
            axis.legend(fontsize=8)
        scale = metadata[key]["score_scale"]
        normalization = metadata[key].get("mixture_weights")
        weight_note = (
            f"Supplied weight total: {normalization['supplied_total']}. "
            f"Effective normalized component weights: {json.dumps(normalization['effective'])}. "
            if normalization is not None
            else ""
        )
        figure.suptitle(f"{labels.get(key, key)} — {scale['kind']}")
        figures.append(
            _figure(
                bundle,
                figure,
                f"score_distribution_{key}.png",
                f"{labels.get(key, key)}: score distributions",
                f"Independent validation women. Each group is scaled to area one: height is density, not the number or percentage of women, and can exceed one in narrow score bins. Women with a tumor already present at entry are excluded from this future biological-onset measure, but remain in screening and outcome calculations. The dotted line is the specified non-case distribution. Non-case scale: {json.dumps(scale, sort_keys=True)}. {weight_note}Hard cutoffs use final-score units directly; equal scores remain together at a cutoff.",
                dpi,
            )
        )
    return figures


def load_report_tables(
    bundle: Path, names: Sequence[str] = TABLE_NAMES
) -> dict[str, pl.DataFrame]:
    selected = [
        name for name in names if (bundle / "tables" / f"{name}.parquet").exists()
    ]
    return {
        name: pl.read_parquet(bundle / "tables" / f"{name}.parquet")
        for name in progress.track(
            selected,
            "Load report tables",
            len(selected),
            "tables",
            eta=False,
            describe=str,
        )
    }


def report_context(
    bundle_path: Path | str,
    *,
    tables: dict | None = None,
    config: dict | None = None,
    means_only: bool = False,
    headline_wtp: float | None = None,
) -> dict:
    """Regenerate report.html and figure PNGs without changing numerical files."""
    bundle = Path(bundle_path)
    if config is None:
        config = _json(bundle / "metadata" / "config.json")
    if not isinstance(config, dict):
        raise ValueError("Run bundle requires a saved metadata/config.json object")
    provenance = _json(bundle / "metadata" / "provenance.json", {})
    statuses = _json(bundle / "metadata" / "stage_statuses.json", {})
    if tables is None:
        tables = load_report_tables(bundle)
    progress.detail("Prepare report summaries and tables")
    definitions = _model_labels(config)
    labels = {
        key: config["models"][key]["definition"]["label"]
        if key != "conventional"
        else "Conventional screening"
        for key in definitions
    }
    reference = config.get("reference", "")
    population = config.get("population", {})
    evaluation_women = provenance.get(
        "evaluation_women",
        population.get("cohort_n", 0) * population.get("replications", 0),
    )
    calibration_women = provenance.get(
        "calibration_women", population.get("calibration_n", 0)
    )
    validation_women = provenance.get(
        "validation_women", population.get("validation_n", 0)
    )
    sample = {
        "cohort_size": provenance.get(
            "average_cohort_size", population.get("cohort_n", 0)
        ),
        "replications": population.get("replications", 0),
        "calibration": calibration_women,
        "validation": validation_women,
        "evaluation": evaluation_women,
        "distinct": provenance.get(
            "distinct_women", calibration_women + validation_women + evaluation_women
        ),
        "branches": provenance.get(
            "evaluation_branches", evaluation_women * len(config.get("strategies", []))
        ),
    }
    report_tables = dict(tables)
    views = _report_views(
        report_tables,
        labels,
        reference,
        wtp_values=config.get("economics", {}).get("willingness_to_pay"),
        headline_wtp=headline_wtp,
    )
    prediction_groups = _prediction_views(tables, config, labels)
    clinical_groups = _clinical_groups(
        tables.get("clinical_outcomes", pl.DataFrame()), labels
    )
    dpi = int(config.get("presentation", {}).get("figure_dpi", 130))
    economics = config.get("economics", {})
    prediction_prices = [
        {
            "strategy": key,
            "prediction_cost": slot.get("prediction_cost")
            if slot.get("prediction_cost") is not None
            else economics.get("prediction_cost"),
        }
        for key, slot in config.get("models", {}).items()
    ]
    distinct_prices = {row["prediction_cost"] for row in prediction_prices}
    price_summary = (
        f"All models {_format(prediction_prices[0]['prediction_cost'], 'cost')}"
        if len(distinct_prices) == 1
        else "; ".join(
            f"{row['Model'] if 'Model' in row else labels.get(row['strategy'], row['strategy'])}: {_format(row['prediction_cost'], 'cost')}"
            for row in prediction_prices
        )
    )
    price_unit = (
        f"{economics.get('price_year', 2018)} {economics.get('currency', 'USD')}"
    )
    figures = _figures(
        bundle,
        report_tables,
        dpi,
        reference,
        labels,
        price_unit,
        means_only=means_only,
    )
    figures.extend(_roc_figures(bundle, tables, dpi, labels, config.get("models", {})))
    figures.extend(_score_scale_figures(bundle, tables, dpi, labels))
    sensitivity_sections, sensitivity_figures = _sensitivity_sections(
        bundle, tables, dpi, labels
    )
    figures.extend(sensitivity_figures)
    failures = [
        f"{name.replace('_', ' ').capitalize()}: {_explanation(item.get('reason'))}"
        for name, item in statuses.items()
        if item.get("status") == "failed"
    ]
    failures.extend(note for group in prediction_groups for note in group["failures"])
    roc_metadata = []
    scalar_metadata = []
    family_details = []
    for model in _json(bundle / "metadata/models.json", []) or []:
        law = model.get("state", {}).get("law")
        if law:
            family_details.append(
                {
                    "Model": labels.get(model["model_id"], model["model_id"]),
                    "ROC family": law["kind"],
                    "Population AUC": law["theoretical_auc"],
                    "Construction": law["calculation"],
                    "Parameters": ", ".join(
                        f"{k}={v:g}" if isinstance(v, (float, int)) else f"{k}={v}"
                        for k, v in law["parameters"]
                    ),
                    "Population AUC minus target": law["residual"],
                    "Population solver iterations": law["iterations"]
                    if law["tolerance"] is not None
                    else None,
                    "Population solver tolerance": law["tolerance"],
                    "Occult scores": law["occult_policy"],
                    "Case weight": law["case_weight"],
                }
            )
    for key in config.get("strategies", []):
        scalar = _json(bundle / "metadata" / "scalar" / key / "metadata.json")
        if scalar:
            definition = scalar["definition"]
            details = {
                **definition["source"],
                **{k: v for k, v in definition.items() if k != "source"},
                "origin": scalar["origin"],
                "occult_score_policy": scalar["occult_score_policy"],
            }
            scalar_metadata.append(
                {
                    "label": labels.get(key, key),
                    "warnings": scalar["warnings"],
                    "table": _table(
                        pl.DataFrame(
                            {
                                "Field": list(details),
                                "Saved value": [
                                    json.dumps(v, ensure_ascii=False)
                                    for v in details.values()
                                ],
                            }
                        ),
                        labels,
                    ),
                }
            )
        metadata = _json(bundle / "metadata" / "roc" / key / "metadata.json")
        if metadata:
            definition = metadata["definition"]
            details = {
                **definition["source"],
                **{k: v for k, v in definition.items() if k != "source"},
                **{
                    k: v
                    for k, v in metadata.items()
                    if k
                    not in {
                        "definition",
                        "construction",
                        "normalized_coordinates",
                        "intervals",
                        "boundaries",
                        "warnings",
                    }
                },
            }
            roc_metadata.append(
                {
                    "label": labels.get(key, key),
                    "warnings": metadata["warnings"],
                    "table": _table(
                        pl.DataFrame(
                            {
                                "Field": list(details),
                                "Saved value": [
                                    json.dumps(v, ensure_ascii=False)
                                    for v in details.values()
                                ],
                            }
                        ),
                        labels,
                    ),
                }
            )
    cancellation = tables.get("psa_summary", pl.DataFrame())
    canceled_strategies = []
    if {"strategy", "prediction_price_cancels"}.issubset(cancellation.columns):
        canceled_strategies = [
            labels.get(str(row["strategy"]), str(row["strategy"]))
            for row in cancellation.to_dicts()
            if row["prediction_price_cancels"]
            and row["strategy"] != config.get("reference")
        ]
    context = {
        "title": config.get("presentation", {}).get("title", DEFAULT_TITLE),
        "study_name": config.get("study_name", bundle.parent.name),
        "run_id": provenance.get("run_id", bundle.name),
        "reference": labels.get(
            config.get("reference", ""), config.get("reference", "")
        ),
        "strategies": [
            {
                "label": definitions.get(key, key),
                "marker": _strategy_marker(key, strategy_styles(labels)),
            }
            for key in config.get("strategies", [])
        ],
        "strategy_styles": strategy_styles(labels),
        "sampling_support": _table(
            _sampling_support_view(tables.get("sampling_support", pl.DataFrame())),
            labels,
        ),
        "coefficient_table": _table(
            pl.DataFrame(
                [
                    {
                        "model": key,
                        "outcome": outcome,
                        "age_center": effects["reference_age"],
                        "age_coefficient": effects[outcome]["beta_age"],
                        "intercept": effects[outcome]["intercept"],
                        **{
                            f"density_{d}": effects[outcome]["density_effects"][i]
                            for i, d in enumerate("ABCD")
                        },
                        "residual_sd": effects[outcome]["residual_sd"],
                    }
                    for key, spec in config.get("models", {}).items()
                    if (effects := spec.get("covariate_effects"))
                    for outcome in ("case", "control")
                ]
            ),
            labels,
        ),
        "headline_wtp": headline_wtp,
        "cutoff_audit": _table(tables.get("cutoff_audit", pl.DataFrame()), labels),
        "failures": list(dict.fromkeys(failures)),
        "prediction_prices": _table(
            pl.DataFrame(prediction_prices, infer_schema_length=None),
            labels,
            markers=not means_only,
        ),
        "prediction_price_summary": price_summary,
        "has_conventional": "conventional" in config.get("strategies", []),
        "roc_metadata": roc_metadata,
        "scalar_metadata": scalar_metadata,
        "has_unequal_binormal": any(
            row["ROC family"] == "binormal_unequal" for row in family_details
        ),
        "auc_family_table": _table(
            pl.DataFrame(family_details, infer_schema_length=None), labels
        ),
        "has_roc": any(group["metric"] == "ROC AUC" for group in prediction_groups),
        "has_gaussian": any(
            slot["definition"]["generator"] in {"gaussian_auc", "gaussian_cindex"}
            for slot in config.get("models", {}).values()
        ),
        "roc_operating_table": _table(_score_operating_table(tables), labels),
        "screening_policy_table": _table(_screening_policy_table(tables), labels),
        "score_atoms_table": _table(
            pl.DataFrame(
                [
                    {
                        "model_id": item["model_id"],
                        **{
                            ("atom_score" if key == "score" else key): value
                            for key, value in atom.items()
                        },
                    }
                    for item in _json(bundle / "metadata/score_scales.json", [])
                    for atom in item["roc_atoms"]
                ]
            ),
            labels,
        ),
        "has_predictions": any(
            key != "conventional" for key in config.get("strategies", [])
        ),
        "clinical_groups": clinical_groups,
        "allocation_enabled": config.get("prediction", {})
        .get("age_density_allocation", {})
        .get("enabled", False),
        "allocation_config": config.get("prediction", {}).get(
            "age_density_allocation", {}
        ),
        "allocation_table": _table(
            tables.get("allocation_diagnostics", pl.DataFrame()),
            labels,
            columns=(
                "model_id",
                "role",
                "replication",
                "n_eligible",
                "n_excluded",
                "original_auc",
                "final_auc",
                "original_cindex",
                "final_cindex",
                "target",
                "coefficient",
                "tuned",
                "target_matched",
                "residual",
                "reason",
            ),
        ),
        "allocation_detail_table": _table(
            tables.get("allocation_diagnostics", pl.DataFrame()), labels
        ),
        "allocation_trace_table": _table(
            tables.get("allocation_traces", pl.DataFrame()), labels
        ),
        "allocation_subgroup_table": _table(
            tables.get("allocation_subgroups", pl.DataFrame()), labels
        ),
        "clinical_calibration": _json(
            bundle / "metadata" / "clinical_calibration.json", {}
        ),
        "detection_calibration": _json(
            bundle / "metadata/detection_calibration.json", {}
        ),
        "density_table": _table(
            tables.get("density_diagnostics", pl.DataFrame()), labels
        ),
        "density_enabled": config.get("density", {}).get("mechanism", "none") != "none",
        "detection_validation_table": _table(
            tables.get("detection_validation", pl.DataFrame()).rename(
                {
                    "target": "Published sensitivity",
                    "achieved": "Sensitivity on independent histories",
                    "difference_pp": "Difference (percentage points)",
                    "target_matched": "Within reporting tolerance",
                },
                strict=False,
            ),
            labels,
            columns=(
                "age_group",
                "density",
                "interval",
                "cancer_type",
                "Published sensitivity",
                "Sensitivity on independent histories",
                "Difference (percentage points)",
                "Within reporting tolerance",
            ),
        ),
        "cure_diagnostics_table": _table(
            tables.get("clinical_calibration", pl.DataFrame()).rename(
                {
                    "treated_target": "Requested ten-year survival",
                    "achieved_survival": "Achieved ten-year survival",
                    "cure": "Applied cure probability",
                    "residual_pp": "Difference (percentage points)",
                    "target_matched": "Survival target matched",
                },
                strict=False,
            ),
            labels,
            columns=(
                "stage",
                "age_group",
                "size_group",
                "subtype",
                "Requested ten-year survival",
                "Achieved ten-year survival",
                "Applied cure probability",
                "Difference (percentage points)",
                "Survival target matched",
            ),
            limit=200,
        ),
        "modality_label": "2D digital mammography"
        if config.get("detection", {}).get("mechanism") == "cisnet_2018_digital"
        else "Historical film mammography",
        "prediction_groups": prediction_groups,
        "cindex_tie_tolerance": config["prediction"]["cindex_score_tie_tolerance"],
        "economic_available": not tables.get("summary", pl.DataFrame()).is_empty(),
        "economic_notes": _economic_notes(
            tables.get("incremental_outcomes", pl.DataFrame()), labels, reference
        ),
        "cost_discount": _format(
            economics.get("cost_discount_rate"), "probability_best"
        ),
        "health_discount": _format(
            economics.get("health_discount_rate"), "probability_best"
        ),
        "price_unit": price_unit,
        "sample": sample,
        "screening": config.get("screening", {}),
        "population": population,
        "economics": config.get("economics", {}),
        "views": views,
        "figures": figures,
        "has_ceac": ("ceac" in report_tables and not report_tables["ceac"].is_empty()),
        "sensitivity_sections": sensitivity_sections,
        "psa_ran": "valuation_psa" in config.get("analyses", []),
        "psa_failed": statuses.get("valuation_psa", {}).get("status") == "failed",
        "psa_failure_reason": _explanation(
            statuses.get("valuation_psa", {}).get("reason")
        ),
        "canceled_strategies": canceled_strategies,
    }
    return context


def render_context(
    bundle_path: Path | str, context: Mapping[str, Any], *, package: str = "riskonomix"
) -> Path:
    """Write a self-contained report using an application's packaged template."""
    environment = Environment(
        loader=PackageLoader(package, "templates"),
        autoescape=True,
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    environment.filters["compact"] = lambda value: (
        f"{value:,.1f}".rstrip("0").rstrip(".")
        if isinstance(value, Real)
        else str(value)
    )
    destination = Path(bundle_path) / "report.html"
    temporary = destination.with_suffix(".html.tmp")
    with progress.task("Render and write HTML report", eta=False):
        temporary.write_text(
            environment.get_template("report.html.j2").render(**context),
            encoding="utf-8",
        )
        temporary.replace(destination)
    return destination


def render_report(bundle_path: Path | str) -> Path:
    """Regenerate presentation without simulation or changing numerical tables."""
    return render_context(bundle_path, report_context(bundle_path))


# Reusable saved-result presentation components.
sampling_support_view = _sampling_support_view
explanation = _explanation
read_json = _json
auc_family_label = _auc_family_label
model_labels = _model_labels
strategy_marker = _strategy_marker
number = _number
format = _format
bounds = _bounds
estimate = _estimate
ci_label = _ci_label
economic_notes = _economic_notes
table = _table
icer = _icer
finite = _finite
prediction_support = _prediction_support
roc_prediction_view = _roc_prediction_view
prediction_views = _prediction_views
report_views = _report_views
clinical_groups = _clinical_groups
clinical_summary = _clinical_summary
figure = _figure
paired_replications = _paired_replications
ceac_zoom = _ceac_zoom
figures = _figures
roc_figures = _roc_figures
score_operating_table = _score_operating_table
screening_policy_table = _screening_policy_table
sensitivity_sections = _sensitivity_sections
score_scale_figures = _score_scale_figures
