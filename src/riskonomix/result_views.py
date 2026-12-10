"""Small saved-result projections; independent of rendering and execution."""

from __future__ import annotations

from collections import Counter

import polars as pl

from riskonomix.preparation import prediction_preparation


def clinical_summary(frame: pl.DataFrame) -> pl.DataFrame:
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


def result_payload(result) -> dict:
    """Presentation data from saved tables only; missing tables stay unavailable."""
    from riskonomix.config import Settings
    from riskonomix.persistence import read_json

    settings = Settings.model_validate(
        read_json(result.output_dir / "metadata/config.json")
    )
    names = (
        "summary",
        "incremental_outcomes",
        "replication_outcomes",
        "nmb",
        "frontier",
        "clinical_summary",
        "ceac",
        "psa_summary",
        "psa_strategy_outcomes",
        "score_distributions",
        "validation",
        "calibration",
        "clinical_calibration",
        "detection_calibration",
        "detection_validation",
        "cutoff_audit",
        "risk_bands",
        "sensitivity",
        "sensitivity_nmb",
        "sensitivity_catalog",
    )
    tables = {
        name: result.table(name).to_dicts()
        for name in names
        if (result.output_dir / "tables" / f"{name}.parquet").exists()
    }
    labels = {s: settings.strategy_label(s) for s in settings.strategies}
    frequencies = Counter(labels.values())
    labels = {
        s: f"{label} · {s}" if frequencies[label] > 1 else label
        for s, label in labels.items()
    }
    checks = []
    for name, label in (
        ("clinical_calibration", "Clinical cure targets"),
        ("detection_calibration", "Mammography calibration targets"),
        ("detection_validation", "Mammography validation targets"),
    ):
        rows = tables.get(name, [])
        if rows:
            checks.append(
                {
                    "name": label,
                    "table": name,
                    "total": len(rows),
                    "defined": sum(r["calculation_defined"] is True for r in rows),
                    "matched": sum(r["target_matched"] is True for r in rows),
                }
            )
    return {
        "title": settings.presentation.title,
        "reference": settings.reference,
        "labels": labels,
        "settings": settings.model_dump(mode="json"),
        "preparation": prediction_preparation(settings).to_dict(),
        "statuses": result.statuses(),
        "provenance": read_json(result.output_dir / "metadata/provenance.json"),
        "storage": read_json(result.output_dir / "metadata/storage.json"),
        "tables": tables,
        "scientific_checks": checks,
        "unavailable": [name for name in names if name not in tables],
    }


COMPARISON_TABLES = ("incremental_outcomes", "nmb", "frontier", "replication_outcomes")


def comparison_payload(result, reference: str) -> dict:
    """Comparisons against another strategy, recomputed from saved replications.

    Uses the engine's own analysis on the bundle's saved paired replication
    outcomes and the run's willingness-to-pay values. Read-only: nothing is
    written and no simulation or randomness is involved.
    """
    from riskonomix.config import Settings
    from riskonomix.economics import analyze_replications
    from riskonomix.persistence import read_json

    settings = Settings.model_validate(
        read_json(result.output_dir / "metadata/config.json")
    )
    if reference not in settings.strategies:
        raise ValueError(f"Unknown strategy: {reference}")
    if reference == settings.reference:
        tables = {name: result.table(name) for name in COMPARISON_TABLES}
    else:
        analysis = analyze_replications(
            result.table("replication_outcomes"),
            result.table("economic_totals"),
            reference,
            settings.economics.willingness_to_pay,
            settings.economics.confidence_level,
        )
        tables = {name: analysis[name] for name in COMPARISON_TABLES}
    return {
        "reference": reference,
        "tables": {name: frame.to_dicts() for name, frame in tables.items()},
    }
