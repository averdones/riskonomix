"""Shared potential tumor episodes and ordered six-month clinical branches."""

from __future__ import annotations

import bisect
import math
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any

import numpy as np

from riskonomix.config import Disease, Settings
from riskonomix.density import density_at, draw_density, validate_trajectory
from riskonomix.inputs import SUBTYPES, InputData, load_inputs, survival_quantile
from riskonomix.prediction import Endpoint
from riskonomix.randomness import rng_for, uniform
from riskonomix.survival_model import UncuredSurvivalModel, prepare_survival

if TYPE_CHECKING:
    from riskonomix.detection import DetectionModel
    from riskonomix.treatment import CureModel


@dataclass(frozen=True)
class Tumor:
    age: float
    diameter: float
    nodes: int
    stage: str
    resolved: bool


@dataclass(frozen=True)
class Episode:
    episode_id: int
    onset_age: float
    growth: float
    lmp: bool
    initial_nodes: int
    distant_age: float | None
    regression_age: float | None
    subtype_draw: float
    survival_draw: float
    cure_draw: float
    trajectory: tuple[Tumor, ...]

    def tumor_at(self, age: float, cycle: float = 0.5) -> Tumor | None:
        if age < self.onset_age:
            return None
        index = round((age - self.onset_age) / cycle)
        if index >= len(self.trajectory):
            return self.trajectory[-1] if self.regression_age is not None else None
        return self.trajectory[index]


@dataclass(frozen=True)
class History:
    woman_id: str
    role: str
    replication: int
    candidate: int
    entry_age: float
    followup_age: float
    other_death_age: float | None
    preentry_diagnosis_age: float | None
    eligible: bool
    episodes: tuple[Episode, ...]
    symptom_draws: tuple[float, ...]
    attendance_draws: tuple[float, ...]
    screening_draws: tuple[float, ...]
    biopsy_draws: tuple[float, ...]
    density: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "density", tuple(self.density))
        validate_trajectory(self.density)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> History:
        data = dict(row)
        for name in (
            "symptom_draws",
            "attendance_draws",
            "screening_draws",
            "biopsy_draws",
            "density",
        ):
            data[name] = tuple(data[name])
        episodes = []
        for record in data["episodes"]:
            episode = dict(record)
            episode["trajectory"] = tuple(Tumor(**x) for x in episode["trajectory"])
            episodes.append(Episode(**episode))
        data["episodes"] = tuple(episodes)
        return cls(**data)

    def episode_at(self, age: float) -> Episode | None:
        return next((e for e in reversed(self.episodes) if e.onset_age <= age), None)

    def tumor_at(self, age: float, cycle: float = 0.5) -> Tumor | None:
        episode = self.episode_at(age)
        return episode.tumor_at(age, cycle) if episode else None


def birth_cohort(settings: Settings) -> int:
    p = settings.population
    return math.floor(p.entry_year + (p.entry_month - 1) / 12 - p.entry_age)


def population_onset_rate(
    age: float, year: float, settings: Settings, inputs: InputData
) -> float:
    """Existing combined onset rate before individual density adjustment."""
    d = settings.disease
    return (
        inputs.incidence(age + d.onset_lag_years, year + d.onset_lag_years)
        / 100000
        * d.onset_proportion
        / (1 - d.lmp_fraction)
    )


def onset_probability(
    age: float,
    year: float,
    settings: Settings,
    inputs: InputData,
    density: str | None = None,
) -> float:
    d = settings.disease
    rate = population_onset_rate(age, year, settings, inputs)
    if settings.density.enabled:
        rate *= inputs.density_risk(age, density)
    return -math.expm1(-rate * d.cycle_years)


def annual_to_cycle(probability: float, years: float = 0.5) -> float:
    if not 0 <= probability <= 1:
        raise ValueError("Annual probability must lie in [0,1]")
    return 1 - (1 - probability) ** years


def gompertz(months: float, growth: float, disease: Disease) -> float:
    return disease.initial_diameter_cm * math.exp(
        math.log(disease.maximum_diameter_cm / disease.initial_diameter_cm)
        * (-math.expm1(-growth * months))
    )


def nodal_mean(month0: float, month1: float, growth: float, disease: Disease) -> float:
    """Historical p22 derivative-bearing integral, monthly units; Gauss quadrature."""
    # Fixed five-point Gauss-Legendre rule: numerical algorithm, not a scientific input.
    x = (
        -0.906179845938664,
        -0.538469310105683,
        0.0,
        0.538469310105683,
        0.906179845938664,
    )
    w = (
        0.236926885056189,
        0.478628670499366,
        0.568888888888889,
        0.478628670499366,
        0.236926885056189,
    )

    def volume(m: float) -> float:
        return (
            math.pi
            / 6
            * (disease.nodal_diameter_multiplier * gompertz(m, growth, disease)) ** 3
        )

    half, mid = (month1 - month0) / 2, (month1 + month0) / 2
    integral = half * sum(
        weight * volume(mid + half * pos) for pos, weight in zip(x, w, strict=True)
    )
    b1, b2, b3 = disease.nodal_coefficients
    return (
        b1 * (month1 - month0) + b2 * integral + b3 * (volume(month1) - volume(month0))
    )


def stage_for(diameter: float, nodes: int, disease: Disease) -> str:
    if nodes >= disease.distant_nodes:
        return "distant"
    if nodes > 0:
        return "regional"
    return "in_situ" if diameter < disease.in_situ_boundary_cm else "localized"


def calendar_year(age: float, settings: Settings) -> float:
    p = settings.population
    return p.entry_year + (p.entry_month - 1) / 12 + age - p.entry_age


def make_episode(
    settings: Settings,
    keys: tuple[Any, ...],
    episode_id: int,
    onset_age: float,
    end_age: float,
    *,
    non_lmp: bool = False,
) -> Episode:
    d, seed = settings.disease, settings.execution.seed
    key = (*keys, "episode", episode_id)
    growth = float(
        rng_for(seed, *key, "growth").gamma(
            d.growth_mean_per_month**2 / d.growth_variance_per_month2,
            d.growth_variance_per_month2 / d.growth_mean_per_month,
        )
    )
    lmp = not non_lmp and uniform(seed, *key, "lmp", 0) < d.lmp_fraction
    aggressive = uniform(seed, *key, "aggressiveness", 0)
    nodes = (
        0
        if lmp
        else d.distant_nodes
        if aggressive < d.highly_aggressive_probability
        else (
            d.aggressive_nodes
            if aggressive < d.highly_aggressive_probability + d.aggressive_probability
            else 0
        )
    )
    initial_nodes = nodes
    cap_age = regression_age = distant_age = None
    trajectory = []
    # A per-episode generator yields a stable sequence independent of all clinical visits.
    node_rng = rng_for(seed, *key, "nodes")
    for j in range(round((end_age - onset_age) / d.cycle_years) + 1):
        age, months = onset_age + j * d.cycle_years, j * d.cycle_years * 12
        size = gompertz(months, growth, d)
        if lmp and size >= d.lmp_maximum_cm:
            if cap_age is None:
                cap_age = age
            size = d.lmp_maximum_cm
        resolved = cap_age is not None and age >= cap_age + d.lmp_dwell_years
        if j and not lmp:
            nodes += int(node_rng.poisson(nodal_mean(months - 6, months, growth, d)))
        stage = stage_for(size, nodes, d)
        if stage == "distant" and distant_age is None:
            distant_age = age
        trajectory.append(Tumor(age, 0.0 if resolved else size, nodes, stage, resolved))
        if resolved:
            regression_age = age
            break
    return Episode(
        episode_id,
        onset_age,
        growth,
        lmp,
        initial_nodes,
        distant_age,
        regression_age,
        uniform(seed, *key, "subtype", 0),
        uniform(seed, *key, "survival", 0),
        uniform(seed, *key, "cure", 0),
        tuple(trajectory),
    )


def assign_subtype(
    episode: Episode, tumor: Tumor, screened: bool, inputs: InputData
) -> str:
    probabilities = inputs.subtype_probabilities(
        tumor.diameter, tumor.nodes, tumor.stage, screened
    )
    index = min(
        int(
            np.searchsorted(
                np.cumsum(probabilities), episode.subtype_draw, side="right"
            )
        ),
        3,
    )
    return SUBTYPES[index]


def cancer_death_age(
    episode: Episode, subtype: str, survival_model: UncuredSurvivalModel, cycle: float
) -> float | None:
    if episode.distant_age is None or episode.lmp:
        return None
    curve = survival_model.curve(subtype, episode.distant_age)
    duration = survival_quantile(curve, episode.survival_draw)
    if math.isinf(duration):
        return None
    return episode.distant_age + max(1, math.ceil(duration / cycle)) * cycle


def prepare_candidate(
    settings: Settings,
    role: str,
    replication: int,
    candidate: int,
    inputs: InputData | None = None,
) -> History:
    inputs = inputs or load_inputs(settings.inputs.directory)
    p, d = settings.population, settings.disease
    seed, keys = settings.execution.seed, (role, replication, candidate)
    density = draw_density(settings, inputs, keys)
    cycles = round((p.maximum_age - p.preparation_age) / d.cycle_years)
    draws = {
        name: tuple(float(v) for v in rng_for(seed, *keys, name).random(cycles + 1))
        for name in (
            "symptom",
            "attendance",
            "screening",
            "biopsy",
            "onset",
            "mortality",
        )
    }
    other_death = None
    for k in range(cycles):
        age = p.preparation_age + k * d.cycle_years
        if draws["mortality"][k] < annual_to_cycle(
            inputs.other_probability(age, birth_cohort(settings))
        ):
            other_death = age + d.cycle_years
            break
    episodes: list[Episode] = []
    for k in range(cycles):
        age, end = (
            p.preparation_age + k * d.cycle_years,
            p.preparation_age + (k + 1) * d.cycle_years,
        )
        if other_death is not None and end >= other_death:
            break
        if episodes and (
            episodes[-1].regression_age is None or age < episodes[-1].regression_age
        ):
            continue
        if draws["onset"][k] < onset_probability(
            age,
            calendar_year(age, settings),
            settings,
            inputs,
            density_at(density, age),
        ):
            episodes.append(
                make_episode(settings, keys, len(episodes), end, p.maximum_age)
            )
    prediagnosis = None
    reference_cancer_death = None
    for episode in episodes:
        if episode.distant_age is not None and episode.distant_age <= p.entry_age:
            distant = episode.tumor_at(episode.distant_age)
            assert distant is not None
            subtype = assign_subtype(episode, distant, False, inputs)
            death = cancer_death_age(
                episode, subtype, prepare_survival(settings, inputs), d.cycle_years
            )
            if death is not None and death < p.entry_age:
                reference_cancer_death = death
        for tumor in episode.trajectory:
            if tumor.age >= p.entry_age or tumor.resolved:
                break
            index = round((tumor.age - p.preparation_age) / d.cycle_years)
            if other_death is not None and tumor.age >= other_death:
                break
            probability = annual_to_cycle(
                inputs.symptom_probability(
                    tumor.diameter, calendar_year(tumor.age, settings)
                )
            )
            if draws["symptom"][index] < probability:
                prediagnosis = tumor.age
                break
        if prediagnosis is not None:
            break
    if reference_cancer_death is not None:
        prediagnosis = min(
            prediagnosis or reference_cancer_death, reference_cancer_death
        )
    eligible = prediagnosis is None and (
        other_death is None or other_death > p.entry_age
    )
    return History(
        f"{role}:{replication}:{candidate}",
        role,
        replication,
        candidate,
        p.entry_age,
        p.maximum_age,
        other_death,
        prediagnosis,
        eligible,
        tuple(episodes),
        draws["symptom"],
        draws["attendance"],
        draws["screening"],
        draws["biopsy"],
        density,
    )


def endpoint_for(history: History, settings: Settings) -> Endpoint:
    p, horizon, cycle = (
        settings.population,
        settings.prediction.horizon_years,
        settings.disease.cycle_years,
    )
    active = history.tumor_at(p.entry_age)
    if active is not None and not active.resolved:
        return Endpoint(history.woman_id, "occult", 0.0, 0.0)
    end = min(p.entry_age + horizon, history.followup_age)
    death = history.other_death_age
    onset = next(
        (e.onset_age for e in history.episodes if e.onset_age > p.entry_age), None
    )
    if onset is not None and onset <= end and (death is None or onset < death):
        time = onset - p.entry_age
        k, total = round(time / cycle), round(horizon / cycle)
        return Endpoint(
            history.woman_id, "incident", time, (total + 1 - k) / (total + 1)
        )
    if death is not None and death <= end:
        return Endpoint(history.woman_id, "competing_death", death - p.entry_age, 0.0)
    if end < p.entry_age + horizon:
        return Endpoint(history.woman_id, "incomplete", end - p.entry_age, 0.0)
    return Endpoint(history.woman_id, "event_free", horizon, 0.0)


def screening_interval(
    score: float | None, thresholds: tuple[float, ...] | None, settings: Settings
) -> float:
    """Return the band interval; a score equal to a cutoff joins the higher band."""
    if thresholds is None or score is None:
        return settings.screening.conventional_interval_years
    return settings.screening.intervals_years[bisect.bisect_right(thresholds, score)]


def simulate_branch(
    history: History,
    strategy: str,
    score: float | None,
    thresholds: tuple[float, ...] | None,
    settings: Settings,
    inputs: InputData,
    cures: CureModel,
    detector: DetectionModel | None = None,
) -> dict[str, list[dict[str, Any]]]:
    if settings.detection.mechanism == "cisnet_2018_digital" and detector is None:
        raise ValueError("Digital mammography requires prepared detection curves")
    if detector is not None and detector.mechanism != settings.detection.mechanism:
        raise ValueError("Prepared detection mechanism differs from settings")
    if bool(history.density) != settings.density.enabled or (
        detector is not None and detector.density_specific != settings.density.enabled
    ):
        raise ValueError(
            "Prepared history/detector density mechanism differs from settings"
        )
    from riskonomix.treatment import regimen_for

    if not history.eligible:
        raise ValueError("Clinical branches require an eligible entry history")
    p, d, det, e = (
        settings.population,
        settings.disease,
        settings.detection,
        settings.economics,
    )
    interval = screening_interval(score, thresholds, settings)
    key = {
        "replication": history.replication,
        "woman_id": history.woman_id,
        "strategy": strategy,
    }
    events: list[dict[str, Any]] = []
    health: list[dict[str, Any]] = []
    harms: list[dict[str, Any]] = []
    clinical: list[dict[str, Any]] = []
    order = 0
    episode: Episode | None = None
    subtype: str | None = None
    potential_death: float | None = None
    clock_started = False
    diagnosis_time: float | None = None
    diagnosis_stage, mode, regimen = "", "", ""
    cured = False
    cure_probability: float | None = None
    death_cause = "censored"
    end_time = history.followup_age - p.entry_age
    next_screen = settings.screening.start_age
    last_screen_age: float | None = None

    def position() -> dict[str, Any]:
        nonlocal order
        order += 1
        return {
            "boundary_order": order,
            "episode_id": episode.episode_id if episode else None,
        }

    def event(time: float, resource: str, stage: str = "") -> None:
        events.append(
            {
                **key,
                "time": time,
                "resource": resource,
                "quantity": 1.0,
                "age": p.entry_age + time,
                "stage": stage,
                **position(),
            }
        )

    def log(time: float, kind: str, stage: str = "", **values: Any) -> None:
        clinical.append(
            {**key, "time": time, "event": kind, "stage": stage, **position(), **values}
        )

    def harm(time: float, kind: str, duration: float) -> None:
        harms.append({**key, "start": time, "end": time + duration, "kind": kind})

    def start_clock() -> None:
        nonlocal subtype, potential_death, clock_started
        if (
            episode is not None
            and episode.distant_age is not None
            and episode.distant_age <= age
            and not clock_started
        ):
            distant = episode.tumor_at(episode.distant_age)
            assert distant is not None
            if subtype is None:
                subtype = assign_subtype(episode, distant, False, inputs)
            potential_death = cancer_death_age(
                episode, subtype, prepare_survival(settings, inputs), d.cycle_years
            )
            clock_started = True
            log(
                time,
                "distant_clock",
                "distant",
                subtype=subtype,
                distant_age=episode.distant_age,
                potential_cancer_death_age=potential_death,
            )

    def diagnose(detection_mode: str, *, terminal: bool = False) -> None:
        nonlocal \
            diagnosis_time, \
            diagnosis_stage, \
            mode, \
            subtype, \
            cured, \
            regimen, \
            cure_probability
        assert tumor is not None and episode is not None
        diagnosis_time, diagnosis_stage, mode = time, tumor.stage, detection_mode
        recent = (
            last_screen_age is not None
            and age - last_screen_age <= det.interval_cancer_window_years
        )
        if subtype is None:
            subtype = assign_subtype(
                episode, tumor, detection_mode == "screen" or recent, inputs
            )
        regimen = regimen_for(tumor.stage, subtype, age, settings)[0]
        cure_probability = (
            0.0
            if terminal
            else 1.0
            if episode.lmp
            else cures.probability(tumor.stage, age, tumor.diameter, subtype)
        )
        cured = not terminal and episode.cure_draw < cure_probability
        if not terminal:
            event(time, "treatment", diagnosis_stage)
        log(
            time,
            "diagnosis",
            diagnosis_stage,
            mode=mode,
            subtype=subtype,
            er=subtype.startswith("ER+"),
            her2=subtype.endswith("HER2+"),
            cured=cured,
            cure_probability=cure_probability,
            regimen=regimen,
            terminal=terminal,
            diameter=tumor.diameter,
            nodes=tumor.nodes,
        )
        if cured:
            log(time, "cure", diagnosis_stage)

    for j in range(round(end_time / d.cycle_years) + 1):
        time, age, order = j * d.cycle_years, p.entry_age + j * d.cycle_years, 0
        if age >= history.followup_age:
            log(time, "censoring")
            break
        if history.other_death_age is not None and age >= history.other_death_age:
            death_cause, end_time = "other", time
            log(time, "death", cause=death_cause)
            break
        current = history.episode_at(age)
        if diagnosis_time is None and current is not episode:
            episode, subtype, potential_death, clock_started = (
                current,
                None,
                None,
                False,
            )
        tumor = episode.tumor_at(age) if episode else None
        active = tumor is not None and not tumor.resolved and not cured
        index = round((age - p.preparation_age) / d.cycle_years)
        if (
            episode is not None
            and episode.distant_age is not None
            and episode.distant_age < age
            and not cured
        ):
            start_clock()
        if j == 0 and score is not None:
            event(time, "prediction")
        if episode is not None and episode.onset_age == age:
            exposure_age = age - d.cycle_years
            exposure_density = density_at(history.density, exposure_age)
            log(
                time,
                "onset",
                tumor.stage if tumor else "",
                density=exposure_density,
                exposure_age=exposure_age,
                relative_risk=inputs.density_risk(exposure_age, exposure_density)
                if settings.density.enabled
                else 1.0,
            )
        if episode is not None and episode.regression_age == age and not cured:
            log(time, "regression")
        screen_diagnosis = False
        if (
            diagnosis_time is None
            and age >= next_screen
            and age <= settings.screening.stop_age
        ):
            next_screen += interval
            if history.attendance_draws[index] < det.attendance:
                gap = age - last_screen_age if last_screen_age is not None else None
                last_screen_age = age
                event(time, "screening")
                harm(time, "screening", e.screening_harm_years)
                sensitivity = (
                    (
                        detector.probability(
                            tumor.diameter,
                            age,
                            calendar_year(age, settings),
                            inputs,
                            density=density_at(history.density, age),
                            gap=gap,
                            first_gap=det.specificity_first_gap_years,
                        )
                        if detector is not None
                        else inputs.screen_probability(
                            tumor.diameter, age, calendar_year(age, settings)
                        )
                    )
                    if active and tumor
                    else 0.0
                )
                specificity = inputs.screen_specificity(
                    age,
                    gap,
                    det.specificity_first_gap_years,
                    digital=det.mechanism == "cisnet_2018_digital",
                    density=density_at(history.density, age),
                )
                positive = history.screening_draws[index] < (
                    sensitivity if active else 1 - specificity
                )
                result = (
                    ("true_positive" if positive else "false_negative")
                    if active
                    else ("false_positive" if positive else "true_negative")
                )
                log(
                    time,
                    "screen",
                    tumor.stage if active and tumor else "",
                    result=result,
                    modality=det.mechanism,
                    gap_years=gap,
                    sensitivity=sensitivity,
                    specificity=specificity,
                    density=density_at(history.density, age),
                )
                if positive:
                    harm(time, "diagnostic", e.diagnostic_harm_years)
                    if active:
                        event(time, "workup_true")
                        diagnose("screen")
                        screen_diagnosis = True
                    else:
                        biopsy = (
                            history.biopsy_draws[index]
                            < det.false_positive_biopsy_probability
                        )
                        event(
                            time,
                            "workup_false_biopsy" if biopsy else "workup_false_imaging",
                        )
            else:
                log(time, "nonattendance")
        if not cured:
            start_clock()
        # The Model W flowchart sends true-positive screens directly through treatment.
        # Its breast-cancer-death check belongs to the other route at this boundary.
        if (
            not screen_diagnosis
            and not cured
            and potential_death is not None
            and age >= potential_death
        ):
            if diagnosis_time is None:
                event(time, "workup_true")
                diagnose("symptom", terminal=True)
            death_cause, end_time = "cancer", time
            log(time, "death", cause=death_cause)
            event(time, "terminal", diagnosis_stage or "distant")
            break
        if diagnosis_time is None and active and tumor is not None:
            probability = annual_to_cycle(
                inputs.symptom_probability(tumor.diameter, calendar_year(age, settings))
            )
            if history.symptom_draws[index] < probability:
                event(time, "workup_true")
                harm(time, "diagnostic", e.diagnostic_harm_years)
                diagnose("symptom")
        state = (
            "cured"
            if cured
            else tumor.stage
            if diagnosis_time is not None and active and tumor
            else "undetected"
            if active
            else "healthy"
        )
        health.append(
            {
                **key,
                "start": time,
                "end": time + d.cycle_years,
                "state": state,
                "diagnosis_time": diagnosis_time,
                "diagnosis_stage": diagnosis_stage,
                "age": age,
            }
        )
    results = [row.get("result") for row in clinical if row["event"] == "screen"]
    outcome = {
        **key,
        "interval_years": interval,
        "score": score,
        "diagnosis_time": diagnosis_time,
        "diagnosis_stage": diagnosis_stage,
        "diagnosis_mode": mode,
        "er": subtype.startswith("ER+") if subtype else None,
        "her2": subtype.endswith("HER2+") if subtype else None,
        "subtype": subtype,
        "regimen": regimen,
        "cure_probability": cure_probability,
        "cured": cured,
        "death_cause": death_cause,
        "end_time": end_time,
        "end_order": order,
        "screens": len(results),
        **{
            label: results.count(label)
            for label in (
                "true_positive",
                "false_positive",
                "true_negative",
                "false_negative",
            )
        },
        "nonattendance": sum(row["event"] == "nonattendance" for row in clinical),
    }
    return {
        "resource_events": events,
        "health_intervals": health,
        "harms": harms,
        "clinical_events": clinical,
        "clinical_outcomes": [outcome],
    }
