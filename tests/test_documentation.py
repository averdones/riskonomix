"""Standalone scientific guides, working links and exact numerical appendix."""

import csv
import json
from html.parser import HTMLParser
from pathlib import Path

from riskonomix.inputs import REFERENCE_TABLES, TABLES

ROOT = Path(__file__).resolve().parents[1]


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
