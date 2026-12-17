"""Flask Backend for Trinode-AI Smart AT&C Loss Intelligence & Theft Detection Platform.

Preserves backward-compatible endpoints (/api/kpis, /api/hotspots, /api/inspections)
and adds modular analytics, explainability, revenue simulation, model evaluation,
data quality, audit logging, and CSV/Excel/Print-PDF report exports.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from flask import Flask, Response, jsonify, render_template, request

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from data_service import DataService  # noqa: E402
from inference_service import InferenceService  # noqa: E402

def _resolve_out_dir() -> Path:
    env_val = os.getenv("S3_OUT_DIR")
    if env_val:
        return Path(env_val)
    for cand in [APP_DIR.parent / "local_outputs", Path(r"D:\OIE\local_outputs\P3")]:
        if cand.exists():
            return cand
    return APP_DIR.parent / "local_outputs"


OUT_DIR = _resolve_out_dir()
service = DataService(OUT_DIR)
inference = InferenceService(OUT_DIR)

app = Flask(__name__, template_folder="templates", static_folder="static")


def _int_arg(name: str, default: int, min_val: int = 1, max_val: int = 500) -> int:
    try:
        v = int(request.args.get(name, default))
        return max(min_val, min(v, max_val))
    except Exception:
        return default


def _float_arg(name: str, default: float, min_val: float = 0.0, max_val: float = 1e9) -> float:
    try:
        v = float(request.args.get(name, default))
        return max(min_val, min(v, max_val))
    except Exception:
        return default


# ---------------------------------------------------------------------------
# Entry & Health Check Routes
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/healthz")
def healthz():
    return jsonify({"status": "ok", "data_available": service.has_real_data()}), 200


# ---------------------------------------------------------------------------
# Backward-Compatible Legacy Endpoints (Preserved)
# ---------------------------------------------------------------------------
@app.route("/api/kpis")
def api_kpis():
    ov = service.get_overview()
    k = ov["kpis"]
    return jsonify({
        "data_available": k["data_available"],
        "n_feeders": k["total_feeder_months"] or 0,
        "unique_feeders": k["total_feeders_analysed"] or 0,
        "avg_atc_loss_pct": k["avg_atc_loss_pct"],
        "total_loss_mwh": k["total_energy_loss_mwh"],
        "n_inspections": k["total_inspections"] or 0,
        "est_recovery_cr": k["total_predicted_assessment_cr"],
        "potential_recoverable_cr": k["potential_recoverable_cr"],
        "insp_mf1": k["insp_macro_f1"],
        "feeder_wape": k["feeder_wape"],
        "mode": "real" if k["data_available"] else "unavailable",
    })


@app.route("/api/hotspots")
def api_hotspots():
    res = service.get_hotspot_feeders(
        sort_by=request.args.get("sort_by", "atc_loss_pct"),
        circle=request.args.get("circle", ""),
        division=request.args.get("division", ""),
        month=request.args.get("month", ""),
        limit=_int_arg("limit", 50, 1, 200),
    )
    return jsonify(res["rows"])


@app.route("/api/inspections")
def api_inspections():
    res = service.get_hotspot_areas(
        level="section",
        limit=_int_arg("limit", 30, 1, 200),
    )
    return jsonify([
        {
            "section": r["area_name"],
            "division": r["parent_division"],
            "n_targets": r["n_targets"],
            "top_irregularity": r["top_irregularity"],
            "est_assessment_lakhs": r["expected_assessment_lakhs"],
        }
        for r in res["rows"]
    ])


# ---------------------------------------------------------------------------
# Platform Overview & Global Filters
# ---------------------------------------------------------------------------
@app.route("/api/overview")
def api_overview():
    recovery_rate = _float_arg("recovery_rate", 0.45, 0.05, 1.0)
    return jsonify(service.get_overview(recovery_rate=recovery_rate))


@app.route("/api/filters")
def api_filters():
    return jsonify(service.get_filter_options())


# ---------------------------------------------------------------------------
# Module 1: Feeder Energy & Revenue Audit
# ---------------------------------------------------------------------------
@app.route("/api/feeders")
def api_feeders():
    return jsonify(service.query_feeders(
        search=request.args.get("search", ""),
        month=request.args.get("month", ""),
        circle=request.args.get("circle", ""),
        division=request.args.get("division", ""),
        sort_by=request.args.get("sort_by", "atc_loss_pct"),
        sort_dir=request.args.get("sort_dir", "desc"),
        page=_int_arg("page", 1, 1, 10000),
        page_size=_int_arg("page_size", 25, 5, 200),
    ))


@app.route("/api/feeders/<path:feeder_mask_id>")
def api_feeder_detail(feeder_mask_id: str):
    detail = service.get_feeder_detail(feeder_mask_id)
    if not detail.get("found") and detail.get("data_available"):
        return jsonify(detail), 404
    return jsonify(detail)


# ---------------------------------------------------------------------------
# Module 2: Inspection & Assessment Intelligence
# ---------------------------------------------------------------------------
@app.route("/api/inspections/list")
def api_inspections_list():
    return jsonify(service.query_inspections(
        search=request.args.get("search", ""),
        month=request.args.get("month", ""),
        circle=request.args.get("circle", ""),
        division=request.args.get("division", ""),
        sub_division=request.args.get("sub_division", ""),
        section=request.args.get("section", ""),
        irregularity=request.args.get("irregularity", ""),
        sort_by=request.args.get("sort_by", "pred_final_bill_amount_inr"),
        sort_dir=request.args.get("sort_dir", "desc"),
        page=_int_arg("page", 1, 1, 10000),
        page_size=_int_arg("page_size", 25, 5, 200),
    ))


@app.route("/api/inspections/analytics")
def api_inspections_analytics():
    return jsonify(service.get_inspection_analytics(
        circle=request.args.get("circle", ""),
        division=request.args.get("division", ""),
        section=request.args.get("section", ""),
        month=request.args.get("month", ""),
    ))


# ---------------------------------------------------------------------------
# Module 3: Hotspot Ranking & Explainability
# ---------------------------------------------------------------------------
@app.route("/api/hotspots/feeders")
def api_hotspot_feeders():
    return jsonify(service.get_hotspot_feeders(
        sort_by=request.args.get("sort_by", "atc_loss_pct"),
        circle=request.args.get("circle", ""),
        division=request.args.get("division", ""),
        month=request.args.get("month", ""),
        limit=_int_arg("limit", 50, 1, 250),
    ))


@app.route("/api/hotspots/areas")
def api_hotspot_areas():
    return jsonify(service.get_hotspot_areas(
        level=request.args.get("level", "section"),
        recovery_rate=_float_arg("recovery_rate", 0.45, 0.05, 1.0),
        limit=_int_arg("limit", 40, 1, 250),
    ))


# ---------------------------------------------------------------------------
# Module 3C / 5: Inspection Prioritization & Revenue Simulator
# ---------------------------------------------------------------------------
@app.route("/api/simulator/revenue", methods=["POST"])
def api_simulator_revenue():
    body = request.get_json(silent=True) or {}
    budget = int(max(1, min(int(body.get("budget_inspections", 100)), 20000)))
    rec_rate = float(max(0.05, min(float(body.get("recovery_rate", 0.45)), 1.0)))
    cost = float(max(0.0, float(body.get("cost_per_inspection_inr", 2500.0))))
    strategy = str(body.get("strategy", "highest_expected_assessment"))
    division = str(body.get("division", ""))
    return jsonify(service.simulate_inspection_budget(
        budget_inspections=budget,
        recovery_rate=rec_rate,
        cost_per_inspection_inr=cost,
        strategy=strategy,
        division=division,
    ))


# ---------------------------------------------------------------------------
# Module 7: Model Performance & Responsible AI
# ---------------------------------------------------------------------------
@app.route("/api/model/performance")
def api_model_performance():
    return jsonify(service.get_model_performance())


# ---------------------------------------------------------------------------
# Module 8: Data Management, Quality & Audit Logs
# ---------------------------------------------------------------------------
@app.route("/api/data/status")
def api_data_status():
    return jsonify(service.get_data_status())


@app.route("/api/data/refresh", methods=["POST"])
def api_data_refresh():
    inference.refresh()
    return jsonify(service.refresh())


# ---------------------------------------------------------------------------
# Live Custom Input Prediction Endpoints (Real Trained Models)
# ---------------------------------------------------------------------------
@app.route("/api/predict/status")
def api_predict_status():
    return jsonify(inference.status())


@app.route("/api/predict/feeder", methods=["POST"])
def api_predict_feeder():
    body = request.get_json(silent=True) or {}
    res = inference.predict_feeder(body)
    service.log_audit("live_predict_feeder", {
        "feeder_name": body.get("feeder_name"),
        "input_energy_kwh": body.get("input_energy_kwh"),
        "atc_loss_pct": res.get("prediction", {}).get("atc_loss_pct"),
    })
    return jsonify(res)


@app.route("/api/predict/inspection", methods=["POST"])
def api_predict_inspection():
    body = request.get_json(silent=True) or {}
    res = inference.predict_inspection(body)
    service.log_audit("live_predict_inspection", {
        "division": body.get("division"),
        "section": body.get("section"),
        "pred_irregularity": res.get("prediction", {}).get("pred_irregularity"),
    })
    return jsonify(res)


# ---------------------------------------------------------------------------
# Module 4: Aggregated Audit Reports (Read-Only · No Bulk Data Extraction)
# ---------------------------------------------------------------------------
ALLOWED_SUMMARY_REPORTS = {
    "monthly_feeder_audit",
    "circle_atc",
    "division_atc",
    "subdivision_performance",
    "section_inspections",
    "top_15_feeders",
    "top_15_areas",
    "irregularity_distribution",
}


@app.route("/api/reports/summary")
def api_reports_summary():
    report_type = request.args.get("type", "monthly_feeder_audit")
    if report_type not in ALLOWED_SUMMARY_REPORTS:
        return jsonify({
            "data_available": False,
            "error": "Bulk data extraction is disabled for confidentiality.",
            "rows": [],
            "columns": [],
            "total": 0,
        }), 403
    filters = {
        "month": request.args.get("month", ""),
        "circle": request.args.get("circle", ""),
        "division": request.args.get("division", ""),
        "sub_division": request.args.get("sub_division", ""),
        "section": request.args.get("section", ""),
    }
    df, title = service.get_report_dataframe(report_type, **filters)
    if df is None:
        return jsonify({
            "data_available": False,
            "report_type": report_type,
            "title": title,
            "rows": [],
            "columns": [],
            "total": 0,
        })
    preview = df.head(50).where(df.head(50).notna(), None)
    return jsonify({
        "data_available": True,
        "report_type": report_type,
        "title": title,
        "columns": list(preview.columns),
        "rows": preview.to_dict(orient="records"),
        "total": int(len(df)),
        "filters": filters,
    })


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5003"))
    app.run(host="0.0.0.0", port=port, debug=False)
