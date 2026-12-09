"""Non-case distribution laws and invariant scientific decisions."""

import copy
import json
from math import fsum

import numpy as np
import pytest
from helpers import ROC, SANITY, A, C
from pydantic import TypeAdapter
from scipy.integrate import quad
from scipy.special import expit, logit
from scipy.stats import lognorm, norm, uniform

from riskonomix.config import ScoreScale, load_settings
from riskonomix.persistence import fingerprints
from riskonomix.roc import ROCCurve
from riskonomix.score_scale import ScoreTransform

MIXTURE: dict = {
    "kind": "logitnormal_mixture",
    "components": [
        {"weight": 0.196124, "logit_mean": -4.39934, "logit_sd": 0.116955},
        {"weight": 0.577752, "logit_mean": -3.8971, "logit_sd": 0.250177},
        {"weight": 0.135264, "logit_mean": -3.20797, "logit_sd": 0.408081},
        {"weight": 0.0908603, "logit_mean": -2.36651, "logit_sd": 0.437086},
    ],
}


SCALES = [
    {"kind": "uniform", "lower": -2.0, "upper": 3.0},
    {"kind": "normal", "mean": 2.0, "sd": 1.5},
    {"kind": "lognormal", "log_mean": -1.0, "log_sd": 0.7},
    {"kind": "logitnormal", "logit_mean": -2.0, "logit_sd": 0.8},
    MIXTURE,
]


def specification(value):
    return TypeAdapter(ScoreScale).validate_python(value)


def target_cdf(scale, values):
    if scale["kind"] == "uniform":
        return uniform.cdf(
            values, loc=scale["lower"], scale=scale["upper"] - scale["lower"]
        )
    if scale["kind"] == "normal":
        return norm.cdf(values, loc=scale["mean"], scale=scale["sd"])
    if scale["kind"] == "lognormal":
        return lognorm.cdf(values, s=scale["log_sd"], scale=np.exp(scale["log_mean"]))
    if scale["kind"] == "logitnormal_mixture":
        components = scale["components"]
        total = fsum(c["weight"] for c in components)
        return sum(
            c["weight"]
            / total
            * norm.cdf(logit(values), loc=c["logit_mean"], scale=c["logit_sd"])
            for c in components
        )
    return norm.cdf(
        np.log(values / (1 - values)), loc=scale["logit_mean"], scale=scale["logit_sd"]
    )


@pytest.mark.parametrize("scale", SCALES)
def test_control_quantiles_and_common_transform(scale):
    transform = ScoreTransform("model", specification(scale), 2.3, 0.8)
    q = np.linspace(0.001, 0.999, 501)
    scores = transform.apply(norm.ppf(q, loc=2.3, scale=0.8))
    np.testing.assert_allclose(target_cdf(scale, scores), q, atol=2e-14)
    np.testing.assert_array_equal(scores, transform.control_quantile(q))
    # Cases, excluded women, and cutoffs share this same transform.
    values = np.array([-0.2, 1.1, 1.9, 2.3, 3.8, 4.1])
    cutoffs = np.quantile(values, [0.6, 0.8])
    selected = transform.apply(np.concatenate((values, cutoffs)))
    for j in range(2):
        np.testing.assert_array_equal(
            values < cutoffs[j], selected[:-2] < selected[-2 + j]
        )


@pytest.mark.parametrize("scale", SCALES)
@pytest.mark.parametrize(
    "vertices",
    [
        ((0, 0), (0.2, 0.6), (1, 1)),
        ((0, 0), (0.6, 1), (1, 1)),
        ((0, 0), (0.2, 0), (0.8, 0.7), (1, 1)),
    ],
)
def test_selected_roc_law_including_horizontal_segments(scale, vertices):
    curve = ROCCurve(vertices)
    transform = ScoreTransform("model", specification(scale), curve=curve)
    q = np.linspace(0.001, 0.999, 1001)
    controls = transform.apply(curve.quantile(q, case=False))
    cases = transform.apply(curve.quantile(q, case=True))
    np.testing.assert_allclose(target_cdf(scale, controls), q, atol=3e-14)
    fpr = 1 - target_cdf(scale, cases)
    case_cdf = 1 - np.interp(
        fpr, np.asarray(vertices)[:, 0], np.asarray(vertices)[:, 1]
    )
    np.testing.assert_allclose(case_cdf, q, atol=3e-14)


@pytest.mark.parametrize("scale", SCALES)
def test_interior_vertical_segments_create_only_intentional_case_atoms(scale):
    curve = ROCCurve(((0, 0), (0.2, 0.3), (0.2, 0.5), (0.7, 0.8), (1, 1)))
    transform = ScoreTransform("model", specification(scale), curve=curve)
    low, high, mass = transform.plateaus[0]
    values = transform.apply(np.linspace(low, high, 21))
    assert np.all(values == values[0])
    assert mass == pytest.approx(0.2)
    q = np.linspace(0.001, 0.999, 1001)
    controls = transform.apply(curve.quantile(q, case=False))
    np.testing.assert_allclose(target_cdf(scale, controls), q, atol=3e-14)
    rates = transform.roc_rates(float(values[0]))
    assert rates == pytest.approx(
        {
            "selected_fpr_gt": 0.2,
            "selected_fpr_ge": 0.2,
            "selected_tpr_gt": 0.3,
            "selected_tpr_ge": 0.5,
        }
    )
    assert transform.metadata()["roc_atoms"][0]["case_mass"] == pytest.approx(0.2)


@pytest.mark.parametrize("scale", [SCALES[0], SCALES[3], MIXTURE])
def test_vertical_endpoint_atoms_are_finite_on_bounded_scales(scale):
    curve = ROCCurve(((0, 0), (0, 0.2), (1, 0.8), (1, 1)))
    transform = ScoreTransform("model", specification(scale), curve=curve)
    support = transform.control_quantile([0, 1])
    np.testing.assert_array_equal(transform.apply([0.01, 0.05]), [support[0]] * 2)
    np.testing.assert_array_equal(transform.apply([0.95, 0.99]), [support[1]] * 2)
    assert transform.roc_rates(float(support[1]))["selected_tpr_ge"] == pytest.approx(
        0.2
    )
    assert transform.roc_rates(float(support[1]))["selected_tpr_gt"] == 0


@pytest.mark.parametrize("scale", [SCALES[1], SCALES[2]])
def test_infinite_roc_atoms_are_rejected_without_clipping(scale):
    curve = ROCCurve(((0, 0), (0, 0.2), (1, 1)))
    with pytest.raises(ValueError, match="infinite score atom"):
        ScoreTransform("model", specification(scale), curve=curve)


def test_lognormal_lower_endpoint_can_have_case_mass_at_zero():
    transform = ScoreTransform(
        "model", specification(SCALES[2]), curve=ROCCurve(((0, 0), (1, 0.8), (1, 1)))
    )
    np.testing.assert_array_equal(transform.apply([0, 0.05]), [0, 0])


def test_roc_atom_does_not_allow_unrelated_numerical_collapse():
    transform = ScoreTransform(
        "model",
        specification({"kind": "normal", "mean": 1e300, "sd": 1}),
        curve=ROCCurve(((0, 0), (0.2, 0.3), (0.2, 0.5), (1, 1))),
    )
    with pytest.raises(ValueError, match="collapsed scores"):
        transform.apply([0.1, 0.2])


def test_adjacent_vertical_segments_share_one_atom():
    curve = ROCCurve(((0, 0), (0.2, 0.3), (0.2, 0.4), (0.2, 0.5), (1, 1)))
    transform = ScoreTransform("model", specification(SCALES[3]), curve=curve)
    assert len(transform.plateaus) == 1
    low, high, _ = transform.plateaus[0]
    assert len(np.unique(transform.apply(np.linspace(low, high, 21)))) == 1


def test_cutoffs_are_transformed_not_reinterpolated():
    transform = ScoreTransform(
        "model", specification({"kind": "lognormal", "log_mean": 0, "log_sd": 1})
    )
    calibration = np.array([1.0, 3.0])
    cutoff = np.quantile(calibration, 0.5)
    woman = 2.2
    # Reinterpolation would wrongly change this woman's screening assignment.
    assert woman > cutoff
    assert transform.apply([woman])[0] > transform.apply([cutoff])[0]
    assert transform.apply([woman])[0] < np.quantile(transform.apply(calibration), 0.5)


@pytest.mark.parametrize(
    "scale,values",
    [
        ({"kind": "normal", "mean": 1e300, "sd": 1}, [0.0, 1.0]),
        ({"kind": "lognormal", "log_mean": 1000, "log_sd": 1}, [0.0, 1.0]),
        ({"kind": "logitnormal", "logit_mean": 1000, "logit_sd": 1}, [0.0, 1.0]),
        (
            {
                "kind": "logitnormal_mixture",
                "components": [
                    {"weight": 0.4, "logit_mean": 1000, "logit_sd": 1},
                    {"weight": 0.6, "logit_mean": 1100, "logit_sd": 2},
                ],
            },
            [0.0, 1.0],
        ),
        ({"kind": "uniform", "lower": 0, "upper": 1}, [40.0, 41.0]),
    ],
)
def test_unrepresentable_scales_fail_without_clipping(scale, values):
    with pytest.raises(ValueError, match="not clipped, jittered, or resampled"):
        ScoreTransform("model", specification(scale)).apply(values)


@pytest.mark.parametrize(
    "scale",
    [
        {"kind": "normal", "mean": 0, "sd": 0},
        {"kind": "normal", "mean": 0, "sd": 1, "log_mean": 0},
        {"kind": "uniform", "lower": 1, "upper": 1},
        {"kind": "lognormal", "log_mean": float("inf"), "log_sd": 1},
        {"kind": "logitnormal", "logit_mean": 0},
        {"kind": "native", "sd": 1},
    ],
)
def test_invalid_parameters_rejected(scale):
    with pytest.raises(ValueError):
        specification(scale)


@pytest.mark.parametrize("config,key", [(SANITY, A), (ROC, C)])
def test_scale_overrides_reuse_native_artifacts(config, key):
    original, _ = load_settings(config)
    selected, _ = load_settings(
        config, {f"models.{key}.definition.score_scale": SCALES[1]}
    )
    old, new = fingerprints(original), fingerprints(selected)
    for stage in (
        "histories",
        "models",
        "clinical_calibration",
        "detection_calibration",
    ):
        assert old[stage] == new[stage]
    for stage in ("scores", "predictions", "branches"):
        assert old[stage] != new[stage]
    with pytest.raises(ValueError):
        load_settings(config, {f"models.{key}.definition.score_scale.kind": "normal"})


def test_normal_coordinates_do_not_round_trip_through_probability_tails():
    normal = ScoreTransform(
        "model", specification({"kind": "normal", "mean": 0, "sd": 1})
    )
    np.testing.assert_array_equal(normal.apply([10.0, 20.0, 30.0]), [10.0, 20.0, 30.0])
    bounded = ScoreTransform(
        "model", specification({"kind": "logitnormal", "logit_mean": 0, "logit_sd": 1})
    )
    np.testing.assert_array_equal(
        bounded.apply([10.0, 20.0, 30.0]), expit([10.0, 20.0, 30.0])
    )


def test_infinite_theoretical_limits_are_explicit():
    transform = ScoreTransform("model", specification(SCALES[1]))
    assert transform.metadata()["support"] == [
        {"value": None, "kind": "negative_infinity"},
        {"value": None, "kind": "positive_infinity"},
    ]


@pytest.mark.parametrize("scale", SCALES)
def test_case_atoms_preserve_binary_auc_on_independent_score_samples(scale):
    from sklearn.metrics import roc_auc_score

    curve = ROCCurve(((0, 0), (0.2, 0.3), (0.2, 0.6), (1, 1)))
    transform = ScoreTransform("model", specification(scale), curve=curve)
    quantiles = (np.arange(1000) + 0.5) / 1000
    native = np.concatenate(
        [curve.quantile(quantiles, case=case) for case in (False, True)]
    )
    labels = np.repeat([0, 1], 1000)
    assert roc_auc_score(labels, transform.apply(native)) == roc_auc_score(
        labels, native
    )


def test_percentile_ties_stay_together_and_can_empty_the_middle_band():
    from riskonomix.clinical import screening_interval
    from riskonomix.score_scale import resolve_cutoffs

    settings, _ = load_settings(SANITY, {"screening.percentiles": [0.3, 0.7]})
    transform = ScoreTransform(
        "model",
        specification(SCALES[3]),
        curve=ROCCurve(((0, 0), (0.2, 0.3), (0.2, 0.6), (1, 1))),
    )
    low, high, _ = transform.plateaus[0]
    scores = np.linspace(low, high, 10)
    cutoffs = resolve_cutoffs(settings.screening, transform, scores)
    assert cutoffs.selected[0] == cutoffs.selected[1]
    assert cutoffs.native is not None
    assert cutoffs.native[0] < cutoffs.native[1]
    assert all(
        screening_interval(float(s), cutoffs.selected, settings) == 1
        for s in transform.apply(scores)
    )


def test_hard_cutoffs_are_in_final_units_and_include_equality_in_higher_band():
    from riskonomix.clinical import screening_interval
    from riskonomix.score_scale import resolve_cutoffs

    settings, _ = load_settings(SANITY, {"screening.cutoff_mode": "hard"})
    mapping = ScoreTransform("model", specification(SCALES[3]))
    cutoffs = resolve_cutoffs(settings.screening, mapping, [])
    assert cutoffs.native is None
    assert cutoffs.selected == (0.017, 0.03)
    assert [
        screening_interval(s, cutoffs.selected, settings)
        for s in (-1, 0.017, 0.025, 0.03, 2)
    ] == [3, 2, 2, 1, 1]


@pytest.mark.parametrize(
    ("cutoffs", "intervals"),
    [((0.02,), (2.0, 1.0)), ((0.01, 0.02, 0.03, 0.04), (3.0, 2.5, 2.0, 1.0, 0.5))],
)
def test_band_assignment_matches_an_independent_oracle_for_any_band_count(
    cutoffs, intervals
):
    from riskonomix.clinical import screening_interval

    settings, _ = load_settings(
        SANITY,
        {
            "screening.cutoff_mode": "hard",
            "screening.hard_cutoffs": list(cutoffs),
            "screening.intervals_years": list(intervals),
        },
    )
    scores = [-1.0, *cutoffs, *(c - 1e-12 for c in cutoffs), 0.025, 2.0]
    for score in scores:
        # Equality joins the more intensive (higher) band.
        band = sum(score >= c for c in cutoffs)
        assert screening_interval(score, cutoffs, settings) == intervals[band]


def test_percentile_cutoffs_resolve_one_value_per_boundary():
    from riskonomix.score_scale import resolve_cutoffs

    percentiles = [0.2, 0.5, 0.8, 0.95]
    settings, _ = load_settings(
        SANITY,
        {
            "screening.percentiles": percentiles,
            "screening.intervals_years": [3, 2.5, 2, 1, 0.5],
        },
    )
    mapping = ScoreTransform("model", specification(SCALES[3]))
    scores = np.linspace(-3, 3, 1001)
    cutoffs = resolve_cutoffs(settings.screening, mapping, scores)
    assert cutoffs.native is not None
    assert cutoffs.native == pytest.approx(tuple(np.quantile(scores, percentiles)))
    assert cutoffs.selected == pytest.approx(tuple(mapping.apply(cutoffs.native)))
    assert list(cutoffs.selected) == sorted(cutoffs.selected)


@pytest.mark.parametrize("scale", SCALES)
def test_selected_operating_rates_match_continuous_roc_segments(scale):
    curve = ROCCurve(((0, 0), (0.2, 0.6), (0.7, 0.6), (1, 1)))
    transform = ScoreTransform("model", specification(scale), curve=curve)
    for native in np.linspace(0.001, 0.999, 31):
        expected_fpr, expected_tpr = curve.rates(native)
        rates = transform.roc_rates(float(transform.apply([native])[0]))
        for op in ("gt", "ge"):
            assert rates[f"selected_fpr_{op}"] == pytest.approx(expected_fpr, abs=1e-14)
            assert rates[f"selected_tpr_{op}"] == pytest.approx(expected_tpr, abs=1e-14)


@pytest.mark.parametrize("scale", [SCALES[3], MIXTURE])
def test_dense_staircase_rates_keep_both_sides_of_each_atom(scale):
    vertices = [(0.0, 0.0)]
    for i in range(100):
        vertices.extend(((i / 100, (i + 1) / 100), ((i + 1) / 100, (i + 1) / 100)))
    transform = ScoreTransform(
        "model", specification(scale), curve=ROCCurve(tuple(vertices))
    )
    for atom in transform.metadata()["roc_atoms"]:
        rates = transform.roc_rates(atom["score"])
        assert rates["selected_fpr_gt"] == rates["selected_fpr_ge"]
        assert rates["selected_tpr_ge"] - rates["selected_tpr_gt"] == pytest.approx(
            atom["case_mass"]
        )


@pytest.mark.parametrize("count", [1, 2, 3, 4])
def test_mixture_component_counts_and_density(count):
    scale = copy.deepcopy(MIXTURE)
    scale["components"] = scale["components"][:count]
    total = fsum(c["weight"] for c in scale["components"])
    for component in scale["components"]:
        component["weight"] /= total
    transform = ScoreTransform("model", specification(scale))
    probabilities = np.linspace(0.0001, 0.9999, 2001)
    scores = transform.control_quantile(probabilities)
    assert np.all(np.diff(scores) > 0)
    np.testing.assert_allclose(target_cdf(scale, scores), probabilities, atol=2e-14)
    np.testing.assert_allclose(
        [transform.selected_control_cdf(s) for s in scores], probabilities, atol=2e-14
    )
    integral, error = quad(
        lambda s: float(transform.control_density(s)), 0, 1, epsabs=1e-11, epsrel=1e-11
    )
    assert integral == pytest.approx(1, abs=1e-9)
    assert error < 1e-8
    for lower, upper in ((0.0, 0.017), (0.017, 0.03), (0.03, 1.0)):
        observed, _ = quad(
            lambda s: float(transform.control_density(s)),
            lower,
            upper,
            epsabs=1e-11,
            epsrel=1e-11,
        )
        expected = target_cdf(scale, upper) - target_cdf(scale, lower)
        assert observed == pytest.approx(expected, abs=1e-10)
    np.testing.assert_array_equal(transform.control_quantile([0, 1]), [0, 1])
    np.testing.assert_array_equal(transform.control_density([-1, 0, 1, 2]), 0)


def test_single_component_is_exactly_the_existing_logitnormal_transform():
    component = {"weight": 0.999999, "logit_mean": -2.0, "logit_sd": 0.7}
    mixture = ScoreTransform(
        "model",
        specification({"kind": "logitnormal_mixture", "components": [component]}),
        2.3,
        0.8,
    )
    single = ScoreTransform(
        "model",
        specification({"kind": "logitnormal", "logit_mean": -2.0, "logit_sd": 0.7}),
        2.3,
        0.8,
    )
    values = np.array([-40.0, -20.0, -3.0, 2.0, 3.0, 10.0, 20.0, 30.0])
    np.testing.assert_array_equal(mixture.apply(values), single.apply(values))
    assert mixture.metadata()["mixture_weights"]["effective"] == [1.0]


def test_mixture_normalization_retains_supplied_values_and_is_immutable():
    scale = specification(MIXTURE)
    assert json.loads(scale.model_dump_json()) == MIXTURE
    assert isinstance(scale.components, tuple)
    with pytest.raises(ValueError, match="frozen"):
        scale.components[0].weight = 0.2
    metadata = ScoreTransform("model", scale).metadata()
    assert json.loads(json.dumps(metadata)) == metadata
    assert metadata["score_scale"] == MIXTURE
    weights = metadata["mixture_weights"]
    assert weights["supplied_total"] == pytest.approx(1.0000003)
    np.testing.assert_array_equal(
        weights["effective"],
        [
            c["weight"] / fsum(c["weight"] for c in MIXTURE["components"])
            for c in MIXTURE["components"]
        ],
    )
    assert fsum(weights["effective"]) == pytest.approx(1, abs=2e-16)


def test_identical_mixture_components_reduce_to_single_distribution():
    # These normalized floats sum to 1 + one ULP under ordinary array reduction.
    weights = [
        0.567591708880563,
        0.10852391682357128,
        0.11683968531287704,
        0.2070446889829888,
    ]
    scale = {
        "kind": "logitnormal_mixture",
        "components": [
            {"weight": weight, "logit_mean": -2, "logit_sd": 0.7} for weight in weights
        ],
    }
    transform = ScoreTransform("model", specification(scale))
    values = np.linspace(-20, 20, 101)
    np.testing.assert_array_equal(transform.apply(values), expit(-2 + 0.7 * values))
    probabilities = [
        transform.selected_control_cdf(s) for s in (0, 1e-8, 0.5, 0.999999, 1)
    ]
    assert all(0 <= p <= 1 for p in probabilities)
    assert probabilities[-2:] == [1, 1]


@pytest.mark.parametrize("total", [0.999999, 1.0, 1.000001])
def test_mixture_accepts_rounding_tolerance_endpoints(total):
    scale = specification(
        {
            "kind": "logitnormal_mixture",
            "components": [{"weight": total, "logit_mean": -4.0, "logit_sd": 0.5}],
        }
    )
    assert ScoreTransform("model", scale).metadata()["mixture_weights"][
        "effective"
    ] == [1]


@pytest.mark.parametrize(
    "components",
    [
        [],
        [{"weight": 0.2, "logit_mean": 0, "logit_sd": 1}] * 5,
        [{"weight": np.nextafter(0.999999, 0), "logit_mean": 0, "logit_sd": 1}],
        [{"weight": np.nextafter(1.000001, 2), "logit_mean": 0, "logit_sd": 1}],
        [{"weight": 1e308, "logit_mean": 0, "logit_sd": 1}] * 4,
        [
            {"weight": 1.0, "logit_mean": 0, "logit_sd": 1},
            {"weight": 0.0, "logit_mean": 0, "logit_sd": 1},
        ],
        [
            {"weight": -0.1, "logit_mean": 0, "logit_sd": 1},
            {"weight": 1.1, "logit_mean": 0, "logit_sd": 1},
        ],
        [{"weight": float("nan"), "logit_mean": 0, "logit_sd": 1}],
        [{"weight": 1.0, "logit_mean": float("inf"), "logit_sd": 1}],
        [{"weight": 1.0, "logit_mean": 0, "logit_sd": 0}],
        [{"weight": 1.0, "logit_mean": 0, "logit_sd": -1}],
        [{"weight": 1.0, "logit_mean": 0, "logit_sd": float("inf")}],
        [{"weight": 1.0, "logit_mean": 0, "logit_sd": 1, "unknown": 1}],
    ],
)
def test_invalid_mixture_parameters_fail(components):
    with pytest.raises(ValueError):
        specification({"kind": "logitnormal_mixture", "components": components})


def test_mixture_tails_separated_modes_and_independent_batching():
    separated = {
        "kind": "logitnormal_mixture",
        "components": [
            {"weight": 0.5, "logit_mean": -10, "logit_sd": 1},
            {"weight": 0.5, "logit_mean": 10, "logit_sd": 1},
        ],
    }
    transform = ScoreTransform("model", specification(separated))
    assert float(transform.apply(0)) == 0.5
    np.testing.assert_allclose(
        transform.control_quantile([0.25, 0.75]), expit([-10, 10]), rtol=1e-14
    )
    transform = ScoreTransform("model", specification(MIXTURE))
    values = np.concatenate(([-40, -30, -20], np.linspace(-8, 8, 107), [20, 30, 40]))
    together = transform.apply(values)
    assert np.all(np.diff(together) > 0)
    for chunks in (1, 7, len(values)):
        separate = np.concatenate(
            [transform.apply(v) for v in np.array_split(values, chunks)]
        )
        np.testing.assert_array_equal(together, separate)
    np.testing.assert_array_equal(transform.apply(values[::-1])[::-1], together)
    np.testing.assert_array_equal(transform.apply(values.reshape(1, -1))[0], together)
    assert transform.apply(np.array([])).shape == (0,)
    for native, score in zip(
        values[[0, 1, -2, -1]], together[[0, 1, -2, -1]], strict=True
    ):
        # An independent log-sum of normal tails checks values whose ordinary
        # normal CDF has already rounded to zero or one.
        from scipy.special import logsumexp

        sign = -1 if native > 0 else 1
        expected = norm.logcdf(sign * native)
        actual = logsumexp(
            [
                np.log(c["weight"] / fsum(c["weight"] for c in MIXTURE["components"]))
                + norm.logcdf(sign * (logit(score) - c["logit_mean"]) / c["logit_sd"])
                for c in MIXTURE["components"]
            ]
        )
        assert actual == pytest.approx(expected, abs=2e-5)


def test_mixture_nonconvergence_fails_explicitly():
    scale = {
        "kind": "logitnormal_mixture",
        "components": [
            {"weight": 0.75, "logit_mean": 0, "logit_sd": 1},
            {"weight": 0.25, "logit_mean": 1e100, "logit_sd": 1},
        ],
    }
    with pytest.raises(ValueError, match="mixture inverse CDF did not converge"):
        ScoreTransform("model", specification(scale)).apply([0])


@pytest.mark.parametrize("config,key", [(SANITY, A), (ROC, C)])
def test_mixture_overrides_replace_components_and_invalidate_dependent_artifacts(
    config, key
):
    path = f"models.{key}.definition.score_scale"
    original, _ = load_settings(config)
    mixture, _ = load_settings(config, {path: MIXTURE})
    modified = copy.deepcopy(MIXTURE)
    modified["components"][0]["logit_mean"] += 0.2
    changed, _ = load_settings(config, {path: modified})
    old, first, second = map(fingerprints, (original, mixture, changed))
    for stage in (
        "histories",
        "models",
        "clinical_calibration",
        "detection_calibration",
    ):
        assert old[stage] == first[stage] == second[stage]
    for stage in ("scores", "predictions", "branches"):
        assert old[stage] != first[stage] != second[stage]
    from riskonomix.config import Settings, merge_checked

    updated = Settings.model_validate(
        merge_checked(
            mixture.model_dump(),
            {
                "models": {
                    key: {
                        "definition": {
                            "score_scale": {
                                "components": [
                                    {"weight": 1, "logit_mean": -4, "logit_sd": 0.8}
                                ]
                            }
                        }
                    }
                }
            },
        )
    )
    updated_scale = updated.model_definition(key).score_scale
    assert updated_scale.kind == "logitnormal_mixture"
    assert len(updated_scale.components) == 1
