"""Prediction population decisions are independent of evaluation size."""

import pytest

from riskonomix.config import Settings, load_settings
from riskonomix.persistence import fingerprints
from riskonomix.preparation import prediction_preparation, run_steps


def with_cutoff(source, mode):
    settings, _ = load_settings(source, {"screening.cutoff_mode": mode})
    # Named schedules each own their cutoff mode, independent of the fallback.
    raw = settings.model_dump(mode="json")
    for policy in raw["policies"]:
        policy["screening"]["cutoff_mode"] = mode
    return Settings.model_validate(raw)


def test_mixed_methods_use_only_their_required_populations():
    from riskonomix.catalog import default_settings, model_templates

    raw = default_settings().model_dump(mode="json")
    templates = model_templates()
    raw.update(
        method="mixed",
        models={key: templates[key] for key in ("auc", "roc", "cindex")},
        strategies=["auc", "roc", "cindex"],
        reference="auc",
        policies=[
            {
                "id": mode,
                "label": mode,
                "screening": {**raw["screening"], "cutoff_mode": mode},
            }
            for mode in ("percentile", "hard")
        ],
        strategy_specs=[
            {
                "id": key,
                "label": key,
                "model_id": key,
                "policy_id": "percentile" if key == "roc" else "hard",
            }
            for key in ("auc", "roc", "cindex")
        ],
    )
    plan = prediction_preparation(Settings.model_validate(raw))
    assert set(plan.calibration_models) == {"roc", "cindex"}
    assert plan.validation_models == ("cindex",)
    assert not plan.uses("auc", "calibration")
    assert not plan.uses("roc", "validation")


@pytest.mark.parametrize(
    "source,cutoff,calibration,validation",
    [
        ("config/browser.toml", "percentile", True, False),
        ("config/browser.toml", "hard", False, False),
        (
            "tests/fixtures/experiments/roc_cd_selective_p80_p95_100k.toml",
            "percentile",
            True,
            False,
        ),
        (
            "tests/fixtures/experiments/roc_cd_selective_p80_p95_100k.toml",
            "hard",
            False,
            False,
        ),
        ("config/verification/sanity_check.toml", "percentile", True, True),
        ("config/verification/sanity_check.toml", "hard", True, True),
    ],
)
def test_required_population_matrix(source, cutoff, calibration, validation):
    settings = with_cutoff(source, cutoff)
    plan = prediction_preparation(settings)
    assert plan.calibration_n == (2000 if calibration else 0)
    assert plan.validation_n == (2000 if validation else 0)
    assert (
        plan.evaluation_n
        == settings.population.cohort_n * settings.population.replications
    )
    for model in settings.models:
        assert plan.uses(model, "calibration") == calibration
        assert plan.uses(model, "validation") == validation
        assert plan.uses(model, "evaluation")
    states = {step["id"]: step["state"] for step in run_steps(settings)}
    assert states["population_calibration"] == (
        "waiting" if calibration else "not_needed"
    )
    assert states["population_validation"] == (
        "waiting" if validation else "not_needed"
    )


def test_evaluation_layout_has_distinct_score_identity():
    first, _ = load_settings("config/browser.toml")
    second, _ = load_settings(
        "config/browser.toml",
        {"population.replications": 5, "population.cohort_n": 2000},
    )
    assert (
        prediction_preparation(first).evaluation_n
        == prediction_preparation(second).evaluation_n
    )
    assert fingerprints(first)["scores"] != fingerprints(second)["scores"]


def test_reanalysis_removes_populations_unused_by_retained_models(tmp_path):
    import polars as pl

    from riskonomix.reanalysis import _selected

    settings = with_cutoff("config/browser.toml", "hard")
    key = next(iter(settings.models))
    path = tmp_path / "predictions.parquet"
    pl.DataFrame(
        {
            "model_id": [key] * 3,
            "role": ["calibration", "validation", "evaluation"],
            "score": [0.1, 0.2, 0.3],
        }
    ).write_parquet(path)
    selected = _selected(path, settings)
    assert selected is not None
    assert selected.collect().to_dicts() == [
        {"model_id": key, "role": "evaluation", "score": 0.3}
    ]
    path = tmp_path / "histories.parquet"
    pl.DataFrame(
        {
            "role": ["calibration", "validation", "evaluation"],
            "woman_id": ["a", "b", "c"],
        }
    ).write_parquet(path)
    selected = _selected(path, settings)
    assert selected is not None
    assert selected.collect()["woman_id"].to_list() == ["c"]
