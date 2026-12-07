"""Current-format configuration fixtures; no runtime compatibility adapters."""

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG_ROOT = ROOT / "config"
SANITY = CONFIG_ROOT / "verification/sanity_check.toml"
EXPERIMENT_FIXTURES = ROOT / "tests/fixtures/experiments"
GAUSSIAN = EXPERIMENT_FIXTURES / "illustrative_ab_cindex_100k.toml"
ROC = EXPERIMENT_FIXTURES / "roc_cd_selective_p80_p95_100k.toml"
A = "model_a_cindex_070"
B = "model_b_cindex_075"
C = "model_c_roc_low_fpr"
D = "model_d_roc_high_fpr"


def scalar_specification(method: str, target: float) -> str:
    """Current-format illustrative evidence for small scalar test models."""
    text = (CONFIG_ROOT / "models" / A / "model.toml").read_text()
    text = text[text.index("[cindex]") :].replace("target = 0.70", f"target = {target}")
    if method == "auc":
        text = (
            text.replace("[cindex", "[auc")
            .replace('metric = "harrell_cindex"', 'metric = "binary_auc"')
            .replace(
                'control_definition = "not_applicable"',
                'control_definition = "event_free_or_competing_death"',
            )
            .replace('competing_death = "censored"', 'competing_death = "control"')
            .replace(
                'censoring_method = "right_censored"',
                'censoring_method = "exclude_incomplete"',
            )
            .replace(
                "Harrell comparable-pair ordering; incomplete histories are censored.",
                "Binary case/control ordering; incomplete histories are excluded.",
            )
        )
    return text


def copy_config(root: Path, experiment: Path = SANITY) -> Path:
    destination = root / "config"
    destination.mkdir(parents=True)
    shutil.copy2(CONFIG_ROOT / "baseline.toml", destination / "baseline.toml")
    for directory in ("models", "verification"):
        shutil.copytree(CONFIG_ROOT / directory, destination / directory)
    if experiment.is_relative_to(EXPERIMENT_FIXTURES):
        path = destination / "experiments" / experiment.name
        path.parent.mkdir()
        path.write_text(experiment.read_text().replace("../../../config/", "../"))
        return path
    return destination / experiment.relative_to(CONFIG_ROOT)


def conventional_config(root: Path) -> Path:
    import re

    path = copy_config(root)
    content = re.sub(
        r"model_cards = \[.*?\]", "model_cards = []", path.read_text(), flags=re.S
    )
    content = content.replace(f'reference = "{A}"', 'reference = "conventional"')
    content = content.replace("comparators = []", 'comparators = ["conventional"]')
    path.write_text(content)
    return path
