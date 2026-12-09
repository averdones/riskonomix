"""Saved screening-threshold diagnostics for all prediction methods."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
import polars as pl
from scipy.special import ndtr, ndtri

from riskonomix.config import Settings

if TYPE_CHECKING:
    from riskonomix.study import PreparedStudy


def cutoff_audit(
    prepared: PreparedStudy,
    settings: Settings,
    root: Path,
    scenario_id: str = "baseline",
    *,
    predictions: pl.DataFrame | None = None,
) -> tuple[list[dict], list[dict]]:
    """Audit each frozen cutoff and the share of women in every risk band."""
    from riskonomix.empirical import EmpiricalConstruction
    from riskonomix.prediction import FitResult
    from riskonomix.score_scale import transform_for

    if predictions is None:
        predictions = pl.read_parquet(root / "tables/predictions.parquet")
    from riskonomix.study import prepare_strategies

    strategy_cutoffs = prepare_strategies(settings, prepared.models, predictions)
    selected_frames = [
        predictions.filter(pl.col("model_id") == s.model_id).with_columns(
            pl.lit(s.strategy_id).alias("strategy"),
            pl.lit(list(s.thresholds), dtype=pl.List(pl.Float64)).alias("thresholds"),
        )
        for s in strategy_cutoffs
        if s.model_id is not None and s.thresholds is not None
    ]
    if not selected_frames:
        return [], []
    predictions = pl.concat(selected_frames)

    states = {m.model_id: m.state for m in prepared.models}
    rows, band_rows = [], []
    ordered = predictions.sort(
        "strategy", "model_id", "role", "replication", "woman_id"
    )
    for (strategy, model_id, role), group in ordered.group_by(
        "strategy", "model_id", "role", maintain_order=True
    ):
        score = group["score"].to_numpy()
        cutoffs = [float(x) for x in group["thresholds"][0]]
        if not np.isfinite(score).all():
            raise ValueError("Cutoff audit found nonfinite scores")
        intervals = settings.strategy_policy(strategy).intervals_years
        counts = np.bincount(
            np.searchsorted(cutoffs, score, side="right"), minlength=len(intervals)
        )
        bounds = [None, *cutoffs, None]
        band_rows.extend(
            {
                "scenario_id": scenario_id,
                "model_id": model_id,
                "strategy": strategy,
                "role": role,
                "band": i + 1,
                "band_count": len(intervals),
                "lower": bounds[i],
                "upper": bounds[i + 1],
                "n_women": int(counts[i]),
                "fraction": float(counts[i] / len(score)),
                "interval_years": float(interval),
            }
            for i, interval in enumerate(intervals)
        )
        status = group["endpoint_status"].to_numpy()
        case, control = (
            status == "incident",
            np.isin(status, ["event_free", "competing_death"]),
        )
        spec = settings.model_definition(model_id)
        state = states[model_id]
        mapping = transform_for(settings, model_id, state)
        for index, cutoff in enumerate(cutoffs, start=1):
            efpr = etpr = None
            if spec.generator == "roc_curve":
                expected = mapping.roc_rates(cutoff)
                efpr, etpr = expected["selected_fpr_ge"], expected["selected_tpr_ge"]
            elif spec.generator == "empirical_scores":
                assert isinstance(state, EmpiricalConstruction)
                if state.covariates:
                    from riskonomix.empirical import conditional_rates

                    efpr, etpr = conditional_rates(state, cutoff, group)
                else:
                    efpr, etpr = state.rates(cutoff)
            elif isinstance(state, FitResult) and state.law is not None:
                # Retain the original equal-binormal audit arithmetic on interior
                # selected-scale CDFs. Direct upper tails also cover saturation.
                cdf = (
                    mapping.selected_control_cdf(cutoff)
                    if (
                        state.generator == "gaussian_auc"
                        and spec.score_scale.kind != "native"
                    )
                    else None
                )
                if cdf is not None and 0 < cdf < 1:
                    efpr = 1 - cdf
                    etpr = float(
                        ndtr(
                            state.law.reference_separation / mapping.control_sd
                            - ndtri(cdf)
                        )
                    )
                else:
                    efpr = mapping.selected_control_fpr(cutoff)
                    etpr = float(state.law.tpr(efpr))
            selected = score >= cutoff
            rows.append(
                {
                    "scenario_id": scenario_id,
                    "model_id": model_id,
                    "strategy": strategy,
                    "role": role,
                    "cutoff_index": index,
                    "cutoff": cutoff,
                    "n_total": len(score),
                    "n_cases": int(case.sum()),
                    "n_controls": int(control.sum()),
                    "at_or_above": int(selected.sum()),
                    "selection_fraction": float(selected.mean()),
                    "equal_to_cutoff": int(np.sum(score == cutoff)),
                    "observed_fpr": float(selected[control].mean())
                    if control.any()
                    else None,
                    "observed_tpr": float(selected[case].mean())
                    if case.any()
                    else None,
                    "expected_fpr": efpr,
                    "expected_tpr": etpr,
                }
            )
    clinical_path = root / "tables/clinical_outcomes.parquet"
    if clinical_path.exists():
        clinical = pl.read_parquet(clinical_path)
        for strategy in settings.strategies:
            model_id = settings.strategy_model(strategy)
            if model_id is None:
                continue
            arm = clinical.filter(pl.col("strategy") == strategy)
            if len(arm):
                selected = predictions.filter(
                    (pl.col("strategy") == strategy) & (pl.col("role") == "evaluation")
                )
                joined = arm.join(
                    selected.select(
                        "woman_id",
                        "replication",
                        "thresholds",
                        pl.col("score").alias("prediction_score"),
                    ),
                    on=["woman_id", "replication"],
                    validate="1:1",
                )
                if len(joined) != len(arm):
                    raise ValueError("Clinical branch lacks its saved screening score")
                if not joined["score"].equals(joined["prediction_score"]):
                    raise ValueError(
                        "Clinical scores disagree with saved final predictions"
                    )
                intervals = settings.strategy_policy(strategy).intervals_years
                for row in joined.select(
                    "score", "thresholds", "interval_years"
                ).iter_rows(named=True):
                    index = int(
                        np.searchsorted(row["thresholds"], row["score"], side="right")
                    )
                    if row["interval_years"] != intervals[index]:
                        raise ValueError(
                            "Clinical screening interval disagrees with final-score cutoffs"
                        )
    return rows, band_rows
