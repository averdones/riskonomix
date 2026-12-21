# Guide

How to build an experiment, run it and read the results. For the science behind it, see [Methods](methods.md).

- [The app](#the-app)
- [Experiments](#experiments)
- [Risk models](#risk-models)
- [Screening schedules](#screening-schedules)
- [Common settings](#common-settings)
- [Results](#results)
- [Command line](#command-line)
- [Python](#python)
- [Demo mode](#demo-mode)

## The app

```sh
docker compose up
```

Open **http://localhost:8000**. After changing the code, use `docker compose up --build`.

1. **Build** the experiment as a table of strategies. Each row pairs a screening schedule with a risk model, or with no model for age-based screening. One row is the baseline that the others are compared with.
2. **Choose** the population size. *Quick* (1,000 women) is for trying things out, *Standard* is 10,000 and *Research* is 100,000.
3. **Run** it. You can close the browser while it works. One run happens at a time.
4. **Read** the results, download the report, or open the run as a new experiment to change it.

**How it works** has example experiments to start from. **Advanced settings** holds every other parameter.

Runs are stored in `./riskonomix-data` and stay there until you delete them. To change the folder, port or upload limit, copy [`.env.example`](../.env.example) to `.env`.

## Experiments

Outside the app, an experiment is a TOML file. This one compares a risk model with screening every two years:

```toml
id = "my_study"
title = "Risk-based vs. usual screening"
defaults = "config/baseline.toml"
method = "auc"
model_cards = ["config/models/illustrative_auc_070/model.toml"]
reference = "conventional"
comparators = ["conventional"]

[overrides]
analyses = ["valuation_psa"]

[overrides.models.illustrative_auc_070.definition]
target = 0.75

[overrides.population]
cohort_n = 1000
replications = 10

[overrides.screening]
percentiles = [0.25, 0.50, 0.75]
intervals_years = [4.0, 3.0, 2.0, 1.0]
```

Save it as `my_study.toml` in the repository folder, then run it:

```sh
uv run riskonomix run --config my_study.toml
```

- Paths are relative to the file.
- `conventional` is age-based screening without a risk model.
- Anything you don't set comes from [`config/baseline.toml`](../config/baseline.toml), which lists and explains every setting.
- Misspelled or invalid settings are errors, never ignored.

To give each strategy its own model and schedule, use `conditions`, `strategy_specs` and `policies`, as in [`config/browser.toml`](../config/browser.toml).

## Risk models

Each model has a **card**: a `model.toml` file describing how accurate it is. Copy one from [`config/models/`](../config/models/) and change it. The experiment's `method` chooses which section of the card to use.

| You have | Section | Main setting | Example card |
|---|---|---|---|
| An AUC | `[auc]` | `target` | [`illustrative_auc_070`](../config/models/illustrative_auc_070/model.toml) |
| A Harrell C-index | `[cindex]` | `target` | [`model_a_cindex_070`](../config/models/model_a_cindex_070/model.toml) |
| A full ROC curve | `[roc]` | `curve_path` | [`model_c_roc_low_fpr`](../config/models/model_c_roc_low_fpr/model.toml) |
| Scores of cases and controls | `[empirical]` | `scores_path` | Use the upload in the app |

Give each model its own `id` and `noise_identity`. Two models with the same `noise_identity` make the same random errors.

The `source` section records where the accuracy came from: citation, population, and how cases and controls were defined. If the source predicts something other than tumor onset, such as diagnosis, set `acknowledge_transport = true` and explain why in `transport_rationale`.

### ROC and score files

A ROC file has the columns `fpr` and `tpr`, as proportions from 0 to 1. It must start at `0,0` and end at `1,1`:

```csv
fpr,tpr
0,0
0.2,0.6
1,1
```

A score file lists scores with how many people had each:

```csv
outcome,score,count
control,0.005,4200
control,0.020,1800
case,0.005,20
case,0.020,45
```

To sample scores by age and density, add `age` and `density` (A to D) columns, and set `sampling = "age_density"` and `age_bandwidth_years`. Full examples are in [`src/riskonomix/data/templates/`](../src/riskonomix/data/templates/).

### Shape of the ROC curve

An AUC does not say what the curve looks like. The default is the equal-variance binormal. To choose another [family](methods.md#roc-families), add this to the card:

```toml
[auc.roc_family]
kind = "beta"
concentration = 2.0
```

The options are `binormal_equal`, `binormal_unequal`, `proper_binormal`, `lehmann`, `lehmann_reverse`, `bilogistic` and `beta`.

### Score scale

By default, scores are arbitrary numbers. If you know how your model's scores are distributed among women without cancer, set a [scale](methods.md#score-scales). This makes fixed cutoffs such as 1.7% meaningful. Replace the card's `score_scale` with, for example:

```toml
[roc.score_scale]
kind = "logitnormal_mixture"
components = [
  { weight = 0.7, logit_mean = -4.0, logit_sd = 0.3 },
  { weight = 0.3, logit_mean = -3.0, logit_sd = 0.5 },
]
```

The other kinds are `native`, `uniform` (`lower`, `upper`), `normal` (`mean`, `sd`), `lognormal` (`log_mean`, `log_sd`) and `logitnormal` (`logit_mean`, `logit_sd`).

## Screening schedules

A schedule splits women into two to six risk bands and gives each band a screening interval, lowest risk first:

```toml
[overrides.screening]
start_age = 50.0
stop_age = 74.0
cutoff_mode = "percentile"
percentiles = [0.80, 0.95]
intervals_years = [3.0, 2.0, 1.0]
conventional_interval_years = 2.0
```

There is always one more interval than cutoffs. Intervals are in steps of half a year.

- `percentile` cutoffs split women by rank. Here, the top 5% are screened every year.
- `hard` cutoffs use fixed score values from `hard_cutoffs`. Set a [score scale](#score-scale) first.

## Common settings

| Setting | What it does | Default |
|---|---|---|
| `population.cohort_n`, `population.replications` | Women per replication, and number of replications | 5,000 × 20 |
| `analyses` | `"valuation_psa"` (price uncertainty), `"sensitivity"` (scenarios), or `[]` for neither | Both |
| `economics.prediction_cost` | Cost of one risk assessment | 25 USD |
| `economics.screening_cost` | Cost of one mammogram | 140.40 USD |
| `economics.willingness_to_pay` | Values of a QALY to report | 0 to 200,000 USD |
| `economics.cost_discount_rate`, `economics.health_discount_rate` | Yearly discount rates | 3% |
| `prediction.horizon_years` | How far ahead the risk model predicts | 10 years |
| `sensitivity.areas` | Which scenarios to run | All four |
| `density.mechanism` | `"none"` turns breast density off | On |
| `execution.workers` | Parallel processes | 2 |
| `execution.seed` | Same seed, same results | 20200914 |
| `execution.artifacts` | `"detailed"` also saves every woman's history; this can take gigabytes | `"standard"` |
| `execution.output_root` | Where results go | `results/v0.7.1` |

Changing `prediction.horizon_years` also requires matching horizons in each model card. Sensitivity analysis runs the experiment again for each scenario, so it takes much longer. To use your own input tables, set `inputs.directory` to a folder with the same files as [`processed/cisnet/`](../src/riskonomix/data/processed/cisnet/), including the manifest.

## Results

Each experiment has a folder, `results/v0.7.1/<id>/`, which a new run of the same experiment replaces. Open `report.html` in any browser. You can move or share the whole folder.

| Folder | Contents |
|---|---|
| `report.html` | The full report, readable offline |
| `tables/` | All results as Parquet files |
| `figures/` | Figures as PNG files |
| `metadata/` | Settings, inputs, software versions and the status of each stage |

### Reading them

- **Cost and QALYs** are averages per woman from age 50 until death or age 100, discounted to today.
- **Incremental** values are differences from the reference strategy.
- **ICER** is the extra cost per QALY gained. *Dominant* means better health at no extra cost; *dominated* means the opposite.
- **Net monetary benefit** turns health into money at a chosen value per QALY and subtracts costs. Higher is better.
- **The acceptability curve** shows how often each strategy is best when prices vary.
- **Confidence intervals** show how much results vary between simulated groups of women. Use more replications to narrow them.
- **Calibration tables** show how closely the fitted cure rates and mammography sensitivity match published values.

A dash or "unavailable" means that a value could not be calculated. It does not mean zero.

### Change the analysis without simulating again

`reanalyze` changes the reference, willingness-to-pay values, confidence level or title of a finished run, or drops strategies:

```sh
uv run riskonomix reanalyze results/v0.7.1/my_study --output reanalysis --set 'reference="illustrative_auc_070"'
```

Changing prices, screening or anything clinical needs a new run. So does reanalyzing a run made with a different version of the code.

### If a run fails

The error message gives the folder with everything finished so far. The reason is in `metadata/stage_statuses.json`. The previous successful result is kept.

## Command line

| Command | What it does |
|---|---|
| `riskonomix init` | Write a starting experiment to `riskonomix.json` |
| `riskonomix validate --config FILE` | Check settings and input files |
| `riskonomix config show --config FILE` | Print every setting, including defaults |
| `riskonomix run --config FILE` | Run the experiment |
| `riskonomix inspect FOLDER` | Check a saved result for consistency |
| `riskonomix report FOLDER` | Rebuild the report |
| `riskonomix reanalyze FOLDER` | Compare strategies differently, without simulating |

Put `uv run` in front of each. Change any setting for one run with `--set`, using JSON values:

```sh
uv run riskonomix run --config my_study.toml --set 'population.cohort_n=500' --set 'execution.workers=4'
```

## Python

```python
from riskonomix import Study, StudyResults

if __name__ == "__main__":
    study = Study.from_toml("my_study.toml", overrides={"execution.workers": 4})
    results = study.run()

    print(results.summary())
    print(results.table("incremental_outcomes"))

saved = StudyResults.load("results/v0.7.1/my_study")
print(saved.table("ceac"))
```

Keep the `if __name__ == "__main__":` line in scripts: the simulation starts extra processes that import your file. Results are [Polars](https://pola.rs) data frames, and `table(name)` reads any file in `tables/`.

| Call | What it does |
|---|---|
| `Study.from_toml(path, overrides=...)` | Load an experiment |
| `Study.from_config(settings)` | The same, from a dictionary or settings object |
| `study.validate()` | Check settings and input files |
| `study.prepare()`, then `.run()` | Prepare once and run several times |
| `StudyResults.load(folder)` | Open a saved result |
| `results.reanalyze({...})` | Compare strategies differently, without simulating |
| `results.render_report()` | Rebuild the report |

`study.run()` also accepts `analysis` and `renderer` functions, to add your own calculations and report.

## Demo mode

Demo mode lets several visitors share one server, each with a temporary workspace and a smaller simulation:

```sh
docker build -t riskonomix:demo .
docker run --rm -p 127.0.0.1:8000:8000 -e RISKONOMIX_DEMO=1 riskonomix:demo
```

Workspaces are deleted after 30 minutes without activity. Uploads, detailed output and sensitivity analysis are turned off. To change the limits, set `RISKONOMIX_DEMO_LIMITS` to a JSON object such as `{"runtime_seconds": 120, "sessions": 12}`; the names are in [`demo.py`](../src/riskonomix/web/demo.py). On a public server, use HTTPS and set `RISKONOMIX_ALLOWED_HOSTS` to its hostname.
