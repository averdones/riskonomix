"""Report rendering is a safe presentation of movable saved numerical data."""

import hashlib
import json
import random
import shutil
from html.parser import HTMLParser

import numpy as np
import polars as pl
import pytest
from polars.testing import assert_frame_equal

from riskonomix.report import (
    _clinical_summary,
    _format,
    _paired_replications,
    _prediction_views,
    _report_views,
    render_report,
)


def write_json(path, content):
    path.write_text(json.dumps(content), encoding="utf-8")


@pytest.fixture
def bundle(tmp_path):
    root = tmp_path / "original" / "sanity_check" / "run_one"
    (root / "tables").mkdir(parents=True)
    (root / "metadata").mkdir()
    config = {
        "execution": {"artifacts": "detailed"},
        "study_name": "sanity_check",
        "strategies": ["model_a", "model_b"],
        "reference": "model_a",
        "analyses": [],
        "method": "cindex",
        "models": {
            "model_a": {
                "definition": {
                    "label": "Model A",
                    "generator": "gaussian_cindex",
                    "target": 0.70,
                }
            },
            "model_b": {
                "definition": {
                    "label": "Model B",
                    "generator": "gaussian_cindex",
                    "target": 0.75,
                }
            },
        },
        "prediction": {"horizon_years": 10.0, "cindex_score_tie_tolerance": 1e-8},
        "population": {
            "calibration_n": 2000,
            "validation_n": 2000,
            "cohort_n": 500,
            "replications": 2,
            "maximum_age": 100,
        },
        "screening": {
            "start_age": 50,
            "stop_age": 74,
            "cutoff_mode": "percentile",
            "hard_cutoffs": [0.017, 0.030],
            "percentiles": [0.8, 0.95],
            "intervals_years": [3, 2, 1],
        },
        "presentation": {"title": "A shared population", "figure_dpi": 55},
    }
    write_json(root / "metadata" / "config.json", config)
    write_json(
        root / "metadata" / "provenance.json",
        {"run_id": "run_one", "distinct_women": 5000, "evaluation_branches": 2000},
    )
    write_json(
        root / "metadata" / "assumptions.json",
        [{"source": "saved evidence", "limitation": "illustrative"}],
    )
    write_json(root / "metadata" / "diagnostics.json", {"test": "complete"})
    write_json(
        root / "metadata" / "stage_statuses.json",
        {"clinical": {"status": "complete", "reason": None}},
    )
    tables = {
        "summary": pl.DataFrame(
            {
                "strategy": ["model_a", "model_b"],
                "cost": [2000.0, 2100.0],
                "qaly": [18.2, 18.21],
                "life_years": [22.1, 22.2],
                "average_cohort_size": [500, 500],
                "average_cohort_total_cost": [1_000_000, 1_050_000],
            }
        ),
        "calibration": pl.DataFrame(
            {
                "model_id": ["model_a", "model_b"],
                "target": [0.7, 0.75],
                "achieved": [0.7001, 0.749],
                "coefficient": [2.0, 2.5],
                "success": [True, True],
            }
        ),
        "validation": pl.DataFrame(
            {
                "model_id": ["model_a", "model_b"],
                "target": [0.7, 0.75],
                "achieved": [0.69, 0.76],
                "coefficient": [2.0, 2.5],
                "valid": [True, True],
            }
        ),
        "replication_outcomes": pl.DataFrame(
            {
                "replication": [0, 0, 1, 1],
                "strategy": ["model_a", "model_b"] * 2,
                "cost": [1990.0, 2080.0, 2010.0, 2120.0],
                "qaly": [18.19, 18.2, 18.21, 18.22],
            }
        ),
        "clinical_outcomes": pl.DataFrame(
            {
                "replication": [0, 0, 1, 1],
                "strategy": ["model_a", "model_b"] * 2,
                "diagnosis_time": [1.0, 1.0, None, None],
                "diagnosis_mode": ["symptom", "screen", "", ""],
                "death_cause": ["cancer", "other", "censored", "censored"],
                "cured": [False, True, False, False],
            }
        ),
    }
    for name, table in tables.items():
        table.write_parquet(root / "tables" / f"{name}.parquet")
    return root


def hashes(root):
    return {
        str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in root.rglob("*")
        if path.is_file() and path.suffix in {".parquet", ".json"}
    }


class ResourceParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images = []
        self.external_resources = []
        self.scripts = 0
        self.links = []
        self.section_ids = []
        self.details = []
        self.visible_text = []
        self.in_summary = False
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == "img":
            self.images.append(attributes.get("src", ""))
        if tag in {"script", "link", "iframe"}:
            self.external_resources.append(attributes)
        if tag == "script":
            self.scripts += 1
        if tag == "a":
            self.links.append(attributes.get("href", ""))
        if tag == "section":
            self.section_ids.append(attributes.get("id"))
        if tag == "details":
            self.details.append("open" in attributes)
        if tag == "summary":
            self.in_summary = True
        if tag in {"style", "script"}:
            self.hidden += 1

    def handle_endtag(self, tag):
        if tag == "details":
            self.details.pop()
        if tag == "summary":
            self.in_summary = False
        if tag in {"style", "script"}:
            self.hidden -= 1

    def handle_data(self, data):
        if not self.hidden and (
            all(self.details) or (self.in_summary and all(self.details[:-1]))
        ):
            self.visible_text.append(data)


@pytest.mark.integration
def test_bundle_moves_and_render_preserves_numerical_artifacts(bundle, tmp_path):
    original_hashes = hashes(bundle)
    moved = tmp_path / "moved_run"
    shutil.copytree(bundle, moved)
    shutil.rmtree(bundle.parents[1])
    destination = render_report(moved)
    assert destination == moved / "report.html"
    assert hashes(moved) == original_hashes
    document = destination.read_text()
    assert "5,000 distinct retained women" in document
    assert "2,000 clinical branches" in document
    assert "one cohort of 500 women" in document
    assert (
        "No CEAC was generated for this study because it did not include probabilistic sensitivity analysis (PSA)"
        in document
    )
    assert "Experiment: sanity check" in document
    assert "CEAC (unavailable)</a>" in document
    assert (
        "Cost-effectiveness acceptability curves (CEAC) — unavailable</h2>" in document
    )
    assert "Harrell's C-index" in document
    assert "NumPy" in document
    assert "Incomplete histories contribute" in document
    assert "Strict onset concordance" not in document
    assert "Score differences of at most 1e-08" in document
    assert "C-index in independent sample" in document
    assert "target C-index 0.70" in document
    assert "target C-index 0.75" in document
    parser = ResourceParser()
    parser.feed(document)
    assert parser.section_ids == [
        "design",
        "economics",
        "uncertainty",
        "details",
    ]
    assert parser.links == [f"#{name}" for name in parser.section_ids]
    visible = " ".join(parser.visible_text)
    assert "Baseline score percentile" in visible
    assert "80th to below 95th" in visible
    assert "Average cohort totals" not in visible
    assert "$1,050,000" not in visible
    assert "Undiscounted outcomes per woman" not in visible
    assert "Costs and QALYs" in visible
    assert "18.210" in visible
    assert "Alive at end of follow-up" not in visible
    assert "Alive at end of follow-up" in document
    assert parser.visible_text.count("All diagnoses") == 0
    assert len(parser.images) == 3
    assert all(src.startswith("data:image/png;base64,") for src in parser.images)
    assert not parser.external_resources
    from urllib.parse import unquote

    for href in parser.links:
        if not href.startswith("#"):
            assert (moved / unquote(href)).is_file(), href
    assert (moved / "figures" / "economic_plane.png").exists()
    render_report(moved)
    assert hashes(moved) == original_hashes


@pytest.mark.integration
def test_economic_plot_identifies_paired_points_and_mean(bundle, monkeypatch):
    import riskonomix.report as reporting

    save_figure = reporting._figure
    checked = []

    def inspect_figure(root, figure, filename, title, caption, dpi):
        if filename == "economic_plane_replications.png":
            axis = figure.axes[0]
            assert [text.get_text() for text in axis.get_legend().get_texts()] == [
                "Model B: paired replications",
                "Model B: mean",
            ]
            replications, mean = axis.collections
            np.testing.assert_allclose(
                replications.get_offsets(), [[0.01, 90], [0.01, 110]]
            )
            np.testing.assert_allclose(mean.get_offsets(), [[0.01, 100]])
            assert len(replications.get_facecolors()) == 0
            assert len(mean.get_facecolors()) == 1
            checked.append(filename)
        return save_figure(root, figure, filename, title, caption, dpi)

    monkeypatch.setattr(reporting, "_figure", inspect_figure)
    render_report(bundle)
    assert checked == ["economic_plane_replications.png"]


@pytest.mark.integration
def test_untrusted_saved_text_is_escaped(bundle):
    malicious = '<script>alert("unsafe")</script>'
    config = json.loads((bundle / "metadata" / "config.json").read_text())
    config["presentation"]["title"] = malicious
    write_json(bundle / "metadata" / "config.json", config)
    write_json(bundle / "metadata" / "diagnostics.json", {"message": malicious})
    pl.DataFrame({"strategy": [malicious], "cost": [1.0], "qaly": [1.0]}).write_parquet(
        bundle / "tables" / "summary.parquet"
    )
    document = render_report(bundle).read_text()
    assert malicious not in document
    assert "&lt;script&gt;" in document
    parser = ResourceParser()
    parser.feed(document)
    assert parser.scripts == 0


@pytest.mark.integration
def test_render_consumes_no_scientific_randomness(bundle, monkeypatch):
    def fail(*args, **kwargs):
        raise AssertionError("Report attempted to consume randomness")

    monkeypatch.setattr(np.random, "default_rng", fail)
    monkeypatch.setattr(np.random, "random", fail)
    monkeypatch.setattr(np.random, "normal", fail)
    monkeypatch.setattr(random, "random", fail)
    render_report(bundle)


@pytest.mark.integration
def test_ceac_renders_each_strategy_and_prediction_price_cancellation(bundle):
    config = json.loads((bundle / "metadata" / "config.json").read_text())
    config["analyses"] = ["valuation_psa"]
    write_json(bundle / "metadata" / "config.json", config)
    pl.DataFrame(
        {
            "strategy": ["model_a", "model_b", "model_a", "model_b"],
            "wtp": [0.0, 0.0, 100_000.0, 100_000.0],
            "probability_best": [1.0, 0.0, 0.5, 0.5],
            "highest_expected_nmb": [True, False, True, True],
            "highest_probability_best": [True, False, True, True],
        }
    ).write_parquet(bundle / "tables" / "ceac.parquet")
    pl.DataFrame(
        {
            "strategy": ["model_a", "model_b"],
            "prediction_price_cancels": [True, True],
            "draws": [200, 200],
        }
    ).write_parquet(bundle / "tables" / "psa_summary.parquet")
    document = render_report(bundle).read_text()
    assert "Cost-effectiveness acceptability curves (CEAC)" in document
    assert "probabilistic sensitivity analysis (PSA)" in document
    assert document.index('<section id="uncertainty">') < document.index(
        '<details id="clinical">'
    )
    parser = ResourceParser()
    parser.feed(document)
    visible = " ".join(parser.visible_text)
    assert (
        "shared prediction-price changes cancel from incremental costs" not in visible
    )
    assert "shared prediction-price changes cancel from incremental costs" in document
    assert "Price uncertainty and CEAC tables" in visible
    assert "Probability that each alternative" in visible
    assert "Highest expected NMB" in document
    assert "Highest probability of being best" in document
    assert "CEAC (unavailable)" not in document
    assert "No CEAC was generated" not in document
    assert (bundle / "figures" / "ceac.png").exists()
    ceac_section = document.split('<section id="uncertainty">', 1)[1].split(
        "</section>", 1
    )[0]
    assert "clinical outcomes and QALYs stay fixed" in ceac_section
    assert "each model’s configured prediction price" in ceac_section
    assert "same percentage price changes across strategies" in ceac_section
    assert "Paired simulation differences" not in ceac_section
    precision_section = document.split('<details id="precision">', 1)[1].split(
        "</section>", 1
    )[0]
    assert "Paired simulation differences" in precision_section


@pytest.mark.parametrize("flat", [False, True])
@pytest.mark.integration
def test_ceac_plot_preserves_saved_probabilities_and_identifies_flat_curves(
    bundle, monkeypatch, flat
):
    import riskonomix.report as reporting

    # Unsorted thresholds exercise the plotting order, including boundary values.
    probabilities = [1.0, 1.0, 1.0] if flat else [1.0, 0.0, 0.5]
    rows = []
    for wtp, probability in zip([100_000, 0, 50_000], probabilities, strict=True):
        rows.extend(
            [
                {
                    "wtp": wtp,
                    "strategy": "model_a",
                    "probability_best": 1 - probability,
                },
                {"wtp": wtp, "strategy": "model_b", "probability_best": probability},
            ]
        )
    ceac = pl.DataFrame(rows)
    ceac.write_parquet(bundle / "tables/ceac.parquet")
    before = hashes(bundle)
    save_figure = reporting._figure
    checked = []

    def inspect_figure(root, figure, filename, title, caption, dpi):
        if filename == "ceac.png":
            axis = figure.axes[0]
            assert len(axis.lines) == 2
            for line, strategy in zip(axis.lines, ("model_a", "model_b"), strict=True):
                expected = ceac.filter(pl.col("strategy") == strategy).sort("wtp")
                np.testing.assert_array_equal(line.get_xdata(), expected["wtp"])
                np.testing.assert_array_equal(
                    line.get_ydata(), expected["probability_best"]
                )
            assert axis.get_ylim()[0] <= 0 and axis.get_ylim()[1] >= 1
            assert axis.get_xlabel() == "Willingness to pay per QALY ($)"
            assert axis.get_ylabel() == "Chance of giving the most value"
            assert ("The curves are flat" in caption) is flat
            checked.append(filename)
        return save_figure(root, figure, filename, title, caption, dpi)

    monkeypatch.setattr(reporting, "_figure", inspect_figure)
    document = render_report(bundle).read_text()
    assert checked == ["ceac.png"]
    if flat:
        assert "Model A 0.0%; Model B 100.0%" in document
    assert hashes(bundle) == before


@pytest.mark.integration
def test_dense_ceac_zoom_and_summary_table_use_saved_values_only(bundle, monkeypatch):
    import riskonomix.report as reporting

    wtp = np.arange(0, 200_001, 100)
    probabilities = np.clip((wtp - 2_000) / 4_000, 0, 1)
    ceac = pl.DataFrame(
        {
            "wtp": np.tile(wtp, 2),
            "strategy": ["model_a"] * len(wtp) + ["model_b"] * len(wtp),
            "probability_best": np.concatenate((probabilities, 1 - probabilities)),
        }
    )
    ceac.write_parquet(bundle / "tables/ceac.parquet")
    config = json.loads((bundle / "metadata/config.json").read_text())
    thresholds = [0, 25_000, 50_000, 100_000, 150_000, 200_000]
    config["economics"] = {"willingness_to_pay": thresholds}
    config["models"]["model_a"]["definition"]["label"] = (
        "Illustrative Model C — stronger at low FPR"
    )
    config["models"]["model_b"]["definition"]["label"] = (
        "Illustrative Model D — stronger at high FPR"
    )
    write_json(bundle / "metadata/config.json", config)
    before = hashes(bundle)
    save_figure = reporting._figure
    checked = []

    def inspect_figure(root, figure, filename, title, caption, dpi):
        if filename == "ceac.png":
            assert len(figure.axes) == 2
            lower, upper = figure.axes[1].get_xlim()
            assert 0 <= lower < 2_000 and 6_000 < upper < 10_000
            for axis in figure.axes:
                for line, expected in zip(
                    axis.lines, (probabilities, 1 - probabilities), strict=True
                ):
                    np.testing.assert_array_equal(line.get_xdata(), wtp)
                    np.testing.assert_array_equal(line.get_ydata(), expected)
                    assert line.get_marker() == "None"
            assert "2,001 evaluated" in caption and "same saved values" in caption
            checked.append(filename)
        return save_figure(root, figure, filename, title, caption, dpi)

    monkeypatch.setattr(reporting, "_figure", inspect_figure)
    document = render_report(bundle).read_text()
    assert "denser saved evaluation grid" in document
    assert checked == ["ceac.png"]
    view = _report_views({"ceac": ceac}, {}, "model_a", wtp_values=thresholds)["ceac"]
    assert view["rows"] == 12
    assert hashes(bundle) == before


def test_clinical_counts_are_average_cohort_counts_and_censoring_is_not_death(bundle):
    frame = pl.read_parquet(bundle / "tables" / "clinical_outcomes.parquet")
    result = _clinical_summary(frame)
    assert result.filter(pl.col("strategy") == "model_a")[0, "diagnoses"] == 0.5
    assert result.filter(pl.col("strategy") == "model_a")[0, "cancer_deaths"] == 0.5
    assert (
        result.filter(pl.col("strategy") == "model_a")[0, "administratively_censored"]
        == 0.5
    )
    assert result.filter(pl.col("strategy") == "model_b")[0, "screen_detected"] == 0.5
    assert result.filter(pl.col("strategy") == "model_b")[0, "cancer_deaths"] == 0


def test_missing_config_has_clear_error(tmp_path):
    with pytest.raises(ValueError, match="config.json"):
        render_report(tmp_path)


@pytest.mark.parametrize(
    ("value", "field", "expected"),
    [
        (3822.2778, "cost", "$3,822.28"),
        (-47.2487, "incremental_cost", "−$47.25"),
        (-0.0001, "cost_ci_lower", "$0.00"),
        (1911138.915, "average_cohort_total_cost", "$1,911,139"),
        (100000.0, "wtp", "$100,000"),
        (27500.49, "icer", "$27,500"),
        (105.254, "incremental_nmb_se", "$105.25"),
        (0.00750014, "incremental_qaly", "0.008"),
        (-0.000001, "qaly", "0.000"),
        (0.50333, "probability_best", "50.3%"),
        (True, "prediction_price_cancels", "Yes"),
        (1.12, "screening_cost_multiplier", "1.120"),
        (np.array([0.688322505, 0.802512181]), "confidence_interval", "0.688 to 0.803"),
        (None, "cost", "—"),
        (np.nan, "qaly", "—"),
    ],
)
def test_metric_display_preserves_units_and_avoids_false_precision(
    value, field, expected
):
    assert _format(value, field) == expected


def test_incremental_view_has_one_comparator_caption_and_combined_intervals():
    frame = pl.DataFrame(
        {
            "strategy": ["model_a", "model_b"],
            "reference": ["model_a"] * 2,
            "confidence_level": [0.9] * 2,
            "incremental_cost": [0.0, -47.2487],
            "incremental_qaly": [0.0, 0.0075001],
            "cost_ci_lower": [0.0, -377.34705],
            "cost_ci_upper": [0.0, 282.849559],
            "qaly_ci_lower": [0.0, -0.084073],
            "qaly_ci_upper": [0.0, 0.099073],
            "icer": [None, None],
            "icer_status": ["reference", "dominant"],
            "icer_null_reason": [
                "Reference strategy",
                "More QALYs with no additional cost.",
            ],
        }
    )
    labels = {"model_a": "Model A", "model_b": "Model B"}
    view = _report_views({"incremental_outcomes": frame}, labels, "model_a")[
        "incremental_outcomes"
    ]
    html = str(view["html"])
    assert view["rows"] == 1
    assert "Model B" in html and "Model A" not in html
    assert "Reference" not in html and "cost_se" not in html
    assert "Incremental cost (90% CI)" in html
    assert "−$47.25\n(−$377.35 to $282.85)" in html
    assert "0.008\n(−0.084 to 0.099)" in html
    assert "Dominant" in html and "$0" not in html
    assert frame[1, "incremental_cost"] == -47.2487


@pytest.mark.integration
def test_validation_intervals_and_model_definitions_render_once(bundle):
    config = json.loads((bundle / "metadata" / "config.json").read_text())
    config["presentation"]["title"] = "Cost-effectiveness analysis"
    write_json(bundle / "metadata" / "config.json", config)
    frame = pl.read_parquet(bundle / "tables" / "validation.parquet")
    frame = frame.with_columns(
        pl.Series(
            "confidence_interval", [[0.688322505, 0.802512181], [0.671124520, 0.799866]]
        )
    )
    frame = frame.with_columns(pl.lit(0.9).alias("confidence"))
    frame.write_parquet(bundle / "tables" / "validation.parquet")
    before = hashes(bundle)
    document = render_report(bundle).read_text()
    assert "<h1>Cost-effectiveness analysis</h1>" in document
    assert "Humana Aestimatio" not in document and "saved research run" not in document
    assert document.count("Model A (target C-index 0.70)") == 1
    assert document.count("Model B (target C-index 0.75)") == 1
    assert "C-index in independent sample (90% CI)" in document
    assert "0.688 to 0.803" in document and "0.688322505" not in document
    assert hashes(bundle) == before


def test_supplement_keeps_frontier_comparator_and_money_units():
    labels = {
        "model_a": "Model A",
        "model_b": "Model B",
        "conventional": "Conventional",
    }
    frontier = pl.DataFrame(
        {
            "strategy": list(labels),
            "comparator": [None, "model_a", "model_b"],
            "cost": [1000.0, 1100.0, 1300.0],
            "qaly": [10.0, 10.1, 10.2],
            "icer": [None, 1000.0, 2000.0],
            "icer_status": ["frontier_origin", "tradeoff", "tradeoff"],
        }
    )
    nmb = pl.DataFrame(
        {
            "strategy": ["model_b"],
            "reference": ["model_a"],
            "wtp": [50000.0],
            "nmb": [90000.5],
            "incremental_nmb": [456.755],
            "incremental_nmb_ci_lower": [-20.678],
            "incremental_nmb_ci_upper": [960.198],
        }
    )
    psa = pl.DataFrame(
        {
            "strategy": list(labels),
            "draws": [200] * 3,
            "mean_cost": [1000.0, 1100.0, 1300.0],
            "mean_incremental_cost": [0.0, 100.0, 300.0],
            "incremental_cost_p025": [0.0, 98.11, 295.12],
            "incremental_cost_p975": [0.0, 102.99, 307.12],
        }
    )
    views = _report_views(
        {"frontier": frontier, "nmb": nmb, "psa_summary": psa}, labels, "model_a"
    )
    assert "Comparator" in views["frontier"]["html"]
    assert "$2,000" in views["frontier"]["html"]
    assert (
        "$50,000" in views["nmb"]["html"]
        and "−$20.68 to $960.20" in views["nmb"]["html"]
    )
    assert "95% draw range" in views["psa_summary"]["html"]
    assert "$100.00\n($98.11 to $102.99)" in views["psa_summary"]["html"]
    assert views["psa_summary"]["rows"] == 3


def test_paired_figure_data_joins_by_replication_and_selected_reference():
    frame = pl.DataFrame(
        {
            "strategy": [
                "model_b",
                "model_a",
                "conventional",
                "model_a",
                "model_b",
                "conventional",
            ],
            "replication": [1, 0, 1, 1, 0, 0],
            "cost": [150, 100, 180, 130, 120, 125],
            "qaly": [12.0, 10.0, 11.5, 11.0, 10.5, 10.25],
        }
    )
    result = _paired_replications(frame, "model_b")
    assert (
        result.filter((pl.col("strategy") == "model_a") & (pl.col("replication") == 0))[
            0, "cost"
        ]
        == -20
    )
    assert (
        result.filter((pl.col("strategy") == "model_a") & (pl.col("replication") == 1))[
            0, "qaly"
        ]
        == -1
    )
    assert (
        result.filter(
            (pl.col("strategy") == "conventional") & (pl.col("replication") == 1)
        )[0, "cost"]
        == 30
    )
    assert len(result) == 4
    assert "model_b" not in result["strategy"]


@pytest.mark.integration
def test_requested_failed_psa_is_visible_and_never_shown_as_zero(bundle):
    config = json.loads((bundle / "metadata" / "config.json").read_text())
    config["analyses"] = ["valuation_psa"]
    write_json(bundle / "metadata" / "config.json", config)
    write_json(
        bundle / "metadata" / "stage_statuses.json",
        {"valuation_psa": {"status": "failed", "reason": "Price draws unavailable"}},
    )
    document = render_report(bundle).read_text()
    assert "no completed CEAC table is saved" in document
    assert "Price draws unavailable" in document
    assert "did not include probabilistic sensitivity analysis" not in document
    assert not (bundle / "figures" / "ceac.png").exists()


@pytest.mark.integration
def test_custom_title_and_single_strategy_partial_bundle(bundle):
    config = json.loads((bundle / "metadata" / "config.json").read_text())
    config["strategies"] = ["model_b"]
    config["reference"] = "model_b"
    write_json(bundle / "metadata" / "config.json", config)
    for path in (bundle / "tables").glob("*.parquet"):
        frame = pl.read_parquet(path)
        if "strategy" in frame:
            frame = frame.filter(pl.col("strategy") == "model_b")
            frame.write_parquet(path)
    document = render_report(bundle).read_text()
    assert "<h1>A shared population</h1>" in document
    assert "An incremental comparison is unavailable" in document
    assert "Costs and health outcomes" in document


def test_prediction_quality_separates_metrics_and_saved_confidence_levels():
    tables = {
        "calibration": pl.DataFrame(
            [
                {
                    "model_id": "model_a",
                    "generator": "gaussian_cindex",
                    "target": 0.7,
                    "achieved": 0.701,
                    "success": True,
                    "coefficient": 2.25,
                    "n_comparable": 321,
                    "iterations": 8,
                },
                {
                    "model_id": "binary_example",
                    "generator": "gaussian_auc",
                    "target": 0.8,
                    "achieved": 0.8,
                    "success": True,
                },
            ]
        ),
        "validation": pl.DataFrame(
            [
                {
                    "model_id": "model_a",
                    "achieved": 0.62,
                    "valid": True,
                    "confidence": 0.9,
                    "confidence_interval": [0.55, 0.69],
                },
                {
                    "model_id": "binary_example",
                    "achieved": 0.75,
                    "valid": True,
                    "confidence": 0.8,
                    "confidence_interval": [0.70, 0.80],
                },
            ]
        ),
    }
    before = {key: value.clone() for key, value in tables.items()}
    groups = _prediction_views(
        tables, {}, {"model_a": "Model A", "binary_example": "Binary example"}
    )
    cindex, auc = groups
    html = str(cindex["table"]["html"])
    assert "Target C-index" in html and "C-index in fitting sample" in html
    assert "C-index in independent sample (90% CI)" in html
    assert "0.620\n(0.550 to 0.690)" in html
    assert "Fitting target reached?" in html and ">Yes<" in html
    assert "Signal multiplier" not in html and ">Valid<" not in html
    technical = str(cindex["fitting"]["html"])
    for heading in [
        "Signal multiplier",
        "Explanation if fitting failed",
        "Comparable pairs of women",
        "Fitting search steps",
    ]:
        assert heading in technical
    assert "Target AUC" in auc["table"]["html"]
    assert "AUC in independent sample (80% CI)" in auc["table"]["html"]
    assert "C-index" not in auc["table"]["html"]
    for key in tables:
        assert_frame_equal(tables[key], before[key])


@pytest.mark.parametrize(
    ("check", "expected"),
    [
        (
            {"achieved": 0.72, "valid": True, "bootstrap_samples": 0},
            "No bootstrap samples were requested",
        ),
        (
            {
                "achieved": 0.72,
                "valid": True,
                "bootstrap_samples": 20,
                "bootstrap_successes": 1,
            },
            "Fewer than two bootstrap samples",
        ),
        ({"achieved": 0.72, "valid": True}, "No complete confidence interval is saved"),
        (
            {
                "achieved": None,
                "valid": False,
                "reason": "undefined_metric_no_comparable_pairs",
            },
            "no comparable pairs of women",
        ),
    ],
)
def test_independent_measurement_and_interval_unavailability_remain_explained(
    check, expected
):
    group = _prediction_views(
        {
            "calibration": pl.DataFrame([{"model_id": "model_a", "success": True}]),
            "validation": pl.DataFrame([{"model_id": "model_a", **check}]),
        },
        {},
        {},
    )[0]
    assert expected in " ".join(group["notes"])
    assert "CI unavailable" in group["table"]["html"]
    assert "undefined_metric_no_comparable_pairs" not in str(group)
    assert "Fitting target reached?" in group["table"]["html"]


@pytest.mark.integration
def test_failed_fit_and_partial_bundle_render_with_plain_explanations(bundle):
    frame = pl.read_parquet(bundle / "tables/calibration.parquet")
    frame[0, "success"] = False
    frame[0, "achieved"] = np.nan
    frame = frame.with_columns(pl.Series("reason", ["target_above_bracket", None]))
    frame.write_parquet(bundle / "tables/calibration.parquet")
    (bundle / "tables/validation.parquet").unlink()
    write_json(
        bundle / "metadata" / "stage_statuses.json",
        {"models": {"status": "failed", "reason": "model_a: target_above_bracket"}},
    )
    document = render_report(bundle).read_text()
    parser = ResourceParser()
    parser.feed(document)
    visible = " ".join(parser.visible_text)
    assert "The target is above the performance attainable" in visible
    assert "The target is above the performance attainable" in document
    assert (
        "Independent performance was not measured because the fitting target was not reached"
        in document
    )
    assert "controls the signal's contribution" in document


@pytest.mark.integration
def test_report_focuses_on_economic_results_and_collapses_details(bundle):
    document = render_report(bundle).read_text()
    parser = ResourceParser()
    parser.feed(document)
    visible = " ".join(parser.visible_text)
    for text in (
        "Costs and QALYs",
        "Experiment overview",
        "Screening interval",
        "Cost-effectiveness acceptability curves",
    ):
        assert text in visible
    for text in (
        "Efficiency frontier",
        "Net monetary benefit",
        "AUC in",
        "NumPy",
        "Average cohort totals",
    ):
        assert text not in visible
    for text in (
        "Net monetary benefit",
        "NumPy",
        "Average cohort totals",
    ):
        assert text in document
    for removed in (
        "Hypothetical example",
        "How synthetic scores work",
        "These illustrative assumptions",
    ):
        assert removed not in document
    assert '<details id="clinical">' in document
    assert '<details id="prediction">' in document


def test_prediction_intervals_keep_mixed_and_missing_saved_confidence_levels():
    tables = {
        "calibration": pl.DataFrame(
            [{"model_id": key, "success": True} for key in ("model_a", "model_b")]
        ),
        "validation": pl.DataFrame(
            [
                {
                    "model_id": "model_a",
                    "achieved": 0.7,
                    "confidence": 0.8,
                    "confidence_interval": [0.6, 0.8],
                },
                {
                    "model_id": "model_b",
                    "achieved": 0.75,
                    "confidence": 0.9,
                    "confidence_interval": [0.65, 0.85],
                },
            ]
        ),
    }
    group = _prediction_views(tables, {}, {})[0]
    assert "80% CI: 0.600 to 0.800" in group["table"]["html"]
    assert "90% CI: 0.650 to 0.850" in group["table"]["html"]
    tables["validation"][1, "confidence"] = np.nan
    group = _prediction_views(tables, {}, {})[0]
    assert "CI: 0.650 to 0.850" in group["table"]["html"]
    assert "confidence level is not recorded" in " ".join(group["notes"])


@pytest.mark.integration
def test_missing_economic_intervals_keep_estimates_and_visible_explanations(bundle):
    pl.DataFrame(
        {
            "strategy": ["model_b"],
            "reference": ["model_a"],
            "incremental_cost": [100.0],
            "incremental_qaly": [0.01],
            "cost_ci_lower": [np.nan],
            "cost_ci_upper": [np.nan],
            "qaly_ci_lower": [np.nan],
            "qaly_ci_upper": [np.nan],
            "confidence_level": [0.9],
            "cost_precision_status": ["unavailable_fewer_than_two_replications"],
            "qaly_precision_status": ["unavailable_fewer_than_two_replications"],
            "icer": [10000.0],
        }
    ).write_parquet(bundle / "tables/incremental_outcomes.parquet")
    before = hashes(bundle)
    document = render_report(bundle).read_text()
    parser = ResourceParser()
    parser.feed(document)
    visible = " ".join(parser.visible_text)
    assert "Incremental cost (90% CI)" in visible
    assert "$100.00\n(CI unavailable)" in visible
    assert "0.010\n(CI unavailable)" in visible
    assert "At least two replications are needed" in visible
    assert hashes(bundle) == before


@pytest.mark.parametrize("empty_table", [True, False])
@pytest.mark.integration
def test_partial_economics_reports_missing_or_empty_summary(bundle, empty_table):
    path = bundle / "tables/summary.parquet"
    if empty_table:
        pl.read_parquet(path).head(0).write_parquet(path)
    else:
        path.unlink()
    document = render_report(bundle).read_text()
    parser = ResourceParser()
    parser.feed(document)
    visible = " ".join(parser.visible_text)
    assert "Economic results are unavailable in this bundle" in visible


@pytest.mark.integration
def test_mixed_binary_report_keeps_metrics_intervals_and_model_labels(bundle):
    config_path = bundle / "metadata/config.json"
    config = json.loads(config_path.read_text())
    config["strategies"] = ["model_a", "binary_example"]
    config["models"]["binary_example"] = {
        "definition": {
            "label": "Binary example",
            "generator": "gaussian_auc",
            "target": 0.75,
        }
    }
    del config["models"]["model_b"]
    write_json(config_path, config)
    for path in (bundle / "tables").glob("*.parquet"):
        frame = pl.read_parquet(path)
        for field in ("strategy", "model_id"):
            if field in frame.columns:
                frame = frame.with_columns(
                    pl.col(field).replace("model_b", "binary_example")
                )
        if path.stem == "validation":
            frame = frame.with_columns(pl.lit(0.9).alias("confidence"))
            frame = frame.with_columns(
                pl.Series("confidence_interval", [[0.6, 0.8], [0.7, 0.82]])
            )
        frame.write_parquet(path)
    before = hashes(bundle)
    document = render_report(bundle).read_text()
    assert "Target AUC" in document and "Target C-index" in document
    assert "AUC in independent sample (90% CI)" in document
    assert "C-index in independent sample (90% CI)" in document
    assert "Binary example (target AUC 0.75)" in document
    assert "Model B" not in document
    assert (bundle / "figures/discrimination_mobile.png").is_file()
    assert (bundle / "figures/replication_outcomes_mobile.png").is_file()
    assert hashes(bundle) == before


@pytest.mark.parametrize("confidence", [None, float("nan")])
def test_absent_confidence_levels_never_render_a_numeric_confidence_label(confidence):
    tables = {
        "calibration": pl.DataFrame([{"model_id": "model_a", "success": True}]),
        "validation": pl.DataFrame(
            [
                {
                    "model_id": "model_a",
                    "achieved": 0.7,
                    "confidence": confidence,
                    "confidence_interval": [0.6, 0.8],
                },
            ]
        ),
    }
    group = _prediction_views(
        tables, {"strategies": ["model_a"]}, {"model_a": "Model A"}
    )[0]
    assert "independent sample (CI)" in str(group["table"]["html"])
    assert "nan%" not in str(group)
    assert any("confidence level is not recorded" in note for note in group["notes"])


@pytest.mark.parametrize(
    "cost_bounds,qaly_bounds,replications,phrases",
    [
        (
            (-100, 30),
            (-0.1, 0.2),
            2,
            ("two paired replications",),
        ),
        ((-100, -30), (-0.1, 0.2), 20, ()),
        ((-100, -30), (0.1, 0.2), 20, ()),
        ((None, None), (None, None), 1, ("unavailable",)),
    ],
)
def test_economic_precision_notes_do_not_reclassify_point_estimates(
    cost_bounds, qaly_bounds, replications, phrases
):
    from riskonomix.report import _economic_notes, _icer

    row = {
        "strategy": "alternative",
        "incremental_cost": -50.0,
        "incremental_qaly": 0.05,
        "icer_status": "dominant",
        "icer": None,
        "confidence_level": 0.95,
        "replications": replications,
        "cost_ci_lower": cost_bounds[0],
        "cost_ci_upper": cost_bounds[1],
        "qaly_ci_lower": qaly_bounds[0],
        "qaly_ci_upper": qaly_bounds[1],
    }
    notes = " ".join(_economic_notes(pl.DataFrame([row]), {}, "reference"))
    for phrase in phrases:
        assert phrase in notes
    if not phrases:
        assert notes == ""
    if replications != 2:
        assert "two paired replications" not in notes
    assert _icer(row) == "Dominant (point estimate)"
    assert row["icer_status"] == "dominant"


@pytest.mark.integration
def test_report_keeps_precision_next_to_economic_differences(bundle):
    pl.DataFrame(
        {
            "strategy": ["model_b"],
            "incremental_cost": [-10.0],
            "incremental_qaly": [0.002],
            "cost_ci_lower": [-20.0],
            "cost_ci_upper": [5.0],
            "qaly_ci_lower": [-0.01],
            "qaly_ci_upper": [0.02],
            "icer": [None],
            "icer_status": ["dominant"],
            "confidence_level": [0.95],
            "replications": [2],
        }
    ).write_parquet(bundle / "tables/incremental_outcomes.parquet")
    render_report(bundle)
    document = (bundle / "report.html").read_text()
    assert (
        document.index('<section id="economics">')
        < document.index("Differences relative to Model A")
        < document.index('<details id="economic-plot">')
    )
    assert (
        "Confidence intervals show the precision of the average difference across 2 simulated cohorts"
        in document
    )
    assert "includes zero" not in document
    assert "Dominant (point estimate)" in document
    assert "noise centered between case and control means" in document
    assert "These score laws are experiment assumptions" in document


def test_empirical_and_analytic_models_report_construction_without_fitting_claims():
    config = {
        "strategies": ["emp", "analytic"],
        "models": {
            "emp": {
                "definition": {"generator": "empirical_scores", "label": "Observed"}
            },
            "analytic": {
                "definition": {
                    "generator": "gaussian_auc",
                    "label": "AUC",
                    "target": 0.503,
                }
            },
        },
    }
    tables = {
        "calibration": pl.DataFrame(
            {
                "model_id": ["emp", "analytic"],
                "generator": ["empirical_scores", "gaussian_auc"],
                "preparation_kind": ["construction"] * 2,
                "theoretical_auc": [0.503, 0.503],
                "achieved": [0.52, 0.51],
                "success": [True, True],
            }
        )
    }
    groups = _prediction_views(tables, config, {"emp": "Observed", "analytic": "AUC"})
    assert [g["metric"] for g in groups] == ["Empirical AUC", "Constructed AUC"]
    assert "Pooled source AUC" in groups[0]["table"]["html"]
    assert "Theoretical AUC" not in groups[0]["table"]["html"]
    assert "Theoretical AUC" in groups[1]["table"]["html"]
    for group in groups:
        assert "Fitting target reached" not in group["table"]["html"]
        assert not group["fitting"]["rows"]


@pytest.mark.parametrize("intervals", [True, False])
def test_headline_incremental_nmb_uses_saved_threshold_and_reference(intervals):
    incremental = pl.DataFrame(
        {
            "strategy": ["alternative"],
            "incremental_cost": [20.0],
            "incremental_qaly": [0.004],
            "confidence_level": [0.9],
            "icer": [5000.0],
            "icer_status": ["tradeoff"],
        }
    )
    rows = [
        {
            "strategy": "alternative",
            "reference": ref,
            "wtp": wtp,
            "incremental_nmb": value,
            "incremental_nmb_ci_lower": -3.25 if intervals else None,
            "incremental_nmb_ci_upper": 91.75 if intervals else None,
        }
        for ref, wtp, value in [
            ("reference", 70000.0, 42.125),
            ("reference", 100000.0, 777.0),
            ("other", 70000.0, 999.0),
        ]
    ]
    tables = {"incremental_outcomes": incremental, "nmb": pl.DataFrame(rows)}
    original = {key: frame.clone() for key, frame in tables.items()}
    html = str(
        _report_views(
            tables,
            {"alternative": "Chosen comparator"},
            "reference",
            headline_wtp=70000.0,
        )["incremental_outcomes"]["html"]
    )
    assert "Incremental NMB per woman (90% CI)" in html
    assert "$42.12" in html and "$777" not in html and "$999" not in html
    assert "−$3.25 to $91.75" in html if intervals else "CI unavailable" in html
    for key in tables:
        assert_frame_equal(tables[key], original[key])
    # Missing or ambiguous saved rows must never be synthesized from cost/QALY.
    for nmb in (
        tables["nmb"].filter(pl.col("wtp") != 70000),
        pl.concat([tables["nmb"], tables["nmb"]]),
    ):
        html = str(
            _report_views(
                {**tables, "nmb": nmb}, {}, "reference", headline_wtp=70000.0
            )["incremental_outcomes"]["html"]
        )
        assert "—\n(CI unavailable)" in html


@pytest.mark.integration
def test_score_density_legend_uses_saved_group_support_and_explains_height(
    bundle, monkeypatch
):
    import riskonomix.report as reporting

    rows = pl.DataFrame(
        [
            {
                "model_id": "model_b",
                "score_kind": kind,
                "group": group,
                "bin_index": 0,
                "lower": 0.01,
                "upper": 0.02,
                "density": height,
                "n_group": n,
                "theoretical_control_density": 100.0,
            }
            for kind in ("original", "final")
            for group, height, n in [
                ("control", 40.0, 1902),
                ("case", 60.0, 80),
                ("excluded", 130.0, 18),
            ]
        ]
    )
    rows.write_parquet(bundle / "tables/score_distributions.parquet")
    write_json(
        bundle / "metadata/score_scales.json",
        [
            {
                "model_id": "model_b",
                "score_scale": {"kind": "logit_normal"},
                "roc_atoms": [],
            }
        ],
    )
    before = hashes(bundle)
    save = reporting._figure
    checked = []

    def capture(root, figure, filename, title, caption, dpi):
        if filename == "score_distribution_model_b.png":
            axis = figure.axes[0]
            assert (
                "Excluded from discrimination (n=18)"
                in axis.get_legend_handles_labels()[1]
            )
            assert "Non-cases (n=1,902)" in axis.get_legend_handles_labels()[1]
            assert axis.get_ylabel() == "Density (each group has area 1)"
            np.testing.assert_array_equal(axis.patches[-1].get_data().values, [130.0])
            assert "height is density, not the number or percentage" in caption
            assert "future biological-onset measure" in caption
            assert "remain in screening and outcome calculations" in caption
            checked.append(filename)
        return save(root, figure, filename, title, caption, dpi)

    monkeypatch.setattr(reporting, "_figure", capture)
    render_report(bundle)
    assert checked == ["score_distribution_model_b.png"]
    assert hashes(bundle) == before


def test_large_model_plane_uses_legend_without_overlapping_point_annotations(
    bundle, monkeypatch
):
    import riskonomix.report as reporting

    names = [f"model_{index}" for index in range(6)]
    labels = {
        key: f"Model family {index} — information reconstruction"
        for index, key in enumerate(names)
    }
    summary = pl.DataFrame({"strategy": names, "cost": [100.0] * 6, "qaly": [20.0] * 6})
    original = reporting._figure
    checked = []

    def capture(root, figure, filename, title, caption, dpi):
        if filename == "economic_plane.png":
            axis = figure.axes[0]
            assert len(axis.collections) == 5
            assert not axis.texts
            assert len(axis.get_legend().get_texts()) == 5
            for collection in axis.collections:
                np.testing.assert_array_equal(collection.get_offsets(), [[0.0, 0.0]])
            checked.append(filename)
        return original(root, figure, filename, title, caption, dpi)

    monkeypatch.setattr(reporting, "_figure", capture)
    reporting._figures(bundle, {"summary": summary}, 55, names[0], labels, "2018 USD")
    assert checked == ["economic_plane.png"]


def test_sensitivity_overlays_skip_models_without_saved_roc_rows(bundle, monkeypatch):
    import riskonomix.report as reporting

    catalog = [
        {
            "scenario_id": scenario,
            "run_id": scenario,
            "area": area,
            "label": scenario,
            "bundle": None,
            "changes": [],
            "affected_models": models,
        }
        for scenario, area, models in (
            ("baseline", "baseline", []),
            ("auc_change", "accuracy", ["auc_model"]),
            ("roc_change", "accuracy", ["roc_model"]),
        )
    ]
    write_json(bundle / "metadata/sensitivity_catalog.json", catalog)
    curves = pl.DataFrame(
        [
            {
                "scenario_id": scenario,
                "model_id": "roc_model",
                "point_index": index,
                "fpr": fpr,
                "tpr": tpr,
            }
            for scenario, points in (
                ("baseline", [(0.0, 0.0), (0.5, 0.8), (1.0, 1.0)]),
                ("roc_change", [(0.0, 0.0), (0.5, 0.9), (1.0, 1.0)]),
            )
            for index, (fpr, tpr) in enumerate(points)
        ]
    )
    original = curves.clone()
    save = reporting._figure
    captured = []

    def capture(root, figure, filename, title, caption, dpi):
        assert filename == "sensitivity_accuracy_roc_model.png"
        axis = figure.axes[0]
        assert len(axis.lines) == 2
        np.testing.assert_array_equal(axis.lines[0].get_ydata(), [0.0, 0.8, 1.0])
        np.testing.assert_array_equal(axis.lines[1].get_ydata(), [0.0, 0.9, 1.0])
        captured.append(filename)
        return save(root, figure, filename, title, caption, dpi)

    monkeypatch.setattr(reporting, "_figure", capture)
    sections, figures = reporting._sensitivity_sections(
        bundle,
        {"sensitivity_roc": curves},
        55,
        {"roc_model": "ROC", "auc_model": "AUC"},
    )
    assert captured == ["sensitivity_accuracy_roc_model.png"]
    assert len(figures) == 1
    assert sections[0]["overlays"] == captured
    assert len(sections[0]["scenarios"]) == 2
    assert_frame_equal(curves, original)


@pytest.mark.integration
def test_custom_figure_layout_runs_after_desktop_export(tmp_path):
    import base64

    from matplotlib.figure import Figure

    from riskonomix.report import figure as export_figure

    canvas = Figure(figsize=(6, 3))
    canvas.subplots().plot([0, 1], [0, 1])
    desktop = tmp_path / "figures/custom.png"
    observed = []

    def mobile(figure):
        assert desktop.is_file()
        observed.append(desktop.read_bytes())
        figure.set_size_inches(3, 6)
        figure.axes[0].set_title("Custom mobile layout")

    record = export_figure(
        tmp_path, canvas, "custom.png", "Title", "Caption", 40, mobile_layout=mobile
    )
    assert observed == [base64.b64decode(record["data"])]
    assert (tmp_path / "figures/custom_mobile.png").read_bytes() == base64.b64decode(
        record["mobile_data"]
    )
    assert record["mobile_data"] != record["data"]
    assert not canvas.axes


def test_custom_table_labels_and_formatter_remain_escaped():
    from riskonomix.report import table

    output = table(
        pl.DataFrame({"custom": [1.25]}),
        {},
        heading_labels={"custom": "<Group>"},
        formatter=lambda value, column: f"<b>{value}</b>",
    )
    assert "&lt;Group&gt;" in str(output)
    assert "&lt;b&gt;1.25&lt;/b&gt;" in str(output)
    assert "<b>1.25</b>" not in str(output)
