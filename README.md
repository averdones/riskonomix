# Riskonomix

Generate prediction scores from AUC, Harrell C-index, supplied ROC curves or empirical score distributions, then compare breast-screening strategies through an individual-level simulation. Explore clinical outcomes, costs, QALYs, incremental net monetary benefit and cost-effectiveness acceptability curves.

## Open the application

With Docker installed, run from this checkout:

```sh
docker compose up
```

Open **http://localhost:8000**. Compose builds the local image if needed. After changing the code, run `docker compose up --build` to refresh the image. Your saved draft still opens first. No host Python or Node setup is needed.

The [opening experiment](config/browser.toml) compares **Standard of care** (screening every two years), **Model A** and **Model B** from ages 50 to 74. It starts with 10,000 simulated women, price uncertainty and Standard output. Select **How it works** for other examples. Detailed output can generate gigabytes.

Runs and settings persist in **`./riskonomix-data`** next to `compose.yaml`. The Storage page shows its absolute path on your computer, usage, downloads and deletion controls. Closing the browser leaves the simulation running; stopping the container interrupts it. Only one job runs at a time. See [.env.example](.env.example) for an optional storage folder, port and Linux file ownership settings.

## Optional public demo

To preview demo mode locally, use a separate container without a data mount. Open **http://localhost:8000** and select **Demo** for limits and session controls.

```sh
docker buildx build --platform linux/amd64 --load -t riskonomix:demo-amd64 .
docker run --rm --platform linux/amd64 -p 127.0.0.1:8000:8000 -e RISKONOMIX_DEMO=1 riskonomix:demo-amd64
```

The demo opens the same experiment with a [smaller workload](config/demo.toml) of 2,000 women. Run it and open **Uncertainty** to see how the most likely cost-effective strategy changes with willingness to pay. The different sample sizes can produce different curves.

Visitors have separate temporary workspaces. One job runs at a time with no queue. Uploads, Detailed output, general sensitivity analyses and scientific caching require the unrestricted local application. Download results before leaving. Idle expiry, restarts and scaling to zero delete session data.

See [demo limits and API behavior](docs/developer.html#public-demo). The sibling `riskonomix-infra` README covers manual Docker publication, Azure deployment, rollback and removal from the Mac.

## Python and CLI

Riskonomix uses Python **3.15.2** and `uv`, with one package and application version. The Python API runs independently of the web server. The CLI uses the same engine.

```sh
uv sync --locked
uv run --locked riskonomix init riskonomix.json
uv run --locked riskonomix validate --config riskonomix.json
uv run --locked riskonomix run --config riskonomix.json
```

`riskonomix inspect BUNDLE`, `report BUNDLE` and `reanalyze BUNDLE` operate on saved results. The software sanity check is `riskonomix run --config config/verification/sanity_check.toml`: two C-index models, 1,000 evaluation women and no optional analyses. Shared research defaults remain in [config/baseline.toml](config/baseline.toml); the smaller application preset is [config/browser.toml](config/browser.toml).

- [Scientific methods](docs/methods.html): equations, assumptions, limitations, source provenance and the complete numerical input appendix.
- [Developer guide](docs/developer.html): Python API, CLI, browser workflow, Docker, storage, contracts and verification.

Both guides and downloaded reports work offline. Processed CSV inputs are packaged; Excel and source converters are not required. Research-specific preparation and orchestration belong in calling applications.

Routine CI runs fast Python and frontend checks on Ubuntu. Longer integration tests and the standalone sanity simulation are manual options; [test commands and local verification requirements](docs/developer.html#checks) are in the developer guide.

This is research software with documented Model W adaptations. Illustrative inputs, simulation precision and software checks do not establish a scientifically validated reproduction of CISNET Model W. The prototype supports its current configuration and bundle formats; release notes describe changes without a backward-compatibility guarantee.
