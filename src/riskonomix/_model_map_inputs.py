"""Meaning and selection of processed scientific tables; no numerical rows copied."""

# Consumers, applicability, selection/lookup rule, raw source key(s).
INPUT_TABLES = {
    "apc": (
        ["onset", "cure_fit", "detection_fit"],
        "all modes",
        "Combined in-situ/invasive no-screening annual incidence. Bilinear age/year interpolation; hold ages 20/84 and years 1975/2010 outside the grid. Apply the forward onset lag and rate conversion separately.",
        ["data-di-comb.csv"],
    ),
    "mortality": (
        ["mortality", "cure_fit", "detection_fit"],
        "all modes",
        "Central annual other-cause probability per 100000; exact birth cohort and integer part of attained age. Missing cohort/age coverage fails; divide by 100000 and convert annual probability to half-year probability.",
        ["bcmort-other_cause.csv"],
    ),
    "screening": (
        ["detection"],
        "registry_2013_film only",
        "Film sensitivity by size, age <50/50+, and calendar 1984/2000. Linear size/calendar interpolation; hold calendar endpoints. Sensitivity zero at <=0.2 cm, constant between 0.2 and 0.5; no density effects.",
        ["screening.csv"],
    ),
    "symptoms": (
        ["detection", "population", "cure_fit", "detection_fit"],
        "all modes",
        "Annual symptomatic-detection probability by size and calendar 1990/2000, with linear interpolation and endpoint holds; convert to half-year probability. Independent of attendance and density.",
        ["symptoms.csv"],
    ),
    "specificity": (
        ["detection"],
        "registry_2013_film only",
        "Film specificity by lower age boundary and first/annual/biennial/triennial attended-screen history; no interpolation between age or history categories.",
        ["specificity.csv"],
    ),
    "subtypes": (
        ["treatment", "mortality", "cure_fit", "detection_fit"],
        "all modes",
        "Normalized joint ER/HER2 probabilities by AJCC stage proxy and screen/interval versus clinical diagnosis route. Age-pooled source transfer; hidden distant progression freezes clinical subtype if needed.",
        ["subtypes.csv"],
    ),
    "survival_er": (
        [],
        "preserved unused input",
        "ER-only workbook sheet retained at full precision; no runtime mechanism selects it. It is not the joint-subtype law used for cure or cancer death.",
        ["appendix_spreadsheet_online_supp.xls"],
    ),
    "survival_erher2": (
        ["mortality", "cure_fit", "detection_fit"],
        "all modes",
        "Joint subtype, stage, age band and size band select a 20-year survival curve. Log-linear interpolation between annual points, hold youngest/70+ age bands and continue last annual hazard beyond year 20.",
        ["appendix_spreadsheet_online_supp.xls"],
    ),
    "mammography_performance": (
        ["detection_fit", "detection"],
        "digital with density disabled; film rows preserved",
        "Population-average targets and specificity by modality, age and exam history. Digital fitting uses sensitivity targets; these are attributed exam outcomes, not size-specific sensitivity knots. Film specificity uses its separate table.",
        ["mammography_performance_cisnet_2018_table_3.csv"],
    ),
    "baseline_utilities": (
        ["health", "inputs"],
        "source reference for configurable baseline utilities",
        "Source age-band utilities validate/provide provenance for baseline defaults; valuation uses resolved economics.utility_ages/utility_values, so explicit study overrides remain assumptions. Below first age hold youngest utility.",
        ["baseline_utilities_cisnet_2024_table_a4.csv"],
    ),
    "density_prevalence": (
        ["density", "cure_fit", "detection_fit"],
        "density enabled",
        "Normalized 2018 prevalence at age groups 40-49,50-64,65+; derive stay/drop-one transitions that match these marginals. Source 65-74 group transferred to 65+.",
        ["density_cisnet_2018_table_2.csv"],
    ),
    "density_relative_risk": (
        ["onset", "cure_fit", "detection_fit"],
        "density enabled",
        "Age/density relative risk with population-average density as referent; use age bands 40/50/65, RR=1 before 40. Apply invasive-risk source to combined-onset rate as an acknowledged transfer.",
        ["density_cisnet_2018_table_2.csv"],
    ),
    "density_transitions": (
        ["density", "detection_fit"],
        "density enabled",
        "Derived transition probabilities at 50 and 65, allowing only stay or one-category decline. Reconciled with selected prevalence marginals; not claimed to reproduce an unpublished original Model W transition matrix.",
        ["density_cisnet_2018_table_2.csv"],
    ),
    "density_mammography": (
        ["detection_fit", "detection"],
        "density enabled and digital",
        "2016 collaboration sensitivity targets and specificity for ages 50-64/65+, A-D and first/annual/biennial/triennial history. Calibration fits size curves; specificity is selected directly. Unused source prevalence/biopsy percentages remain reference-only.",
        ["density_mammography_trentham_dietz_2016_appendix_3.csv"],
    ),
}

REFERENCE_DESCRIPTIONS = {
    "dm_dbt_sensitivity_bcsc_advance_2023_table_c2": "2023 BCSC ADVANCE shared DM/DBT sensitivity; missing first-screen 65+ and triennial values remain missing. Does not enable DBT.",
    "dm_dbt_performance_cisnet_2024_table_3": "2024 DM/DBT sensitivity and modality-specific false-positive percentages; distinct release, not merged with the 2023 source.",
    "historical_cure_probabilities_modelw_2013_table_5": "Historical ER-only cure probabilities, not replacements for current joint-subtype survival-to-cure preparation.",
    "density_mammography_trentham_dietz_2016_appendix_3": "Complete 2016 source table including unused prevalence, relative risks and biopsy percentages; selected performance columns also support the active density_mammography table.",
    "density_miglioretti_2016_appendix_2": "Alternative published density prevalence from a related study, not selected for the current age-only density mechanism.",
    "density_transitions_miglioretti_2016_appendix_2": "Alternative published transitions; original PDF has D-to-C .525 and D-to-D .475 at 50. Not the active derived transitions.",
    "density_mammography_cisnet_2015_table_2": "Earlier density-specific digital performance including younger ages; does not enable current density-specific screening below 50.",
    "density_prevalence_cisnet_2015_table_4": "Earlier five-year density prevalence groups; preserved separately from the selected 2018 release.",
}

# Column annotations shared only where the units/semantics are identical.
COLUMNS = {
    "age": ("years", "Attained age or transition age."),
    "age_lower": ("years", "Inclusive lower age-band boundary."),
    "year": ("calendar year", "Calendar lookup year."),
    "cohort": ("birth year", "Birth cohort used for background mortality."),
    "annual_rate_per_100000": (
        "cases per 100000 woman-years",
        "Annual incidence rate, not an annual probability.",
    ),
    "annual_probability_per_100000": (
        "annual probability times 100000",
        "Central annual other-cause death probability.",
    ),
    "annual_probability": (
        "probability per year",
        "Annual symptomatic-detection probability.",
    ),
    "probability": (
        "probability",
        "Probability of the event/category/transition identified by this table's keys.",
    ),
    "utility": ("utility weight", "General-health utility in this age band."),
    "density": (
        "category",
        "BI-RADS A-D (some reference transcriptions use lower-case letters).",
    ),
    "from_density": ("category", "Density category before transition."),
    "to_density": ("category", "Density category after transition."),
    "interval": ("category", "First/annual/biennial/triennial attended-exam history."),
    "relative_risk": (
        "ratio",
        "Density relative risk; referent and transfer documented at table level.",
    ),
    "prevalence": (
        "probability",
        "Published density prevalence; retained source precision/rounding.",
    ),
    "sensitivity_invasive": (
        "probability",
        "Cancer-attributed invasive sensitivity target.",
    ),
    "sensitivity_in_situ": (
        "probability",
        "Cancer-attributed in-situ/DCIS sensitivity target.",
    ),
    "specificity": (
        "probability",
        "Probability of negative examination without cancer.",
    ),
    "sensitivity": ("probability", "Cancer-attributed source sensitivity."),
    "sensitivity_percent": (
        "percent",
        "Source cancer-attributed sensitivity, not a fraction.",
    ),
    "dm_false_positive_recall_percent": (
        "percent",
        "Digital mammography false-positive recall percentage.",
    ),
    "dbt_false_positive_recall_percent": (
        "percent",
        "DBT false-positive recall percentage; reference only.",
    ),
    "biopsy_after_false_positive_percent": (
        "percent",
        "Source biopsy percentage, not the active configured biopsy probability.",
    ),
    "modality": ("category", "Film or digital modality."),
    "modality_scope": ("category", "Modalities covered by this reference release."),
    "population": ("category", "Source population stratum."),
    "age_group": (
        "age-band label in years",
        "Age stratum; lookup rules are table-specific.",
    ),
    "diameter_cm": (
        "cm or diameter interval",
        "Tumor-size knot or source interval; lookup conventions are table-specific.",
    ),
    "size_group": ("size-band label in cm", "Source diameter band: <2, 2-5, >5."),
    "stage": ("category", "Clinical stage."),
    "ajcc_group": ("category", "Source stage proxy I, IIA, IIB or III/IV."),
    "subtype": (
        "category",
        "Receptor status: ER-only or joint ER/HER2 according to the table.",
    ),
    "screen_interval_probability": (
        "probability",
        "Subtype probability conditional on screen/interval diagnosis and source stage group.",
    ),
    "clinical_probability": (
        "probability",
        "Subtype probability conditional on clinical diagnosis and source stage group.",
    ),
    "er": ("category", "ER status in historical cure reference."),
}
for _regimen in (
    "no_adjuvant",
    "tamoxifen_2y",
    "tamoxifen_5y",
    "chemotherapy",
    "tamoxifen_2y_chemotherapy",
    "tamoxifen_5y_chemotherapy",
):
    COLUMNS[_regimen] = (
        "probability",
        f"Historical cure probability for {_regimen}; not used by current cure fitting.",
    )
for _year in range(1, 21):
    COLUMNS[f"survival_year_{_year}"] = (
        "probability",
        f"Source conditional survival at elapsed year {_year}.",
    )
