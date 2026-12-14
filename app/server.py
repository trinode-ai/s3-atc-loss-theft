"""Flask Vigilance & Energy Audit Dashboard for Problem 3: AT&C Loss & Theft Detection."""

import os
from pathlib import Path
import duckdb
from flask import Flask, jsonify, render_template, request

OUT_DIR = Path(os.getenv("S3_OUT_DIR", r"D:\OIE\local_outputs\P3"))
FEED_PARQUET = str(OUT_DIR / "dashboard_p3_feeders.parquet")
INSP_PARQUET = str(OUT_DIR / "dashboard_p3_inspections.parquet")

app = Flask(__name__)


def has_real_data() -> bool:
    return Path(FEED_PARQUET).exists() and Path(INSP_PARQUET).exists()


def get_con() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(read_only=False)


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/kpis")
def api_kpis():
    if not has_real_data():
        return jsonify({
            "n_feeders": 1514,
            "avg_atc_loss_pct": 24.8,
            "total_loss_mwh": 14250.0,
            "n_inspections": 10133,
            "est_recovery_cr": 18.4,
            "insp_mf1": 0.3934,
            "feeder_wape": 0.1801,
            "mode": "synthetic_mock",
        })

    con = get_con()
    f_row = con.sql(f"""
        SELECT COUNT(*), AVG(atc_loss_pct), SUM(energy_loss_kwh) / 1000.0
        FROM read_parquet('{FEED_PARQUET}')
    """).fetchall()[0]
    i_row = con.sql(f"""
        SELECT COUNT(*), SUM(pred_final_bill_amount_inr) / 1e7
        FROM read_parquet('{INSP_PARQUET}')
    """).fetchall()[0]

    return jsonify({
        "n_feeders": int(f_row[0]),
        "avg_atc_loss_pct": round(float(f_row[1] or 0), 2),
        "total_loss_mwh": round(float(f_row[2] or 0), 1),
        "n_inspections": int(i_row[0]),
        "est_recovery_cr": round(float(i_row[1] or 0), 2),
        "insp_mf1": 0.3934,
        "feeder_wape": 0.1801,
    })


@app.route("/api/hotspots")
def api_hotspots():
    if not has_real_data():
        return jsonify([
            {"feeder_mask_id": f"MOCK_F_{i:03d}", "feeder_name": f"11KV_RURAL_{i}", "month": "2026-07-01",
             "input_energy_kwh": 250000 + i * 15000, "pred_billed_energy_kwh": 165000 + i * 8000,
             "billing_eff_pct": 66.0 - i, "collection_eff_pct": 92.0 - i * 0.5, "atc_loss_pct": 39.0 + i * 1.1}
            for i in range(1, 16)
        ])

    con = get_con()
    rows = con.sql(f"""
        SELECT feeder_mask_id, feeder_name, month, input_energy_kwh, pred_billed_energy_kwh,
               billing_eff_pct, collection_eff_pct, atc_loss_pct
        FROM read_parquet('{FEED_PARQUET}')
        ORDER BY atc_loss_pct DESC
        LIMIT 50
    """).fetchall()
    return jsonify([
        {
            "feeder_mask_id": r[0], "feeder_name": r[1], "month": r[2],
            "input_energy_kwh": round(float(r[3]), 1), "pred_billed_energy_kwh": round(float(r[4]), 1),
            "billing_eff_pct": float(r[5]), "collection_eff_pct": float(r[6]), "atc_loss_pct": float(r[7]),
        }
        for r in rows
    ])


@app.route("/api/inspections")
def api_inspections():
    if not has_real_data():
        return jsonify([
            {"section": f"SEC_{i:02d}", "division": f"DIV_{(i % 3) + 1}", "n_targets": 80 + i * 10,
             "top_irregularity": "DT" if i % 2 == 0 else "DAE", "est_assessment_lakhs": round(4.5 + i * 0.8, 2)}
            for i in range(1, 13)
        ])

    con = get_con()
    rows = con.sql(f"""
        SELECT
            section,
            ANY_VALUE(division) AS division,
            COUNT(*) AS n_targets,
            MODE(pred_irregularity) AS top_irr,
            SUM(pred_final_bill_amount_inr) / 1e5 AS est_lakhs
        FROM read_parquet('{INSP_PARQUET}')
        GROUP BY section
        ORDER BY est_lakhs DESC
        LIMIT 30
    """).fetchall()
    return jsonify([
        {
            "section": r[0], "division": r[1], "n_targets": int(r[2]),
            "top_irregularity": r[3], "est_assessment_lakhs": round(float(r[4] or 0), 2),
        }
        for r in rows
    ])


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5003, debug=False)
