<p align="center">
  <img src="docs/images/riskonomix.svg" width="360" alt="Riskonomix">
</p>

<p align="center"><em>Synthetic risk scores for cost-effectiveness analysis</em></p>

Riskonomix is a framework for generating synthetic risk scores in decision
models. It lets you evaluate the cost-effectiveness of using a prediction
model to guide care even when the original patient-level predictions are
unavailable.

Start with a target AUC or Harrell's C-index, a full ROC curve, or observed
scores for cases and controls. You can compare risk models under the same
decision rule or vary the threshold while keeping each person's score fixed.

In the breast cancer screening application, Riskonomix links each woman's
score to her simulated cancer outcome. The score determines how often she
is offered a mammogram. A discrete-event simulation follows the same women
under different screening schedules to compare lifetime costs, quality-adjusted
life-years (QALYs), false positives and breast cancer deaths.

## Quick start

With Git and Docker Compose installed, run these commands in a terminal.

```sh
git clone https://github.com/averdones/riskonomix.git
cd riskonomix
docker compose up --build -d
```

Open `localhost:8000` in your browser.
