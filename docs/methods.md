# Methods

Suppose a woman develops a tumor at 51. With screening every two years from age 50, her next mammogram is due at 52. With a three-year interval it is due at 53. In the meantime, symptoms might lead to a diagnosis. The extra year can change the size and stage at detection, the treatment she receives and the cost of her care.

Riskonomix uses discrete-event microsimulation to follow each woman under both schedules. The disease model draws primarily on the 2018 description of CISNET Model W [[1]](#references). The July 2013 Wisconsin profile [[2]](#references) supplies additional equations and historical parameters. The [input tables](#input-data) identify which release supplies each series.

- [Population and timing](#overview) · [Tumor onset](#tumor-onset) · [Growth and spread](#tumor-growth-and-spread)
- [Prediction scores](#prediction-scores) · [Screening schedules](#from-score-to-screening) · [Detection](#detection) · [Treatment and survival](#treatment-and-survival)
- [Costs and health](#costs-and-health) · [Comparing strategies](#comparing-strategies) · [Uncertainty](#uncertainty)
- [Scope](#scope) · [Input data](#input-data) · [References](#references)

## Overview

A strategy pairs a screening schedule with an optional risk model. Before applying any strategy, Riskonomix generates each woman's potential tumor history, breast density and time of death from other causes. Each strategy starts from that history with a fresh record of screening, diagnosis and treatment. A risk score affects the timing of screening. It cannot cause a tumor to appear.

When two strategies offer the same woman an exam at the same age, they use the same random draws for attendance and test results. Detection probabilities can still differ if the time since her last mammogram differs. Strategies that use the same model also share her score.

### Groups of simulated women

| Group | Default size | Used for |
|---|---|---|
| Evaluation | 100,000 (20 replications of 5,000) | All reported health and cost results |
| Calibration | 2,000 | Fit C-index models and set percentile cutoffs |
| Validation | 2,000 | Checking fitted C-index models on new women |

The table gives the research defaults. The local app evaluates 10,000 women. Only the evaluation group contributes to the reported health and economic outcomes. The counts exclude candidates who died or received a diagnosis before entry.

Riskonomix draws a calibration group for C-index fitting or whenever a strategy uses percentile cutoffs. It draws an independent validation group only for C-index models. Screening by age alone requires neither group. Separate samples provide the reference data for [mammography](#mammography) and [treatment](#cure).

### A simulated life

By default, simulation starts at age 20. Women alive and undiagnosed at 50 enter the comparison in January 2020. Some already have an undetected tumor. Costs and health accrue from entry until death or age 100. The last routine mammogram can fall on the 74th birthday. Diagnosis and treatment can still occur after screening ends.

The clinical cycle lasts six months. At each boundary the order matters.

1. End follow-up at the maximum age. Otherwise check for death from other causes.
2. If an exam is due, check attendance and the test result. A true positive leads directly to diagnosis and treatment, skipping the breast cancer death check at this boundary.
3. On all other paths, check for breast cancer death before symptoms. If the cancer is still undiagnosed, record the diagnosis at death without treatment or a new survival draw.
4. Check whether symptoms reveal any remaining undiagnosed tumor.
5. During the next six months, existing uncured disease progresses. A new onset enters at the end of the interval and first grows in the following interval.

Routine screening stops at diagnosis.

## Tumor onset

Published incidence describes when cancer would be *diagnosed* without screening. Tumors start earlier, so the model reads incidence $`L`$ years ahead. For a woman aged $`a`$ in calendar year $`y`$, the annual onset rate is

```math
r(a,y) = \frac{\mathrm{APC}(a+L,\,y+L)}{100\,000} \times \frac{\rho}{1-f}
```

- $`\mathrm{APC}`$ is no-screening incidence per 100,000 woman-years [[7]](#references), for ages 20–84 and years 1975–2010. Values are interpolated, and held at the nearest edge outside that range.
- $`L = 3`$ years is the lag from onset to clinical incidence. Riskonomix treats the reversed lag in the source equation as a typographical error.
- $`\rho = 0.90`$ scales incidence to onset of tumors that can progress.
- $`f = 0.42`$ is the share of tumors with limited malignant potential (LMP). Dividing by $`1-f`$ adds them to the total.

For a woman with breast density $`D_i(a)`$ at age $`a`$, the relative risk $`R`$ multiplies the onset rate to give

```math
\lambda_i(a,y) = r(a,y) \times R\bigl(a, D_i(a)\bigr)
```

The probability of onset over $`\Delta = 0.5`$ years is

```math
p_i(a,y) = 1 - \exp\bigl(-\lambda_i(a,y)\,\Delta\bigr)
```

A new tumor can start only when no earlier one is active. If an undetected tumor regresses, the woman can develop another.

### Breast density

At age 40 each woman draws a BI-RADS category from A to D. At ages 50 and 65 she either stays in that category or drops one level [[14]](#references). The model uses her current density for both onset and mammography. A change on her 50th birthday affects the exam that day and the following six months of onset risk.

The [age-specific proportions](../src/riskonomix/data/processed/cisnet/density_prevalence.csv) and [relative risks](../src/riskonomix/data/processed/cisnet/density_relative_risk.csv) come from Table 2 of the 2018 CISNET inputs [[3]](#references). The proportions in each age group sum to one after normalization. Given frequencies $`p`$ before a change and $`q`$ after it, the probability of dropping from category $`k`$ is

```math
t_k = \frac{\sum_{j<k}(q_j - p_j)}{p_k} \quad (k = B, C, D), \qquad t_A = 0
```

This reproduces the next age group's frequencies while allowing one-level drops only. The transition probabilities are derived by Riskonomix.

Riskonomix applies the published invasive cancer relative risks to all tumors, including LMP. Without rescaling, average onset shifts by 0.4% to 1.8% depending on age. The multiplier is one before age 40 and stays at the 65–74 value after age 74. Disabling density uses the population-average rate $`r(a,y)`$.

### Death from other causes

The [mortality table](../src/riskonomix/data/processed/cisnet/mortality.csv) gives the annual death probability $`q`$ by age and birth cohort [[8]](#references). Assuming a constant hazard within the year, the probability over $`\Delta`$ years is

```math
p_\Delta = 1 - (1-q)^{\Delta}, \qquad p_{0.5} = 1 - \sqrt{1-q}
```

Each woman has one age of death from other causes, shared by all strategies.

## Tumor growth and spread

At $`t`$ **months** after onset, the Gompertz curve gives the tumor diameter in centimeters.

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

Here $`b = (0.0058,\ 0.0053,\ 0.0002)`$. The equation integrates the nodal spread model in the July 2013 profile [[2]](#references). The profile leaves the time unit unspecified, so Riskonomix uses months to match the growth curve. The integral uses five-point Gauss–Legendre quadrature.

| Stage | Rule |
|---|---|
| In situ | No involved nodes, diameter below 0.95 cm |
| Localized | No involved nodes, diameter 0.95 cm or more |
| Regional | 1–4 involved nodes |
| Distant | 5 or more involved nodes |

## Prediction scores

By default, a *case* is a woman who develops a new tumor within ten years of entry, before death from another cause. A *control* reaches ten years without onset or dies of another cause first. A tumor that regressed before entry leaves a woman eligible for a later onset.

Riskonomix uses those outcomes and the model card to generate scores with the specified discrimination. Each woman keeps her entry score throughout follow-up. The score ranks women for screening. Its numerical value alone does not tell us her probability of cancer.

| Method | You supply | How scores are built |
|---|---|---|
| AUC | A target AUC | Directly, from an assumed ROC shape |
| C-index | A target Harrell C-index | By fitting the strength of the onset-time signal |
| ROC curve | Points on a curve | Directly, from the curve |
| Empirical | Scores of cases and controls | By sampling your scores |

For the AUC and supplied ROC methods, two cases have the same score distribution whether onset is in the first or last year. For the C-index method, earlier onset gives a larger signal on average. An AUC of 0.75 and a C-index of 0.75 therefore describe different comparisons.

### AUC

The area under the receiver operating characteristic curve (AUC) measures how often a randomly chosen case ranks above a randomly chosen control, with half credit for ties. The default model uses Gaussian scores with common standard deviation $`\sigma`$. Write $`Y=1`$ for cases and $`Y=0`$ for controls. With noise $`\varepsilon \sim N(\mu,\sigma^2)`$ (default $`\mu=0,\ \sigma=1`$),

```math
Z = b\left(Y - \tfrac{1}{2}\right) + \varepsilon, \qquad
\mathrm{AUC} = \Phi\left(\frac{b}{\sqrt{2}\,\sigma}\right)
```

The card supplies the target AUC. Riskonomix computes the separation $`b`$ directly using the standard normal quantile function $`\Phi^{-1}`$.

```math
b = \sqrt{2}\,\sigma\,\Phi^{-1}(\mathrm{AUC})
```

For example, an AUC of 0.75 with $`\sigma = 1`$ gives $`b \approx 0.954`$. This is a population calculation. The AUC in a finite evaluation group will vary around the target, and Riskonomix leaves the separation fixed.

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
| Proper binormal | Likelihood-ratio ranking with controls $`\chi^2_1(\theta)`$ and cases $`\lambda\chi^2_1(\lambda\theta)`$, solved for $`\lambda`$ | Noncentrality $`\theta`$ (default 1) and wider or narrower cases |

For example, take the two proper binormal curves with AUC 0.75 and $`\theta = 1`$. Set each score cutoff so that 5% of controls fall above it. The proportion of cases above the cutoff is about 12.3% for the narrower case distribution and 37.6% for the wider one. These percentages describe the risk scores before screening. Mammography has its own [sensitivity and specificity](#mammography).

Beta and proper binormal need an AUC of at least 0.5. The unequal binormal can dip below the chance line near one end. See Hillis [[17]](#references), Gneiting and Vogel [[18]](#references), and Sewak and Hothorn [[19]](#references).

All families share the same control distribution, a normal with mean $`\mu - b/2`$ and SD $`\sigma`$, where $`\mu`$ is the noise mean and $`b`$ is the equal-binormal separation. With $`Q_0`$ the control quantile function, case quantiles are

```math
Q_1(v) = Q_0\bigl(1 - R^{-1}(1-v)\bigr)
```

### C-index

The C-index asks whether women whose cancer starts earlier get higher scores. For onset in cycle $`k_i`$ of $`K`$ half-year cycles, the signal $`g_i`$ and score $`Z_i`$ are

```math
g_i = \frac{K+1-k_i}{K+1}, \qquad Z_i = b\,g_i + \varepsilon_i, \qquad \varepsilon_i \sim N(\mu,\sigma^2)
```

Women without an observed onset have $`g_i = 0`$. At $`b = 0`$ the score is pure noise. How much a larger $`b`$ improves the ranking depends on the observed onset and censoring times. Riskonomix holds the calibration histories and noise fixed and bisects the interval from 0 to 128. The fit must reach the target within 0.002 in at most 64 iterations or preparation stops. The independent validation group receives the fitted coefficient unchanged.

**Harrell's C-index** [[9]](#references) uses comparable pairs. For observed time $`u_i`$ capped at the horizon and onset indicator $`\delta_i`$, the set of pairs is

```math
\Omega = \bigl\{(i,j) : \delta_i = 1 \text{ and } [\,u_i < u_j \text{ or } (u_i = u_j \text{ and } \delta_j = 0)\,]\bigr\}
```

```math
\hat{C} = \frac{1}{|\Omega|}\sum_{(i,j)\in\Omega} \left[I(Z_i - Z_j > \tau) + \tfrac{1}{2}\,I(|Z_i - Z_j| \le \tau)\right]
```

Here $`I(\cdot)`$ is 1 when the condition holds and 0 otherwise. Scores within $`\tau = 10^{-8}`$ count as ties. Death from another cause is censoring. AUC uses the same half credit for exact ties ($`\tau = 0`$), over all case–control pairs [[10]](#references).

For $`\sigma = 1`$, averaging over the noise gives the probability of ranking a pair correctly and the expected C-index over $`M`$ comparable pairs. The fit uses the observed scores.

```math
P(Z_i > Z_j) = \Phi\left(\frac{b(g_i-g_j)}{\sqrt{2}}\right), \qquad
C_{\text{expected}}(b) = \frac{1}{M}\sum_{\text{pairs}} \Phi\left(\frac{b(g_i-g_j)}{\sqrt{2}}\right)
```

For a validation interval, Riskonomix resamples the validation women with replacement 500 times and takes the 2.5th and 97.5th percentiles of the C-index estimates. The calculation uses NumPy grouped cumulative counts, including each woman's bootstrap multiplicity. Resampling leaves her score fixed.

### Supplied ROC curve

Riskonomix joins consecutive points $`(x_j,y_j)`$ on the supplied ROC curve from (0,0) to (1,1) with straight lines. The interval boundaries $`c_j`$ and probabilities for controls $`w_{0j}`$ and cases $`w_{1j}`$ are

```math
c_j = 1 - \frac{x_j + y_j}{2}, \qquad w_{0j} = x_j - x_{j-1}, \qquad w_{1j} = y_j - y_{j-1}
```

Scores are uniform within each interval. The resulting population curve is exactly the one supplied, with area

```math
A = \sum_{j=1}^{J} (x_j - x_{j-1})\,\frac{y_j + y_{j-1}}{2}
```

A curve specifies rates at successive thresholds. It cannot recover the original numerical score cutoffs.

### Empirical scores

Each woman draws from the supplied scores for her outcome. If score $`j`$ occurs $`n_j`$ times, its sampling probability is proportional to $`n_j`$. With age and density sampling, only records in the matching density category contribute. For age $`a`$, record age $`a_j`$ and bandwidth $`h`$ in years, the probability becomes

```math
w_j=n_j\exp\left[-\frac{(a_j-a)^2}{2h^2}\right],\qquad P(j)=\frac{w_j}{\sum_k w_k}
```

An empty outcome and density group stops preparation. Weighting by age and density can change the AUC relative to the pooled file.

### Women outside the accuracy calculation

An undetected tumor at entry is called *occult*. These women still receive a score and count toward screening percentiles, but the tumor is already present, so they are outside the incident-onset accuracy calculation. Each method makes an explicit assumption about their scores before rescaling.

| Method | Score for a woman with an undetected tumor at entry |
|---|---|
| C-index | Noise only, $`b\,g_i = 0`$ |
| AUC | Gaussian noise, centered midway between the two means for the equal binormal family |
| AUC (optional) | $`(1-w)\,Q_0(v) + w\,Q_1(v)`$ using the same percentile $`v`$ in both distributions, with $`w = 0.5`$ by default |
| ROC curve | Uniform between 0 and 1 |
| Empirical | Equal mix of case and control scores |

If follow-up ends before the prediction horizon without an event or competing death, the C-index treats that observation as censored and the AUC excludes it. The default follow-up extends beyond the prediction horizon.

### Score scales

The chosen distribution of control scores can be uniform, normal, log-normal, logit-normal or a mixture of up to four logit-normals. With original control CDF $`G_0`$ and chosen CDF $`F_0`$, the transformed score is

```math
S = F_0^{-1}\bigl(G_0(Z)\bigr), \qquad
F_0(s) = \sum_{k=1}^{K} w_k\,\Phi\left(\frac{\mathrm{logit}(s)-\mu_k}{\sigma_k}\right) \text{ for a mixture}
```

A strictly increasing transformation preserves ranking and AUC. For a supplied ROC curve, a vertical segment creates a range of case scores with the same control percentile. Transforming those scores creates ties and can change time-based concordance. The case distribution follows $`F_1(s) = 1 - R(1 - F_0(s))`$ with the corresponding jumps. Finite ties stay together. A transformation that produces an infinite score stops preparation.

### Age and density allocation

Optional allocation reassigns the existing scores according to entry age $`a_i`$, density $`D_i`$ and independent noise. Each woman receives an ordering value

```math
h_i = \beta_{\text{age}}(a_i - a_{\text{ref}}) + \delta(D_i), \qquad
\eta_i = b\,g_i + h_i + \sigma_{\text{ordering}}\,\varepsilon_i, \quad \varepsilon_i \sim N(0,1)
```

For AUC, ROC and pooled empirical models, the ordering omits $`b\,g_i`$. Reassigning scores within cases and within controls preserves the AUC. For C-index models, the ordering spans all eligible women. Riskonomix tunes the ordering coefficient on the calibration group and separately within each evaluation replication. Independent validation uses the calibration coefficient unchanged. Because everyone enters at the same age, the age term is constant within a group.

## From score to screening

A risk-based schedule assigns a screening interval to each of two to six bands. The research baseline uses three.

| Score | Screening |
|---|---|
| Below the 80th percentile | Every 3 years |
| 80th to below the 95th | Every 2 years |
| 95th and above | Every year |

- **Percentile cutoffs** come from each model's calibration scores. The quantile $`p`$ of $`n`$ sorted native scores sits at position $`(n-1)p`$, counting from zero, with linear interpolation. The score transformation also applies to these cutoffs, which stay fixed for follow-up.
- **Hard cutoffs** are fixed score values that you supply.
- With cutoffs $`q_1 < \dots < q_{k-1}`$, a score belongs to band $`1 + \sum_j I(s \ge q_j)`$. A score equal to a cutoff goes to the more intensive band.

A strategy without a risk model screens everyone at one interval, two years by default.

## Detection

### Mammography

Attendance is a separate draw at each scheduled exam. The default attendance probability is one. At an attended exam, sensitivity gives the probability of finding an existing tumor. In the absence of a tumor the probability of a false positive is one minus specificity. Both are probabilities per exam.

For digital mammography, sensitivity is zero at diameters up to 0.2 cm, 0.99 at 5 cm and 1 at 8 cm. The four interior knots at 0.5, 0.75, 1.5 and 2 cm use a logistic curve with nonnegative slope.

```math
q(d) = \min\left(0.99, \frac{1}{1 + \exp[-(\alpha+\beta\log d)]}\right),\qquad \beta\geq 0
```

Between successive knots $`(d_0,q_0)`$ and $`(d_1,q_1)`$, starting at 0.5 cm, sensitivity is linear in diameter.

```math
q(d) = q_0 + \frac{d - d_0}{d_1 - d_0}(q_1 - q_0)
```

Between 0.2 and 0.5 cm, excluding 0.2, sensitivity takes the 0.5 cm value. The default fit uses 32 curves for two age groups (50–64 and 65+), four density categories and four intervals since the last attended exam. With density disabled, the model uses 16 curves for four age groups (25–39, 40–49, 50–64 and 65+) and the same four intervals.

For each curve, the two parameters minimize the squared differences between simulated and published sensitivities for invasive and in situ cancer [[11]](#references). Both cancer types use the same curve.

```math
J(\alpha,\beta) = \sum_{c\,\in\,\{\text{invasive},\ \text{in situ}\}}
       \left[\hat{s}_c(\alpha,\beta) - s_c^{\text{source}}\right]^2
```

The denominator counts cancers diagnosed from the exam date up to, but excluding, the first anniversary. The numerator counts those detected by that exam. On the six-month grid this window includes the exam and the following six-month boundary. A new attended exam owns diagnoses on its date. Age and density are those at the exam.

The fit uses 10,000 weighted histories, including women who develop a new tumor after an earlier one regresses. Another 10,000 histories provide an independent check. The report flags differences above two percentage points. An undefined sensitivity or failed fit stops preparation. A converged fit can still miss a target.

Specificity comes from the same source, by age, density and time since the last exam. Gaps up to 1.5 years use annual values, up to 2.5 biennial, up to 4 triennial, and longer gaps count as a first exam. A false positive leads to immediate workup, with a biopsy in 10.6% of cases.

A historical film option uses the 1984 and 2000 Model W curves, blended by year, with separate curves below and above age 50.

### Symptoms

Symptoms can lead to diagnosis between screens and after screening ends. The [annual detection probabilities](../src/riskonomix/data/processed/cisnet/symptoms.csv) come from the July 2013 profile [[2]](#references). Riskonomix interpolates by diameter in centimeters, blends the 1990 and 2000 curves by calendar year and converts the result to a six-month probability.

```math
\begin{aligned}
w &= \min\bigl(1, \max(0, (y-1990)/10)\bigr) \\
q(d,y) &= (1-w)\,q_{1990}(d) + w\,q_{2000}(d) \\
p_{\text{symptom}} &= 1 - \sqrt{1-q(d,y)}
\end{aligned}
```

For a 2 cm tumor in 2000 or later, the annual probability is 30%. The corresponding six-month probability is about 16.3%.

## Treatment and survival

### Subtype

At diagnosis the model assigns estrogen receptor (ER) and HER2 status using stage and route of detection [[5]](#references). It pools the source proportions over age and approximates the source stage from diameter and involved nodes. If a tumor reaches distant stage before diagnosis, the model assigns its subtype then using the clinical proportions and keeps it fixed.

| Involved nodes | Up to 2 cm | Over 2 to 5 cm | Over 5 cm |
|---|---|---|---|
| 0 | I | IIA | IIB |
| 1–3 | IIA | IIB | III/IV |
| 4 or more | III/IV | III/IV | III/IV |

In situ cancers use stage I. Screen-detected cancers, and symptomatic ones within 42 months of a screen, use the screen/interval proportions. Others use the clinical proportions.

### Treatment effects

The treatment scenario assumes full adherence to the most effective regimen for each stage and subtype. The hazard multipliers approximate the effects in Table 5 of the 2018 CISNET inputs [[3]](#references). They apply to cancer mortality only and stay constant across ages.

| Component | Multiplier | Applies to |
|---|---|---|
| Chemotherapy | 0.67 | Localized and regional |
| Hormonal therapy | 0.70 | ER-positive in situ, localized and regional |
| Trastuzumab | 0.78 | HER2-positive localized and regional |
| HER2 treatment | 0.80 | HER2-positive distant |

Effects combine by multiplication. For localized and regional disease this gives 0.670 (ER−/HER2−), 0.469 (ER+/HER2−), 0.523 (ER−/HER2+) and 0.366 (ER+/HER2+).

### Cure

Cure stops tumor progression and cancels breast cancer death. The woman's time of death from other causes stays fixed. To estimate cure probabilities, the model groups diagnoses by age, stage, diameter and subtype [[4]](#references).

Let $`C`$ be ten-year survival with cure and $`U`$ ten-year survival without cure. Both include mortality from other causes. For invasive cancers, $`B`$ is the published cancer survival multiplied by background survival. The model applies the combined treatment multiplier $`e`$ to the cancer component $`B/C`$ to obtain the treated target $`T`$.

```math
p_0 = \frac{B-U}{C-U}, \qquad T = C\left(\frac{B}{C}\right)^{e}, \qquad p_{\text{raw}} = \frac{T-U}{C-U}
```

Here $`p_0`$ is the baseline cure probability. For in situ cancers, $`B = 0.99\,C + 0.01\,U`$. Bounding the cure probability between 0 and 1 gives the achieved survival $`A`$ and residual

```math
p = \min\bigl(1, \max(0, p_{\text{raw}})\bigr), \qquad A = pC + (1-p)U, \qquad e_{\text{residual}} = A - T
```

The fit uses 4,000 independent unscreened reference tumors, weighted across possible onset ages. Only women who could receive treatment contribute to the fit. A diagnosis at death is counted separately and has zero chance of cure. For diagnosis weights $`w_j`$ summed within each reference tumor, the effective sample size is $`(\sum_j w_j)^2 / \sum_j w_j^2`$.

The saved tables distinguish a defined calculation, a probability at a boundary and a matched survival target. If $`C-U\leq 10^{-12}`$ or a group has no support, preparation stops. Otherwise the raw and applied probabilities and residual show whether the fit reached its target within $`10^{-8}`$.

### Death from breast cancer

The survival clock starts at **first distant progression**. Diagnosis can occur later without restarting the clock.

For each of four subtypes and two age groups at distant progression (under 50 and 50 or older), Riskonomix fits a Weibull mixture to 20 annual points on the published distant survival curve. The mixture separates an assumed long-term survivor fraction $`\pi`$ from the survival curve $`S`$ for uncured disease.

```math
S_{\mathrm{mixture}}(t) = \pi + (1-\pi)\,S(t),\qquad S(t) = \exp\left(-(t/\lambda)^k\right)
```

The fit minimizes the sum of squared errors over years 1–20. The fraction $`\pi`$ lies between zero and published survival at year 20. The model uses only the uncured component for the death draw. The original published curves remain the survival targets for [cure](#cure).

Between years $`j`$ and $`j+1`$, the model interpolates log survival with $`t = j+w`$ and $`S(0)=1`$. Beyond the last observation at $`K=20`$ years, it holds the final annual hazard constant.

```math
S(t) = \exp\bigl[(1-w)\log S(j) + w\log S(j+1)\bigr]
```

```math
h_K = -\log\frac{S(K)}{S(K-1)}, \qquad S(t) = S(K)\exp\bigl[-h_K(t-K)\bigr]
```

A single survival draw $`T_d`$ places death on a six-month boundary at least one cycle after first distant progression at age $`a_d`$.

```math
a_{\text{cancer death}} = a_d + \Delta \max\bigl(1, \lceil T_d/\Delta \rceil\bigr)
```

For a woman who survives $`t`$ years from distant progression to diagnosis, the cure calculation uses the conditional probability of surviving another $`h`$ years.

```math
\Pr(\text{alive after another } h \mid \text{alive at } t) = \frac{S(t+h)}{S(t)}
```

Survival tables use the 25–39 group for younger women and the 70+ group for older ones.

## Costs and health

### Costs

The model approximates a federal payer perspective in 2018 US dollars. Most prices come from Lowry and colleagues, Table 1 [[6]](#references). The cost of a risk assessment and the annual follow-up prices are illustrative. Each strategy pays for its risk assessment once at entry. An age-only strategy has no assessment charge.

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

A quality-adjusted life-year (QALY) weights time alive by health on a scale of 0 to 1. The [baseline utility](../src/riskonomix/data/processed/cisnet/baseline_utilities.csv) changes in steps at ages 40, 50, 60, 70 and 80 [[5]](#references). Below 40 the model uses the youngest available value. Screening, diagnostic workup and cancer reduce utility over the following periods [[6]](#references).

| Event | Reduction | Duration |
|---|---|---|
| Mammogram | 0.006 | 1 week |
| Diagnostic workup | 0.105 | 5 weeks |
| In situ or localized cancer | 0.10 | 2 years |
| Regional cancer | 0.25 | 2 years |
| Distant cancer | 0.40 | Until death |

Each reduction applies only while the woman is alive and the event's effect is still present. Overlapping effects add together. For age-specific utility $`u_0`$, cancer reduction $`d_c`$ and temporary reductions $`d_h`$, the model bounds the result between 0 and 1.

```math
u(t) = \min\Bigl(u_{\max},\ \max\bigl(u_{\min},\ u_0(a(t)) - d_c(t) - \textstyle\sum_h d_h(t)\bigr)\Bigr)
```

For example, a woman aged 55 in localized treatment has utility 0.837 − 0.10 = 0.737, so half a year gives 0.3685 QALYs before discounting.

### Discounting

The default annual discount rate is 3% for both costs and health. An amount $`x`$ at time $`t`$ years after entry is worth $`x / 1.03^t`$ at entry. Events use the time they occur. Ongoing costs and health use the midpoint $`m_j`$ of interval $`[t_j, t_{j+1}]`$, with no further half-cycle adjustment. For health discount rate $`r_h`$,

```math
\mathrm{LY} = \sum_j \frac{t_{j+1}-t_j}{(1+r_h)^{m_j}}, \qquad
Q = \sum_j \frac{\int_{t_j}^{t_{j+1}} u(t)\,dt}{(1+r_h)^{m_j}}
```

For cost discount rate $`r_c`$, event quantities $`v_k`$ at price $`c_k`$ and annual prices $`f_j`$ over durations $`\ell_j`$, the total discounted cost is

```math
\mathrm{Cost} = \sum_k \frac{v_k c_k}{(1+r_c)^{t_k}} + \sum_j \frac{f_j \ell_j}{(1+r_c)^{m_j}}
```

## Comparing strategies

Riskonomix averages outcomes $`x_{irs}`$ for women $`i`$ within each replication $`r`$, then averages across the $`R`$ replications. It compares strategy $`s`$ with the reference $`s_0`$ within each replication.

```math
\bar{x}_{rs} = \frac{1}{n_r}\sum_i x_{irs}, \qquad
\bar{x}_s = \frac{1}{R}\sum_r \bar{x}_{rs}, \qquad
\Delta x_{rs} = \bar{x}_{rs} - \bar{x}_{rs_0}
```

The incremental cost-effectiveness ratio (ICER) divides the change in cost by the change in QALYs. Net monetary benefit (NMB) values each QALY at the willingness to pay $`\lambda`$ and subtracts costs.

```math
\mathrm{ICER} = \frac{\Delta C}{\Delta Q}, \qquad \mathrm{NMB}_s(\lambda) = \lambda Q_s - C_s
```

For example, a strategy that costs 1,000 USD more and adds 0.02 QALYs has an ICER of 50,000 USD per QALY. At a willingness to pay of 100,000 USD, its incremental NMB is 1,000 USD.

| Compared with the reference | Result |
|---|---|
| More QALYs, same or lower cost | Dominant |
| Fewer QALYs, same or higher cost | Dominated |
| More QALYs, higher cost | Cost per QALY gained |
| Fewer QALYs, lower cost | Savings per QALY lost |
| Same QALYs | Compare costs directly because the ratio is undefined |

The **efficiency frontier** keeps the strategies that no other strategy, or combination of strategies, beats. Its ICERs compare each strategy with the next cheaper one on the frontier.

## Uncertainty

### Simulation precision

The Monte Carlo standard error (MCSE) measures how precisely the simulation estimates a difference. For paired replication differences $`d_r`$ with mean $`\bar{d}`$, the model uses a Student's $`t`$ interval.

```math
s_d^2 = \frac{1}{R-1}\sum_r (d_r-\bar{d})^2, \qquad
\mathrm{MCSE} = \frac{s_d}{\sqrt{R}}, \qquad
\mathrm{CI}_{1-\alpha} = \bar{d} \pm t_{1-\alpha/2,\,R-1}\,\mathrm{MCSE}
```

At least two replications are needed for an interval. These intervals reflect the number of simulated women, with all inputs held fixed.

### Price uncertainty

The price analysis reuses the same clinical outcomes for every draw. It varies mammography and risk assessment prices, sharing each pair of multipliers across strategies. Each multiplier $`M`$ is log-normal with mean one and standard deviation $`v`$ (0.20 for screening and 0.40 for risk assessment).

```math
\sigma_{\log}^2 = \log(1+v^2), \qquad \mu_{\log} = -\frac{\sigma_{\log}^2}{2}, \qquad
M = \exp(\mu_{\log} + \sigma_{\log} X), \quad X \sim N(0,1)
```

The cost-effectiveness acceptability curve (CEAC) shows how often a strategy has the highest NMB in $`D`$ price draws. Strategies tied for the highest value in draw $`d`$ form the set $`W_d`$ and share credit equally.

```math
\mathrm{CEAC}_s(\lambda) = \frac{1}{D}\sum_{d=1}^{D} \frac{I(s \in W_d)}{|W_d|}
```

The strategy with the highest average NMB can differ from the one that wins most often. The research default is 200 price draws. The browser example uses 500. Each draw contributes to every willingness-to-pay value. The default grid has 2,001 points from 0 to 200,000 USD and always includes the thresholds in the summary tables.

### Sensitivity scenarios

Each scenario changes one assumption or a related group of assumptions and reruns the comparison. Percentages in the table are relative to the baseline value.

| Area | What changes | Values |
|---|---|---|
| Disease | Growth mean, growth variance, LMP share | 80%, 120% |
| Disease | LMP duration | 50%, 150% |
| Treatment | Each of the four effects, and all together | 80%, 120% |
| Quality of life | Screening loss, workup loss | 0%, 50% |
| Quality of life | Screening and workup losses together | 0% |
| Quality of life | All cancer losses together | 80%, 120% |
| Accuracy | Each risk model except the reference | −0.05, +0.05 |

The default changes produce 25 alternatives plus two per eligible nonreference risk model. A change in accuracy applies to the target AUC, Harrell C-index or area under a supplied ROC curve. Empirical score files stay fixed. Four optional stress scenarios vary disease, treatment, quality of life and accuracy together. The ranges describe assumptions chosen for exploration.

For a supplied ROC curve, Riskonomix inserts a midpoint in every segment and transforms all points. It solves for $`p`$ to reach the requested area.

```math
\mathrm{FPR}' = \mathrm{FPR}^{p}, \qquad \mathrm{TPR}' = 1 - (1-\mathrm{TPR})^{p}
```

## Scope

Routine screening ends at diagnosis. Follow-up covers treatment, costs and survival, with no recurrence or second primary cancer. The model does not estimate overdiagnosis.

The available modalities are digital 2D mammography and historical film. The tomosynthesis tables below are for reference only. Scores stay fixed at entry. The density model uses age alone, without BMI, family history or race.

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

The following tables are archived for reference. Simulations use only the inputs above.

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
