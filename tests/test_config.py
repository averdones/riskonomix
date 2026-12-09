"""Model-owned inputs, selected methods, and immutable experiment composition."""

import copy
import html
import tomllib
from importlib.metadata import version

import pytest
from helpers import (
    CONFIG_ROOT,
    GAUSSIAN,
    ROC,
    ROOT,
    SANITY,
    A,
    B,
    C,
    D,
    copy_config,
    scalar_specification,
)
from pydantic import ValidationError

from riskonomix.config import (
    GaussianDefinition,
    ModelCard,
    Settings,
    expand_overrides,
    load_settings,
)
from riskonomix.persistence import fingerprints, new_bundle, read_json
from riskonomix.study import generator_for


def test_documented_mixture_card_and_component_override(tmp_path):
    from test_score_scale import MIXTURE

    document = (ROOT / "docs/developer.html").read_text()
    section = document.split('<h4 id="logitnormal-mixture-configuration">', 1)[1]
    example = html.unescape(
        section.split('<code class="language-toml">', 1)[1].split("</code>", 1)[0]
    )
    assert tomllib.loads(example)["roc"]["score_scale"] == MIXTURE
    source = copy_config(tmp_path, ROC)
    card = source.parent.parent / "models" / C / "model.toml"
    card.write_text(
        card.read_text().replace('score_scale = { kind = "native" }', "")
        + "\n"
        + example
    )
    settings, resolution = load_settings(source)
    assert settings.model_definition(C).score_scale.model_dump(mode="json") == MIXTURE
    assert resolution["sources"]["models"][C]["content"] == card.read_text()
    source.write_text(
        source.read_text()
        + f"\n[overrides.models.{C}.definition.score_scale]\n"
        + "components = [{weight = 1.0, logit_mean = -4.0, logit_sd = 0.5}]\n"
    )
    changed, _ = load_settings(source)
    scale = changed.model_definition(C).score_scale
    assert scale.kind == "logitnormal_mixture"
    assert len(scale.components) == 1
    assert scale.components[0].logit_mean == -4
    # The same JSON shape accepted by CLI --set replaces the complete list.
    restored, _ = load_settings(
        source, {f"models.{C}.definition.score_scale.components": MIXTURE["components"]}
    )
    assert restored.model_definition(C).score_scale.model_dump(mode="json") == MIXTURE


def test_sanity_scope_and_research_analysis_defaults():
    sanity, source = load_settings(SANITY)
    assert sanity.strategies == (A, B)
    assert sanity.reference == A
    assert sanity.analyses == ()
    assert source["baseline"]["analyses"] == "all"
    assert sanity.model_definition(A).model_dump()["target"] == 0.70
    assert sanity.model_definition(B).model_dump()["target"] == 0.75
    assert sanity.population.calibration_n == sanity.population.validation_n == 2000
    assert sanity.population.cohort_n * sanity.population.replications == 1000
    gaussian, _ = load_settings(GAUSSIAN)
    roc, _ = load_settings(ROC)
    assert gaussian.analyses == ("valuation_psa", "sensitivity")
    assert gaussian.sensitivity_models() == (B,)
    assert roc.strategies == (C, D)
    assert roc.analyses == ("valuation_psa", "sensitivity")
    assert gaussian.psa.draws == roc.psa.draws == 200
    for experiment in GAUSSIAN.parent.glob("*.toml"):
        research, _ = load_settings(experiment)
        assert research.population.cohort_n == 5000
        assert research.population.replications == 20
        assert (
            research.population.calibration_n
            == research.population.validation_n
            == 2000
        )
        assert research.prediction.bootstrap_samples == 500
        assert research.psa.ceac_points == 2001


def test_ceac_resolution_preserves_preparation_clinical_and_valuation_caches():
    original, _ = load_settings(ROC)
    denser, _ = load_settings(ROC, {"psa.ceac_points": 4001})
    before, after = fingerprints(original), fingerprints(denser)
    assert before["presentation"] != after["presentation"]
    for stage in before.keys() - {"presentation"}:
        assert before[stage] == after[stage]


def test_override_precedence_and_immutability():
    overrides = {"population.cohort_n": 75, f"models.{B}.definition.target": 0.8}
    original = copy.deepcopy(overrides)
    settings, resolution = load_settings(SANITY, overrides)
    assert overrides == original == resolution["run_overrides"]
    assert settings.population.cohort_n == 75
    assert settings.model_definition(B).model_dump()["target"] == 0.8
    with pytest.raises(ValidationError):
        settings.population.entry_age = 55  # ty: ignore[invalid-assignment]
    with pytest.raises(ValidationError):
        settings.models.root = ()  # ty: ignore[invalid-assignment]
    with pytest.raises(ValidationError):
        settings.models[B].noise_identity = "changed"  # ty: ignore[invalid-assignment]
    with pytest.raises(TypeError):
        settings.economics.utility_ages[0] = 25  # ty: ignore[invalid-assignment]
    assert Settings.model_validate(settings.model_dump(mode="json")) == settings


@pytest.mark.parametrize(
    "config,root",
    [
        (SANITY, ".riskonomix/verification"),
        (GAUSSIAN, f"results/v{version('riskonomix')}"),
        (ROC, f"results/v{version('riskonomix')}"),
    ],
)
@pytest.mark.parametrize("explicit_root", [False, True])
def test_staging_destinations_and_source_snapshots(
    config, root, explicit_root, tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    original, _ = load_settings(config)
    override = {"execution.output_root": "custom results"} if explicit_root else {}
    settings, source = load_settings(config, override)
    destination = "custom results" if explicit_root else root
    assert settings.execution.output_root == destination
    assert fingerprints(settings) == fingerprints(original)
    bundle = new_bundle(settings, config.read_text(), source)
    assert bundle.parent == tmp_path / destination / ".work" / settings.study_name
    saved = bundle / "metadata/configuration"
    assert (saved / "experiment.toml").read_text() == config.read_text()
    assert (saved / "defaults.toml").is_file()
    for model in settings.models:
        assert (saved / "models" / model / "model.toml").is_file()
    assert (
        read_json(bundle / "metadata/provenance.json")["study"] == settings.study_name
    )


@pytest.mark.parametrize(
    "override",
    [
        {"population.unknown": 2},
        {"prediction.target": 0.8},
        {"population": 5},
        {"population.entry_age": {"bad": 4}},
    ],
)
def test_unknown_paths_and_table_mismatches_rejected(override):
    with pytest.raises(ValueError):
        load_settings(SANITY, override)


@pytest.mark.parametrize(
    "override",
    [
        {"disease.cycle_years": 1},
        {"disease.ordering": "annual"},
        {"disease.onset_after_regression": False},
        {"disease.distant_survival_law": "weibull"},
        {"screening.intervals_years": [3, 2, 0.75]},
        {"screening.start_age": 50.25},
        {"screening.percentiles": [0.95, 0.8]},
        {"population.entry_age": 50.2},
        {"prediction.horizon_years": 10.25},
        {f"models.{B}.noise_identity": "model_a"},
        {"detection.attendance": 1.01},
        {"inputs.apc_extrapolation": "linear"},
        {"clinical_calibration.reference_years": 1.25},
        {"prediction.coefficient_upper": 0},
        {"psa.ceac_points": 1},
        {"psa.ceac_points": 2.5},
        {"economics.stage_utility_decrements": [0.1]},
        {"economics.true_workup_costs": [100, 200]},
        {"economics.stage_decrement_durations": [2, 2, 2, -2]},
    ],
)
def test_scientific_configuration_constraints(override):
    with pytest.raises(ValidationError):
        load_settings(SANITY, override)


@pytest.mark.parametrize(
    "overrides",
    [
        {"population": 5, "population.cohort_n": 3},
        {"population.cohort_n": 3, "population": {"cohort_n": 4}},
    ],
)
def test_conflicting_overrides(overrides):
    with pytest.raises(ValueError, match="Conflicting override"):
        expand_overrides(overrides)


def test_model_card_modes_and_unselected_roc_do_not_affect_caches(tmp_path):
    source = copy_config(tmp_path)
    card = source.parent.parent / "models" / A / "model.toml"
    # Attach a valid ROC specification whose file is absent and horizon differs.
    roc_card = (CONFIG_ROOT / "models" / C / "model.toml").read_text()
    roc_spec = (
        roc_card[roc_card.index("[roc]") :]
        .replace('curve_path = "roc.csv"', 'curve_path = "absent.csv"')
        .replace("horizon_years = 10.0", "horizon_years = 5.0")
    )
    before, _ = load_settings(source)
    card.write_text(
        card.read_text() + "\n" + scalar_specification("auc", 0.72) + roc_spec
    )
    after, _ = load_settings(source)
    assert fingerprints(before) == fingerprints(after)
    with pytest.raises(ValueError, match="horizons"):
        load_settings(source, {"prediction.horizon_years": 5})
    import tomllib

    data = ModelCard.model_validate(tomllib.loads(card.read_text()))
    assert data.select("auc", card.parent).model_dump()["target"] == 0.72
    assert data.select("cindex", card.parent).model_dump()["target"] == 0.70
    assert data.select("roc", card.parent).generator == "roc_curve"


def test_missing_selected_method_duplicates_and_unknown_fields(tmp_path):
    source = copy_config(tmp_path)
    original = source.read_text()
    for text, match in [
        (
            original.replace('method = "cindex"', 'method = "auc"'),
            "lacks the selected auc",
        ),
        (
            original.replace(f"../models/{B}/model.toml", f"../models/{A}/model.toml"),
            "Duplicate model ID",
        ),
        ("extra = true\n" + original, "extra"),
        (
            original.replace(f'reference = "{A}"', 'reference = "absent"'),
            "selected reference",
        ),
    ]:
        source.write_text(text)
        with pytest.raises(ValueError, match=match):
            load_settings(source)


def test_arbitrary_model_ids_and_nonreference_sensitivity(tmp_path):
    source = copy_config(tmp_path, GAUSSIAN)
    card = source.parent.parent / "models" / "other.toml"
    card.write_text(
        'id = "new_model"\nlabel = "A third risk model"\nnoise_identity = "third"\norigin = "illustrative"\n'
        + scalar_specification("cindex", 0.65)
    )
    source.write_text(
        source.read_text().replace(
            f'"../models/{B}/model.toml"]',
            f'"../models/{B}/model.toml", "../models/other.toml"]',
        )
    )
    settings, _ = load_settings(source)
    assert settings.strategies == (A, B, "new_model")
    assert settings.sensitivity_models() == (B, "new_model")
    changed, _ = load_settings(source, {"reference": B})
    assert changed.sensitivity_models() == (A, "new_model")


def test_auc_and_conventional_capabilities(tmp_path):
    source = copy_config(tmp_path, GAUSSIAN)
    source.write_text(
        source.read_text()
        .replace('method = "cindex"', 'method = "auc"')
        .replace("comparators = []", 'comparators = ["conventional"]')
    )
    for model in (A, B):
        card = source.parent.parent / "models" / model / "model.toml"
        card.write_text(
            card.read_text()
            + "\n"
            + scalar_specification("auc", 0.70 if model == A else 0.75)
        )
    settings, _ = load_settings(source)
    assert settings.strategies == (A, B, "conventional")
    assert generator_for(settings, A).tie_tolerance == 0
    assert settings.model_definition(A).generator == "gaussian_auc"


def test_current_format_only(tmp_path):
    old = tmp_path / "old.toml"
    old.write_text("[studies.old]\nanalyses = []\n")
    with pytest.raises(ValidationError):
        load_settings(old)


def test_curve_override_resolves_from_model_card(tmp_path):
    source = copy_config(tmp_path, ROC)
    card_dir = source.parent.parent / "models" / C
    (card_dir / "alternate.csv").write_bytes((card_dir / "roc.csv").read_bytes())
    settings, _ = load_settings(
        source, {f"models.{C}.definition.curve_path": "alternate.csv"}
    )
    assert settings.model_definition(C).model_dump()["curve_path"] == str(
        card_dir / "alternate.csv"
    )


def test_experiment_can_override_selected_target_without_changing_shared_card(tmp_path):
    source = copy_config(tmp_path)
    source.write_text(
        source.read_text() + f"\n[overrides.models.{B}.definition]\ntarget = 0.80\n"
    )
    settings, _ = load_settings(source)
    assert settings.model_definition(B).model_dump()["target"] == 0.80
    original, _ = load_settings(SANITY)
    assert original.model_definition(B).model_dump()["target"] == 0.75


def test_missing_card_cli_reports_path_without_traceback(tmp_path, capsys):
    from riskonomix.cli import main

    source = copy_config(tmp_path)
    (source.parent.parent / "models" / B / "model.toml").unlink()
    assert main(["run", "--config", str(source)]) == 1
    error = capsys.readouterr().err
    assert B in error and "Traceback" not in error


@pytest.mark.parametrize(
    "field,value,match",
    [
        ("source.metric", "uno_cindex", "metric"),
        ("source.metric", "binary_auc", "Source metric"),
        ("source.endpoint", "diagnosis", "unacknowledged transport"),
        ("source.competing_death", "excluded", "unacknowledged transport"),
        ("source.censoring_method", "ipcw", "unacknowledged transport"),
        ("evaluation_horizon_years", 5, "horizons"),
        ("source.citation", "   ", "cannot be blank"),
    ],
)
def test_scalar_source_contract_rejects_incompatible_inputs(field, value, match):
    with pytest.raises(ValueError, match=match):
        load_settings(SANITY, {f"models.{A}.definition.{field}": value})


def test_scalar_source_transport_unknowns_and_published_evidence():
    prefix = f"models.{A}.definition."
    settings, _ = load_settings(
        SANITY,
        {
            prefix + "source.endpoint": "diagnosis",
            prefix + "acknowledge_transport": True,
            prefix
            + "transport_rationale": "Explicit experimental transfer to biological onset.",
            prefix + "source.population": "unknown",
        },
    )
    definition = settings.model_definition(A)
    assert isinstance(definition, GaussianDefinition)
    warnings = definition.source_warnings("incident_onset")
    assert any("Acknowledged transport" in warning for warning in warnings)
    assert any("Unknown source population" in warning for warning in warnings)
    with pytest.raises(ValueError, match="nonempty rationale"):
        load_settings(SANITY, {prefix + "acknowledge_transport": True})
    with pytest.raises(ValueError, match="citation and reported value"):
        load_settings(SANITY, {f"models.{A}.origin": "published"})
    published, _ = load_settings(
        SANITY,
        {
            f"models.{A}.origin": "published",
            prefix + "source.citation": "Explicit test evidence",
            prefix + "source.reported_value": 0.7,
            prefix + "target": 0.8,
        },
    )
    spec = published.model_definition(A)
    assert isinstance(spec, GaussianDefinition)
    assert spec.source.reported_value == 0.7
    assert any(
        "Synthetic scenario target 0.8" in note
        for note in spec.source_warnings("incident_onset")
    )


def test_scalar_evidence_is_required_and_immutable(tmp_path):
    source = copy_config(tmp_path)
    card = source.parent.parent / "models" / A / "model.toml"
    card.write_text(card.read_text().split("[cindex.source]")[0])
    with pytest.raises(ValueError, match="source"):
        load_settings(source)
    settings, _ = load_settings(SANITY)
    with pytest.raises(ValidationError):
        settings.model_definition(A).source.endpoint = "diagnosis"  # ty: ignore[invalid-assignment]


def test_scalar_descriptive_metadata_changes_only_presentation_cache():
    original, _ = load_settings(SANITY)
    changed, _ = load_settings(
        SANITY,
        {
            f"models.{A}.definition.source.citation": "Revised provenance description",
        },
    )
    before, after = fingerprints(original), fingerprints(changed)
    assert before["presentation"] != after["presentation"]
    for stage in before.keys() - {"presentation"}:
        assert before[stage] == after[stage]


def test_occult_policy_is_explicit_and_obsolete_noise_overrides_fail():
    settings, _ = load_settings(SANITY)
    assert settings.prediction.occult_score_policy == "method_specific"
    for override in (
        {"prediction.occult_score_policy": "uniform"},
        {"prediction.occult_score_policy": "control_distribution"},
        {"prediction.occult_noise_mean": 4},
    ):
        with pytest.raises(ValueError):
            load_settings(SANITY, override)


@pytest.mark.parametrize(
    "overrides",
    [
        {"screening.cutoff_mode": "unknown"},
        {"screening.hard_cutoffs": [0.03, 0.017]},
        {"screening.hard_cutoffs": [0.03, 0.03]},
        {"screening.cutoff_mode": "hard", "screening.hard_cutoffs": [0.017]},
        {"screening.hard_cutoffs": [0.017, float("inf")]},
        {"screening.percentiles": [0.5, 0.8, 0.95]},
        {"screening.intervals_years": [2.0]},
        {
            "screening.percentiles": [0.2, 0.4, 0.6, 0.8, 0.9, 0.95],
            "screening.intervals_years": [3.0, 3.0, 2.0, 2.0, 1.0, 1.0, 0.5],
        },
        {"screening.percentiles": [0.0, 0.8]},
        {"screening.percentiles": [0.5, 1.0]},
        {"screening.hard_cutoffs": [float("nan"), 0.03]},
    ],
)
def test_invalid_screening_cutoffs_are_rejected(overrides):
    with pytest.raises(ValidationError):
        load_settings(SANITY, overrides)


@pytest.mark.parametrize(
    ("overrides", "bands"),
    [
        ({"screening.percentiles": [0.9], "screening.intervals_years": [2, 1]}, 2),
        (
            {
                "screening.percentiles": [0.5, 0.7, 0.9, 0.97],
                "screening.intervals_years": [3, 2, 1.5, 1, 0.5],
            },
            5,
        ),
        (
            {
                "screening.cutoff_mode": "hard",
                "screening.hard_cutoffs": [0.01, 0.02, 0.03, 0.04, 0.05],
                "screening.intervals_years": [3, 2.5, 2, 1.5, 1, 0.5],
            },
            6,
        ),
    ],
)
def test_policies_accept_two_to_six_risk_bands(overrides, bands):
    settings, _ = load_settings(SANITY, overrides)
    assert settings.screening.band_count == bands
    assert len(settings.screening.active_cutoffs) == bands - 1


def test_inactive_cutoffs_need_not_match_the_band_count():
    settings, _ = load_settings(
        SANITY,
        {"screening.percentiles": [0.9], "screening.intervals_years": [2, 1]},
    )
    assert settings.screening.hard_cutoffs == (0.017, 0.030)


def test_cutoff_modes_validate_score_units_and_only_active_dependencies():
    baseline, _ = load_settings(SANITY)
    assert baseline.screening.cutoff_mode == "percentile"
    assert baseline.screening.hard_cutoffs == (0.017, 0.030)
    inactive, _ = load_settings(SANITY, {"screening.hard_cutoffs": [-2, 3]})
    assert fingerprints(baseline) == fingerprints(inactive)
    hard, _ = load_settings(SANITY, {"screening.cutoff_mode": "hard"})
    hard_other, _ = load_settings(
        SANITY, {"screening.cutoff_mode": "hard", "screening.percentiles": [0.3, 0.6]}
    )
    assert fingerprints(hard) == fingerprints(hard_other)
    before, after = fingerprints(baseline), fingerprints(hard)
    for stage in (
        "histories",
        "models",
        "scores",
        "clinical_calibration",
        "detection_calibration",
    ):
        assert before[stage] == after[stage]
    for stage in ("predictions", "branches", "valuation"):
        assert before[stage] != after[stage]
