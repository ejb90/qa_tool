"""QA dashboard module for views."""

from __future__ import annotations

from qa_tool.webapp.views.all_runs import show_all_runs
from qa_tool.webapp.views.compare_collection import show_compare_collection
from qa_tool.webapp.views.compare_run import show_compare_run
from qa_tool.webapp.views.compare_versions import show_version_comparison
from qa_tool.webapp.views.models import show_models_tab
from qa_tool.webapp.views.outliers import show_outlier_runs
from qa_tool.webapp.views.pie_charts import show_pie_charts
from qa_tool.webapp.views.regression_policies import show_regression_policies
from qa_tool.webapp.views.run_detail import show_run_detail
from qa_tool.webapp.views.saved_comparisons import show_saved_comparisons
from qa_tool.webapp.views.versions import show_versions_tab

__all__ = [
    "show_all_runs",
    "show_compare_collection",
    "show_compare_run",
    "show_models_tab",
    "show_outlier_runs",
    "show_pie_charts",
    "show_regression_policies",
    "show_run_detail",
    "show_saved_comparisons",
    "show_version_comparison",
    "show_versions_tab",
]
