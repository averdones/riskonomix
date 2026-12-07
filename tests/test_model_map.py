"""Catalogue completeness, clinical route agreement and independent documentation QA."""

from __future__ import annotations

import copy
import csv
import json
import tomllib
from html.parser import HTMLParser
from pathlib import Path

import pytest
from helpers import SANITY
from test_clinical import branch, changed, input_fixture, woman

import riskonomix.clinical as clinical
import riskonomix.model_map as catalogue
import riskonomix.randomness as randomness
import riskonomix.study as study
from riskonomix.cli import main
from riskonomix.config import load_settings
from riskonomix.inputs import REFERENCE_TABLES, TABLES

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def document():
    return catalogue.build_model_map()


def test_committed_catalogue_is_current_and_deterministic(document):
    generated = (
        json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    )
    assert generated == (ROOT / "docs/model-map.json").read_text()
    assert catalogue.model_map_text() == generated
    assert str(ROOT) not in generated
    assert "created_utc" not in document["metadata"]
    assert (
        document["metadata"]["package_version"]
        == tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
    )


def test_complete_fields_variants_defaults_and_data(document):
    entities = {e["id"]: e for e in document["entities"]}
    schemas = document["schema_definitions"]
    expected = {
        f"parameter:{name}.{field}"
        for name, schema in schemas.items()
        for field in schema.get("properties", {})
    }
    assert expected == {k for k, e in entities.items() if e["kind"] == "parameter"}
    assert all(
        entities[key]["consumers"] and entities[key]["units"] for key in expected
    )
    assert entities["parameter:Screening.percentiles"]["baseline_values"][0][
        "value"
    ] == [0.8, 0.95]
    assert entities["parameter:Disease.cycle_years"]["schema"]["minimum"] == 0.5
    assert (
        entities["parameter:Disease.cycle_years"]["configurability"]
        == "fixed_in_variant"
    )
    assert entities["parameter:ScalarSpecification.target"]["baseline_values"] == []
    assert {e["id"] for e in entities.values() if e["kind"] == "input_table"} == {
        f"input:{name}" for name in (*TABLES, *REFERENCE_TABLES)
    }
    assert entities["input:survival_er"]["availability"] == "preserved_unused"
    for name in REFERENCE_TABLES:
        assert entities[f"input:{name}"]["consumers"] == []
        assert entities[f"input:{name}"]["availability"] == "reference_only"
    locations = entities["parameter:NormalScoreScale.mean"]["locations"]
    assert {p["document"] for p in locations} == {"Settings", "ModelCard"}
    assert {p["path"] for p in locations if p["document"] == "ModelCard"} == {
        "auc.score_scale.mean",
        "cindex.score_scale.mean",
        "roc.score_scale.mean",
    }
    assert {p["path"] for p in locations if p["document"] == "Settings"} == {
        "models.<model_id>.definition.score_scale.mean"
    }
    assert (
        entities["parameter:Settings.analyses"]["baseline_values"][0]["value"] == "all"
    )
    assert all("numerical_rows" not in e for e in entities.values())


def test_unknown_configuration_field_annotations_fail(monkeypatch):
    original = catalogue._annotations

    def incomplete():
        annotations = original()
        del annotations["Screening.percentiles"]
        return annotations

    monkeypatch.setattr(catalogue, "_annotations", incomplete)
    with pytest.raises(ValueError, match="Field annotation coverage"):
        catalogue.build_model_map()


def test_unreviewed_validator_fails(monkeypatch):
    monkeypatch.setattr(catalogue, "VALIDATORS", {})
    with pytest.raises(ValueError, match="validator annotations"):
        catalogue.build_model_map()


def test_bad_manifest_fails_without_conversion(monkeypatch, tmp_path):
    # Build the data catalogue from copied tables, then corrupt a numerical row.
    import shutil

    target = tmp_path / "src/riskonomix/data/processed/cisnet"
    shutil.copytree(ROOT / "src/riskonomix/data/processed/cisnet", target)
    source = target / "apc.csv"
    source.write_bytes(source.read_bytes() + b"\n")
    before = source.read_bytes()
    with pytest.raises(ValueError, match="checksum mismatch"):
        catalogue._data_entities(tmp_path)
    assert source.read_bytes() == before


@pytest.mark.parametrize(
    "fault",
    ["dangling", "missing_branch", "duplicate", "unmarked_loop", "orphan", "hierarchy"],
)
def test_invalid_diagrams_are_rejected(document, fault):
    damaged = copy.deepcopy(document)
    if fault == "dangling":
        damaged["dependency_graph"]["edges"][0]["target"] = "missing"
    elif fault == "missing_branch":
        damaged["patient_flow"]["edges"] = [
            e
            for e in damaged["patient_flow"]["edges"]
            if not (e["source"] == "flow:attend" and e["condition"] == "no")
        ]
    elif fault == "duplicate":
        damaged["patient_flow"]["nodes"].append(damaged["patient_flow"]["nodes"][0])
    elif fault == "unmarked_loop":
        next(e for e in damaged["patient_flow"]["edges"] if e["kind"] == "loop")[
            "kind"
        ] = "sequence"
    elif fault == "orphan":
        next(e for e in damaged["entities"] if e["kind"] == "parameter")[
            "consumers"
        ] = []
    else:
        next(e for e in damaged["entities"] if e["id"] == "component:system")[
            "parent"
        ] = "component:clinical"
    with pytest.raises(ValueError):
        catalogue.validate_model_map(damaged)


def test_export_and_check_are_read_only_scientifically(monkeypatch, tmp_path, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("Catalogue operation attempted scientific work")

    for module, names in (
        (
            study,
            (
                "prepare_histories",
                "_prepare_cures",
                "_prepare_detection",
                "_fit_models",
                "generator_for",
                "noise_for",
                "simulate_branch",
            ),
        ),
        (
            clinical,
            (
                "prepare_candidate",
                "simulate_branch",
                "make_episode",
                "rng_for",
                "uniform",
            ),
        ),
        (randomness, ("rng_for", "uniform")),
    ):
        for name in names:
            monkeypatch.setattr(module, name, forbidden)
    monkeypatch.setattr(study.Study, "prepare", forbidden)
    monkeypatch.setattr(study.Study, "run", forbidden)
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "catalogue.json"
    assert main(["model-map", "--output", str(path)]) == 0
    before = path.read_bytes()
    assert main(["model-map", "--check", str(path)]) == 0
    assert path.read_bytes() == before
    path.write_text("{}\n")
    assert main(["model-map", "--check", str(path)]) == 1
    assert path.read_text() == "{}\n"
    assert "stale" in capsys.readouterr().err
    assert sorted(p.name for p in tmp_path.iterdir()) == ["catalogue.json"]


def test_failed_export_preserves_existing_destination(monkeypatch, tmp_path):
    def invalid():
        raise ValueError("Source annotations incomplete")

    monkeypatch.setattr(catalogue, "model_map_text", invalid)
    path = tmp_path / "map.json"
    path.write_text("previous document")
    assert main(["model-map", "--output", str(path)]) == 1
    assert path.read_text() == "previous document"


def test_export_requires_own_checkout(monkeypatch, tmp_path):
    monkeypatch.setattr(
        catalogue, "__file__", str(tmp_path / "site-packages/riskonomix/model_map.py")
    )
    with pytest.raises(ValueError, match="source checkout"):
        catalogue.build_model_map()


@pytest.fixture
def film_settings():
    return load_settings(
        SANITY,
        {
            "detection.mechanism": "registry_2013_film",
            "density.mechanism": "none",
            "detection_calibration.screening_start_age": 25.0,
            "detection_calibration.screening_stop_age": 84.0,
        },
    )[0]


def path_events(document, start, stop, choices):
    """Follow documented decisions selected for a known clinical fixture."""
    nodes = {n["id"]: n for n in document["patient_flow"]["nodes"]}
    key, labels = f"flow:{start}", []
    while key != f"flow:{stop}":
        if nodes[key]["ledger_event"]:
            labels.append(nodes[key]["ledger_event"])
        outgoing = [e for e in document["patient_flow"]["edges"] if e["source"] == key]
        if len(outgoing) > 1:
            outgoing = [
                e
                for e in outgoing
                if e["condition"] == choices[key.removeprefix("flow:")]
            ]
        assert len(outgoing) == 1
        key = outgoing[0]["target"]
    if nodes[key]["ledger_event"]:
        labels.append(nodes[key]["ledger_event"])
    return [
        x for x in labels if not x.startswith("resource:") and x != "health_interval"
    ]


def clinical_labels(result, time):
    labels = []
    for row in result["clinical_events"]:
        if row["time"] != time:
            continue
        label = row["event"]
        if label == "screen":
            label += f":{row['result']}"
        elif label == "diagnosis":
            label += ":terminal" if row["terminal"] else f":{row['mode']}"
        if label != "cure":  # cure is represented by the decision after treatment.
            labels.append(label)
    return labels


@pytest.mark.parametrize("screen,cure", [(0, 1), (1, 0), (1, 1)])
def test_documented_death_boundary_routes_match_actual_ledgers(
    document, film_settings, screen, cure
):
    settings = changed(film_settings, screening={"start_age": 51})
    result = branch(
        woman(onset=49.5, distant_age=50),
        settings,
        cure=cure,
        data=input_fixture(screen=screen),
    )
    choices = {
        "screen_due": "yes",
        "attend": "yes",
        "active": "yes",
        "sensitive": "yes" if screen else "no",
        "screen_cured": "yes; cancel cancer death" if cure else "no",
        "cancer_death_due": "yes",
        "terminal_needed": "yes",
    }
    stop = "alive_interval" if screen else "cancer_death"
    assert path_events(document, "screen_due", stop, choices) == clinical_labels(
        result, 1.0
    )
    if not screen:
        assert not any(e["resource"] == "treatment" for e in result["resource_events"])
    elif cure:
        assert result["clinical_outcomes"][0]["death_cause"] == "censored"
    else:
        assert result["clinical_outcomes"][0]["end_time"] == 1.5


@pytest.mark.parametrize("censor", [False, True])
def test_documented_precedence_prevents_living_events(document, film_settings, censor):
    history = woman(onset=None, other_death_age=55 if censor else 50)
    result = branch(history, film_settings)
    choices = {"boundary": "yes" if censor else "no", "other_death_due": "yes"}
    stop = "censored" if censor else "other_death"
    time = 5.0 if censor else 0.0
    assert path_events(document, "boundary", stop, choices) == clinical_labels(
        result, time
    )
    assert all(row["time"] < time for row in result["resource_events"])


@pytest.mark.parametrize("attendance,specificity", [(0, 1), (1, 0), (1, 1)])
def test_documented_non_cancer_screen_routes(
    document, film_settings, attendance, specificity
):
    settings = changed(film_settings, detection={"attendance": attendance})
    result = branch(
        woman(onset=None), settings, data=input_fixture(specificity=specificity)
    )
    choices = {
        "screen_due": "yes",
        "attend": "yes" if attendance else "no",
        "active": "no",
        "false_positive_due": "yes" if specificity == 0 else "no",
        "biopsy": "no",
        "cancer_death_due": "no",
        "symptom_eligible": "no",
    }
    assert path_events(
        document, "screen_due", "alive_interval", choices
    ) == clinical_labels(result, 0.0)
    assert not any(row["event"] == "diagnosis" for row in result["clinical_events"])


class GuideParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = []
        self.links = []
        self.external_assets = []
        self.datasets = {}
        self.table = None
        self.columns = []
        self.rows = []
        self.row = []
        self.cell = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "a" and "href" in attrs:
            self.links.append(attrs["href"])
        if tag in ("script", "link", "img") and any(
            attrs.get(k, "").startswith(("http:", "https:", "//"))
            for k in ("src", "href")
        ):
            self.external_assets.append(attrs)
        if tag == "table" and "data-input" in attrs:
            self.table = attrs["data-input"]
            self.columns = json.loads(attrs["data-columns"])
            self.rows = []
        if self.table and tag == "tr":
            self.row = []
        if self.table and tag == "td":
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if self.table and tag == "td":
            assert self.cell is not None
            self.row.append("".join(self.cell).strip())
            self.cell = None
        if self.table and tag == "tr" and self.row:
            self.rows.append(self.row)
        if self.table and tag == "table":
            self.datasets[self.table] = (self.columns, self.rows)
            self.table = None


def test_guides_keep_links_standalone_assets_and_exact_input_appendix():
    guides = {}
    for name in ("methods.html", "developer.html"):
        parser = GuideParser()
        parser.feed((ROOT / "docs" / name).read_text())
        assert len(parser.ids) == len(set(parser.ids))
        assert not parser.external_assets
        guides[name] = parser
    for name, parser in guides.items():
        for link in parser.links:
            if link.startswith(("http:", "https:", "mailto:")):
                continue
            target, _, anchor = link.partition("#")
            if not target or target in guides:
                if anchor:
                    assert anchor in guides[target or name].ids, link
            elif target:
                assert (ROOT / "docs" / target).exists(), link
    data = guides["methods.html"].datasets
    assert len(data) == len(TABLES) + len(REFERENCE_TABLES)
    for name, (columns, rows) in data.items():
        relative = name.replace("reference-", "reference/", 1)
        path = ROOT / "src/riskonomix/data/processed/cisnet" / f"{relative}.csv"
        with path.open(newline="") as stream:
            reader = csv.reader(stream)
            assert columns == next(reader)
            assert rows == list(reader), name


def test_current_documentation_matches_corrected_contracts():
    methods = (ROOT / "docs/methods.html").read_text()
    developer = (ROOT / "docs/developer.html").read_text()
    assert "same conditional score law as controls, for every method" not in methods
    assert "default discrimination scenario grid is 0.65" not in methods
    assert "Default accuracy sensitivity adds −0.05, 0, and +0.05" in methods
    assert "The clinical cycle itself is fixed at half a year" in methods
    assert "Version 13 deliberately rejects" not in developer
    assert "NumPy grouped cumulative sums" in developer
    assert (
        "uv run --locked riskonomix model-map --check docs/model-map.json" in developer
    )
