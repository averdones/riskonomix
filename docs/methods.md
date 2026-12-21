# Methods

Riskonomix is an individual-level simulation of breast cancer screening. It creates women one by one, gives each a cancer history, and then replays that history under every screening strategy you want to compare. The disease model is adapted from the CISNET Model W breast cancer model [[1]](#references), [[2]](#references) and uses published CISNET inputs [[3]](#references).

![How Riskonomix compares screening strategies](images/how-it-works.svg)

## Overview

A **strategy** is a screening schedule, optionally guided by a risk model. Every strategy is applied to the same women, with the same tumors, the same other causes of death and the same chance events. Differences in outcomes therefore come from the strategies, not from who happened to be simulated.

1. **Histories.** Simulate when tumors start, how they grow, and when each woman would die of other causes.
2. **Scores.** Give each woman a risk score with the accuracy you chose.
3. **Screening.** Turn the score into a screening interval, and simulate mammograms, symptoms, diagnosis, treatment and survival.
4. **Economics.** Attach costs and quality of life to what happened, then compare strategies.

A risk score never changes whether a woman gets cancer. It only changes when she is screened.

### Groups of simulated women

| Group | Default size | Used for |
|---|---|---|
| Evaluation | 100,000 (20 replications of 5,000) | All reported health and cost results |
| Calibration | 2,000 | Fitting C-index models; setting percentile cutoffs |
| Validation | 2,000 | Checking fitted C-index models on new women |

Calibration and validation women are created only when a method needs them. Treatment cure and mammography curves are prepared with their own separate reference samples. These are research defaults; the app starts with a smaller population.

### A simulated life

Histories start at age 20. Women who are alive and undiagnosed enter the comparison at 50, possibly with a tumor nobody has found yet. Screening runs from 50 through 74, including an exam due at 74. Follow-up continues until death or age 100, so tumors can still appear, cause symptoms and be treated after screening stops. Costs and health count from entry.

Time moves in six-month steps. At each step:

1. End follow-up if the woman reaches the maximum age or dies of another cause.
2. If a mammogram is due, simulate it. If it finds cancer, diagnose and treat, and skip step 3 until the next boundary.
3. Check for death from breast cancer. If the cancer was never diagnosed, record the diagnosis at death, without treatment.
4. Check whether symptoms lead to diagnosis and treatment.
5. Grow existing tumors over the next six months. A new tumor appears at the end of the interval and starts growing in the next one.

Routine screening stops after any diagnosis.

## Tumor onset

Published incidence describes when cancer would be *diagnosed* without screening. Tumors start earlier, so the model reads incidence $`L`$ years ahead. For a woman aged $`a`$ in calendar year $`y`$, the annual onset rate is

```math
r(a,y) = \frac{\mathrm{APC}(a+L,\,y+L)}{100\,000} \times \frac{\rho}{1-f}
```

- $`\mathrm{APC}`$ is no-screening incidence per 100,000 woman-years [[7]](#references), for ages 20–84 and years 1975–2010. Values are interpolated, and held at the nearest edge outside that range.
- $`L = 3`$ years is the lag from onset to clinical incidence. The source prints the lag in the opposite direction; Riskonomix treats this as a typographical error.
- $`\rho = 0.90`$ scales incidence to onset of tumors that can progress.
- $`f = 0.42`$ is the share of tumors with limited malignant potential (LMP). Dividing by $`1-f`$ adds them to the total.

Breast density multiplies this rate by a relative risk $`R`$ for the woman's age and density category $`D_i(a)`$:

```math
\lambda_i(a,y) = r(a,y) \times R\bigl(a, D_i(a)\bigr)
```

The rate becomes a probability for one cycle of length $`\Delta = 0.5`$ years:

```math
p_i(a,y) = 1 - \exp\bigl(-\lambda_i(a,y)\,\Delta\bigr)
```

A new tumor can start only when no earlier one is active. If an undetected tumor regresses, the woman can develop another.

### Breast density

Each woman gets a BI-RADS category (A to D) at age 40. At 50 and 65 she either keeps it or drops one level [[14]](#references). Density affects tumor onset and mammography performance. It does not affect growth, symptoms, treatment or survival.

| Age | A | B | C | D |
|---|---|---|---|---|
| 40–49 | 0.05 | 0.35 | 0.46 | 0.13 |
| 50–64 | 0.09 | 0.46 | 0.38 | 0.07 |
| 65–74 | 0.13 | 0.53 | 0.31 | 0.03 |

Frequencies and relative risks come from the 2018 CISNET inputs, Table 2 [[3]](#references). Each row is rescaled to sum to one. With $`p`$ and $`q`$ the category frequencies before and after a change, the probability of dropping from category $`k`$ is

```math
t_k = \frac{\sum_{j<k}(q_j - p_j)}{p_k} \quad (k = B, C, D), \qquad t_A = 0
```

This reproduces the next age group's frequencies while allowing one-level drops only. The transition probabilities are derived by Riskonomix.

The model applies the published relative risks, measured for invasive cancer, to all tumors including LMP. It does not rescale them, so average onset shifts by 0.4% to 1.8% depending on age. Before 40 the multiplier is one; after 74 the 65–74 values are held. Density can be turned off, which uses the population-average rate $`r(a,y)`$.

### Death from other causes

Mortality tables [[8]](#references) give an annual death probability $`q`$ by age and birth cohort, converted to one cycle by assuming a constant hazard within the year:

```math
p_\Delta = 1 - (1-q)^{\Delta}, \qquad p_{0.5} = 1 - \sqrt{1-q}
```

Each woman has one age of death from other causes, shared by all strategies.

## Tumor growth and spread

Tumor diameter in centimeters follows a Gompertz curve, with $`t`$ in **months** since onset:

```math
d(t) = d_0 \exp\left[\log\left(\frac{d_\infty}{d_0}\right)\left(1 - e^{-\alpha t}\right)\right]
```

Tumors start at $`d_0 = 0.2`$ cm and approach $`d_\infty = 8`$ cm. Growth speed $`\alpha`$ varies between tumors, following a Gamma distribution with mean $`\mu = 0.12`$ and variance $`\sigma^2 = 0.012`$, so shape and scale are

```math
k = \frac{\mu^2}{\sigma^2} = 1.2, \qquad \theta = \frac{\sigma^2}{\mu} = 0.1
```

**LMP tumors** never spread. They grow to 1 cm, stay there for two years, and then regress if undetected. If diagnosed, they are always cured.

**Other tumors** can spread to lymph nodes. They start with four involved nodes (probability 0.01), five (0.02) or none. The number of new nodes between $`t_0`$ and $`t_1`$ is Poisson with mean

```math
\begin{aligned}
\lambda(t_0,t_1) &= b_1(t_1-t_0) + b_2\int_{t_0}^{t_1} V(u)\,du + b_3\bigl[V(t_1)-V(t_0)\bigr] \\
V(u) &= \frac{\pi}{6}\bigl[0.75\,d(u)\bigr]^3
\end{aligned}
```

with $`b = (0.0058,\ 0.0053,\ 0.0002)`$. This is the integrated form from the 2013 Model W profile [[2]](#references). The profile does not state the time unit; Riskonomix uses months, matching the growth curve. The integral uses five-point Gauss–Legendre quadrature.

| Stage | Rule |
|---|---|
| In situ | No involved nodes, diameter below 0.95 cm |
| Localized | No involved nodes, diameter 0.95 cm or more |
| Regional | 1–4 involved nodes |
| Distant | 5 or more involved nodes |

## Prediction scores

Riskonomix does not run a real risk model. It builds a score with the accuracy you specify, using the cancer history it has already simulated. The default target is **tumor onset within ten years of entry, before death from another cause**. Women with that outcome are *cases*. Women who finish the ten years without onset, or die of another cause first, are *controls*.

A score is a ranking, not a probability of cancer. It is assigned once at entry and stays fixed.

| Method | You supply | How scores are built |
|---|---|---|
| AUC | A target AUC | Directly, from an assumed ROC shape |
| C-index | A target Harrell C-index | By fitting the strength of the onset-time signal |
| ROC curve | Points on a curve | Directly, from the curve |
| Empirical | Scores of cases and controls | By sampling your scores |

AUC and ROC methods treat early and late cases alike. The C-index method gives earlier cancers higher scores. The same number under two methods does not mean the same screening assignments.

### AUC

The default assumes case and control scores are both Gaussian with the same standard deviation $`\sigma`$. With $`Y=1`$ for cases, $`Y=0`$ for controls and $`\varepsilon \sim N(0,\sigma^2)`$:

```math
Z = b\left(Y - \tfrac{1}{2}\right) + \varepsilon, \qquad
\mathrm{AUC} = \Phi\left(\frac{b}{\sqrt{2}\,\sigma}\right)
```

Solving for the separation gives $`b`$ directly, with no fitting:

```math
b = \sqrt{2}\,\sigma\,\Phi^{-1}(\mathrm{AUC})
```

For example, an AUC of 0.75 with $`\sigma = 1`$ needs $`b \approx 0.954`$. The AUC measured in a finite group of women will vary around the target.

### ROC families

Many curves share the same AUC but differ in sensitivity at the false-positive rates that matter. You can choose another shape. Below, $`A`$ is the target AUC, $`u`$ the false-positive rate and $`R(u)`$ the sensitivity.

| Family | Curve | Shape setting |
|---|---|---|
| Equal binormal (default) | $`R(u) = \Phi\bigl(d + \Phi^{-1}(u)\bigr)`$, $`d = \sqrt{2}\,\Phi^{-1}(A)`$ | None |
| Unequal binormal | $`R(u) = \Phi\bigl((d + \Phi^{-1}(u))/r\bigr)`$, $`d = \sqrt{1+r^2}\,\Phi^{-1}(A)`$ | Case/control SD ratio $`r`$, default 1.5 |
| Lehmann | $`R(u) = u^{\theta}`$, $`\theta = (1-A)/A`$ | None |
| Reverse Lehmann | $`R(u) = 1-(1-u)^{\gamma}`$, $`\gamma = A/(1-A)`$ | None |
| Bilogistic | $`\mathrm{logit}\,R(u) = \mathrm{logit}\,u + \delta`$, solved for $`\delta`$ | None |
| Beta | Beta CDF with $`\alpha = (1-A)c`$, $`\beta = Ac`$ | Concentration $`c`$, default 2, with $`1/A \le c \le 1/(1-A)`$ |
| Proper binormal | Likelihood-ratio ranking: controls $`\chi^2_1(\theta)`$, cases $`\lambda\chi^2_1(\lambda\theta)`$, solved for $`\lambda`$ | Noncentrality $`\theta`$, default 1; wider or narrower cases |

The choice matters. At AUC 0.75, the two proper binormal branches have sensitivities of about 0.376 and 0.123 at a 5% false-positive rate. Beta and proper binormal need an AUC of at least 0.5. The unequal binormal can dip below the chance line near one end. See Hillis [[17]](#references), Gneiting and Vogel [[18]](#references), and Sewak and Hothorn [[19]](#references).

All families share the same control distribution, a normal with mean $`\mu - b/2`$ and SD $`\sigma`$, where $`\mu`$ is the noise mean and $`b`$ is the equal-binormal separation. With $`Q_0`$ the control quantile function, case quantiles are

```math
Q_1(v) = Q_0\bigl(1 - R^{-1}(1-v)\bigr)
```

### C-index

The C-index asks whether women whose cancer starts earlier get higher scores. If the horizon has $`K`$ half-year cycles and woman $`i`$ has onset in cycle $`k_i`$:

```math
g_i = \frac{K+1-k_i}{K+1}, \qquad Z_i = b\,g_i + \varepsilon_i, \qquad \varepsilon_i \sim N(\mu,\sigma^2)
```

Controls have $`g_i = 0`$. With $`b = 0`$ the score is pure noise; a larger $`b`$ makes the ranking more accurate. There is no simple formula for $`b`$, so Riskonomix searches for it by bisection between 0 and 128, holding the calibration women and their noise fixed, until the measured C-index is within 0.002 of the target. The run stops if it cannot get there. The fitted model is then measured on separate validation women, without refitting.

**Harrell's C-index** [[9]](#references) is measured on comparable pairs. Let $`u_i`$ be observed time, capped at the horizon, and $`\delta_i = 1`$ for onset:

```math
\Omega = \bigl\{(i,j) : \delta_i = 1 \text{ and } [\,u_i < u_j \text{ or } (u_i = u_j \text{ and } \delta_j = 0)\,]\bigr\}
```

```math
\hat{C} = \frac{1}{|\Omega|}\sum_{(i,j)\in\Omega} \left[I(Z_i - Z_j > \tau) + \tfrac{1}{2}\,I(|Z_i - Z_j| \le \tau)\right]
```

Here $`I(\cdot)`$ is 1 when the condition holds and 0 otherwise. Scores within $`\tau = 10^{-8}`$ count as ties. Death from another cause is censoring. AUC uses the same half credit for exact ties ($`\tau = 0`$), over all case–control pairs [[10]](#references).

Averaged over the noise, the probability of ranking a pair correctly, and the expected C-index over $`M`$ comparable pairs, are as follows for $`\sigma = 1`$. This explains how $`b`$ behaves; the fit itself uses the actual scores.

```math
P(Z_i > Z_j) = \Phi\left(\frac{b(g_i-g_j)}{\sqrt{2}}\right), \qquad
C_{\text{expected}}(b) = \frac{1}{M}\sum_{\text{pairs}} \Phi\left(\frac{b(g_i-g_j)}{\sqrt{2}}\right)
```

Confidence intervals for prediction accuracy resample validation women with replacement (500 times by default) and take percentiles. Scores are not refitted.

### Supplied ROC curve

You can supply the full curve as points from (0,0) to (1,1), joined by straight lines. For consecutive points $`(x_j, y_j)`$, scores fall in intervals with boundaries $`c_j`$, and controls and cases land in interval $`j`$ with probabilities $`w_{0j}`$ and $`w_{1j}`$:

```math
c_j = 1 - \frac{x_j + y_j}{2}, \qquad w_{0j} = x_j - x_{j-1}, \qquad w_{1j} = y_j - y_{j-1}
```

Scores are uniform within each interval. The resulting population curve is exactly the one supplied, with area

```math
A = \sum_{j=1}^{J} (x_j - x_{j-1})\,\frac{y_j + y_{j-1}}{2}
```

Nothing is smoothed, sorted or repaired. The original score cutoffs cannot be recovered from a curve, so this scale is only a ranking.

### Empirical scores

You can supply scores for cases and controls, with counts. Each simulated woman draws a score from the group matching her simulated outcome. If the file includes age and density, draws come from the matching density category, weighted by a Gaussian kernel around her age. An empty group is an error. Drawing by age and density can change the overall accuracy.

### Women outside the accuracy calculation

Women who enter with an undetected tumor are neither cases nor controls, but they still need a score because they are still screened. Their scores are an assumption, set by method:

| Method | Score for a woman with an undetected tumor at entry |
|---|---|
| C-index | Noise only, $`b\,g_i = 0`$ |
| AUC | Noise only, midway between control and case means |
| AUC (optional) | $`(1-w)\,Q_0(v) + w\,Q_1(v)`$: a point between the control and case quantiles, $`w = 0.5`$ by default |
| ROC curve | Uniform between 0 and 1 |
| Empirical | Equal mix of case and control scores |

These women count when percentile cutoffs are set. Women whose follow-up ends before the horizon are treated as censored in the C-index and left out of the AUC. This does not happen with the default ages.

### Score scales

You can put scores on a familiar numerical scale by choosing the distribution of control scores: uniform, normal, log-normal, logit-normal, or a mixture of up to four logit-normals. If $`G_0`$ is the original control CDF and $`F_0`$ the chosen one,

```math
S = F_0^{-1}\bigl(G_0(Z)\bigr), \qquad
F_0(s) = \sum_{k=1}^{K} w_k\,\Phi\left(\frac{\mathrm{logit}(s)-\mu_k}{\sigma_k}\right) \text{ for a mixture}
```

The same transformation applies to every woman, so ranking and AUC are preserved. For a supplied ROC curve, case scores follow $`F_1(s) = 1 - R(1 - F_0(s))`$, and vertical segments become ties. A new scale does not turn scores into calibrated probabilities.

### Age and density allocation

This option is off by default. It reassigns the existing scores so that they also depend on age and density. Each woman gets an ordering value from her age $`a_i`$, density $`D_i`$ and independent noise:

```math
h_i = \beta_{\text{age}}(a_i - a_{\text{ref}}) + \delta(D_i), \qquad
\eta_i = b\,g_i + h_i + \sigma_{\text{ordering}}\,\varepsilon_i, \quad \varepsilon_i \sim N(0,1)
```

For AUC, ROC and empirical models the $`b\,g_i`$ term is left out. Scores are re-dealt in order of $`\eta`$ within cases and within controls, so the AUC does not change. For C-index models, scores are re-dealt across all eligible women and $`b`$ is tuned again to hit the target. It is tuned once on calibration women, and once within each evaluation replication. All women are scored at the same entry age, so only density changes the order.

## From score to screening

A schedule splits women into two to six risk bands, each with its own screening interval. By default:

| Score | Screening |
|---|---|
| Below the 80th percentile | Every 3 years |
| 80th to below the 95th | Every 2 years |
| 95th and above | Every year |

- **Percentile cutoffs** are computed from all calibration women, separately for each model, and then frozen. The quantile $`p`$ of $`n`$ sorted scores sits at position $`(n-1)p`$, counting from zero, with linear interpolation.
- **Hard cutoffs** are fixed score values that you supply.
- With cutoffs $`q_1 < \dots < q_{k-1}`$, a score belongs to band $`1 + \sum_j I(s \ge q_j)`$. A score equal to a cutoff goes to the more intensive band.

A strategy without a risk model screens everyone at one interval, two years by default.

## Detection

### Mammography

Every due exam is attended by default. When an active tumor is present, the exam finds it with a probability that depends on tumor size, age, density and time since the last exam. Without a tumor, the exam is falsely positive with probability one minus specificity.

Sensitivity is zero up to 0.2 cm, 0.99 at 5 cm and 1 at 8 cm. Between those, two parameters per curve set the values at 0.5, 0.75, 1.5 and 2 cm as an increasing logistic function of log diameter, capped at 0.99. Other sizes are interpolated linearly:

```math
q(d) = q_0 + \frac{d - d_0}{d_1 - d_0}(q_1 - q_0)
```

From just above 0.2 cm to 0.5 cm, sensitivity is held at the 0.5 cm value. There are 32 curves: ages 50–64 and 65+, four density categories, and first, annual, biennial or triennial exams. Without density there are 16, for four age groups and four intervals.

Curves are **fitted** to 64 published sensitivities [[11]](#references), one for invasive and one for in situ cancer per curve, by least squares on 10,000 simulated histories:

```math
J(v) = \sum_{c=1}^{64}\left[\hat{s}_c(v) - s_c^{\text{source}}\right]^2
```

Sensitivity is measured as in the source data: of the cancers diagnosed within 12 months of an exam, the share where that exam was positive. An exam exactly 12 months later takes over the diagnoses at its date. The curves are then checked on another 10,000 histories. The report shows every difference and flags those above two percentage points.

Specificity comes from the same source, by age, density and time since the last exam. Gaps up to 1.5 years use annual values, up to 2.5 biennial, up to 4 triennial, and longer gaps count as a first exam. A false positive leads to immediate workup, with a biopsy in 10.6% of cases.

A historical film option uses the 1984 and 2000 Model W curves, blended by year, with separate curves below and above age 50.

### Symptoms

Every six months, an undiagnosed tumor can be found through symptoms, including between screens and after screening stops. The annual probability depends on size and calendar year [[2]](#references):

| Diameter (cm) | 0.3 | 1 | 1.5 | 2 | 3 | 4 | 5 | 8 |
|---|---|---|---|---|---|---|---|---|
| 1990 | 0% | 6% | 7% | 15% | 40% | 70% | 80% | 100% |
| 2000 onward | 0% | 6% | 7% | 30% | 55% | 75% | 80% | 100% |

```math
\begin{aligned}
w &= \min\bigl(1, \max(0, (y-1990)/10)\bigr) \\
q(d,y) &= (1-w)\,q_{1990}(d) + w\,q_{2000}(d) \\
p_{\text{symptom}} &= 1 - \sqrt{1-q(d,y)}
\end{aligned}
```

For example, a 2 cm tumor today has a 30% annual and a 16.3% six-month probability.

## Treatment and survival

### Subtype

ER and HER2 status is drawn at diagnosis from published proportions by stage and route of detection [[5]](#references), pooled over age. If an undiagnosed cancer reaches distant stage first, its subtype is fixed then. The proportions use source stages, mapped as follows:

| Involved nodes | Up to 2 cm | Over 2 to 5 cm | Over 5 cm |
|---|---|---|---|
| 0 | I | IIA | IIB |
| 1–3 | IIA | IIB | III/IV |
| 4 or more | III/IV | III/IV | III/IV |

In situ cancers use stage I. Screen-detected cancers, and symptomatic ones within 42 months of a screen, use the screen/interval proportions. Others use the clinical proportions.

### Treatment effects

All women receive the most effective treatment, with full adherence. Each component multiplies the cancer hazard. The values are rounded from the 2018 CISNET inputs, Table 5 [[3]](#references):

| Component | Multiplier | Applies to |
|---|---|---|
| Chemotherapy | 0.67 | Localized and regional |
| Hormonal therapy | 0.70 | ER-positive localized and regional, and in situ |
| Trastuzumab | 0.78 | HER2-positive localized and regional |
| HER2 treatment | 0.80 | HER2-positive distant |

Effects combine by multiplication. For localized and regional disease this gives 0.670 (ER−/HER2−), 0.469 (ER+/HER2−), 0.523 (ER−/HER2+) and 0.366 (ER+/HER2+).

### Cure

Treatment either cures a woman or does not. Cure stops the cancer and cancels death from it; other causes of death remain. The cure probability is set so that ten-year survival matches published survival by age, stage, size and subtype [[4]](#references). For each group, let $`C`$ be survival if everyone were cured, $`U`$ if nobody were, $`B`$ the published baseline and $`e`$ the combined treatment multiplier:

```math
p_0 = \frac{B-U}{C-U}, \qquad T = C\left(\frac{B}{C}\right)^{e}, \qquad p_{\text{raw}} = \frac{T-U}{C-U}
```

Here $`p_0`$ is the baseline cure probability and $`T`$ the survival target with treatment. In situ cancers use $`B = 0.99\,C + 0.01\,U`$. The probability is limited to between 0 and 1, which gives the achieved survival $`A`$ and its difference from the target:

```math
p = \min\bigl(1, \max(0, p_{\text{raw}})\bigr), \qquad A = pC + (1-p)U, \qquad e_{\text{residual}} = A - T
```

$`C`$ and $`U`$ come from 4,000 separate unscreened reference tumors, weighted by the chance of each onset age. When clipping prevents an exact match, the report shows the difference. If $`C`$ and $`U`$ are too close to separate, the run stops. With $`w_j`$ the diagnosis weight of reference tumor $`j`$, the effective sample size of a group is $`(\sum_j w_j)^2 / \sum_j w_j^2`$.

### Death from breast cancer

For uncured women, the survival clock starts when the cancer **first reaches distant stage**, not at diagnosis. Finding a distant cancer later does not add survival time.

Published distant survival curves include long-term survivors, so each of the eight curves (four subtypes, under 50 and 50 or older) is split with a Weibull mixture. The uncured part drives cancer death:

```math
S(t) = \pi + (1-\pi)\exp\left(-(t/\lambda)^k\right)
```

Survival is interpolated on the log scale between the yearly points $`k`$ and $`k+1`$, with $`t = k + w`$ and $`S(0) = 1`$. After the last year, $`K = 20`$, the final yearly hazard continues:

```math
S(t) = \exp\bigl[(1-w)\log S(k) + w\log S(k+1)\bigr]
```

```math
h_K = -\log\frac{S(K)}{S(K-1)}, \qquad S(t) = S(K)\exp\bigl[-h_K(t-K)\bigr]
```

One random draw gives a survival time $`T_d`$. Death falls on the next six-month boundary, at least one cycle after distant progression at age $`a_d`$:

```math
a_{\text{cancer death}} = a_d + \Delta \max\bigl(1, \lceil T_d/\Delta \rceil\bigr)
```

If distant progression happened $`t`$ years before diagnosis, the cure calculation uses survival given that she is still alive:

```math
\Pr(\text{alive after another } h \mid \text{alive at } t) = \frac{S(t+h)}{S(t)}
```

Survival tables use the 25–39 group for younger women and the 70+ group for older ones.

## Costs and health

### Costs

Costs are in 2018 US dollars from a federal payer perspective. Most come from Lowry and colleagues, Table 1 [[6]](#references). Prediction and yearly follow-up costs are placeholders for you to replace.

| Item | Cost (USD) |
|---|---|
| Mammogram | 140.40 |
| Risk prediction, once at entry | 25 |
| False positive, imaging only | 157.47 |

| Item, by age | 40–49 | 50–64 | 65–74 | 75+ |
|---|---|---|---|---|
| Diagnostic workup | 2,555.88 | 2,399.17 | 2,412.47 | 2,034.18 |
| False positive with biopsy | 1,039.93 | 1,507.76 | 1,515.93 | 1,605.91 |

| Item, by stage at diagnosis | In situ | Localized | Regional | Distant |
|---|---|---|---|---|
| Initial treatment | 14,440 | 23,573 | 40,215 | 54,446 |
| Care at cancer death | 55,428 | 57,912 | 62,741 | 79,411 |
| Follow-up, per year alive | 300 | 500 | 1,000 | 2,000 |

### Quality of life

A life-year is one year alive. A quality-adjusted life-year (QALY) weights that year by health, from 0 to 1. The starting weight depends on age [[5]](#references):

| Age | 40–49 | 50–59 | 60–69 | 70–79 | 80+ |
|---|---|---|---|---|---|
| Utility | 0.863 | 0.837 | 0.811 | 0.771 | 0.724 |

Screening and cancer reduce it for a time [[6]](#references):

| Event | Reduction | Duration |
|---|---|---|
| Mammogram | 0.006 | 1 week |
| Diagnostic workup | 0.105 | 5 weeks |
| In situ or localized cancer | 0.10 | 2 years |
| Regional cancer | 0.25 | 2 years |
| Distant cancer | 0.40 | Until death |

Reductions add up. With $`u_0`$ the age weight, $`d_c`$ the cancer reduction and $`d_h`$ the temporary ones:

```math
u(t) = \min\Bigl(u_{\max},\ \max\bigl(u_{\min},\ u_0(a(t)) - d_c(t) - \textstyle\sum_h d_h(t)\bigr)\Bigr)
```

For example, a woman aged 55 in localized treatment has utility 0.837 − 0.10 = 0.737, so half a year gives 0.3685 QALYs before discounting.

### Discounting

Costs and health are discounted at 3% per year from entry: an amount $`x`$ received after $`t`$ years is worth $`x / 1.03^t`$ today. Events are discounted at the time they happen; ongoing costs and health at the midpoint $`m_j`$ of each interval $`[t_j, t_{j+1}]`$. For health rate $`r_h`$:

```math
\mathrm{LY} = \sum_j \frac{t_{j+1}-t_j}{(1+r_h)^{m_j}}, \qquad
Q = \sum_j \frac{\int_{t_j}^{t_{j+1}} u(t)\,dt}{(1+r_h)^{m_j}}
```

For cost rate $`r_c`$, events with quantity $`v_k`$ and price $`c_k`$, and ongoing yearly prices $`f_j`$ over durations $`\ell_j`$:

```math
\mathrm{Cost} = \sum_k \frac{v_k c_k}{(1+r_c)^{t_k}} + \sum_j \frac{f_j \ell_j}{(1+r_c)^{m_j}}
```

## Comparing strategies

For woman $`i`$, replication $`r`$ and strategy $`s`$, outcomes are averaged within each replication and then across the $`R`$ replications. Differences from the reference strategy $`s_0`$ are taken within a replication:

```math
\bar{x}_{rs} = \frac{1}{n_r}\sum_i x_{irs}, \qquad
\bar{x}_s = \frac{1}{R}\sum_r \bar{x}_{rs}, \qquad
\Delta x_{rs} = \bar{x}_{rs} - \bar{x}_{rs_0}
```

The incremental cost-effectiveness ratio (ICER) is the extra cost per QALY gained. Net monetary benefit (NMB) puts health and cost in dollars, at a willingness to pay of $`\lambda`$ per QALY:

```math
\mathrm{ICER} = \frac{\Delta C}{\Delta Q}, \qquad \mathrm{NMB}_s(\lambda) = \lambda Q_s - C_s
```

For example, a strategy that costs 1,000 USD more and adds 0.02 QALYs has an ICER of 50,000 USD per QALY. At a willingness to pay of 100,000 USD, its incremental NMB is 1,000 USD.

| Compared with the reference | Result |
|---|---|
| More QALYs, same or lower cost | Dominant |
| Fewer QALYs, same or higher cost | Dominated |
| More QALYs, higher cost | ICER: cost per QALY gained |
| Fewer QALYs, lower cost | ICER: savings per QALY lost |
| Same QALYs | No ratio; compare costs |

The **efficiency frontier** keeps the strategies that no other strategy, or combination of strategies, beats. Its ICERs compare each strategy with the next cheaper one on the frontier.

## Uncertainty

### Simulation precision

Replications show how much results vary by chance. For paired differences $`d_r`$ with mean $`\bar{d}`$:

```math
s_d^2 = \frac{1}{R-1}\sum_r (d_r-\bar{d})^2, \qquad
\mathrm{MCSE} = \frac{s_d}{\sqrt{R}}, \qquad
\mathrm{CI}_{1-\alpha} = \bar{d} \pm t_{1-\alpha/2,\,R-1}\,\mathrm{MCSE}
```

At least two replications are needed for an interval. These intervals reflect the number of simulated women, with all inputs held fixed.

### Price uncertainty

The price analysis redraws the screening and prediction prices and keeps everything else fixed. Each draw multiplies a price by a log-normal factor $`M`$ with mean one and standard deviation $`v`$ (0.20 for screening, 0.40 for prediction):

```math
\sigma_{\log}^2 = \log(1+v^2), \qquad \mu_{\log} = -\frac{\sigma_{\log}^2}{2}, \qquad
M = \exp(\mu_{\log} + \sigma_{\log} X), \quad X \sim N(0,1)
```

The cost-effectiveness acceptability curve (CEAC) is the share of the $`D`$ draws in which a strategy has the highest NMB. $`W_d`$ is the set of winners in draw $`d`$, and ties are split equally:

```math
\mathrm{CEAC}_s(\lambda) = \frac{1}{D}\sum_{d=1}^{D} \frac{I(s \in W_d)}{|W_d|}
```

The strategy that wins most often is not always the one with the highest average NMB. Defaults are 200 draws and 2,001 willingness-to-pay values from 0 to 200,000 USD.

### Sensitivity scenarios

Sensitivity analysis reruns the experiment with one assumption changed at a time:

| Area | What changes | Values |
|---|---|---|
| Disease | Growth mean, growth variance, LMP share | 80%, 120% |
| Disease | LMP duration | 50%, 150% |
| Treatment | Each of the four effects, and all together | 80%, 120% |
| Quality of life | Screening loss, workup loss | 0%, 50% |
| Quality of life | Screening and workup losses together | 0% |
| Quality of life | All cancer losses together | 80%, 120% |
| Accuracy | Each risk model except the reference | −0.05, +0.05 |

That is 25 scenarios, plus two per risk model. Four optional stress scenarios change growth, treatment, quality of life and accuracy together. The ranges are choices for exploration, not confidence intervals.

To change the AUC of a supplied ROC curve, midpoints are added to its segments and every point is transformed, with $`p`$ solved to reach the new area:

```math
\mathrm{FPR}' = \mathrm{FPR}^{p}, \qquad \mathrm{TPR}' = 1 - (1-\mathrm{TPR})^{p}
```

## Scope

- Follow-up after diagnosis covers treatment, costs and survival. Recurrence and second cancers are not simulated.
- Mammography is digital 2D or historical film. Tomosynthesis (DBT) is not simulated.
- Overdiagnosis is not estimated.
- Risk scores are fixed at entry and not updated.
- Density depends on age only, not on BMI, family history or race.
- Inputs come from CISNET releases and related publications from different years.

## Input data

All inputs ship with the package as CSV files, with sources and checksums in [`input_manifest.json`](../src/riskonomix/data/processed/cisnet/input_manifest.json). Every other setting, with its default, is in [`config/baseline.toml`](../config/baseline.toml).

| Table | Contents | Source |
|---|---|---|
| [`apc.csv`](../src/riskonomix/data/processed/cisnet/apc.csv) | Incidence without screening, per 100,000 woman-years | [[7]](#references) |
| [`mortality.csv`](../src/riskonomix/data/processed/cisnet/mortality.csv) | Annual death probability from other causes, per 100,000 | [[8]](#references) |
| [`density_prevalence.csv`](../src/riskonomix/data/processed/cisnet/density_prevalence.csv) | Density frequencies by age, rescaled to sum to one | [[3]](#references), Table 2 |
| [`density_relative_risk.csv`](../src/riskonomix/data/processed/cisnet/density_relative_risk.csv) | Relative risk by age and density | [[3]](#references), Table 2 |
| [`density_transitions.csv`](../src/riskonomix/data/processed/cisnet/density_transitions.csv) | Density changes at 50 and 65 | Derived from the prevalence table |
| [`density_mammography.csv`](../src/riskonomix/data/processed/cisnet/density_mammography.csv) | Digital sensitivity and specificity by age, density and interval | [[11]](#references), Appendix Table 3 |
| [`mammography_performance.csv`](../src/riskonomix/data/processed/cisnet/mammography_performance.csv) | Digital sensitivity and specificity without density | [[3]](#references), Table 3 |
| [`screening.csv`](../src/riskonomix/data/processed/cisnet/screening.csv) | Film detection by size, age and year | [[2]](#references), Table 2 |
| [`specificity.csv`](../src/riskonomix/data/processed/cisnet/specificity.csv) | Film specificity by age and interval | [[3]](#references), Table 3 |
| [`symptoms.csv`](../src/riskonomix/data/processed/cisnet/symptoms.csv) | Annual detection through symptoms, by size and year | [[2]](#references), Table 1 |
| [`subtypes.csv`](../src/riskonomix/data/processed/cisnet/subtypes.csv) | ER/HER2 proportions by stage and detection route | [[5]](#references), Appendix A Table 3 |
| [`survival_erher2.csv`](../src/riskonomix/data/processed/cisnet/survival_erher2.csv) | Survival by age, stage, size and ER/HER2, years 1–20 | [[4]](#references) |
| [`survival_er.csv`](../src/riskonomix/data/processed/cisnet/survival_er.csv) | The same by ER status only; not used by default | [[4]](#references) |
| [`baseline_utilities.csv`](../src/riskonomix/data/processed/cisnet/baseline_utilities.csv) | General health utility by age | [[5]](#references), Appendix A Table 4 |

These extra tables are included for reference and are not used in simulations:

| Table | Source |
|---|---|
| [`density_mammography_trentham_dietz_2016_appendix_3.csv`](../src/riskonomix/data/processed/cisnet/reference/density_mammography_trentham_dietz_2016_appendix_3.csv) | [[11]](#references), full table |
| [`density_mammography_cisnet_2015_table_2.csv`](../src/riskonomix/data/processed/cisnet/reference/density_mammography_cisnet_2015_table_2.csv) | [[12]](#references), Table 2 |
| [`density_prevalence_cisnet_2015_table_4.csv`](../src/riskonomix/data/processed/cisnet/reference/density_prevalence_cisnet_2015_table_4.csv) | [[12]](#references), Table 4 |
| [`density_miglioretti_2016_appendix_2.csv`](../src/riskonomix/data/processed/cisnet/reference/density_miglioretti_2016_appendix_2.csv) | [[13]](#references), Appendix Table 2 |
| [`density_transitions_miglioretti_2016_appendix_2.csv`](../src/riskonomix/data/processed/cisnet/reference/density_transitions_miglioretti_2016_appendix_2.csv) | [[13]](#references), Appendix Table 2 |
| [`dm_dbt_sensitivity_bcsc_advance_2023_table_c2.csv`](../src/riskonomix/data/processed/cisnet/reference/dm_dbt_sensitivity_bcsc_advance_2023_table_c2.csv) | BCSC ADVANCE 2023, Appendix C Table C2 |
| [`dm_dbt_performance_cisnet_2024_table_3.csv`](../src/riskonomix/data/processed/cisnet/reference/dm_dbt_performance_cisnet_2024_table_3.csv) | [[5]](#references), Table 3 |
| [`historical_cure_probabilities_modelw_2013_table_5.csv`](../src/riskonomix/data/processed/cisnet/reference/historical_cure_probabilities_modelw_2013_table_5.csv) | [[2]](#references), Table 5 |

## References

1. Alagoz and colleagues (2018). Model W update. Growth and onset, pp. 102S–103S; treatment, p. 104S. [PDF](https://rgangnon.org/publication/alagoz-2018/alagoz-2018.pdf)
2. University of Wisconsin CISNET Model W profile, July 2013. Onset, p. 18; growth, pp. 20–22; nodes and stage, pp. 22–24; symptoms, p. 28; film, p. 29; cure, pp. 32–33. [PDF](https://cisnet.cancer.gov/resources/files/mpd/breast/CISNET_ModelProfile_BREAST_UWISC_001_07232013_58567.pdf)
3. Mandelblatt and colleagues (2018). CISNET common inputs. Tables 2, 3 and 5. [PDF](https://rgangnon.org/publication/mandelblatt-2018/mandelblatt-2018.pdf)
4. Breast cancer survival by ER and HER2 status, supplementary tables. [Article](https://pmc.ncbi.nlm.nih.gov/articles/PMC6635303/)
5. CISNET technical report for the USPSTF (2024). Table 3; Appendix A Tables 3 and 4. [PDF](https://www.ncbi.nlm.nih.gov/sites/books/NBK603560/pdf/Bookshelf_NBK603560.pdf)
6. Lowry and colleagues (2020). *JNCI* 112(6), 582. Table 1. The mammogram cost follows the table (140.40), not the text (140.14). [Article](https://academic.oup.com/jnci/article/112/6/582/5567105)
7. CISNET breast cancer incidence without screening, age–period–cohort model. [CSV](https://resources.cisnet.cancer.gov/projects/projects/bcr/pubs/apc/data/data-di-comb.csv)
8. CISNET mortality from other causes, by birth cohort. [CSV](https://resources.cisnet.cancer.gov/projects/projects/bcr/pubs/bcmort/data/bcmort-other_cause.csv)
9. Harrell, Lee and Mark (1996). *Statistics in Medicine* 15(4), 361–387. Pair and tie rules follow [scikit-survival](https://scikit-survival.readthedocs.io/en/stable/api/generated/sksurv.metrics.concordance_index_censored.html).
10. scikit-learn, [`roc_auc_score`](https://scikit-learn.org/stable/modules/generated/sklearn.metrics.roc_auc_score.html).
11. Trentham-Dietz and colleagues (2016), doi:10.7326/M16-0476. Appendix Table 3, reproduced in van den Broek's thesis, pp. 253–254. [PDF](https://repub.eur.nl/pub/118968/proefschriftfinaljeroenvandenbroek.pdf)
12. CISNET technical report for the USPSTF (2015). Tables 2, 4 and 5. [PDF](https://www.uspreventiveservicestaskforce.org/Home/GetFile/1/16255/collabmodelingbc/pdf)
13. Miglioretti and colleagues (2016), doi:10.7326/M15-1241. Appendix Table 2. [PDF](https://www.uspreventiveservicestaskforce.org/Home/GetFile/1/16473/rad-induced-breastcan-es/pdf)
14. Trentham-Dietz and colleagues (2021). *PLOS Computational Biology*, doi:10.1371/journal.pcbi.1009020. [Article](https://journals.plos.org/ploscompbiol/article?id=10.1371/journal.pcbi.1009020)
15. Sprague and colleagues (2014), doi:10.1093/jnci/dju255. Background on density prevalence. [PDF](https://rgangnon.org/publication/sprague-2014/sprague-2014.pdf)
16. Alagoz and colleagues (2026), doi:10.1001/jamanetworkopen.2025.52944. Background on absolute risk. [Article](https://pmc.ncbi.nlm.nih.gov/articles/PMC12820738/)
17. Hillis. *Statistics in Medicine*, doi:10.1002/sim.6816. Proper binormal curves. [Article](https://pmc.ncbi.nlm.nih.gov/articles/PMC5570585/)
18. Gneiting and Vogel. *Machine Learning*, doi:10.1007/s10994-021-06115-2. Beta curves. [Article](https://link.springer.com/article/10.1007/s10994-021-06115-2)
19. Sewak and Hothorn. Transformation models for ROC analysis. [arXiv:2208.03679](https://arxiv.org/abs/2208.03679)
