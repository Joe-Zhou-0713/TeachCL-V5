"""Build a participant-facing percentage chart from teacher-turn codes."""

from io import BytesIO

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt


CATEGORIES = {
    "Task Setup (Neutral)": ("A1", "A2"),
    "Critical Engagement (Desired)": ("B2", "B3", "B4", "B5"),
    "Design Refinement (Desired)": ("B1", "C1"),
    "Off-task (Undesired)": ("D2",),
}

COLORS = ("#5B9BD5", "#70AD47", "#ED7D31", "#FFC000")


def build_percentage_chart_data(coding_result):
    """Count each recognized code at most once per teacher turn and calculate percentages."""
    code_to_category = {
        code: category
        for category, codes in CATEGORIES.items()
        for code in codes
    }
    counts = {category: 0 for category in CATEGORIES}

    for turn in (coding_result or {}).get("turns", []):
        if not isinstance(turn, dict):
            continue
        codes = turn.get("codes", [])
        if not isinstance(codes, (list, tuple, set)):
            continue
        for code in set(codes):
            category = code_to_category.get(code)
            if category:
                counts[category] += 1

    total = sum(counts.values())
    if total == 0:
        percentages = {category: 0 for category in CATEGORIES}
    else:
        # Round each share to the nearest integer, then correct the largest group
        # so the displayed percentages add up to exactly 100.
        percentages = {
            category: int((count * 100 / total) + 0.5)
            for category, count in counts.items()
        }
        largest = max(counts, key=counts.get)
        percentages[largest] += 100 - sum(percentages.values())

    return {"counts": counts, "percentages": percentages, "total": total}


def render_percentage_doughnut_chart(chart_data):
    """Render the four-category percentage chart to PNG bytes in memory."""
    if not chart_data or chart_data.get("total", 0) <= 0:
        return None

    counts = chart_data["counts"]
    percentages = chart_data["percentages"]
    labels = list(CATEGORIES)
    values = [counts[label] for label in labels]
    legend_labels = [
        f"{label}: {counts[label]} ({percentages[label]}%)"
        for label in labels
    ]

    fig, ax = plt.subplots(figsize=(8, 5.2), dpi=160)
    wedges, _ = ax.pie(
        values,
        startangle=90,
        counterclock=False,
        colors=COLORS,
        wedgeprops={"width": 0.34, "edgecolor": "white", "linewidth": 2},
    )
    ax.text(0, 0, "Collaboration\nprofile", ha="center", va="center", fontsize=12)
    ax.set_title("Your Collaboration Profile", fontsize=15, pad=18)
    ax.legend(
        wedges,
        legend_labels,
        loc="lower center",
        bbox_to_anchor=(0.5, -0.12),
        ncol=2,
        frameon=False,
        fontsize=9,
    )
    ax.set(aspect="equal")
    fig.tight_layout()

    image = BytesIO()
    fig.savefig(image, format="png", bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return image.getvalue()
