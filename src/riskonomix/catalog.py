"""Packaged defaults and capability descriptions shared by every interface."""

from __future__ import annotations

import json
import tomllib
from importlib.resources import files
from pathlib import Path
from typing import Any

from riskonomix.config import ModelCard, ModelSpec, Settings, load_settings


def configuration_directory() -> Path:
    packaged = Path(str(files("riskonomix").joinpath("resources/config")))
    if packaged.is_dir():
        return packaged
    checkout = Path(__file__).resolve().parents[2] / "config"
    if not checkout.is_dir():
        raise FileNotFoundError(
            "Packaged Riskonomix configuration resources are missing"
        )
    return checkout


def default_settings(*, demo: bool = False) -> Settings:
    """Use one browser experiment, optionally with the public demo workload."""
    root = configuration_directory()
    overrides = tomllib.loads((root / "demo.toml").read_text()) if demo else None
    return load_settings(root / "browser.toml", overrides)[0]


def model_templates() -> dict[str, dict[str, Any]]:
    """Illustrative construction templates; empirical inputs must be supplied."""
    root = configuration_directory() / "models"
    result = {}
    for method, folder in (
        ("auc", "illustrative_auc_070"),
        ("cindex", "model_a_cindex_070"),
        ("roc", "model_c_roc_low_fpr"),
    ):
        path = root / folder / "model.toml"
        card = ModelCard.model_validate(tomllib.loads(path.read_text()))
        result[method] = ModelSpec(
            noise_identity=card.noise_identity,
            origin=card.origin,
            definition=card.select(method, path.parent),
        ).model_dump(mode="json")
    source = dict(result["roc"]["definition"]["source"])
    source.update(
        citation="unknown",
        population="unknown",
        origin="author_supplied",
        score_description="User-supplied empirical score distribution",
        definition_notes="Source endpoint and censoring conventions must be reviewed.",
    )
    roc = result["roc"]["definition"]
    result["empirical"] = {
        **result["roc"],
        "origin": "author_supplied",
        "noise_identity": "empirical",
        "definition": {
            "generator": "empirical_scores",
            "label": "Empirical scores",
            "scores_path": "upload-required.csv",
            "sampling": "pooled",
            "age_bandwidth_years": None,
            "score_scale": {"kind": "native"},
            "prediction_horizon_years": roc["prediction_horizon_years"],
            "evaluation_horizon_years": roc["evaluation_horizon_years"],
            "acknowledge_transport": False,
            "transport_rationale": "",
            "source": source,
        },
    }
    return result


def baseline_annotations() -> dict[str, str]:
    """Keep explanations beside the authoritative TOML values, not in JavaScript."""
    group, comments, notes = "", [], {}
    for raw in (configuration_directory() / "baseline.toml").read_text().splitlines():
        line = raw.strip()
        if line.startswith("#"):
            comments.append(line[1:].strip())
        elif line.startswith("["):
            group = line.strip("[]")
            comments = []
        elif "=" in line:
            key, value = line.split("=", 1)
            if "#" in value:
                comments.append(value.split("#", 1)[1].strip())
            notes[f"{group}.{key.strip()}".strip(".")] = " ".join(comments)
            comments = []
        elif not line:
            comments = []
    return notes


def capability_catalog() -> dict[str, Any]:
    return {
        "schema": Settings.model_json_schema(mode="serialization"),
        "notes": baseline_annotations(),
        "limitations": [
            "Six-month event ordering and fixed baseline predictions are structural assumptions.",
            "Selected models share the prediction horizon and simulated population.",
            "Density-specific screening is supported from ages 50 through 74.",
            "Price PSA varies screening and prediction prices; it is not comprehensive parameter uncertainty.",
            "Recurrence, second primaries after diagnosis and overdiagnosis are unavailable.",
            "Software verification does not establish clinical validation or CISNET Model W reproduction.",
        ],
        "derived": [
            "Cure probabilities",
            "Detection fits",
            "Frozen percentile thresholds",
            "Economic comparisons",
        ],
    }


def read_configuration(path: str | Path, overrides: dict[str, Any] | None = None):
    from riskonomix.study import Study

    path = Path(path).resolve()
    if path.suffix.lower() == ".json":
        return Study.from_config(
            json.loads(path.read_text()), base_dir=path.parent, overrides=overrides
        )
    return Study.from_toml(path, overrides=overrides)
