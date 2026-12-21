# Riskonomix

**Compare breast cancer screening strategies: who gets screened, how often, and whether it is worth the cost.**

Riskonomix simulates thousands of women, screens the same women under each strategy you define, and reports health outcomes, costs and cost-effectiveness. Use it in the browser, from the command line or from Python.

![Results in the Riskonomix app](docs/images/results.png)

## Features

- **Risk-based screening.** Screen women more or less often depending on a risk score, and compare with age-based screening.
- **Any risk model.** Describe a model by its AUC, C-index or ROC curve, or supply its scores. No patient data is needed.
- **Fair comparisons.** Every strategy is applied to the same simulated women.
- **Complete results.** Cancers, stages, deaths, costs, QALYs, ICERs, net monetary benefit and acceptability curves.
- **Uncertainty.** Vary prices, disease, treatment, quality of life and model accuracy.
- **Reproducible.** Each run saves its settings, inputs, results and an offline report.

## Quick start

With [Docker](https://docs.docker.com/get-docker/) installed:

```sh
git clone https://github.com/averdones/riskonomix.git
cd riskonomix
docker compose up
```

Open **http://localhost:8000** and select **Run simulation**. The opening experiment compares screening every two years with two risk models. Your runs are saved in `./riskonomix-data`.

## Command line

You need [uv](https://docs.astral.sh/uv/), which installs the right Python version for you.

```sh
uv sync --locked
uv run riskonomix init
uv run riskonomix run --config riskonomix.json
```

`init` writes the opening experiment to `riskonomix.json`, ready to edit. `run` prints a summary and saves a full report in `results/`.

## Python

```python
from riskonomix import Study

if __name__ == "__main__":
    study = Study.from_toml("config/browser.toml")
    results = study.run()

    print(results.summary().select("strategy", "cost", "qaly"))
    results.render_report()
```

## Documentation

- [Guide](docs/guide.md): build experiments, add your own risk model and read the results.
- [Methods](docs/methods.md): how the simulation works, with equations, parameters and sources.
