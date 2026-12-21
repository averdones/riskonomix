<p align="center">
  <img src="docs/images/riskonomix.svg" width="360" alt="Riskonomix">
</p>

<p align="center"><em>Synthetic risk scores for cost-effectiveness analysis</em></p>

---

**Live demo** · [https://riskonomix.app](https://riskonomix.app)

**Source code** · [https://github.com/averdones/riskonomix](https://github.com/averdones/riskonomix)

---

Riskonomix is a framework for generating synthetic breast cancer risk scores.
All you need from the prediction model is its reported ROC curve, AUC or
Harrell's C-index. You don't need access to the model itself or its
patient-level predictions.

Each woman's score is linked to her simulated cancer outcome. You can choose
how scores are distributed among women who remain cancer-free. If a study
reports only the AUC, you can also specify the shape of the ROC curve.

A discrete-event microsimulation then uses the scores to set screening
intervals and estimate lifetime costs and quality-adjusted life-years (QALYs)
for each strategy. These estimates help screening programs assess whether
a more accurate risk model is worth its higher price and how that decision
depends on the screening schedule.

## Quick start

With Git and Docker Compose installed, run these commands in a terminal.

```sh
git clone https://github.com/averdones/riskonomix.git
cd riskonomix
docker compose up --build -d
```

Open `localhost:8000` in your browser.

---

All versions of the Riskonomix source code, including earlier releases, are
licensed under the GNU Affero General Public License, version 3 only
(`AGPL-3.0-only`).
