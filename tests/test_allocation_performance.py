"""Opt-in isolated score-layer benchmark; does not simulate clinical histories.

Riskonomix_RUN_ALLOCATION_BENCHMARK=1 uv run --locked pytest \
    tests/test_allocation_performance.py -q -s
"""

import json
import multiprocessing
import os
import platform
import resource
import sys
import time
from importlib.metadata import version

import numpy as np
import pytest
from helpers import ROC, SANITY

from riskonomix.allocation import allocate_scores
from riskonomix.config import ROCDefinition, load_settings
from riskonomix.prediction import (
    Endpoint,
    GaussianAUCGenerator,
    GaussianCIndexGenerator,
    binary_auc,
    harrell_c_index,
)
from riskonomix.randomness import rng_for
from riskonomix.roc import ROCCurveGenerator, load_roc

pytestmark = pytest.mark.performance


def benchmark(mode, path):
    n = 1_000_000
    seed = 291
    started = time.perf_counter()
    rng = np.random.default_rng(seed)
    case = rng.random(n) < 0.10
    cycles = rng.integers(1, 21, n)
    statuses = np.where(case, "incident", "event_free").astype("U15")
    censored = (~case) & (rng.random(n) < 0.15)
    statuses[censored] = "competing_death"
    times = np.where(case | censored, cycles * 0.5, 10.0)
    records = tuple(
        Endpoint(
            str(i),
            str(statuses[i]),
            float(times[i]),
            (21 - cycles[i]) / 21 if case[i] else 0.0,
        )
        for i in range(n)
    )
    settings, _ = load_settings(
        ROC if mode == "roc_curve" else SANITY,
        {
            "prediction.age_density_allocation.enabled": True,
            "prediction.age_density_allocation.density_effect": {
                "A": 0,
                "B": 0.2,
                "C": 0.4,
                "D": 0.6,
            },
        },
    )
    age = np.full(n, 50.0)
    density = np.resize(["A", "B", "C", "D"], n)
    setup_seconds = time.perf_counter() - started
    started = time.perf_counter()
    noise = np.fromiter(
        (
            (
                rng_for(seed, "evaluation", 0, i, "prediction", "benchmark", 0).random()
                if mode == "roc_curve"
                else rng_for(
                    seed, "evaluation", 0, i, "prediction", "benchmark", 0
                ).normal()
            )
            for i in range(n)
        ),
        dtype=float,
        count=n,
    )
    if mode == "roc_curve":
        spec = settings.model_definition(settings.reference)
        assert isinstance(spec, ROCDefinition)
        construction = ROCCurveGenerator(
            model_id=settings.reference,
            bootstrap_samples=0,
            confidence=0.95,
            tie_tolerance=1e-8,
        )
        state = construction.construct(load_roc(spec, settings.prediction.endpoint))
        original = construction.predict(records, noise, state)
        target, coefficient = None, 0.0
    else:
        generator = (
            GaussianCIndexGenerator
            if mode == "gaussian_cindex"
            else GaussianAUCGenerator
        )(model_id="benchmark", target=0.7, bootstrap_samples=0)
        fit = generator.fit(records[:2000], noise[:2000])
        assert fit.success
        original = generator.predict(records, noise, fit)
        target, coefficient = 0.7, fit.coefficient
    generation_seconds = time.perf_counter() - started
    started = time.perf_counter()
    ordering_noise = np.fromiter(
        (
            rng_for(
                seed, "evaluation", 0, i, "prediction_allocation_v1", 0, "benchmark", 0
            ).normal()
            for i in range(n)
        ),
        dtype=float,
        count=n,
    )
    noise_seconds = time.perf_counter() - started
    print(f"{mode}: generated one million scores and fixed ordering draws", flush=True)
    started = time.perf_counter()
    # The production allocation includes sorting the unchanged pool once.
    timings = {}
    result = allocate_scores(
        records,
        original,
        age,
        density,
        ordering_noise,
        settings.prediction.age_density_allocation,
        generator=mode,
        target=target,
        tie_tolerance=1e-8,
        initial_coefficient=coefficient,
        timings=timings,
    )
    allocation_seconds = time.perf_counter() - started
    assert result.success
    started = time.perf_counter()
    final = (
        harrell_c_index(records, result.scores)
        if mode == "gaussian_cindex"
        else binary_auc(records, result.scores)
    )
    validation_seconds = time.perf_counter() - started
    np.testing.assert_array_equal(np.sort(original), np.sort(result.scores))
    if mode == "gaussian_cindex":
        assert target is not None
        assert final == result.achieved
        assert (
            abs(final - target) <= settings.prediction.age_density_allocation.tolerance
        )
    else:
        assert final == binary_auc(records, original)
    # Also exercise numerical ties using the same entire million-woman sample.
    started = time.perf_counter()
    tied_original = np.round(original, 1)
    tied = allocate_scores(
        records,
        tied_original,
        age,
        density,
        ordering_noise,
        settings.prediction.age_density_allocation,
        generator=mode,
        target=target,
        tie_tolerance=1e-8,
        initial_coefficient=coefficient,
    )
    tied_seconds = time.perf_counter() - started
    assert tied.success
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    # macOS reports bytes; Linux reports KiB.
    peak_mib = rss / (1024**2 if sys.platform == "darwin" else 1024)
    data = {
        "mode": mode,
        "women": n,
        "events": int(case.sum()),
        "comparable_pairs": result.n_comparable,
        "fixture_setup_seconds": setup_seconds,
        "original_generation_seconds": generation_seconds,
        "allocation_noise_seconds": noise_seconds,
        "allocation_including_tuning_seconds": allocation_seconds,
        **timings,
        "full_cohort_final_validation_seconds": validation_seconds,
        "evaluations": len(result.trace),
        "achieved": final,
        "residual": final - target if target is not None else None,
        "tied_pool_allocation_including_tuning_seconds": tied_seconds,
        "tied_pool_evaluations": len(tied.trace),
        "tied_pool_achieved": tied.achieved,
        "peak_process_mib_including_inputs_and_stress_run": peak_mib,
        "platform": platform.platform(),
        "processor": platform.processor(),
        "python": platform.python_version(),
        "versions": {name: version(name) for name in ("numpy", "scipy", "numpy")},
    }
    path.write_text(json.dumps(data, indent=2))


@pytest.mark.skipif(
    os.getenv("Riskonomix_RUN_ALLOCATION_BENCHMARK") != "1",
    reason="opt-in million-woman performance measurement",
)
@pytest.mark.parametrize("mode", ["roc_curve", "gaussian_auc", "gaussian_cindex"])
def test_million_woman_allocation(mode, tmp_path):
    path = tmp_path / f"{mode}.json"
    process = multiprocessing.get_context("spawn").Process(
        target=benchmark, args=(mode, path)
    )
    process.start()
    process.join(600)
    if process.is_alive():
        process.terminate()
        process.join()
        pytest.fail("Million-woman score-layer benchmark exceeded ten minutes")
    assert process.exitcode == 0
    print(path.read_text(), flush=True)
