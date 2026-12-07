"""Age-only density trajectories and transparent reconstruction of transitions.

The 2018 common-input prevalence and invasive relative risks are published.
Adjacent-category transitions matching those marginals are a Riskonomix derivation.
"""

from __future__ import annotations

import math
from bisect import bisect_right
from itertools import product
from typing import TYPE_CHECKING, Any

from riskonomix.randomness import uniform

if TYPE_CHECKING:
    from riskonomix.clinical import History
    from riskonomix.config import Settings
    from riskonomix.inputs import InputData

DENSITIES = ("A", "B", "C", "D")
DENSITY_AGES = (40, 50, 65)


def derive_transitions(
    prevalence: tuple[tuple[float, ...], ...],
) -> tuple[tuple[tuple[float, ...], ...], ...]:
    """Unique stay/drop-one matrices: cumulative marginal gain / source mass."""
    if len(prevalence) != 3 or any(
        len(row) != 4
        or any(not math.isfinite(p) or p <= 0 for p in row)
        or abs(sum(row) - 1) > 1e-12
        for row in prevalence
    ):
        raise ValueError(
            "Density prevalence must contain three positive normalized rows"
        )
    matrices = []
    for previous, following in zip(prevalence, prevalence[1:], strict=False):
        rows = [(1.0, 0.0, 0.0, 0.0)]
        for k in range(1, 4):
            drop = (sum(following[:k]) - sum(previous[:k])) / previous[k]
            if not 0 <= drop <= 1:
                raise ValueError(
                    "Density marginals cannot be reached by stay/drop-one transitions"
                )
            rows.append(
                tuple(
                    drop if j == k - 1 else 1 - drop if j == k else 0.0
                    for j in range(4)
                )
            )
        matrices.append(tuple(rows))
    return tuple(matrices)


def validate_trajectory(path: tuple[str, ...]) -> None:
    if not path:
        return
    if len(path) != 3 or any(d not in DENSITIES for d in path):
        raise ValueError("Density trajectory requires categories at 40, 50 and 65")
    if any(
        DENSITIES.index(a) - DENSITIES.index(b) not in (0, 1)
        for a, b in zip(path, path[1:], strict=False)
    ):
        raise ValueError("Density can only stay or decrease one category")


def density_at(path: tuple[str, ...], age: float) -> str | None:
    return path[bisect_right(DENSITY_AGES, age) - 1] if path and age >= 40 else None


def draw_density(settings: Settings, inputs: InputData, key: tuple) -> tuple[str, ...]:
    if not settings.density.enabled:
        return ()
    path = []
    probabilities = inputs.density_prevalence[0]
    for k, age in enumerate(DENSITY_AGES):
        draw = uniform(settings.execution.seed, *key, "density", age)
        cumulative = 0.0
        category = 3
        for j, probability in enumerate(probabilities):
            cumulative += probability
            if draw < cumulative:
                category = j
                break
        path.append(DENSITIES[category])
        if k < 2:
            probabilities = inputs.density_transitions[k][category]
    return tuple(path)


def density_paths(inputs: InputData) -> tuple[tuple[tuple[str, ...], float], ...]:
    """Enumerate supported paths for stratified references, not study allocation."""
    paths = []
    for a, b, c in product(range(4), repeat=3):
        weight = (
            inputs.density_prevalence[0][a]
            * inputs.density_transitions[0][a][b]
            * inputs.density_transitions[1][b][c]
        )
        if weight > 0:
            paths.append(((DENSITIES[a], DENSITIES[b], DENSITIES[c]), weight))
    return tuple(paths)


def density_diagnostics(
    histories: tuple[History, ...], settings: Settings, inputs: InputData
) -> list[dict[str, Any]]:
    """Checks of retained potential histories, not observed population incidence.

    Reference prevalence describes the unselected generator; retained distributions
    can differ after pre-entry eligibility selection. No clinical branch is counted.
    """
    if not settings.density.enabled:
        return []
    from riskonomix.clinical import (
        calendar_year,
        onset_probability,
        population_onset_rate,
    )

    cycle = settings.disease.cycle_years
    labels = ("under40", "40-49", "50-64", "65+")
    cells: dict[tuple[str, int, int, str], dict[str, Any]] = {}
    probabilities: dict[tuple[float, str | None], float] = {}
    baseline: dict[float, float] = {}
    for history in histories:
        for band, age in enumerate(
            (settings.population.preparation_age, *DENSITY_AGES)
        ):
            densities = ("unavailable",) if band == 0 else DENSITIES
            for j, density in enumerate(densities):
                key = (history.role, history.replication, band, density)
                if key not in cells:
                    prev = 1.0 if band == 0 else inputs.density_prevalence[band - 1][j]
                    risk = (
                        1.0 if band == 0 else inputs.density_relative_risks[band - 1][j]
                    )
                    mean = (
                        1.0
                        if band == 0
                        else sum(
                            p * r
                            for p, r in zip(
                                inputs.density_prevalence[band - 1],
                                inputs.density_relative_risks[band - 1],
                                strict=True,
                            )
                        )
                    )
                    cells[key] = dict(
                        role=history.role,
                        replication=history.replication,
                        age_group=labels[band],
                        density=density,
                        source_prevalence=prev,
                        relative_risk=risk,
                        source_mean_relative_risk=mean,
                        retained_women=0,
                        trajectory_count=0,
                        retained_prevalence=0.0,
                        eligible_person_years=0.0,
                        onsets=0,
                        lmp_onsets=0,
                        progressive_onsets=0,
                        expected_onsets=0.0,
                        population_average_expected_onsets=0.0,
                        potential_onset_rate_per_100000=None,
                    )
                row = cells[key]
                row["retained_women"] += 1
                row["trajectory_count"] += int(
                    (density_at(history.density, age) or "unavailable") == density
                )
        onsets = {episode.onset_age: episode for episode in history.episodes}
        for k in range(
            round((history.followup_age - settings.population.preparation_age) / cycle)
        ):
            age = settings.population.preparation_age + k * cycle
            end = age + cycle
            if history.other_death_age is not None and end >= history.other_death_age:
                break
            episode = history.episode_at(age)
            if episode is not None and (
                episode.regression_age is None or age < episode.regression_age
            ):
                continue
            density = density_at(history.density, age)
            band = bisect_right(DENSITY_AGES, age)
            row = cells[
                history.role, history.replication, band, density or "unavailable"
            ]
            if (age, density) not in probabilities:
                probabilities[age, density] = onset_probability(
                    age, calendar_year(age, settings), settings, inputs, density
                )
            if age not in baseline:
                rate = population_onset_rate(
                    age, calendar_year(age, settings), settings, inputs
                )
                baseline[age] = -math.expm1(-cycle * rate)
            row["eligible_person_years"] += cycle
            row["expected_onsets"] += probabilities[age, density]
            row["population_average_expected_onsets"] += baseline[age]
            if end in onsets:
                row["onsets"] += 1
                row["lmp_onsets" if onsets[end].lmp else "progressive_onsets"] += 1
    for row in cells.values():
        row["retained_prevalence"] = row["trajectory_count"] / row["retained_women"]
        if row["eligible_person_years"] > 0:
            row["potential_onset_rate_per_100000"] = (
                row["onsets"] / row["eligible_person_years"] * 100000
            )
    return [cells[key] for key in sorted(cells)]
