"""Small saved-result projections; independent of rendering and execution."""

from __future__ import annotations

import polars as pl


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
        "nmb",
        "frontier",
        "clinical_summary",
        "ceac",
        "psa_summary",
        "score_distributions",
        "validation",
        "calibration",
        "cutoff_audit",
        "sensitivity",
        "sensitivity_nmb",
    )
    tables = {
        name: result.table(name).to_dicts()
        for name in names
        if (result.output_dir / "tables" / f"{name}.parquet").exists()
    }
    return {
        "title": settings.presentation.title,
        "reference": settings.reference,
        "labels": {s: settings.strategy_label(s) for s in settings.strategies},
        "settings": settings.model_dump(mode="json"),
        "statuses": result.statuses(),
        "provenance": read_json(result.output_dir / "metadata/provenance.json"),
        "storage": read_json(result.output_dir / "metadata/storage.json"),
        "tables": tables,
        "unavailable": [name for name in names if name not in tables],
    }
