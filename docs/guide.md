# User guide

[Start the app](../README.md#quick-start) · [Command line](#command-line) · [Experiment files](#experiment-files) · [Python](#python) · [Methods](methods.md)

## The example experiment

The local app opens with [three screening strategies](../config/browser.toml)
for the same 10,000 women. **Standard of care** offers a mammogram every two
years from ages 50 to 74. **Model A** and **Model B** each use a risk score to
set the interval between mammograms, from one to four years.

Select **Run simulation** to compare all three, or change a schedule first.

### Change one screening cutoff

Under Schedule A, a woman with a score at the 80th percentile is offered a
mammogram every two years. Lower the cutoff for annual screening from the
85th to the 75th percentile and she gets an invitation every year.

Schedule B already uses the 75th percentile. Switching to Model B would
also change the risk score, the assessment price and the lowest cutoff.
To see the effect of changing just one cutoff, duplicate Model A.

1. In the local app, open the menu at the end of the **Model A** row and choose **Duplicate**.
2. In the new row, select the screening schedule and choose **Edit Schedule A**.
3. Name the schedule `Annual from the 75th percentile`. Change **Cutoff 3** from 85 to 75 and select **Only this strategy**.
4. Select **Run simulation**. When the results appear, set **Compare with** to **Model A · Schedule A**.

Both rows now use the same score for each woman. **Independent copy** in the
risk model menu would give her a new score, even with the same target accuracy.

The app runs one job at a time. You can close the tab and return to **Results**
while the server is running. Docker stores your runs in `./riskonomix-data`.
To change the folder or port, copy [`.env.example`](../.env.example) to `.env`
and edit it before starting Docker Compose.

## Read the results

Start with **Health**. Compare mammograms, false positives and breast cancer
deaths per 1,000 women. One woman can have several mammograms and more than
one false positive. If you lowered the cutoff, check whether the extra
exams changed the stage at which cancers were diagnosed.

**Summary** shows average lifetime cost and quality-adjusted life-years (QALYs)
per woman. A year in full health counts as one QALY. To get the difference,
subtract the baseline from the strategy you're interested in. You can switch
the baseline without running the simulation again.

In **Costs and value**, read the changes in cost and QALYs together. Suppose a
schedule costs $100 more per woman and adds 0.002 QALYs. Its incremental
cost-effectiveness ratio (ICER) is $100 ÷ 0.002, or $50,000 per QALY gained.
At a willingness to pay of $75,000 per QALY, its extra health is worth $150,
leaving $50 in incremental net monetary benefit per woman.

If a schedule improves health at the same or lower cost, the report calls it
*dominant*. If QALYs are unchanged, compare costs directly. An unavailable
ratio appears as a dash.

In **Uncertainty**, look at what happens when mammography and risk assessment
prices vary. How often does each strategy have the highest net monetary benefit?
The [acceptability curve](methods.md#price-uncertainty) gives that share at each
willingness to pay. The confidence intervals on differences describe variation
across simulated groups of women at fixed prices.

Use **Export** to download the offline report or the full **Reproducibility
bundle**. To try a different schedule, choose **More actions** → **Open as new
experiment**.

## Command line

To run the [example experiment](#the-example-experiment) without Docker,
install [uv](https://docs.astral.sh/uv/getting-started/installation/) and run
these commands from the repository root.

```sh
uv sync --locked
uv run --locked riskonomix run --config config/browser.toml
```

The command prints a summary and the path to `report.html`. Open the report
in a browser or [read the saved tables in Python](#open-saved-results).

## Experiment files

The [example experiment](../config/browser.toml) is a TOML file. To see all
the settings in one place, use `init` to write an editable copy to
`riskonomix.json`.

```sh
uv run --locked riskonomix init
uv run --locked riskonomix validate --config riskonomix.json
uv run --locked riskonomix run --config riskonomix.json
```

For a shorter file, keep only the choices that define your experiment.
Save the following as `my_study.toml` beside the `config` directory. It compares
one risk-based schedule with a mammogram every two years.

```toml
id = "my_study"
title = "Risk-based or biennial screening?"
defaults = "config/baseline.toml"
method = "auc"
model_cards = ["config/models/illustrative_auc_070/model.toml"]
reference = "conventional"
comparators = ["conventional"]

[overrides]
analyses = ["valuation_psa"]

[overrides.models.illustrative_auc_070.definition]
label = "Risk-based screening"
target = 0.75

[overrides.population]
cohort_n = 1000
replications = 10

[overrides.screening]
percentiles = [0.25, 0.50, 0.75]
intervals_years = [4.0, 3.0, 2.0, 1.0]
```

Here `conventional` means screening by age alone. The example uses the same
10,000 women for both strategies and varies prices after the simulation.
The [model card](#risk-models) specifies an area under the ROC curve (AUC)
of 0.70. The override sets it to 0.75 for this experiment alone.

```sh
uv run --locked riskonomix validate --config my_study.toml
uv run --locked riskonomix run --config my_study.toml
```

`validate` checks the settings and input files. To see exactly what the run
will use, including [shared defaults](../config/baseline.toml), use
`uv run --locked riskonomix config show --config my_study.toml`. Paths to
defaults and cards are relative to the experiment file. A card's data files
are relative to the card.

For a one-off change, pass `--set` once per setting. Values use JSON syntax.

```sh
uv run --locked riskonomix run --config my_study.toml --set 'execution.workers=4'
```

### Saved results

Open `results/v0.8.0/my_study/report.html` in a browser. The folder also holds
Parquet files in `tables/` and the settings, inputs and run history in `metadata/`.
The standard report embeds its figures. Detailed output also saves individual
histories and event records, which can take gigabytes of disk space.

Each successful run replaces the previous result with the same experiment ID.
Change `id` before rerunning if you want to keep both. If a run fails, the
previous result stays in place. The error gives the folder containing the
partial results and `metadata/stage_statuses.json` explains which step failed.

`inspect` checks the saved files without changing them. `report` rebuilds the
offline report from those files.

```sh
uv run --locked riskonomix inspect results/v0.8.0/my_study
uv run --locked riskonomix report results/v0.8.0/my_study
```

To make the risk-based schedule the reference, use `reanalyze`. This command
writes a new comparison to `reanalysis/my_study/` and preserves the original.

```sh
uv run --locked riskonomix reanalyze results/v0.8.0/my_study \
  --output reanalysis --set 'reference="illustrative_auc_070"'
```

You can also change willingness to pay, the confidence level or the title, or
drop strategies. Reanalysis reuses the original outcomes and price draws.
Changing the prices themselves, the model or the schedule requires a new run.

## Risk models

A model card describes how to simulate scores. Choose a card by the information
you have and copy its whole directory so any data files come with it.

| Available evidence | Method | Example |
|---|---|---|
| Area under the ROC curve (AUC) | `auc` | [AUC card](../config/models/illustrative_auc_070/model.toml) |
| Harrell's concordance index | `cindex` | [C-index card](../config/models/model_a_cindex_070/model.toml) |
| Sensitivity at several false-positive rates | `roc` | [ROC card](../config/models/model_c_roc_low_fpr/model.toml) and [curve](../config/models/model_c_roc_low_fpr/roc.csv) |
| Scores for cases and controls | `empirical` | [Pooled scores](../src/riskonomix/data/templates/empirical_pooled.csv) or [scores by age and density](../src/riskonomix/data/templates/empirical_age_density.csv) |

Give each independent model its own `id` and `noise_identity`. To compare
schedules with identical scores, refer to the same `model_id` in two
`strategy_specs` and give each a different `policy_id`. See
[the opening experiment](../config/browser.toml) for how conditions, strategies
and policies fit together.

Record the population, endpoint and case and control definitions in the
card's source section. The prediction and evaluation horizons must match the
experiment. If the published endpoint is diagnosis and you apply it to tumor
onset, set `acknowledge_transport = true` and explain the assumption in
`transport_rationale`.

### ROC curves and score files

The local app accepts CSV uploads under **New risk model**. For a ROC curve,
use `fpr,tpr` in increasing order from `0,0` to `1,1`. Either coordinate may
stay constant over a segment. For scores, use `outcome,score,count`, with
`case` or `control` in the first column and the frequency of each score in the
last. For age and density sampling, include `age` and `density` (A–D) and
specify the age bandwidth in years.

### Shape of the ROC curve

Two models with the same AUC can identify different numbers of cases in the
highest risk band. To explore that difference, append a
[ROC family](methods.md#roc-families) to an AUC card. This example uses a
beta curve.

```toml
[auc.roc_family]
kind = "beta"
concentration = 2.0
```

### Score scale

If the screening rule uses a fixed threshold, check the units of the scores
first. For example, the number `0.017` represents 1.7% on a probability
scale. Rescaling a ranking by itself does not establish that interpretation.

To try a [mixture of two logit-normal distributions](methods.md#score-scales)
for control scores, remove the inline `score_scale` line from the
[ROC card](../config/models/model_c_roc_low_fpr/model.toml) and append this block.

```toml
[roc.score_scale]
kind = "logitnormal_mixture"
components = [
  { weight = 0.7, logit_mean = -4.0, logit_sd = 0.3 },
  { weight = 0.3, logit_mean = -3.0, logit_sd = 0.5 },
]
```

Cards that use `score_scale_path` keep the scale in a separate file instead.

## Screening schedules

The experiment above assigns intervals of four, three, two and one year, in
order of increasing score. For three bands, replace its `[overrides.screening]`
section with the following.

```toml
[overrides.screening]
start_age = 50.0
stop_age = 74.0
cutoff_mode = "percentile"
percentiles = [0.80, 0.95]
intervals_years = [3.0, 2.0, 1.0]
conventional_interval_years = 2.0
```

A score at the 80th percentile gets a two-year interval. A score at the 95th
gets a one-year interval. Riskonomix sets the cutoffs once in a separate
calibration group. Tied scores stay together, so the share of women in the
annual band can differ from 5%.

For fixed thresholds, set `cutoff_mode = "hard"` and supply `hard_cutoffs` in
the model's final score units. Use two to six bands, one more interval than
cutoffs, and multiples of half a year for ages and intervals.

## Python

If you already ran the example from the [command line](#command-line),
you can [open the saved results](#open-saved-results) directly.

To run it from Python, save this as `example.py` next to `pyproject.toml`
and run `uv run --locked python example.py` with
[uv](https://docs.astral.sh/uv/getting-started/installation/).
Keep the simulation inside the main guard because worker processes import
the script when they start.

```python
from riskonomix import Study

if __name__ == "__main__":
    study = Study.from_toml("config/browser.toml")
    results = study.run()
    print(results.summary().select("strategy", "cost", "qaly"))
```

To run [your own experiment](#experiment-files) with four workers, replace
the `Study.from_toml` call with
`Study.from_toml("my_study.toml", overrides={"execution.workers": 4})`.
Use `study.validate()` to check the inputs before running.

Use `Study.from_config(settings)` for a dictionary of resolved settings.
To separate preparation from simulation, call `prepared = study.prepare()`
and then `prepared.run()`. You can pass your own `analysis` and `renderer`
functions to `run()`.

### Open saved results

`StudyResults.load` reads the results folder without running the simulation
again. The tables are [Polars](https://pola.rs/) data frames.

```python
from riskonomix import StudyResults

results = StudyResults.load("results/v0.8.0/screening_comparison")
print(results.summary().select("strategy", "cost", "qaly"))
print(results.table("incremental_outcomes"))
print(results.table("ceac"))
```

On a saved result, `results.render_report()` rebuilds the report and
`results.reanalyze({"reference": "model_a"})` changes the baseline for the
opening experiment.

## Demo mode

For a temporary workspace per visitor, start the demo locally with Docker.

```sh
docker build -t riskonomix:demo .
docker run --rm -p 127.0.0.1:8000:8000 -e RISKONOMIX_DEMO=1 riskonomix:demo
```

Open [localhost:8000](http://localhost:8000). The demo uses the same strategies
as the local app with a [smaller population](../config/demo.toml). Visitors
share one job slot. Download results before leaving. Workspaces expire after
30 minutes of inactivity.

The demo disables uploads, detailed output, scientific caching and general
sensitivity analysis. Configure the [resource limits](../src/riskonomix/web/demo.py)
through `RISKONOMIX_DEMO_LIMITS`, for example `{"runtime_seconds": 120, "sessions": 12}`.
For a public host, use HTTPS and set `RISKONOMIX_ALLOWED_HOSTS` to its hostname.
