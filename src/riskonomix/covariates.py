"""Fixed external equations for within-outcome score ordering."""

from __future__ import annotations

import csv
import hashlib
import io
import math
from pathlib import Path

from riskonomix.config import CovariateEffects, CovariateEquation


def load_coefficients(path: Path, model: str) -> CovariateEffects:
    content = path.read_bytes()
    rows = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))
    equations = {}
    for cohort, outcome in (("cases", "case"), ("non_cases", "control")):
        selected = [
            r
            for r in rows
            if r["cohort"] == cohort
            and r["model"] == model
            and r["age_adjustment"] == "linear"
        ]
        terms = {r["term"]: r for r in selected}
        required = {"intercept", "age_centered_50", *(f"density_{d}" for d in "ABCD")}
        if len(selected) != len(required) or set(terms) != required:
            raise ValueError(
                f"Incomplete or duplicate linear coefficients: {model}/{cohort}"
            )
        if any(r["fit_status"] != "ok" for r in selected):
            raise ValueError(f"Undefined external coefficient fit: {model}/{cohort}")
        for row in selected:
            sd = float(row["residual_sd"])
            if (
                not math.isfinite(sd)
                or sd <= 0
                or not math.isclose(
                    float(row["normalized_coefficient"]),
                    float(row["coefficient"]) / sd,
                    rel_tol=1e-13,
                    abs_tol=1e-15,
                )
            ):
                raise ValueError(
                    "External coefficient normalization does not reconcile"
                )
        values = {k: float(r["normalized_coefficient"]) for k, r in terms.items()}
        if (
            any(float(r["normalized_residual_sd"]) != 1.0 for r in selected)
            or values["density_A"] != 0
        ):
            raise ValueError(
                "Coefficients require residual SD 1 and density A as reference"
            )
        equations[outcome] = CovariateEquation(
            intercept=values["intercept"],
            beta_age=values["age_centered_50"],
            density_effects=tuple(values[f"density_{d}"] for d in "ABCD"),
            residual_sd=1.0,
        )
    return CovariateEffects(
        reference_age=50.0,
        source_sha256=hashlib.sha256(content).hexdigest(),
        **equations,
    )
