"""Concise offline presentation from compact numerical artifacts."""

from __future__ import annotations

import base64
import io
from importlib.resources import files
from pathlib import Path

from jinja2 import Environment, StrictUndefined, select_autoescape
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from riskonomix.report import axis_currency
from riskonomix.result_views import result_payload


def render_compact_report(bundle: str | Path) -> Path:
    from riskonomix.study import StudyResults

    result = StudyResults(Path(bundle))
    data = result_payload(result)
    tables, labels = data["tables"], data["labels"]
    dpi = data["settings"]["presentation"]["figure_dpi"]
    economics = data["settings"]["economics"]
    unit = axis_currency(economics)
    figures = []
    for name in ("cost_effectiveness", "ceac"):
        rows = tables.get("summary" if name == "cost_effectiveness" else "ceac", [])
        if not rows:
            continue
        fig = Figure(figsize=(7.2, 4.0), dpi=dpi, layout="constrained")
        FigureCanvasAgg(fig)
        ax = fig.subplots()
        for strategy, label in labels.items():
            selected = [r for r in rows if r["strategy"] == strategy]
            if name == "cost_effectiveness":
                ax.scatter(
                    [r["qaly"] for r in selected],
                    [r["cost"] for r in selected],
                    s=48,
                    label=label,
                )
                ax.set(
                    xlabel="Discounted QALYs per woman",
                    ylabel=f"Discounted cost per woman ({unit})",
                )
            else:
                ax.plot(
                    [r["wtp"] for r in selected],
                    [r["probability_best"] for r in selected],
                    label=label,
                )
                ax.set(
                    xlabel=f"Willingness to pay per QALY ({unit})",
                    ylabel="Chance of giving the most value",
                    ylim=(0, 1),
                )
        ax.spines[["top", "right"]].set_visible(False)
        ax.grid(alpha=0.15)
        ax.legend(frameon=False, fontsize=8)
        stream = io.BytesIO()
        fig.savefig(stream, format="png", dpi=dpi)
        figures.append(
            {
                "title": "Cost effectiveness"
                if name == "cost_effectiveness"
                else "Cost-effectiveness acceptability · price uncertainty",
                "image": base64.b64encode(stream.getvalue()).decode(),
            }
        )
        fig.clear()
    template = files("riskonomix").joinpath("templates/compact.html.j2").read_text()
    env = Environment(
        autoescape=select_autoescape(default=True), undefined=StrictUndefined
    )
    env.filters["number"] = lambda value: (
        "Unavailable" if value is None else f"{value:,.3f}"
    )
    content = env.from_string(template).render(**data, figures=figures)
    target = result.output_dir / "report.html"
    temp = target.with_suffix(".tmp")
    temp.write_text(content)
    temp.replace(target)
    return target
