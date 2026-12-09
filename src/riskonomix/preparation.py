"""One source of truth for required prediction populations."""

from dataclasses import asdict, dataclass

from riskonomix.config import Settings


@dataclass(frozen=True)
class PredictionPreparation:
    calibration_models: tuple[str, ...]
    validation_models: tuple[str, ...]
    calibration_n: int
    validation_n: int
    evaluation_n: int

    def uses(self, model_id: str, role: str) -> bool:
        return role == "evaluation" or model_id in (
            self.calibration_models if role == "calibration" else self.validation_models
        )

    def counts(self) -> dict[str, int]:
        return {
            role: getattr(self, f"{role}_n")
            for role in ("calibration", "validation", "evaluation")
        }

    def to_dict(self) -> dict:
        return asdict(self)


def prediction_preparation(settings: Settings) -> PredictionPreparation:
    fitted = tuple(
        key
        for key in settings.models
        if settings.model_definition(key).generator == "gaussian_cindex"
    )
    percentile = {
        settings.strategy_model(strategy)
        for strategy in settings.strategies
        if settings.strategy_policy(strategy).cutoff_mode == "percentile"
    }
    calibration = tuple(
        key for key in settings.models if key in fitted or key in percentile
    )
    population = settings.population
    return PredictionPreparation(
        calibration,
        fitted,
        population.calibration_n if calibration else 0,
        population.validation_n if fitted else 0,
        population.cohort_n * population.replications,
    )


def run_steps(settings: Settings, kind: str = "simulation") -> list[dict]:
    """Ordered work shown before execution; optional steps remain explicitly visible."""
    population = prediction_preparation(settings)
    steps = []

    def add(identifier: str, label: str, needed: bool = True):
        steps.append(
            dict(
                id=identifier,
                label=label,
                state="waiting" if needed else "not_needed",
                completed=None,
                total=None,
                unit="",
                detail="",
            )
        )

    if kind == "simulation":
        add("inputs", "Check simulation inputs")
        add("clinical_calibration", "Calibrate clinical cure probabilities")
        digital = settings.detection.mechanism == "cisnet_2018_digital"
        add("mammography_calibration", "Calibrate mammography detection", digital)
        add("mammography_validation", "Validate mammography detection", digital)
        add(
            "population_calibration",
            "Generate prediction calibration women",
            bool(population.calibration_n),
        )
        add(
            "population_validation",
            "Generate prediction validation women",
            bool(population.validation_n),
        )
        add("population_evaluation", "Generate evaluation women")
        for key in settings.models:
            fitted = key in population.validation_models
            name = settings.model_definition(key).label
            add(f"model:{key}", f"{'Calibrate' if fitted else 'Construct'} {name}")
            add(f"validation:{key}", f"Validate {name}", fitted)
        add("scores", "Generate fixed prediction scores", bool(settings.models))
        add("cutoffs", "Set screening cutoffs", bool(settings.models))
        add("clinical", "Simulate screening strategies")
        add("valuation", "Calculate costs, life-years and QALYs")
    elif kind == "reanalysis":
        add("reanalysis", "Reanalyze saved results")
    if kind == "simulation":
        add(
            "valuation_psa",
            "Calculate price uncertainty",
            "valuation_psa" in settings.analyses,
        )
        add(
            "sensitivity",
            "Run sensitivity analyses",
            "sensitivity" in settings.analyses,
        )
        if kind == "simulation":
            add("diagnostics", "Save result checks")
    add(
        "presentation",
        "Create report",
        kind == "report" or settings.presentation.render,
    )
    add("finalization", "Finalize saved results")
    return steps
