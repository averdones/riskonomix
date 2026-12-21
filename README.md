<p align="center">
  <img src="docs/images/riskonomix.svg" width="360" alt="Riskonomix">
</p>

<p align="center"><em>Synthetic risk scores for cost-effectiveness analysis</em></p>

<p align="center">
  <a href="docs/guide.md">User guide</a> ·
  <a href="docs/methods.md">Methods</a>
</p>

Riskonomix is a discrete-event simulation framework for evaluating breast
cancer screening strategies. It generates synthetic risk scores linked to each
woman's simulated cancer outcome and estimates lifetime costs, quality-adjusted
life-years (QALYs), false positives and breast cancer deaths.

## Quick start

With [Git](https://git-scm.com/downloads) and
[Docker Compose](https://docs.docker.com/compose/install/) installed, run these
commands in a terminal.

```sh
git clone https://github.com/averdones/riskonomix.git
cd riskonomix
docker compose up --build -d
```

Open [localhost:8000](http://localhost:8000) in your browser.

## How the simulation works

The clinical model draws on the [2018 description of CISNET Model W](https://rgangnon.org/publication/alagoz-2018/alagoz-2018.pdf).
Riskonomix follows the same women under each strategy in [six-month steps](docs/methods.md#a-simulated-life).
If a woman develops a tumor at age 51, it appears at 51 under every strategy.
The screening schedule can change when the tumor is found, its stage at
diagnosis and the treatment she receives.

To [generate risk scores](docs/methods.md#prediction-scores), you can supply
a target area under the ROC curve (AUC), Harrell's C-index, a full ROC curve
or observed scores for cases and controls. Schedules that use the same risk
model share each woman's score.

## Comparing two risk models

Suppose a screening program offers annual mammograms to women classified
as high risk. Consider [two synthetic models](docs/methods.md#roc-families)
with an AUC of 0.75. Set each cutoff so that 5% of women who remain
cancer-free over ten years fall into the high-risk group.

Of every 100 women who develop cancer over those ten years, one model
would put about **12** in that group and the other about **38**.
Compare each strategy with age-based screening to estimate the number
of mammograms, stage at diagnosis and
[cost per QALY gained](docs/methods.md#comparing-strategies).

## Results and reproducibility

Each completed run includes an offline report and a [results bundle](docs/guide.md#saved-results)
with the numerical tables, settings, [input data](docs/methods.md#input-data), random seed and software
version. You can change the reference strategy or the willingness to pay
per QALY and recalculate incremental net monetary benefit without rerunning
the simulation.
