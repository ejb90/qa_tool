"""Edit shared regression policies and preserve evaluated comparisons."""

from __future__ import annotations

import hashlib
from dataclasses import asdict
from typing import Any

import pandas as pd
import streamlit as st
from packaging.version import Version

from qa_tool.core.archive import create_comparison_archive
from qa_tool.core.comparisons import build_collection_metric_deltas
from qa_tool.core.gates import GatePolicy, evaluate_gate, gate_evaluation_junit, parse_gate_policy
from qa_tool.core.policies import gate_policy_toml, policy_files, read_policy_revision, save_policy_revision
from qa_tool.webapp.exports import select_archive_formats, show_archive_download
from qa_tool.webapp.heatmaps import show_regression_heatmap
from qa_tool.webapp.views.compare_collection import collection_parameter_columns, select_collection_runs


def policy_editor_rows(metrics: list[str], policy: GatePolicy | None = None) -> pd.DataFrame:
    """Include every available parameter and retain unavailable rules from loaded policies."""
    rules = dict(policy.metrics) if policy else {}
    rows = []
    for metric in dict.fromkeys([*metrics, *rules]):
        rule = rules.get(metric)
        rows.append(
            {
                "metric": metric,
                "enabled": rule is not None,
                "direction": rule.direction if rule else "increase",
                "absolute_tolerance": rule.absolute_tolerance if rule else None,
                "percentage_tolerance": rule.percentage_tolerance if rule else None,
            }
        )
    frame = pd.DataFrame(rows)
    if not frame.empty:
        for field in ("absolute_tolerance", "percentage_tolerance"):
            frame[field] = pd.to_numeric(frame[field], errors="coerce").astype(float)
    return frame


def policy_from_editor(rows: pd.DataFrame, unmatched_models: str) -> GatePolicy:
    """Validate enabled parameter rows using the same rules as the CLI."""
    metrics = {}
    for row in rows.to_dict("records"):
        if not row["enabled"]:
            continue
        rule = {"direction": row["direction"]}
        for field in ("absolute_tolerance", "percentage_tolerance"):
            if row[field] is not None and not pd.isna(row[field]):
                rule[field] = row[field]
        metrics[row["metric"]] = rule
    return parse_gate_policy({"schema_version": 1, "gate": {"unmatched_models": unmatched_models}, "metrics": metrics})


def show_regression_policies(
    filtered: pd.DataFrame, settings: dict[str, Any], metrics: list[str], *, complete_selection: bool = True
) -> None:
    """Edit, save, preview, and archive per-parameter regression rules."""
    st.subheader("Regression Policies")
    st.caption(
        "Enable each parameter to check, choose which change is a regression, and enter one or both tolerances. "
        "When both are set, the larger allowance applies. Blank tolerances are disabled; zero is a strict limit."
    )
    root = settings.get("policies", {}).get("save_path", "qa_tool_policies")
    try:
        files = policy_files(root)
    except OSError as error:
        st.error(f"Could not list shared policies: {error}")
        files = []
    chosen = st.selectbox("Load policy revision", ["New policy", *[path.name for path in files]], key="policy_revision")
    if st.session_state.get("_policy_loaded") != chosen:
        try:
            loaded = None if chosen == "New policy" else read_policy_revision(root, chosen)
        except (OSError, ValueError) as error:
            st.error(f"Could not load policy: {error}")
            return
        st.session_state["_policy_loaded"] = chosen
        st.session_state["_policy_model"] = loaded
    loaded = st.session_state.get("_policy_model")
    rows = policy_editor_rows(metrics, loaded)
    if rows.empty:
        st.info("No numeric parameters are available.")
        return
    edited = st.data_editor(
        rows,
        hide_index=True,
        disabled=["metric"],
        num_rows="fixed",
        key=f"policy_editor_{chosen}",
        column_config={
            "metric": st.column_config.TextColumn("Parameter"),
            "enabled": st.column_config.CheckboxColumn("Check"),
            "direction": st.column_config.SelectboxColumn(
                "Regression direction", options=["increase", "decrease", "either"], required=True
            ),
            "absolute_tolerance": st.column_config.NumberColumn("Absolute tolerance", min_value=0.0, format="%.8g"),
            "percentage_tolerance": st.column_config.NumberColumn(
                "Percentage tolerance (%)", min_value=0.0, format="%.8g"
            ),
        },
        use_container_width=True,
    )
    unmatched = st.selectbox(
        "Models present on only one side",
        ["fail", "ignore"],
        index=1 if loaded and loaded.unmatched_models == "ignore" else 0,
        key=f"policy_unmatched_{chosen}",
    )
    try:
        policy = policy_from_editor(edited, unmatched)
    except ValueError as error:
        st.info(f"Policy needs attention: {error}")
        return
    source = gate_policy_toml(policy)
    st.success("Policy is valid.")
    with st.expander("Policy TOML"):
        st.code(source, language="toml")
    st.download_button("Download policy TOML", source, file_name="regression-policy.toml", mime="application/toml")
    name = st.text_input("Policy name", value=chosen.split("--")[0] if chosen != "New policy" else "regression-policy")
    st.caption("Saved revisions are shared with all dashboard users. Saving creates a new revision.")
    if st.button("Save policy revision"):
        try:
            path = save_policy_revision(root, name, policy)
        except (OSError, ValueError) as error:
            st.error(f"Could not save policy: {error}")
        else:
            st.success(f"Saved policy revision `{path.name}`.")

    st.subheader("Preview regression results")
    if not complete_selection:
        st.warning(
            "Narrow the shared filters below the analytical row limit before evaluating. "
            "Regression results require the complete selection."
        )
        return
    missing = sorted(set(policy.metric_names) - set(metrics))
    if missing:
        st.warning("Policy parameters unavailable in this database: " + ", ".join(missing))
        return
    if filtered.empty:
        st.info("No runs match the current filters.")
        return
    mode = st.radio("Compare", ["Versions", "Collections"], horizontal=True)
    if mode == "Versions":
        versions = sorted(filtered["version"].dropna().unique(), key=Version)
        if len(versions) < 2:
            st.info("At least two versions are needed for a comparison.")
            return
        base_label = st.selectbox("Base version", versions, key="policy_base_version")
        test_label = st.selectbox("Test version", versions, index=1, key="policy_test_version")
        if base_label == test_label:
            st.info("Choose two different versions.")
            return
        base_runs = filtered[filtered["version"] == base_label]
        test_runs = filtered[filtered["version"] == test_label]
        parameters = {"base_version": base_label, "test_version": test_label}
    else:
        columns = collection_parameter_columns(filtered, metrics)
        if not columns:
            st.info("No collection parameters are available.")
            return
        field = st.selectbox("Collection parameter", columns, key="policy_collection_field")
        match = st.selectbox(
            "Match", ["Exact values", "Starts with", "Contains", "Regex", "Non-empty"], key="policy_collection_match"
        )
        base_label, base_runs = select_collection_runs(filtered, field, "policy_base", "Base collection", match, 0)
        test_label, test_runs = select_collection_runs(filtered, field, "policy_test", "Test collection", match, 1)
        parameters = {"field": field, "match": match}
    if base_runs.empty or test_runs.empty:
        st.info("Both collections must contain runs.")
        return
    if base_label == test_label:
        st.info("Choose different collection names.")
        return
    comparison = build_collection_metric_deltas(base_runs, base_label, test_runs, test_label, policy.metric_names)
    try:
        evaluation = evaluate_gate(
            comparison,
            policy,
            base_models=set(base_runs["model"].dropna().astype(str)),
            test_models=set(test_runs["model"].dropna().astype(str)),
        )
    except ValueError as error:
        st.error(f"Cannot evaluate policy: {error}")
        show_regression_heatmap(base_runs, test_runs, policy, "policy_regression_heatmap")
        return
    st.caption(
        f"Base: {len(base_runs):,} runs; test: {len(test_runs):,} runs. Preview updates with your rules and selection."
    )
    message = f"{evaluation.status.upper()}: {evaluation.passed} passed, {evaluation.failed} failed."
    (st.success if evaluation.status == "passed" else st.error)(message)
    st.dataframe(
        pd.DataFrame([asdict(result) for result in evaluation.results]), hide_index=True, use_container_width=True
    )
    junit = gate_evaluation_junit(evaluation)
    st.download_button("Download results JUnit XML", junit, file_name="regression.xml", mime="application/xml")
    formats = select_archive_formats(settings, "policy_evidence")
    if formats is None:
        return
    selection = hashlib.sha256(
        (
            source
            + formats.archive_format
            + formats.data_format
            + mode
            + base_label
            + test_label
            + base_runs.to_json(orient="split", date_format="iso")
            + test_runs.to_json(orient="split", date_format="iso")
        ).encode()
    ).hexdigest()
    if st.button("Preserve evaluated comparison"):
        try:
            archive = create_comparison_archive(
                settings.get("archive", {}).get("save_path", "qa_tool_archive"),
                archive_format=formats.archive_format,
                data_format=formats.data_format,
                comparison_type="versions" if mode == "Versions" else "collections",
                base_label=base_label,
                test_label=test_label,
                base_runs=base_runs,
                test_runs=test_runs,
                comparison=comparison,
                metrics=policy.metric_names,
                parameters=parameters,
                gate_policy_text=source,
                gate_results_xml=junit,
                gate_summary={
                    "status": evaluation.status,
                    "evaluated": len(evaluation.results),
                    "passed": evaluation.passed,
                    "failed": evaluation.failed,
                    "failures": [
                        f"{r.model}/{r.metric}: {r.reason}" for r in evaluation.results if r.status == "failed"
                    ],
                },
            )
        except (OSError, ValueError) as error:
            st.error(f"Could not preserve comparison: {error}")
        else:
            st.session_state["_policy_evidence"] = (selection, archive)
    saved = st.session_state.get("_policy_evidence")
    if saved and saved[0] == selection:
        archive = saved[1]
        st.success(f"Preserved comparison `{archive.snapshot_id}` with its exact policy and results.")
        st.link_button("Open saved comparison", f"?view=saved_comparisons&comparison={archive.snapshot_id}")
        show_archive_download(archive, "evaluated_snapshot_download")

    show_regression_heatmap(base_runs, test_runs, policy, "policy_regression_heatmap")
