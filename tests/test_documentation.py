"""The README and guides: working links, complete input list and valid examples."""

import re
import runpy
import tomllib
from importlib.metadata import version

from helpers import ROOT

from riskonomix.config import load_settings
from riskonomix.inputs import REFERENCE_TABLES, TABLES

PAGES = [ROOT / "README.md", ROOT / "docs/guide.md", ROOT / "docs/methods.md"]
DATA = ROOT / "src/riskonomix/data"


def blocks(path, language):
    return re.findall(rf"```{language}\n(.*?)```", path.read_text(), flags=re.S)


def anchors(path):
    text = re.sub(r"```.*?```", "", path.read_text(), flags=re.S)
    return {
        re.sub(r"[^\w\s-]", "", heading.lower()).strip().replace(" ", "-")
        for heading in re.findall(r"^#+ (.+)$", text, flags=re.M)
    }


def test_links_resolve():
    for page in PAGES:
        text = page.read_text()
        links = re.findall(r"\]\(([^)\s]+)\)", text)
        links.extend(re.findall(r'<(?:img|a)\b[^>]*\b(?:href|src)="([^"]+)"', text))
        for link in links:
            if link.startswith("https://") or link == "http://localhost:8000":
                continue
            target, _, anchor = link.partition("#")
            path = (page.parent / target).resolve() if target else page
            assert path.exists(), f"{page.name}: {link}"
            assert not anchor or anchor in anchors(path), f"{page.name}: {link}"


def test_documented_simulations_are_safe_to_import(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for page in PAGES:
        for example in blocks(page, "python"):
            if "study.run(" in example:
                script = tmp_path / "example.py"
                script.write_text(example)
                runpy.run_path(str(script), run_name="__mp_main__")


def test_guide_uses_current_result_paths():
    guide = (ROOT / "docs/guide.md").read_text()
    browser, _ = load_settings(ROOT / "config/browser.toml")
    root = f"results/v{version('riskonomix')}"
    assert f"{root}/{browser.study_name}" in guide
    assert f"{root}/my_study" in guide


def test_configuration_and_sources_point_to_existing_sections():
    text = "".join(
        path.read_text()
        for path in (ROOT / "config/baseline.toml", DATA / "assumptions.json")
    )
    links = re.findall(r"docs/methods\.\w+#[\w-]+", text)
    assert links
    for link in links:
        path, anchor = link.split("#")
        assert anchor in anchors(ROOT / path), link


def test_methods_list_every_input_table():
    methods = (ROOT / "docs/methods.md").read_text()
    for name in [*TABLES, *(f"reference/{name}" for name in REFERENCE_TABLES)]:
        assert f"data/processed/cisnet/{name}.csv)" in methods, name


def test_guide_configuration_examples_are_valid(tmp_path):
    experiment, family, _scale, schedule = blocks(ROOT / "docs/guide.md", "toml")
    (tmp_path / "config").symlink_to(ROOT / "config")
    path = tmp_path / "my_study.toml"
    path.write_text(experiment)
    settings, _ = load_settings(path)
    assert (
        settings.model_definition("illustrative_auc_070").model_dump()["target"] == 0.75
    )

    changed, _ = load_settings(
        path,
        {
            "models.illustrative_auc_070.definition.roc_family": tomllib.loads(family)[
                "auc"
            ]["roc_family"],
            **{
                f"screening.{key}": value
                for key, value in tomllib.loads(schedule)["overrides"][
                    "screening"
                ].items()
            },
        },
    )
    assert (
        changed.model_definition("illustrative_auc_070").model_dump()["roc_family"][
            "kind"
        ]
        == "beta"
    )
    assert changed.screening.intervals_years == (3.0, 2.0, 1.0)
