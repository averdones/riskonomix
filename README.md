# Riskonomix

Riskonomix generates prediction scores and evaluates screening strategies through an individual-level breast cancer microsimulation. Strategies share the same women's potential histories; the engine estimates clinical outcomes, costs, life-years and quality-adjusted life-years (QALYs).

Score construction supports AUC, Harrell C-index, supplied ROC curves and frequency-weighted empirical scores, with explicit score-scale and optional age/density assumptions. Screening rules, clinical assumptions, prices and execution settings live in configuration files.

This is research software using selected CISNET inputs and documented Model W adaptations. Illustrative inputs and software checks do not establish a scientifically validated reproduction of CISNET Model W.

## Run the software check

Version **0.1.0** uses **Python 3.15.2** and **uv**.

```sh
uv sync --locked
uv run --locked riskonomix run --config config/verification/sanity_check.toml
uv run --locked riskonomix inspect .riskonomix/verification/sanity_check
```

Open `.riskonomix/verification/sanity_check/report.html`. This check uses two C-index strategies and 1,000 evaluation women, with no optional analyses. Shared defaults are in [config/baseline.toml](config/baseline.toml); reusable illustrative model cards are in `config/models/`. The synthetic AUC card at `config/models/illustrative_auc_070/model.toml` demonstrates an assumed AUC of 0.70; supplied ROC examples and the two C-index cards are illustrative too.

## Documentation

- [Scientific methods](docs/methods.html): assumptions, equations, source provenance and the complete numerical input appendix.
- [Developer guide](docs/developer.html): configuration, Python APIs, existing commands, extension callbacks, bundles and checks.

The HTML guides and generated reports work offline; download them and open them in a browser. Scientific inputs are supplied as ready-to-use CSVs and loaded offline. You do not need the original workbooks or Excel software. The [data catalogue](docs/methods.html#data-catalogue) explains each table’s source, units, preparation and use. Reference-only tables are included separately and are not used by simulation.

The Python interface exposes `Study.from_toml`, `Study.prepare`, `Study.run`, `PreparedStudy.run` and `StudyResults.load`. Applications can supply analysis and report callbacks while the engine owns simulation, valuation and safe result publication. Research-specific workflows and source-data preparation belong in the calling application.

New runs default to `results/v0.1.0/<experiment_id>/`. A successful rerun replaces that experiment's current result; failures retain numerical artifacts and preserve the previous successful bundle. Keep complete bundles when relocating results. Result loading, inspection and report regeneration do not run simulation.
