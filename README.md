<p align="center">
  <img src="docs/images/riskonomix.svg" width="360" alt="Riskonomix">
</p>

<p align="center"><em>Synthetic risk scores for cost-effectiveness analysis</em></p>

<p align="center">
  <a href="docs/guide.md">User guide</a> ·
  <a href="docs/methods.md">Methods</a>
</p>

Riskonomix is a Python framework that generates synthetic risk scores linked to
each woman's simulated breast cancer outcome. It follows the same women under
different screening strategies to compare lifetime costs, quality-adjusted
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
