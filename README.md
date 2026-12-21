<p align="center">
  <img src="docs/images/riskonomix.svg" width="360" alt="Riskonomix">
</p>

<p align="center"><em>What changes when breast cancer screening depends on risk?</em></p>

<p align="center">
  <a href="docs/guide.md">User guide</a> ·
  <a href="docs/methods.md">Methods</a> ·
  <a href="docs/guide.md#python">Python API</a>
</p>

Riskonomix is a Python package for comparing breast cancer screening strategies.
It follows the same simulated women under each schedule so you can weigh changes
in life expectancy and quality of life against extra mammograms, false positives
and costs.

## First run

Clone the repository, then choose one of the three ways to run the example.

```sh
git clone https://github.com/averdones/riskonomix.git
cd riskonomix
```

### In the browser

[Docker Compose](https://docs.docker.com/compose/install/) starts the app and
stores your runs in `./riskonomix-data`.

```sh
docker compose up --build
```

Open [localhost:8000](http://localhost:8000) and select **Run simulation**.
The example compares screening every two years from ages 50 to 74 with two
schedules that offer more frequent mammograms to women with higher risk scores.

In **Health**, compare mammograms and false positives per 1,000 women.
In **Costs and value**, compare lifetime costs and quality-adjusted life-years per woman.

### From the command line

[uv](https://docs.astral.sh/uv/getting-started/installation/) installs Python
and the dependencies for the [example experiment](config/browser.toml).

```sh
uv sync --locked
uv run --locked riskonomix run --config config/browser.toml
```

The command prints a summary and the path to an offline `report.html`.

### In Python

Save this as `example.py` next to `pyproject.toml` and run
`uv run --locked python example.py` with [uv](https://docs.astral.sh/uv/getting-started/installation/).

```python
from riskonomix import Study

if __name__ == "__main__":
    study = Study.from_toml("config/browser.toml")
    results = study.run()
    print(results.summary().select("strategy", "cost", "qaly"))
```

If you already ran the experiment, you can [open the saved results](docs/guide.md#python)
without repeating the simulation.
