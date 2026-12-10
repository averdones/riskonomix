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
        add("inputs", "Checking simulation inputs")
        add("clinical_calibration", "Calibrating treatment cure rates")
        digital = settings.detection.mechanism == "cisnet_2018_digital"
        add("mammography_calibration", "Calibrating mammography sensitivity", digital)
        add("mammography_validation", "Checking mammography sensitivity", digital)
        add(
            "population_calibration",
            "Simulating women to calibrate risk scores",
            bool(population.calibration_n),
        )
        add(
            "population_validation",
            "Simulating women to check risk scores",
            bool(population.validation_n),
        )
        add("population_evaluation", "Simulating the women who are screened")
        for key in settings.models:
            fitted = key in population.validation_models
            name = settings.model_definition(key).label
            add(
                f"model:{key}",
                f"{'Tuning' if fitted else 'Building'} risk scores for {name}",
            )
            add(f"validation:{key}", f"Checking risk scores for {name}", fitted)
        add("scores", "Assigning each woman her risk score", bool(settings.models))
        add("cutoffs", "Setting risk-band cutoffs", bool(settings.models))
        add("clinical", "Simulating screening strategies")
        add("valuation", "Calculating costs, life-years and QALYs")
    elif kind == "reanalysis":
        add("reanalysis", "Reanalyzing saved results")
    if kind == "simulation":
        add(
            "valuation_psa",
            "Running price uncertainty analysis",
            "valuation_psa" in settings.analyses,
        )
        add(
            "sensitivity",
            "Running sensitivity analyses",
            "sensitivity" in settings.analyses,
        )
        if kind == "simulation":
            add("diagnostics", "Checking saved results")
    add(
        "presentation",
        "Creating the report",
        kind == "report" or settings.presentation.render,
    )
    add("finalization", "Saving results")
    return steps
