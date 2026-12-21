# Working on Riskonomix

Riskonomix is an individual-level breast screening research microsimulation. Experiments apply selected synthetic prediction models to the same women. Software verification and scientific validation are separate: do not describe illustrative inputs or the sanity check as a validated reproduction of CISNET Model W.

## Environment and checks

Use Python 3.15.2 and `uv`. Keep the lockfile consistent with dependency changes.

```sh
uv sync --locked
uv run --locked ruff check .
uv run --locked ruff format --check .
uv run --locked ty check
uv run --locked pytest -m "not integration and not performance"
```

Tests without a category marker are fast unit/component checks. Mark tests that run multi-stage preparation/simulation, real worker processes, installed-package workflows, larger reference simulations or complete report rendering with `pytest.mark.integration`. Keep small scientific equation, timing-boundary, validation and API-schema checks in the fast group. Mark resource benchmarks with `pytest.mark.performance`; their existing explicit opt-in still applies. Do not reduce sample sizes, remove assertions or weaken numerical tolerances just to meet a timing target.

Run affected integration tests locally when changing scientific mechanisms, preparation, economics, persisted results, reports, CLI/workers or dependencies. Before pushing changes that span these components, run the full integration group with `uv run --locked pytest -m integration`. `uv run --locked pytest` still runs all ordinary tests; run it before releases. For test-selection/CI-only changes, verify that fast, integration and performance selections are disjoint and together retain every test. Do not claim full integration verification from a fast-only pass.

Agents must run the agreed end-to-end sanity check locally before releases and after changes affecting numerical behavior, shared scientific defaults or the end-to-end simulation/publication workflow:

```sh
uv run --locked riskonomix run --config config/verification/sanity_check.toml
uv run --locked riskonomix inspect .riskonomix/verification/sanity_check
uv run --locked riskonomix report .riskonomix/verification/sanity_check
```

Pure documentation, CI/test categorization and presentation-only edits do not require another standalone simulation. Report changes should use saved-bundle rendering tests. For frontend changes, run `npm ci --ignore-scripts`, `npm test` and `npm run build` from `web/`; run `npm run test:e2e` when changing interactive workflows or backend/frontend integration.

GitHub Actions runs one Ubuntu job: lint, formatting, Python types, fast Python tests and frontend unit/type/build checks on pushes and pull requests. Longer Python/browser integration tests and the standalone sanity run are separate opt-in checkboxes on the manual Checks workflow. No scheduled full simulations or automatic sanity run. Superseded runs on the same ref are cancelled. Agents own the relevant local integration/sanity checks before pushing; GitHub's default green check covers only the fast group.

Keep reusable implementation here. Research designs, private source records, source import checks and paper-specific reports belong to calling applications. Reusable illustrative cards live under `config/models/`; current-format test configurations live under `tests/fixtures/experiments/`. Do not add application-specific schemas, model names, source checks or orchestration to the engine.

Run `riskonomix run --config EXPERIMENT.toml` without a named-study selector. The active baseline publishes the latest successful result at `results/v0.7.2/<experiment_id>/`, using hidden work directories, per-experiment writer locks and recoverable replacement. Failed runs retain numerical artifacts without replacing previous successful results. Preserve explicit output-root overrides and temporary test directories. Shared research population defaults remain 100,000 evaluation women (20 × 5,000), with 2,000 calibration and 2,000 validation women only when needed by the selected methods and policies. The verification configuration explicitly retains 1,000 evaluation women (2 × 500), only its two C-index models and no optional analyses. The sanity check publishes under `.riskonomix/verification/sanity_check/`; caches live under `.riskonomix/cache/` and development previews under `.riskonomix/previews/`. Both `.riskonomix/` and `results/` are ignored. Preserve paired histories, fixed scores and shared price draws when comparing policies.

Use the packaged `riskonomix init`, `riskonomix validate`, `riskonomix config show`, `riskonomix run`, `riskonomix reanalyze BUNDLE`, `riskonomix report BUNDLE`, and `riskonomix inspect BUNDLE` commands for operational tasks. Keep the Docker quick start in `README.md` and the example experiment, Riskonomix CLI and Python API examples in `docs/guide.md`. Do not add standalone launcher or inspection scripts. Inspection must be read-only and must not run simulation.

Use focused tests while changing a mechanism, then the fast checks and relevant integration/sanity checks described above. Harrell concordance uses NumPy grouped cumulative counts; test against an independent pairwise oracle, including time/score ties and integer bootstrap multiplicities. Keep application analysis and rendering behind public callbacks and test failure preservation. Fixtures should test scientific or public-interface contracts, especially boundary timing, paired histories, economic reconciliation, artifact reuse, and failure preservation. Test result reload and report generation independently from simulation.

The local browser application and public demo share the same opening strategies, schedules, assessment prices and 500 price draws in `config/browser.toml`. The local preset uses 10,000 evaluation women (10 × 1,000), 2,000 calibration women for percentile cutoffs and no validation women for its supplied-AUC default, price PSA on and general sensitivity off. Standard artifacts and no scientific cache are the defaults. Detailed output and scientific cache require visible storage warnings. Keep the React/TypeScript frontend, FastAPI adapter and engine in this repository with one version. Generate TypeScript contracts from OpenAPI after schema changes. One managed computational job runs at a time; browser closure does not stop it. SQLite and run artifacts live in the visible Compose bind mount. Do not publish container images or add a registry workflow without a new instruction.

The optional public demo is enabled only by `RISKONOMIX_DEMO=1` on the web server. Keep its smaller workload in `config/demo.toml` and its resource policy in the web adapter. Load the same scenario as local mode and test that only workload settings differ. Preserve session ownership on every API operation, one job across all workspaces, idle cleanup, and no uploads, Detailed output, scientific caching or general sensitivity in demo mode. Test both modes and rerun the documented linux/amd64 benchmark after changing workload limits. The sibling `riskonomix-infra` repository owns local OpenTofu deployment and the image digest. Never publish or deploy as part of verification.

## Versions and experiment records

- Bump the package version only when the user explicitly requests it. Recommend a new version when scientific mechanisms, result-affecting fixes, public configuration/bundle formats or substantial capabilities change; adding an experiment using existing capabilities does not itself require a bump.
- Use annotated Git tags (`v0.1.0`, `v0.2.0`, etc.); GitHub Releases are not required. A tag names one committed checkpoint. Never move an existing version tag to include later experiments or fixes.
- When the user requests a version transition, preserve the previous committed checkpoint with its version tag before editing, update `pyproject.toml` and `uv.lock`, update the active baseline output root to `results/v<VERSION>`, and keep these instructions, `compose.yaml` and the versioned paths in `docs/guide.md` consistent. Complete the required checks and sanity check before committing and tagging the new version. Keep commits and tags local unless the user asks to push.
- Bundles record exact configuration and code provenance. If code has changed since a version tag, do not describe the run as a clean execution of that tag. Source exports and installed wheels without checkout provenance must report it as unavailable, never borrow an unrelated working directory's Git identity.

## Configuration and public API

Riskonomix is a prototype. Support only the current code, configuration, and bundle formats. Update writers, readers, tests, and documentation together when a format changes; do not add backward compatibility or migrations unless explicitly requested.

- Keep shared adjustable scientific, economic, fitting, execution, analysis and presentation defaults in annotated `config/baseline.toml`; model specifications belong in their reusable cards and checked experiment overrides in their experiment files. Study drivers and examples should contain no scientific parameter values.
- Validate full resolved settings with Pydantic. Reject unknown inputs, conflicting paths, unsupported mechanisms, and off-grid schedules. Preserve recursively immutable runtime settings and records.
- Keep `Study.from_toml`, `Study.prepare`, `Study.run`, `PreparedStudy.run`, and `StudyResults` result accessors import-safe. Reading results or rendering a saved report must not start simulation.
- Support immutable keyed model collections with arbitrary configured IDs and references. Every risk model in an experiment uses its declared `auc`, `cindex`, `roc` or `empirical` method; missing specifications fail without fallback. Model cards own stable noise identities and source evidence. Explicit conditions may select different methods; declared draw groups couple ranking quantiles across paired representations. Read ROC files only for selected ROC experiments; unused specifications must not affect scientific cache identities. The sanity check retains its two Gaussian C-index models. AUC generation and conventional-screening capabilities remain supported.
- Preserve the method-specific occult score assumptions: ordinary noise for C-index, ordinary Gaussian noise for scalar AUC (the midpoint for equal binormal), and Uniform(0,1) for ROC. AUC cards may explicitly interpolate matched native case/control quantiles for occult women before score rescaling. Occult women remain excluded from discrimination metrics and contribute to frozen screening percentiles. These are illustrative assumptions, not evidence about prevalent-cancer discrimination. Scalar cards separate source-reported evidence from scenario targets, validate metric/horizon conventions and record acknowledged endpoint/censoring transfers. Prediction preparation defaults to 2,000 calibration and 2,000 validation women only when each group is needed; research uses 500 bootstrap resamples and the sanity check keeps 100.

## Explaining prediction construction and validation

Before explaining or changing score construction or validation, read `docs/methods.md#prediction-scores`. Keep these distinctions explicit:

- Gaussian AUC uses only `construction = "analytic"`: `b = sqrt(2) * noise_sd * Phi_inverse(target_auc)`. The user supplies AUC, not b. Sample-based AUC fitting is unsupported. Other scalar families use population formulas or deterministic population inversion. No prediction validation is generated for AUC, ROC or empirical models. Retain calibration women only for C-index fitting or percentile cutoffs, checking every selected policy; conventional-only runs need neither prediction population. In mixed runs only C-index models use the validation population. Evaluation plots describe evaluation women, never relabeled validation women.
- Scalar AUC also supports unequal and proper binormal, both Lehmann orientations, equal-scale bilogistic and concave beta ROC families. Their shape settings and target determine a population curve without finite-sample fitting. Keep chosen family and occult assumptions in model identities and saved diagnostics. Supplied ROC cards use their given curve.
- The current C-index construction numerically fits its onset-time signal multiplier; its mapping depends on histories and censoring and has no analogous simple universal inverse. ROC and empirical constructions do not fit b. Calibration women also determine percentile cutoffs when selected, but hard cutoffs are supplied settings. Independent simulated validation does not retune the construction; evaluation women provide the reported clinical and economic outcomes. Clinical cure and detection references are separate again.
- Patient-held-out source checks belong to applications, separate from simulated calibration/validation/evaluation. Do not describe completed execution, point-estimate proximity or overlapping intervals as scientific validation or equivalence.

## Scientific information boundaries

- Preserve one shared potential history containing episode-specific tumor records and background mortality per woman. Start a fresh clinical state for each strategy. Predictions affect screening decisions, never cancer generation.
- Use the `six_month` ordering and a 0.5-year cycle. Process administrative censoring and other-cause death before living actions. Follow the Model W screening-before-breast-cancer-death route: true-positive screening proceeds through treatment; other routes check breast cancer death before symptomatic diagnosis. Record within-boundary event order, including forced terminal diagnosis without a new death draw. Progress existing uncured disease across an interval; initialize new onset at its ending boundary without same-interval growth.
- Screening supports percentile cutoffs (default 0.80/0.95) or hard final-score cutoffs (default 0.017/0.030) for every prediction method. Hard values use the selected score units without implying calibration. Equality receives the more intensive band; identical final scores stay together. ROC rescaling permits intentional atoms on true control-CDF plateaus, including finite boundary atoms, while rejecting infinite generated scores and accidental numerical collapse.
- Keep attendance separate from test sensitivity/specificity. Keep baseline predictions fixed and calibration percentile cutoffs frozen throughout follow-up. Stop routine screening after diagnosis.
- Assign subtype at diagnosis using shared episode-specific latent draws and diagnosis-specific probabilities; if undiagnosed distant progression happens earlier, freeze its hidden subtype from the clinical distribution. Cure stops untreated progression and cancels cancer death. Diagnosis never resets survival anchored to first distant progression.
- Undetected LMP regression restores onset eligibility. A resolved pre-entry tumor does not exclude a later incident prediction endpoint. Diagnosis stops eligibility for subsequent episodes; post-diagnosis recurrence, second primaries, and overdiagnosis remain explicitly unavailable.
- Keep random domains independent of repository names (`simulation-rng-v1`, `diagnostic-bootstrap-v1`). Use stable random keys for role, replication, woman, process, and event. Share appropriate clinical draws between strategies; separate model noise and PSA randomness. Execution order and worker count must not change scientific results.

## Sources and assumptions

Read `docs/methods.md`, including its input data and references, before changing disease or economic mechanisms. Keep source location, units, provenance, and limitations in that guide and `src/riskonomix/data/assumptions.json`. Use the 2018 Model W article as principal source and identify the July 2013 historical profile separately. Document the adopted forward APC lag (biological onset precedes clinical incidence), treat the opposite source expression as a typographical error, and preserve the nodal equation with inferred month units. Distinguish incidence rates from annual death/detection probabilities. Preserve the processed survival tables, selected source versions, pooled subtype/stage approximation, and approximate treatment-effect derivation. Do not claim these reproduce an unavailable original calibration.

Documentation is three Markdown files, and no more: `README.md` (what it is, install, first run), `docs/guide.md` (how to use it) and `docs/methods.md` (how the model works, with every equation, parameter and source). Write plainly and briefly, for a reader who has never seen the project. Do not add changelogs, contributing guides, verification logs, release notes, or disclaimers such as "not a validated reproduction"; state what the model does, its assumptions and its scope, and make no validation claim either way. Settings are explained in the comments of `config/baseline.toml`, not repeated in the guide. Link to packaged input CSVs instead of copying their rows, and list every table in the methods. Use GitHub math (`` $`x`$ `` inline and ```` ```math ```` blocks). `web/methods-page.ts` renders `docs/methods.md` as the app's offline `/methods.html` during the frontend build; never commit generated HTML. `tests/test_documentation.py` checks links, input tables and TOML examples.

Ship ready-to-use, validated processed CSVs with concise provenance. Keep all reference tables separate from active runtime inputs. Original workbooks, archive conversion and source-fidelity checks belong to calling research applications; do not add converters or Excel dependencies here. Clinical cure calibration uses an independent unscreened, treatment-eligible reference; count terminal diagnoses separately and never treat them as fully curable. Apply treatment multipliers to cancer-only survival, preserving background mortality. Separate uncured survival using the documented Weibull mixture of the eight distant subtype/age curves; preserve the annual interpolation, terminal hazard and progression-anchored clock. Keep support counts, raw/applied probabilities, residuals and separate calculation-defined/boundary/target-matched indicators. Digital mammography uses 10,000 calibration and a separate 10,000 validation histories, includes LMP renewal, and uses the half-open 12-month attribution window. Use age/density/attended-screen-interval curves with nonnegative log-size slopes; the annual symptomatic detection floor is removed. Density-disabled digital mode uses four age groups and four intervals. Reference-only DBT archives must not enter runtime inputs or cache identities. Defined converged mismatches remain visible; they are not successful target matches. Undefined fits must stop preparation. Never silently replace source inputs, cure failures, prices or utilities with invented verified values. Record source transfers and implementation approximations explicitly. A source-mapped equation does not establish that the full simulator is calibrated.

## Ledgers, economics, and bundles

- Keep clinical resources unpriced. Value boundary events at event time; discount ongoing costs and health at interval midpoints with no additional half-cycle correction. Apply temporary harms by overlap with alive intervals and respect utility bounds.
- Evaluate CEACs on the configured dense `psa.ceac_points` grid, retaining every summary WTP threshold. More evaluated thresholds do not add PSA draws. Save the full numerical grid before rendering; compact summary tables and detail panels use those saved values only.
- Reconcile cost categories with totals. Compute paired replication differences, ICER statuses, NMB, frontier, and CEAC independently of presentation. Do not report an undefined ratio or unavailable endpoint as zero.
- Preserve distinctions between clinical-calibration reference tumors, retained prediction calibration/validation women, evaluation women, clinical branches, excluded preparation candidates, per-woman means, average cohort totals, and computational totals.
- Save numerical results before presentation. Preserve completed artifacts and failure reasons if a later analysis or rendering stage fails.
- Fingerprint each stage by its actual dependencies; reject stale prepared inputs. A compatible price change should reuse clinical pathways. Reusing calibration points requires the same histories, score construction, and noise identity.
- Keep bundles portable, with schemas, hashes, processed input snapshots, configuration snapshots, provenance, assumptions, diagnostics and stage statuses. Standard output retains aggregate results and supported reanalysis data; Detailed explicitly retains episode histories and ordered individual ledgers. Never write individual intermediate tables to disk in Standard mode. Offline reports use packaged autoescaped Jinja templates with `StrictUndefined`, inline CSS, and embedded figures. Regenerating a relocated bundle must not change numerical artifacts or consume scientific randomness.

The `sanity_check` experiment has only `model_a_cindex_070` and `model_b_cindex_075`, A as reference, and no optional analyses. Research experiments default to price PSA and general sensitivity across disease, treatment, quality of life and nonreference-model accuracy for every prediction method; ROC diagnostics remain part of preparation. Combined stress scenarios require explicit selection. Sensitivity children inherit enabled PSA and disable recursion. Additional analyses or comparators must not silently expand the sanity check.

## Commit-Message Handoff

At the end of an implementation turn, include one suggested commit message in
the final response. Do not suggest a commit message after answers,
explanations, reviews, plans, or other turns that do not modify the repository.

Normally use one short imperative line describing what changed, without
requiring a Conventional Commits prefix. Add a body only in the rare case that
important motivation or constraints are not clear from the subject and diff.
The subject explains what changed, the optional body explains why, and the diff
shows how.

When a change is clearly a bug fix, start the subject with `Fix` and identify
the broken behavior or outcome being corrected, rather than only describing the
underlying file edit. For example: `Fix duplicate SOP instances overwriting
catalog data`.
