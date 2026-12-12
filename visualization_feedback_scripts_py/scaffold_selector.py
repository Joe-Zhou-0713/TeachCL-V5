"""Prepare grouped interaction counts and percentages for visualization."""

from visualization.percentage_chart import build_percentage_chart_data


def select_scaffold(coding_result):
    """Return stable-order category counts and percentages for the participant chart."""
    return {
        "visualization_type": "percentage_doughnut",
        "data": build_percentage_chart_data(coding_result),
    }
