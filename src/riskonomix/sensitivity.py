"""Expand exploratory scenarios without simulation or scientific randomness."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

from riskonomix.config import ROCDefinition, ScalarSpecification, Settings
from riskonomix.persistence import digest
from riskonomix.roc import load_roc

AREA_LABELS = {
    "baseline": "Experiment baseline",
    "disease": "Tumor growth and disease development",
    "treatment": "Treatment effectiveness",
    "quality_of_life": "Quality of life",
    "accuracy": "AI risk-score performance",
    "combined": "Combined stress scenarios",
}
DISEASE_PATHS = {
    "growth_mean": "disease.growth_mean_per_month",
    "growth_variance": "disease.growth_variance_per_month2",
    "lmp_fraction": "disease.lmp_fraction",
    "lmp_duration": "disease.lmp_dwell_years",
}
TREATMENT_PATHS = {
    name: f"treatment.{name}_effect"
    for name in ("chemotherapy", "hormonal", "trastuzumab", "distant_her2")
}
LOSS_PATHS = {
    "screening": "economics.screening_harm_decrement",
    "diagnostic": "economics.diagnostic_harm_decrement",
    "cancer_treatment": "economics.stage_utility_decrements",
}
COMBINATIONS = {
    "faster_weaker_higher_weaker": (1, 1, 0),
    "faster_weaker_lower_stronger": (1, 0, 1),
    "slower_stronger_higher_weaker": (0, 1, 0),
    "slower_stronger_lower_stronger": (0, 0, 1),
}
COMBINED_LABELS = {
    "faster_weaker_higher_weaker": "Faster growth, weaker treatment, higher harms, weaker AI",
    "faster_weaker_lower_stronger": "Faster growth, weaker treatment, lower harms, stronger AI",
    "slower_stronger_higher_weaker": "Slower growth, stronger treatment, higher harms, weaker AI",
    "slower_stronger_lower_stronger": "Slower growth, stronger treatment, lower harms, stronger AI",
}


@dataclass(frozen=True)
class Change:
    parameter: str
    baseline: float | tuple[float, ...]
    scenario: float | tuple[float, ...] | str


@dataclass(frozen=True)
class Scenario:
    scenario_id: str
    run_id: str | None
    area: str
    test: str
    label: str
    changes: tuple[Change, ...]
    affected_models: tuple[str, ...]
    settings: Settings | None
    reason: str | None = None

    def record(self) -> dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "run_id": self.run_id,
            "area": self.area,
            "test": self.test,
            "label": self.label,
            "changes": [asdict(c) for c in self.changes],
            "affected_models": list(self.affected_models),
            "status": "unavailable" if self.settings is None else "pending",
            "reason": self.reason,
            "bundle": None,
            "reused_from": None,
        }


def _value(raw: dict[str, Any], path: str) -> Any:
    value = raw
    for part in path.split("."):
        value = value[part]
    return tuple(value) if isinstance(value, list) else value


def _set(raw: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    for part in parts[:-1]:
        raw = raw[part]
    raw[parts[-1]] = value


def expand_scenarios(settings: Settings) -> tuple[Scenario, ...]:
    """Retain every label, using one execution identity per distinct setting."""
    base = settings.model_dump(mode="json")
    selected = settings.sensitivity
    models = settings.sensitivity_models()
    scenarios = [
        Scenario(
            "baseline",
            "baseline",
            "baseline",
            "baseline",
            "Experiment baseline",
            (),
            (),
            settings,
        )
    ]

    def add(
        area: str,
        test: str,
        label: str,
        factors: dict[str, float],
        affected: tuple[str, ...] = (),
        accuracy: float | None = None,
        absolute: bool = False,
    ) -> None:
        raw = settings.model_dump(mode="json")
        changes = []
        reason = None
        for path, factor in factors.items():
            before = _value(base, path)
            after = (
                tuple(v * factor for v in before)
                if isinstance(before, tuple)
                else before * factor
            )
            if not all(
                math.isfinite(v)
                for v in (after if isinstance(after, tuple) else (after,))
            ):
                reason = (
                    f"{path}: requested factor {factor:g} produces a nonfinite value"
                )
                changes.append(Change(path, before, repr(after)))
                continue
            changes.append(Change(path, before, after))
            _set(raw, path, after)
        for model_id in affected:
            spec = settings.model_definition(model_id)
            assert accuracy is not None
            if isinstance(spec, ScalarSpecification):
                target = accuracy if absolute else spec.target + accuracy
                path = f"models.{model_id}.definition.target"
                changes.append(Change(path, spec.target, target))
                _set(raw, path, target)
            elif spec.generator == "empirical_scores":
                reason = "Empirical scores remain fixed; accuracy sensitivity requires a generated model"
            else:
                assert isinstance(spec, ROCDefinition)
                source = load_roc(spec, settings.prediction.endpoint)
                target = accuracy if absolute else source.curve.auc + accuracy
                changes.append(
                    Change(
                        f"models.{model_id}.definition.theoretical_auc",
                        source.curve.auc,
                        target,
                    )
                )
                if absolute:
                    reason = "Explicit scalar target grids are unavailable for ROC; select relative accuracy changes"
                elif accuracy != 0:
                    raw["models"][model_id]["definition"]["variant"] = {
                        "requested_auc": target,
                        "source_sha256": source.source_sha256,
                    }
        if accuracy is not None and not affected:
            reason = "No selected nonreference prediction models"
        candidate = None
        if reason is None:
            try:
                candidate = Settings.model_validate(raw)
                for model_id in affected:
                    spec = candidate.model_definition(model_id)
                    if isinstance(spec, ROCDefinition):
                        load_roc(spec, settings.prediction.endpoint)
            except ValueError as exc:
                reason = str(exc)
                candidate = None
        effective = {
            c.parameter: c.scenario for c in changes if c.baseline != c.scenario
        }
        run_id = "scenario_" + digest(effective)[:20] if effective else "baseline"
        identity = digest([area, test, affected, factors, accuracy, absolute])[:16]
        scenarios.append(
            Scenario(
                f"{area}_{test}_{identity}",
                run_id if candidate else None,
                area,
                test,
                label,
                tuple(changes),
                affected,
                candidate,
                reason,
            )
        )

    if "disease" in selected.areas:
        for test in selected.disease_tests:
            factors = (
                selected.lmp_duration_factors
                if test == "lmp_duration"
                else selected.disease_factors
            )
            for factor in factors:
                add(
                    "disease",
                    test,
                    f"{test.replace('_', ' ').capitalize()} ×{factor:g}",
                    {DISEASE_PATHS[test]: factor},
                )
    if "treatment" in selected.areas:
        for test in selected.treatment_tests:
            paths = (
                tuple(TREATMENT_PATHS.values())
                if test == "all"
                else (TREATMENT_PATHS[test],)
            )
            for factor in selected.treatment_factors:
                label = (
                    "All treatment multipliers"
                    if test == "all"
                    else test.replace("_", " ").capitalize()
                )
                add(
                    "treatment",
                    test,
                    f"{label} ×{factor:g}",
                    dict.fromkeys(paths, factor),
                )
    if "quality_of_life" in selected.areas:
        for test in selected.quality_of_life_tests:
            if test == "no_screening_workup":
                add(
                    "quality_of_life",
                    test,
                    "No screening or diagnostic-workup loss",
                    {LOSS_PATHS["screening"]: 0, LOSS_PATHS["diagnostic"]: 0},
                )
                continue
            factors = (
                selected.cancer_loss_factors
                if test == "cancer_treatment"
                else selected.procedure_loss_factors
            )
            for factor in factors:
                add(
                    "quality_of_life",
                    test,
                    f"{test.replace('_', ' ').capitalize()} losses ×{factor:g}",
                    {LOSS_PATHS[test]: factor},
                )
    if "accuracy" in selected.areas:
        for test in selected.accuracy_tests:
            groups = [(m,) for m in models] if test == "individual" else [models]
            for group in groups or [()]:
                for value in selected.targets or selected.accuracy_changes:
                    label = (
                        ", ".join(settings.model_definition(m).label for m in group)
                        or "No eligible model"
                    )
                    change = (
                        f"target {value:g}"
                        if selected.targets
                        else f"change {value:+g}"
                    )
                    add(
                        "accuracy",
                        test,
                        f"{label}: accuracy {change}",
                        {},
                        group,
                        value,
                        bool(selected.targets),
                    )
    for test in selected.combined_scenarios:
        growth, harms, accuracy = COMBINATIONS[test]
        c = selected.combined
        factors = {
            DISEASE_PATHS["growth_mean"]: c.growth_factors[growth],
            **dict.fromkeys(TREATMENT_PATHS.values(), c.treatment_factors[growth]),
            LOSS_PATHS["screening"]: c.procedure_loss_factors[harms],
            LOSS_PATHS["diagnostic"]: c.procedure_loss_factors[harms],
            LOSS_PATHS["cancer_treatment"]: c.cancer_loss_factors[harms],
        }
        for group in [(m,) for m in models] or [()]:
            model_label = (
                settings.model_definition(group[0]).label
                if group
                else "No eligible model"
            )
            add(
                "combined",
                test,
                f"{COMBINED_LABELS[test]} · {model_label}",
                factors,
                group,
                c.accuracy_changes[accuracy],
            )
    # Repeated factors retain only one identical label; distinct explanatory labels survive.
    return tuple({s.scenario_id: s for s in scenarios}.values())


def announce_scenarios(scenarios: tuple[Scenario, ...]) -> None:
    from riskonomix import _progress as progress

    runs = {s.run_id for s in scenarios if s.settings is not None} - {"baseline"}
    progress.notice(
        f"Sensitivity catalog: {len(scenarios) - 1} selected labels; {len(runs)} unique child runs; parent baseline reused"
    )
    for s in scenarios[1:]:
        suffix = (
            f"unavailable: {s.reason}"
            if s.settings is None
            else "baseline reused"
            if s.run_id == "baseline"
            else s.run_id
        )
        progress.notice(f"  {AREA_LABELS[s.area]} · {s.label} · {suffix}")
