"""Modular data access, analytics, explainability, and audit logging service for Problem 3.

Strictly uses real Parquet/JSON artifacts from S3_OUT_DIR. Never fabricates data,
metrics, or SHAP values when artifacts are unavailable.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

try:
    import duckdb  # noqa: F401
    HAS_DUCKDB = True
except ImportError:
    HAS_DUCKDB = False

ALL_IRREGULARITY_CLASSES = ["DT", "DAE", "UUE", "FSMTR", "NOIRR"]

IRREGULARITY_DESCRIPTIONS = {
    "DT": "Direct Theft (Unauthorized tapping / bypassing meter)",
    "DAE": "Dishonest Abstraction of Energy (Meter tampering / load manipulation)",
    "UUE": "Unauthorized Use of Electricity (Sec. 126 tariff / category misuse)",
    "FSMTR": "Faulty / Suspected Meter (Metering anomaly requiring testing)",
    "NOIRR": "No Irregularity Found (Compliant installation)",
}

SHAP_FEATURE_LABELS = {
    "input_energy_kwh": "Monthly Input Energy (kWh)",
    "log_input_kwh": "Log Input Energy Scale",
    "inp_z_month": "Input Energy vs Monthly Grid Mean (Z-Score)",
    "feeder_inp_mean": "Feeder Average Monthly Input Energy",
    "feeder_inp_std": "Feeder Input Energy Volatility",
    "feeder_inp_rel": "Current Month vs Feeder Historical Mean",
    "circle_eff_prior": "Circle Historical Billing Efficiency Prior",
    "division_eff_prior": "Division Historical Billing Efficiency Prior",
    "s1_kwh_sum": "S1 15-Min Metered Energy Sum",
    "s1_kwh_mean": "S1 15-Min Mean Load",
    "s1_kwh_max": "S1 Peak 15-Min Load",
    "s1_kwh_std": "S1 Load Variability",
    "s1_zero_rate": "S1 Zero-Reading / Outage Interval Rate",
    "s1_peak_mean": "S1 Evening Peak (18:00-22:00) Load",
    "s1_kwh_exp_sum": "S1 Export Energy Sum",
    "s1_to_input_ratio": "S1 Metered vs Monthly Input Ratio",
    "s1_peak_to_mean": "Evening Peak-to-Mean Load Ratio",
    "month_num": "Calendar Month Seasonality",
    "feeder_prefix": "Feeder Code Prefix / Zone",
    "circle": "Administrative Circle",
    "division": "Administrative Division",
    "substation": "Feeding Substation",
    "section": "Electrical Section",
    "sub_division": "Sub-Division",
    "div_sec": "Division-Section Profile",
    "sec_day_insp": "Section Daily Inspection Density",
    "sec_mon_insp": "Section Monthly Inspection Density",
    "div_mon_insp": "Division Monthly Inspection Density",
    "consumer_insp_count": "Consumer Repeat Inspection Count",
}


def mask_id(val: Any) -> str:
    s = str(val or "").strip()
    if not s or s.startswith("***"):
        return s or "****"
    return f"***{s[-4:]}" if len(s) > 4 else "****"


def safe_float(val: Any, default: float | None = None) -> float | None:
    try:
        if val is None or (isinstance(val, float) and np.isnan(val)):
            return default
        return float(val)
    except Exception:
        return default


def parse_shap_json(raw: Any) -> list[dict[str, Any]]:
    if not raw or not isinstance(raw, str):
        return []
    try:
        items = json.loads(raw)
        if not isinstance(items, list):
            return []
        enriched = []
        for item in items:
            feat = str(item.get("feature", ""))
            label = SHAP_FEATURE_LABELS.get(feat, feat.replace("_", " ").title())
            if feat.startswith("fn_svd_"):
                label = f"Feeder Name Pattern Component #{feat.split('_')[-1]}"
            elif "_prior_" in feat:
                label = f"{feat.split('_')[0].title()} Historical Class Prior #{feat.split('_')[-1]}"
            enriched.append({
                "feature": feat,
                "label": label,
                "shap": round(float(item.get("shap", 0.0)), 5),
                "direction": "increases_efficiency" if float(item.get("shap", 0.0)) >= 0 else "reduces_efficiency",
            })
        return enriched
    except Exception:
        return []


class DataService:
    """Thread-safe lazy loader & analytics engine backed by S3_OUT_DIR artifacts."""

    def __init__(self, out_dir: Path | None = None) -> None:
        self.out_dir = out_dir or Path(os.getenv("S3_OUT_DIR", r"D:\OIE\local_outputs\P3"))
        self._feeders_df: pd.DataFrame | None = None
        self._inspections_df: pd.DataFrame | None = None
        self._eval_json: dict[str, Any] | None = None
        self._quality_json: dict[str, Any] | None = None
        self._last_loaded: str | None = None
        self._memory_audit_log: list[dict[str, Any]] = []

    @property
    def feed_path(self) -> Path:
        return self.out_dir / "dashboard_p3_feeders.parquet"

    @property
    def insp_path(self) -> Path:
        return self.out_dir / "dashboard_p3_inspections.parquet"

    @property
    def eval_path(self) -> Path:
        return self.out_dir / "model_evaluation.json"

    @property
    def quality_path(self) -> Path:
        return self.out_dir / "data_quality.json"

    @property
    def history_path(self) -> Path:
        return self.out_dir / "prediction_history.jsonl"

    @property
    def audit_path(self) -> Path:
        return self.out_dir / "audit_log.jsonl"

    def log_audit(self, action: str, details: dict[str, Any] | None = None) -> None:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "action": action,
            "details": details or {},
        }
        self._memory_audit_log.insert(0, entry)
        self._memory_audit_log = self._memory_audit_log[:200]
        try:
            if self.out_dir.exists():
                with self.audit_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, default=str) + "\n")
        except Exception:
            pass

    def get_audit_log(self, limit: int = 50) -> list[dict[str, Any]]:
        entries: list[dict[str, Any]] = []
        if self.audit_path.exists():
            try:
                lines = self.audit_path.read_text(encoding="utf-8").splitlines()
                for line in reversed(lines[-limit:]):
                    if line.strip():
                        entries.append(json.loads(line))
            except Exception:
                pass
        if not entries:
            entries = self._memory_audit_log[:limit]
        return entries

    def get_prediction_history(self, limit: int = 50) -> list[dict[str, Any]]:
        if not self.history_path.exists():
            return []
        entries: list[dict[str, Any]] = []
        try:
            lines = self.history_path.read_text(encoding="utf-8").splitlines()
            for line in reversed(lines[-limit:]):
                if line.strip():
                    entries.append(json.loads(line))
        except Exception:
            return []
        return entries

    def refresh(self) -> dict[str, Any]:
        self._feeders_df = None
        self._inspections_df = None
        self._eval_json = None
        self._quality_json = None
        self._last_loaded = datetime.now(timezone.utc).isoformat()
        f_ok = self.load_feeders() is not None
        i_ok = self.load_inspections() is not None
        e_ok = self.load_evaluation() is not None
        q_ok = self.load_quality() is not None
        self.log_audit("data_refresh", {
            "feeders_loaded": f_ok,
            "inspections_loaded": i_ok,
            "evaluation_loaded": e_ok,
            "quality_loaded": q_ok,
        })
        return {
            "refreshed_at": self._last_loaded,
            "feeders_available": f_ok,
            "inspections_available": i_ok,
            "evaluation_available": e_ok,
            "quality_available": q_ok,
        }

    def has_feeders(self) -> bool:
        return self.feed_path.exists()

    def has_inspections(self) -> bool:
        return self.insp_path.exists()

    def has_real_data(self) -> bool:
        return self.has_feeders() or self.has_inspections()

    def load_feeders(self) -> pd.DataFrame | None:
        if self._feeders_df is not None:
            return self._feeders_df
        if not self.feed_path.exists():
            return None
        df = pd.read_parquet(self.feed_path).copy()
        # Normalize & enforce consistent AT&C formulas safely without fabricating missing columns
        df["month"] = df["month"].astype(str)
        df["feeder_mask_id"] = df["feeder_mask_id"].astype(str)
        if "feeder_name" not in df.columns:
            df["feeder_name"] = df["feeder_mask_id"]
        else:
            df["feeder_name"] = df["feeder_name"].fillna(df["feeder_mask_id"]).astype(str)

        for col in ["circle", "division", "substation"]:
            if col not in df.columns:
                df[col] = "Unavailable"
            else:
                df[col] = df[col].fillna("UNMATCHED").astype(str)

        inp = np.maximum(pd.to_numeric(df["input_energy_kwh"], errors="coerce").fillna(0.0).values, 0.0)
        bill = np.maximum(pd.to_numeric(df["pred_billed_energy_kwh"], errors="coerce").fillna(0.0).values, 0.0)
        df["input_energy_kwh"] = np.round(inp, 2)
        df["pred_billed_energy_kwh"] = np.round(bill, 2)
        df["energy_loss_kwh"] = np.round(np.maximum(inp - bill, 0.0), 2)

        # Safe Billing Efficiency = Billed / Input
        be = np.where(inp > 0, bill / inp, 0.0)
        df["billing_eff_pct"] = np.round(be * 100.0, 2)
        df["billing_loss_pct"] = np.round(np.maximum(1.0 - be, 0.0) * 100.0, 2)

        # Collection Efficiency = Min(Collected / Billed, 1) * 100%
        has_rev = "pred_amount_billed_inr" in df.columns and "pred_amount_collected_inr" in df.columns
        if has_rev:
            ab = np.maximum(pd.to_numeric(df["pred_amount_billed_inr"], errors="coerce").fillna(0.0).values, 0.0)
            ac = np.maximum(pd.to_numeric(df["pred_amount_collected_inr"], errors="coerce").fillna(0.0).values, 0.0)
            ce = np.where(ab > 0, np.minimum(ac / ab, 1.0), 0.0)
            df["pred_amount_billed_inr"] = np.round(ab, 2)
            df["pred_amount_collected_inr"] = np.round(ac, 2)
            df["revenue_gap_inr"] = np.round(np.maximum(ab - ac, 0.0), 2)
            df["collection_eff_pct"] = np.round(ce * 100.0, 2)
        else:
            ce = np.clip(pd.to_numeric(df.get("collection_eff_pct", 0.0), errors="coerce").fillna(0.0).values / 100.0, 0.0, 1.0)
            df["collection_eff_pct"] = np.round(ce * 100.0, 2)
            df["pred_amount_billed_inr"] = np.nan
            df["pred_amount_collected_inr"] = np.nan
            df["revenue_gap_inr"] = np.nan

        df["collection_loss_pct"] = np.round(np.maximum(1.0 - ce, 0.0) * 100.0, 2)
        df["atc_loss_pct"] = np.round((1.0 - be * ce) * 100.0, 2)
        self._feeders_df = df
        self._last_loaded = datetime.now(timezone.utc).isoformat()
        return self._feeders_df

    def load_inspections(self) -> pd.DataFrame | None:
        if self._inspections_df is not None:
            return self._inspections_df
        if not self.insp_path.exists():
            return None
        df = pd.read_parquet(self.insp_path).copy()
        # Privacy enforcement: never keep unmasked consumer_id in memory/API
        if "consumer_id_masked" not in df.columns:
            if "consumer_id" in df.columns:
                df["consumer_id_masked"] = df["consumer_id"].map(mask_id)
            else:
                df["consumer_id_masked"] = "****"
        if "consumer_id" in df.columns:
            df = df.drop(columns=["consumer_id"])

        df["inspection_date"] = df["inspection_date"].astype(str)
        df["month_ym"] = df["inspection_date"].str.slice(0, 7)
        for col in ["circle_name", "division", "sub_division", "section"]:
            if col not in df.columns:
                df[col] = "Unavailable"
            else:
                df[col] = df[col].fillna("UNKNOWN").astype(str)

        df["pred_irregularity"] = df["pred_irregularity"].fillna("UNKNOWN").astype(str)
        df["pred_final_bill_amount_inr"] = np.round(
            np.maximum(pd.to_numeric(df["pred_final_bill_amount_inr"], errors="coerce").fillna(0.0), 0.0), 2
        )
        if "pred_confidence" not in df.columns:
            df["pred_confidence"] = np.nan
        else:
            df["pred_confidence"] = pd.to_numeric(df["pred_confidence"], errors="coerce")

        self._inspections_df = df
        self._last_loaded = datetime.now(timezone.utc).isoformat()
        return self._inspections_df

    def load_evaluation(self) -> dict[str, Any] | None:
        if self._eval_json is not None:
            return self._eval_json
        if not self.eval_path.exists():
            return None
        try:
            self._eval_json = json.loads(self.eval_path.read_text(encoding="utf-8"))
            return self._eval_json
        except Exception:
            return None

    def load_quality(self) -> dict[str, Any] | None:
        if self._quality_json is not None:
            return self._quality_json
        if not self.quality_path.exists():
            return None
        try:
            self._quality_json = json.loads(self.quality_path.read_text(encoding="utf-8"))
            return self._quality_json
        except Exception:
            return None

    # ------------------------------------------------------------------
    # Explainability Builders (Strictly Evidence-Backed)
    # ------------------------------------------------------------------
    def explain_feeder_row(self, row: pd.Series) -> dict[str, Any]:
        """Generate factual, data-backed explanation for a feeder's AT&C loss ranking."""
        be = float(row["billing_eff_pct"])
        ce = float(row["collection_eff_pct"])
        atc = float(row["atc_loss_pct"])
        inp = float(row["input_energy_kwh"])
        bill = float(row["pred_billed_energy_kwh"])
        loss_kwh = float(row["energy_loss_kwh"])
        ab = safe_float(row.get("pred_amount_billed_inr"))
        ac = safe_float(row.get("pred_amount_collected_inr"))
        rev_gap = safe_float(row.get("revenue_gap_inr"))

        billing_deficit = max(100.0 - be, 0.0)
        coll_deficit = max(100.0 - ce, 0.0)
        primary_driver = "Billing Loss (Unmetered / Energy Gap)" if billing_deficit >= coll_deficit else "Collection Loss (Arrears / Billing Realization)"

        reasons: list[str] = []
        if billing_deficit > 20.0:
            reasons.append(
                f"Substantial energy gap: predicted billed energy is {bill:,.0f} kWh against {inp:,.0f} kWh input "
                f"({loss_kwh:,.0f} kWh unbilled, {be:.1f}% billing efficiency)."
            )
        else:
            reasons.append(
                f"Billing efficiency is {be:.1f}% ({bill:,.0f} kWh billed vs {inp:,.0f} kWh input)."
            )

        if coll_deficit > 10.0:
            if ab is not None and ac is not None:
                reasons.append(
                    f"Elevated collection shortfall: predicted collection is ₹{ac:,.0f} against ₹{ab:,.0f} billed "
                    f"(₹{rev_gap:,.0f} revenue gap, {ce:.1f}% collection efficiency)."
                )
            else:
                reasons.append(f"Collection efficiency is depressed at {ce:.1f}%, amplifying AT&C loss.")
        elif ab is not None and ac is not None:
            reasons.append(
                f"Collection efficiency is {ce:.1f}% (₹{ac:,.0f} collected vs ₹{ab:,.0f} billed)."
            )

        s1_zero = safe_float(row.get("s1_zero_rate"))
        if s1_zero is not None and s1_zero >= 0.0:
            if s1_zero > 0.15:
                reasons.append(f"S1 15-min load survey shows {s1_zero * 100:.1f}% zero-reading intervals, suggesting meter outages or feeder downtime.")
            s1_ratio = safe_float(row.get("s1_to_input_ratio"))
            if s1_ratio is not None and s1_ratio > 0 and abs(1.0 - s1_ratio) > 0.25:
                reasons.append(f"S1 metered energy to monthly input ratio is {s1_ratio:.2f}x, indicating potential meter reconciliation discrepancy.")

        actions: list[str] = []
        if billing_deficit >= 25.0:
            actions.append("Conduct physical feeder energy audit, DT meter reconciliation, and targeted vigilance inspection along feeder route.")
        if coll_deficit >= 12.0:
            actions.append("Prioritize revenue collection drive, high-value arrear follow-up, and disconnection-notice verification.")
        if s1_zero is not None and s1_zero > 0.15:
            actions.append("Inspect feeder boundary meter health and AMR/MDM communication logs for missing 15-min intervals.")
        if not actions:
            actions.append("Maintain routine monthly energy accounting and monitor for efficiency drift.")

        shap_items = parse_shap_json(row.get("shap_top_features"))
        return {
            "primary_driver": primary_driver,
            "severity": "critical" if atc >= 35 else ("high" if atc >= 25 else ("elevated" if atc >= 15 else "normal")),
            "reasons": reasons,
            "corrective_actions": actions,
            "shap_available": len(shap_items) > 0,
            "shap_contributions": shap_items,
            "supporting_figures": {
                "input_energy_kwh": inp,
                "pred_billed_energy_kwh": bill,
                "energy_loss_kwh": loss_kwh,
                "billing_eff_pct": be,
                "collection_eff_pct": ce,
                "atc_loss_pct": atc,
                "pred_amount_billed_inr": ab,
                "pred_amount_collected_inr": ac,
                "revenue_gap_inr": rev_gap,
            },
        }

    def explain_area_row(
        self,
        level: str,
        name: str,
        n_targets: int,
        total_assessment: float,
        avg_assessment: float,
        top_irr: str,
        class_counts: dict[str, int],
        avg_conf: float | None,
        hist_stat: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Generate factual, data-backed 'WHY THIS IS FLAGGED' explanation for an area."""
        per_100 = (total_assessment / max(n_targets, 1)) * 100.0
        dt_dae = class_counts.get("DT", 0) + class_counts.get("DAE", 0)
        dt_dae_pct = 100.0 * dt_dae / max(n_targets, 1)

        reasons: list[str] = [
            f"{name} ({level}) has {n_targets:,} scheduled inspection records with ₹{total_assessment / 1e5:.2f} Lakhs "
            f"predicted total assessment (₹{per_100 / 1e5:.2f} Lakhs per 100 inspections)."
        ]
        if dt_dae > 0:
            reasons.append(
                f"Predicted irregularity mix is led by {top_irr}, with {dt_dae:,} cases ({dt_dae_pct:.1f}%) "
                f"predicted as high-severity DT/DAE."
            )
        else:
            reasons.append(f"Most frequent predicted class is {top_irr} across {n_targets:,} records.")

        if hist_stat:
            h_n = int(hist_stat.get("hist_inspections", 0))
            h_dt = float(hist_stat.get("hist_dt_share", 0.0)) * 100.0
            h_avg = float(hist_stat.get("hist_avg_assessment_inr", 0.0))
            reasons.append(
                f"Historical inspection records ({h_n:,} past inspections) show {h_dt:.1f}% DT findings "
                f"and ₹{h_avg:,.0f} average historical assessment."
            )

        if avg_conf is not None:
            conf_note = (
                "High average model confidence" if avg_conf >= 0.7
                else ("Moderate model confidence" if avg_conf >= 0.5 else "Lower confidence — prioritize human verification")
            )
            reasons.append(f"Average predicted class probability: {avg_conf * 100:.1f}% ({conf_note}).")

        return {
            "summary": reasons[0],
            "reasons": reasons,
            "avg_confidence": round(avg_conf, 4) if avg_conf is not None else None,
            "caution": "Historical inspection outcomes reflect targeted enforcement samples, not true area-wide theft prevalence. Human field verification is mandatory.",
        }

    # ------------------------------------------------------------------
    # Filter Options
    # ------------------------------------------------------------------
    def get_filter_options(self) -> dict[str, Any]:
        fdf = self.load_feeders()
        idf = self.load_inspections()
        return {
            "data_available": self.has_real_data(),
            "feeders_available": fdf is not None,
            "inspections_available": idf is not None,
            "feeder_months": sorted(fdf["month"].dropna().unique().tolist()) if fdf is not None else [],
            "feeder_circles": sorted([c for c in fdf["circle"].dropna().unique().tolist() if c != "Unavailable"]) if fdf is not None else [],
            "feeder_divisions": sorted([d for d in fdf["division"].dropna().unique().tolist() if d != "Unavailable"]) if fdf is not None else [],
            "inspection_months": sorted(idf["month_ym"].dropna().unique().tolist()) if idf is not None else [],
            "inspection_circles": sorted([c for c in idf["circle_name"].dropna().unique().tolist() if c != "Unavailable"]) if idf is not None else [],
            "inspection_divisions": sorted(idf["division"].dropna().unique().tolist()) if idf is not None else [],
            "inspection_sub_divisions": sorted([s for s in idf["sub_division"].dropna().unique().tolist() if s != "Unavailable"]) if idf is not None else [],
            "inspection_sections": sorted(idf["section"].dropna().unique().tolist()) if idf is not None else [],
            "irregularity_classes": ALL_IRREGULARITY_CLASSES,
        }

    # ------------------------------------------------------------------
    # Overview / Executive Home
    # ------------------------------------------------------------------
    def get_overview(self, recovery_rate: float = 0.45) -> dict[str, Any]:
        fdf = self.load_feeders()
        idf = self.load_inspections()
        ev = self.load_evaluation()
        dq = self.load_quality()

        kpis: dict[str, Any] = {
            "data_available": self.has_real_data(),
            "feeders_available": fdf is not None,
            "inspections_available": idf is not None,
            "total_feeders_analysed": int(fdf["feeder_mask_id"].nunique()) if fdf is not None else None,
            "total_feeder_months": int(len(fdf)) if fdf is not None else None,
            "avg_atc_loss_pct": round(float(fdf["atc_loss_pct"].mean()), 2) if fdf is not None and len(fdf) else None,
            "avg_billing_eff_pct": round(float(fdf["billing_eff_pct"].mean()), 2) if fdf is not None and len(fdf) else None,
            "avg_collection_eff_pct": round(float(fdf["collection_eff_pct"].mean()), 2) if fdf is not None and len(fdf) else None,
            "feeders_requiring_attention": int((fdf.groupby("feeder_mask_id")["atc_loss_pct"].mean() >= 25.0).sum()) if fdf is not None and len(fdf) else None,
            "critical_feeders_count": int((fdf.groupby("feeder_mask_id")["atc_loss_pct"].mean() >= 35.0).sum()) if fdf is not None and len(fdf) else None,
            "total_energy_loss_mwh": round(float(fdf["energy_loss_kwh"].sum() / 1000.0), 1) if fdf is not None and len(fdf) else None,
            "total_revenue_gap_cr": round(float(fdf["revenue_gap_inr"].sum() / 1e7), 2) if (fdf is not None and fdf["revenue_gap_inr"].notna().any()) else None,
            "total_inspections": int(len(idf)) if idf is not None else None,
            "total_predicted_assessment_cr": round(float(idf["pred_final_bill_amount_inr"].sum() / 1e7), 2) if idf is not None and len(idf) else None,
            "potential_recoverable_cr": round(float(idf["pred_final_bill_amount_inr"].sum() * recovery_rate / 1e7), 2) if idf is not None and len(idf) else None,
            "recovery_rate_assumption_pct": round(recovery_rate * 100.0, 1),
            "high_priority_sections": None,
            "insp_macro_f1": ev.get("inspection", {}).get("macro_f1") if ev else None,
            "feeder_wape": ev.get("feeder", {}).get("wape") if ev else None,
        }

        monthly_trend: list[dict[str, Any]] = []
        top5_feeders: list[dict[str, Any]] = []
        alerts: list[dict[str, Any]] = []

        if fdf is not None and len(fdf):
            mon = (
                fdf.groupby("month", as_index=False)
                .agg(
                    avg_atc_loss_pct=("atc_loss_pct", "mean"),
                    avg_billing_eff_pct=("billing_eff_pct", "mean"),
                    avg_collection_eff_pct=("collection_eff_pct", "mean"),
                    n_feeders=("feeder_mask_id", "count"),
                    energy_loss_mwh=("energy_loss_kwh", lambda s: float(s.sum()) / 1000.0),
                )
                .sort_values("month")
                .round(2)
            )
            monthly_trend = mon.to_dict(orient="records")

            top5_df = fdf.sort_values("atc_loss_pct", ascending=False).head(5)
            for _, r in top5_df.iterrows():
                top5_feeders.append({
                    "feeder_mask_id": r["feeder_mask_id"],
                    "feeder_name": r["feeder_name"],
                    "month": r["month"],
                    "division": r["division"],
                    "billing_eff_pct": float(r["billing_eff_pct"]),
                    "collection_eff_pct": float(r["collection_eff_pct"]),
                    "atc_loss_pct": float(r["atc_loss_pct"]),
                    "energy_loss_kwh": float(r["energy_loss_kwh"]),
                    "revenue_gap_inr": safe_float(r.get("revenue_gap_inr")),
                })

            crit_n = int((fdf["atc_loss_pct"] >= 35.0).sum())
            if crit_n > 0:
                alerts.append({
                    "severity": "critical",
                    "category": "Feeder AT&C Loss",
                    "title": f"{crit_n:,} feeder-month records exceed 35% predicted AT&C loss",
                    "detail": f"Highest predicted feeder loss is {top5_feeders[0]['atc_loss_pct']:.1f}% on {top5_feeders[0]['feeder_name']}.",
                    "target_view": "hotspot-feeders",
                })

            low_ce = int((fdf["collection_eff_pct"] < 80.0).sum())
            if low_ce > 0:
                alerts.append({
                    "severity": "warning",
                    "category": "Collection Efficiency",
                    "title": f"{low_ce:,} feeder-month records show collection efficiency below 80%",
                    "detail": "Separate collection drives from technical/billing loss audits for targeted revenue realization.",
                    "target_view": "feeder-collection",
                })

            if fdf["pred_amount_billed_inr"].isna().all():
                alerts.append({
                    "severity": "info",
                    "category": "Data Persistence",
                    "title": "Predicted revenue columns not yet present in feeder parquet",
                    "detail": "Re-run ml/04_train_v3.py to persist pred_amount_billed_inr, pred_amount_collected_inr, and TreeSHAP values.",
                    "target_view": "data-quality",
                })

        top5_sections: list[dict[str, Any]] = []
        if idf is not None and len(idf):
            sec = (
                idf.groupby("section", as_index=False)
                .agg(
                    division=("division", "first"),
                    n_targets=("pred_irregularity", "count"),
                    total_assessment_inr=("pred_final_bill_amount_inr", "sum"),
                    top_irregularity=("pred_irregularity", lambda s: s.mode().iloc[0] if len(s) else "UNKNOWN"),
                )
                .sort_values("total_assessment_inr", ascending=False)
            )
            sec["est_assessment_lakhs"] = np.round(sec["total_assessment_inr"] / 1e5, 2)
            sec["per_100_lakhs"] = np.round((sec["total_assessment_inr"] / np.maximum(sec["n_targets"], 1)) * 100.0 / 1e5, 2)
            kpis["high_priority_sections"] = int((sec["est_assessment_lakhs"] >= 5.0).sum())
            top5_sections = sec.head(5).to_dict(orient="records")

            if len(top5_sections):
                alerts.append({
                    "severity": "elevated",
                    "category": "Inspection Priority",
                    "title": f"Top vigilance section: {top5_sections[0]['section']} ({top5_sections[0]['division']})",
                    "detail": f"₹{top5_sections[0]['est_assessment_lakhs']:.2f} Lakhs estimated assessment across {top5_sections[0]['n_targets']} targets (top class: {top5_sections[0]['top_irregularity']}).",
                    "target_view": "hotspot-areas",
                })

        if not self.has_real_data():
            alerts.append({
                "severity": "warning",
                "category": "Data Unavailable",
                "title": f"Prediction artifacts not found in {self.out_dir}",
                "detail": "Run ml/03_train_v2.py and ml/04_train_v3.py (or set S3_OUT_DIR) to populate real predictions. No synthetic figures are fabricated.",
                "target_view": "data-overview",
            })
        elif dq is None or ev is None:
            alerts.append({
                "severity": "info",
                "category": "Evaluation Artifacts",
                "title": "Model evaluation or data quality JSON not yet generated",
                "detail": "Re-run ml/03_train_v2.py and ml/04_train_v3.py to export real validation metrics, confusion matrix, and TreeSHAP values.",
                "target_view": "model-accuracy",
            })

        return {
            "kpis": kpis,
            "monthly_trend": monthly_trend,
            "top5_feeders": top5_feeders,
            "top5_sections": top5_sections,
            "alerts": alerts,
            "out_dir": str(self.out_dir),
            "last_loaded": self._last_loaded,
        }

    # ------------------------------------------------------------------
    # Module 1: Feeder Energy Audit
    # ------------------------------------------------------------------
    def query_feeders(
        self,
        search: str = "",
        month: str = "",
        circle: str = "",
        division: str = "",
        sort_by: str = "atc_loss_pct",
        sort_dir: str = "desc",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        fdf = self.load_feeders()
        if fdf is None:
            return {"data_available": False, "rows": [], "total": 0, "page": page, "page_size": page_size, "summary": None}

        df = fdf
        if month:
            df = df[df["month"] == month]
        if circle:
            df = df[df["circle"] == circle]
        if division:
            df = df[df["division"] == division]
        if search:
            q = search.strip().lower()
            mask = (
                df["feeder_mask_id"].str.lower().str.contains(q, na=False)
                | df["feeder_name"].str.lower().str.contains(q, na=False)
                | df["division"].str.lower().str.contains(q, na=False)
                | df["circle"].str.lower().str.contains(q, na=False)
            )
            df = df[mask]

        allowed_sorts = {
            "atc_loss_pct", "billing_eff_pct", "collection_eff_pct",
            "input_energy_kwh", "pred_billed_energy_kwh", "energy_loss_kwh",
            "pred_amount_billed_inr", "pred_amount_collected_inr", "revenue_gap_inr",
            "month", "feeder_name", "feeder_mask_id",
        }
        col = sort_by if sort_by in allowed_sorts else "atc_loss_pct"
        asc = sort_dir.lower() == "asc"
        df = df.sort_values(col, ascending=asc, na_position="last")

        total = int(len(df))
        start = max(0, (page - 1) * page_size)
        page_df = df.iloc[start : start + page_size]

        rows = []
        for _, r in page_df.iterrows():
            atc = float(r["atc_loss_pct"])
            rows.append({
                "feeder_mask_id": r["feeder_mask_id"],
                "feeder_name": r["feeder_name"],
                "month": r["month"],
                "circle": r["circle"],
                "division": r["division"],
                "substation": r["substation"],
                "input_energy_kwh": float(r["input_energy_kwh"]),
                "pred_billed_energy_kwh": float(r["pred_billed_energy_kwh"]),
                "energy_loss_kwh": float(r["energy_loss_kwh"]),
                "pred_amount_billed_inr": safe_float(r.get("pred_amount_billed_inr")),
                "pred_amount_collected_inr": safe_float(r.get("pred_amount_collected_inr")),
                "revenue_gap_inr": safe_float(r.get("revenue_gap_inr")),
                "billing_eff_pct": float(r["billing_eff_pct"]),
                "collection_eff_pct": float(r["collection_eff_pct"]),
                "billing_loss_pct": float(r["billing_loss_pct"]),
                "collection_loss_pct": float(r["collection_loss_pct"]),
                "atc_loss_pct": atc,
                "status": "critical" if atc >= 35 else ("high" if atc >= 25 else ("elevated" if atc >= 15 else "normal")),
            })

        summary = {
            "total_records": total,
            "unique_feeders": int(df["feeder_mask_id"].nunique()) if total else 0,
            "total_input_mwh": round(float(df["input_energy_kwh"].sum() / 1000.0), 2) if total else 0.0,
            "total_billed_mwh": round(float(df["pred_billed_energy_kwh"].sum() / 1000.0), 2) if total else 0.0,
            "total_loss_mwh": round(float(df["energy_loss_kwh"].sum() / 1000.0), 2) if total else 0.0,
            "avg_billing_eff_pct": round(float(df["billing_eff_pct"].mean()), 2) if total else None,
            "avg_collection_eff_pct": round(float(df["collection_eff_pct"].mean()), 2) if total else None,
            "avg_atc_loss_pct": round(float(df["atc_loss_pct"].mean()), 2) if total else None,
            "total_billed_inr": round(float(df["pred_amount_billed_inr"].sum()), 2) if (total and df["pred_amount_billed_inr"].notna().any()) else None,
            "total_collected_inr": round(float(df["pred_amount_collected_inr"].sum()), 2) if (total and df["pred_amount_collected_inr"].notna().any()) else None,
            "total_revenue_gap_inr": round(float(df["revenue_gap_inr"].sum()), 2) if (total and df["revenue_gap_inr"].notna().any()) else None,
            "abnormal_energy_gap_count": int((df["billing_eff_pct"] < 65.0).sum()) if total else 0,
        }

        ev = self.load_evaluation()
        historical_monthly = ev.get("feeder", {}).get("historical_monthly", []) if ev else []

        return {
            "data_available": True,
            "rows": rows,
            "total": total,
            "page": page,
            "page_size": page_size,
            "summary": summary,
            "historical_monthly": historical_monthly,
        }

    def get_feeder_detail(self, feeder_mask_id: str) -> dict[str, Any]:
        fdf = self.load_feeders()
        if fdf is None:
            return {"data_available": False, "found": False}
        sub = fdf[fdf["feeder_mask_id"] == feeder_mask_id].sort_values("month")
        if sub.empty:
            return {"data_available": True, "found": False}

        latest = sub.iloc[-1]
        worst = sub.sort_values("atc_loss_pct", ascending=False).iloc[0]
        explanation = self.explain_feeder_row(worst)

        # Rank among all feeders by mean AT&C loss
        ranks = fdf.groupby("feeder_mask_id")["atc_loss_pct"].mean().sort_values(ascending=False)
        rank_pos = int(ranks.index.get_loc(feeder_mask_id)) + 1 if feeder_mask_id in ranks.index else None

        monthly_rows = []
        for _, r in sub.iterrows():
            monthly_rows.append({
                "month": r["month"],
                "input_energy_kwh": float(r["input_energy_kwh"]),
                "pred_billed_energy_kwh": float(r["pred_billed_energy_kwh"]),
                "energy_loss_kwh": float(r["energy_loss_kwh"]),
                "pred_amount_billed_inr": safe_float(r.get("pred_amount_billed_inr")),
                "pred_amount_collected_inr": safe_float(r.get("pred_amount_collected_inr")),
                "revenue_gap_inr": safe_float(r.get("revenue_gap_inr")),
                "billing_eff_pct": float(r["billing_eff_pct"]),
                "collection_eff_pct": float(r["collection_eff_pct"]),
                "atc_loss_pct": float(r["atc_loss_pct"]),
            })

        return {
            "data_available": True,
            "found": True,
            "feeder_mask_id": feeder_mask_id,
            "feeder_name": str(latest["feeder_name"]),
            "circle": str(latest["circle"]),
            "division": str(latest["division"]),
            "substation": str(latest["substation"]),
            "rank": rank_pos,
            "total_feeders": int(len(ranks)),
            "summary": {
                "months_observed": int(len(sub)),
                "avg_atc_loss_pct": round(float(sub["atc_loss_pct"].mean()), 2),
                "max_atc_loss_pct": round(float(sub["atc_loss_pct"].max()), 2),
                "avg_billing_eff_pct": round(float(sub["billing_eff_pct"].mean()), 2),
                "avg_collection_eff_pct": round(float(sub["collection_eff_pct"].mean()), 2),
                "total_input_kwh": round(float(sub["input_energy_kwh"].sum()), 2),
                "total_billed_kwh": round(float(sub["pred_billed_energy_kwh"].sum()), 2),
                "total_energy_loss_kwh": round(float(sub["energy_loss_kwh"].sum()), 2),
                "total_billed_inr": round(float(sub["pred_amount_billed_inr"].sum()), 2) if sub["pred_amount_billed_inr"].notna().any() else None,
                "total_collected_inr": round(float(sub["pred_amount_collected_inr"].sum()), 2) if sub["pred_amount_collected_inr"].notna().any() else None,
                "total_revenue_gap_inr": round(float(sub["revenue_gap_inr"].sum()), 2) if sub["revenue_gap_inr"].notna().any() else None,
            },
            "monthly": monthly_rows,
            "explainability": explanation,
        }

    # ------------------------------------------------------------------
    # Module 2: Inspection & Assessment Intelligence
    # ------------------------------------------------------------------
    def query_inspections(
        self,
        search: str = "",
        month: str = "",
        circle: str = "",
        division: str = "",
        sub_division: str = "",
        section: str = "",
        irregularity: str = "",
        sort_by: str = "pred_final_bill_amount_inr",
        sort_dir: str = "desc",
        page: int = 1,
        page_size: int = 25,
    ) -> dict[str, Any]:
        idf = self.load_inspections()
        if idf is None:
            return {"data_available": False, "rows": [], "total": 0, "page": page, "page_size": page_size}

        df = idf
        if month:
            df = df[df["month_ym"] == month]
        if circle:
            df = df[df["circle_name"] == circle]
        if division:
            df = df[df["division"] == division]
        if sub_division:
            df = df[df["sub_division"] == sub_division]
        if section:
            df = df[df["section"] == section]
        if irregularity:
            df = df[df["pred_irregularity"] == irregularity]
        if search:
            q = search.strip().lower()
            mask = (
                df["section"].str.lower().str.contains(q, na=False)
                | df["division"].str.lower().str.contains(q, na=False)
                | df["circle_name"].str.lower().str.contains(q, na=False)
                | df["consumer_id_masked"].str.lower().str.contains(q, na=False)
                | df["pred_irregularity"].str.lower().str.contains(q, na=False)
            )
            df = df[mask]

        allowed_sorts = {
            "inspection_date", "pred_final_bill_amount_inr", "pred_confidence",
            "pred_irregularity", "division", "section", "circle_name",
        }
        col = sort_by if sort_by in allowed_sorts else "pred_final_bill_amount_inr"
        df = df.sort_values(col, ascending=(sort_dir.lower() == "asc"), na_position="last")

        total = int(len(df))
        start = max(0, (page - 1) * page_size)
        page_df = df.iloc[start : start + page_size]

        rows = []
        for _, r in page_df.iterrows():
            probs = {}
            for cls in ALL_IRREGULARITY_CLASSES:
                pcol = f"prob_{cls}"
                if pcol in page_df.columns:
                    probs[cls] = safe_float(r.get(pcol))
            rows.append({
                "consumer_id_masked": r["consumer_id_masked"],
                "inspection_date": r["inspection_date"],
                "circle_name": r["circle_name"],
                "division": r["division"],
                "sub_division": r["sub_division"],
                "section": r["section"],
                "pred_irregularity": r["pred_irregularity"],
                "pred_final_bill_amount_inr": float(r["pred_final_bill_amount_inr"]),
                "pred_confidence": safe_float(r.get("pred_confidence")),
                "class_probabilities": probs if probs else None,
                "record_type": "Predicted Inspection Outcome (Unverified)",
                "shap_contributions": parse_shap_json(r.get("shap_top_features")),
            })

        return {
            "data_available": True,
            "rows": rows,
            "total": total,
            "page": page,
            "page_size": page_size,
        }

    def get_inspection_analytics(
        self,
        circle: str = "",
        division: str = "",
        section: str = "",
        month: str = "",
    ) -> dict[str, Any]:
        idf = self.load_inspections()
        ev = self.load_evaluation()
        if idf is None:
            return {"data_available": False}

        df = idf
        if circle:
            df = df[df["circle_name"] == circle]
        if division:
            df = df[df["division"] == division]
        if section:
            df = df[df["section"] == section]
        if month:
            df = df[df["month_ym"] == month]

        n = max(len(df), 1)
        counts = df["pred_irregularity"].value_counts().to_dict()
        amt_by_cls = df.groupby("pred_irregularity")["pred_final_bill_amount_inr"].agg(["sum", "mean"]).to_dict("index")

        hist_counts = ev.get("inspection", {}).get("historical_irregularity_counts", {}) if ev else {}
        hist_total = max(sum(hist_counts.values()), 1) if hist_counts else 0

        class_distribution = []
        for cls in ALL_IRREGULARITY_CLASSES:
            c = int(counts.get(cls, 0))
            hc = int(hist_counts.get(cls, 0)) if hist_counts else None
            class_distribution.append({
                "class": cls,
                "description": IRREGULARITY_DESCRIPTIONS[cls],
                "predicted_count": c,
                "predicted_pct": round(100.0 * c / n, 2) if len(df) else 0.0,
                "predicted_total_assessment_inr": round(float(amt_by_cls.get(cls, {}).get("sum", 0.0)), 2),
                "predicted_avg_assessment_inr": round(float(amt_by_cls.get(cls, {}).get("mean", 0.0)), 2),
                "historical_count": hc,
                "historical_pct": round(100.0 * hc / hist_total, 2) if (hc is not None and hist_total > 0) else None,
            })

        monthly = (
            df.groupby("month_ym", as_index=False)
            .agg(
                n_inspections=("pred_irregularity", "count"),
                total_assessment_inr=("pred_final_bill_amount_inr", "sum"),
                avg_assessment_inr=("pred_final_bill_amount_inr", "mean"),
                dt_dae_count=("pred_irregularity", lambda s: int(s.isin(["DT", "DAE"]).sum())),
            )
            .sort_values("month_ym")
            .round(2)
        )
        monthly["assessment_per_100_inr"] = np.round(monthly["avg_assessment_inr"] * 100.0, 2)

        div_summary = (
            df.groupby("division", as_index=False)
            .agg(
                n_inspections=("pred_irregularity", "count"),
                total_assessment_inr=("pred_final_bill_amount_inr", "sum"),
                avg_assessment_inr=("pred_final_bill_amount_inr", "mean"),
                top_irregularity=("pred_irregularity", lambda s: s.mode().iloc[0] if len(s) else "UNKNOWN"),
                dt_count=("pred_irregularity", lambda s: int((s == "DT").sum())),
                dae_count=("pred_irregularity", lambda s: int((s == "DAE").sum())),
            )
            .sort_values("total_assessment_inr", ascending=False)
            .round(2)
        )
        div_summary["assessment_per_100_lakhs"] = np.round(div_summary["avg_assessment_inr"] * 100.0 / 1e5, 2)

        return {
            "data_available": True,
            "total_inspections": int(len(df)),
            "total_predicted_assessment_inr": round(float(df["pred_final_bill_amount_inr"].sum()), 2),
            "avg_predicted_assessment_inr": round(float(df["pred_final_bill_amount_inr"].mean()), 2) if len(df) else 0.0,
            "expected_per_100_inspections_inr": round(float(df["pred_final_bill_amount_inr"].mean() * 100.0), 2) if len(df) else 0.0,
            "avg_confidence": round(float(df["pred_confidence"].mean()), 4) if df["pred_confidence"].notna().any() else None,
            "class_distribution": class_distribution,
            "monthly_trends": monthly.to_dict(orient="records"),
            "division_outcomes": div_summary.head(25).to_dict(orient="records"),
            "historical_monthly": ev.get("inspection", {}).get("historical_monthly", []) if ev else [],
            "bias_disclaimer": (
                "Historical inspection records represent targeted vigilance samples rather than random population surveys. "
                "Predicted outcomes and historical irregularity rates must not be interpreted as true area-wide theft prevalence."
            ),
        }

    # ------------------------------------------------------------------
    # Module 3: Hotspot Ranking & Explainability
    # ------------------------------------------------------------------
    def get_hotspot_feeders(
        self,
        sort_by: str = "atc_loss_pct",
        circle: str = "",
        division: str = "",
        month: str = "",
        limit: int = 50,
    ) -> dict[str, Any]:
        fdf = self.load_feeders()
        if fdf is None:
            return {"data_available": False, "rows": []}

        df = fdf
        if circle:
            df = df[df["circle"] == circle]
        if division:
            df = df[df["division"] == division]
        if month:
            df = df[df["month"] == month]

        # Aggregate per feeder across selected months, keeping worst-month SHAP row
        sort_map = {
            "atc_loss_pct": ("atc_loss_pct", False),
            "billing_eff_pct": ("billing_eff_pct", True),
            "collection_eff_pct": ("collection_eff_pct", True),
            "revenue_gap_inr": ("revenue_gap_inr", False),
            "energy_loss_kwh": ("energy_loss_kwh", False),
        }
        col, asc = sort_map.get(sort_by, ("atc_loss_pct", False))
        ranked = df.sort_values(col, ascending=asc, na_position="last").head(limit)

        rows = []
        for idx, (_, r) in enumerate(ranked.iterrows(), start=1):
            exp = self.explain_feeder_row(r)
            rows.append({
                "rank": idx,
                "feeder_mask_id": r["feeder_mask_id"],
                "feeder_name": r["feeder_name"],
                "month": r["month"],
                "circle": r["circle"],
                "division": r["division"],
                "substation": r["substation"],
                "input_energy_kwh": float(r["input_energy_kwh"]),
                "pred_billed_energy_kwh": float(r["pred_billed_energy_kwh"]),
                "energy_loss_kwh": float(r["energy_loss_kwh"]),
                "billing_eff_pct": float(r["billing_eff_pct"]),
                "collection_eff_pct": float(r["collection_eff_pct"]),
                "atc_loss_pct": float(r["atc_loss_pct"]),
                "revenue_gap_inr": safe_float(r.get("revenue_gap_inr")),
                "explainability": exp,
            })

        return {"data_available": True, "sort_by": col, "rows": rows}

    def get_hotspot_areas(
        self,
        level: str = "section",
        recovery_rate: float = 0.45,
        limit: int = 40,
    ) -> dict[str, Any]:
        idf = self.load_inspections()
        ev = self.load_evaluation()
        if idf is None:
            return {"data_available": False, "rows": []}

        col_map = {
            "circle": "circle_name",
            "division": "division",
            "sub_division": "sub_division",
            "section": "section",
        }
        grp_col = col_map.get(level, "section")

        hist_sec_map: dict[str, dict[str, Any]] = {}
        if ev and "inspection" in ev:
            for item in ev["inspection"].get("historical_section_stats", []):
                hist_sec_map[str(item.get("section", ""))] = item

        grouped = []
        for name, g in idf.groupby(grp_col):
            n = int(len(g))
            total_amt = float(g["pred_final_bill_amount_inr"].sum())
            avg_amt = total_amt / max(n, 1)
            cls_counts = {c: int((g["pred_irregularity"] == c).sum()) for c in ALL_IRREGULARITY_CLASSES}
            top_irr = max(cls_counts.items(), key=lambda kv: kv[1])[0] if n else "UNKNOWN"
            avg_conf = safe_float(g["pred_confidence"].mean()) if g["pred_confidence"].notna().any() else None
            hist_stat = hist_sec_map.get(str(name)) if grp_col == "section" else None

            exp = self.explain_area_row(
                level=level.replace("_", " ").title(),
                name=str(name),
                n_targets=n,
                total_assessment=total_amt,
                avg_assessment=avg_amt,
                top_irr=top_irr,
                class_counts=cls_counts,
                avg_conf=avg_conf,
                hist_stat=hist_stat,
            )
            grouped.append({
                "area_name": str(name),
                "level": level,
                "parent_division": str(g["division"].iloc[0]) if grp_col != "division" else str(name),
                "parent_circle": str(g["circle_name"].iloc[0]) if grp_col != "circle_name" else str(name),
                "n_targets": n,
                "expected_assessment_inr": round(total_amt, 2),
                "expected_assessment_lakhs": round(total_amt / 1e5, 2),
                "assessment_per_inspection_inr": round(avg_amt, 2),
                "assessment_per_100_lakhs": round(avg_amt * 100.0 / 1e5, 2),
                "est_recovery_lakhs": round(total_amt * recovery_rate / 1e5, 2),
                "top_irregularity": top_irr,
                "class_counts": cls_counts,
                "avg_confidence": round(avg_conf, 4) if avg_conf is not None else None,
                "explainability": exp,
            })

        grouped.sort(key=lambda r: r["expected_assessment_inr"], reverse=True)
        for idx, item in enumerate(grouped[:limit], start=1):
            item["rank"] = idx

        return {
            "data_available": True,
            "level": level,
            "recovery_rate_pct": round(recovery_rate * 100.0, 1),
            "rows": grouped[:limit],
        }

    # ------------------------------------------------------------------
    # Module 3C / 5: Inspection Prioritization & Revenue Simulator
    # ------------------------------------------------------------------
    def simulate_inspection_budget(
        self,
        budget_inspections: int = 100,
        recovery_rate: float = 0.45,
        cost_per_inspection_inr: float = 2500.0,
        strategy: str = "highest_expected_assessment",
        division: str = "",
    ) -> dict[str, Any]:
        idf = self.load_inspections()
        if idf is None:
            return {"data_available": False}

        df = idf.copy()
        if division:
            df = df[df["division"] == division]
        if df.empty:
            return {"data_available": True, "selected_count": 0, "message": "No records match selected division."}

        # Priority score options (strictly transparent)
        if strategy == "confidence_weighted":
            conf = df["pred_confidence"].fillna(0.5)
            df["_score"] = df["pred_final_bill_amount_inr"] * conf
        elif strategy == "high_severity_dt_dae":
            sev = df["pred_irregularity"].isin(["DT", "DAE"]).astype(float)
            df["_score"] = sev * 1e7 + df["pred_final_bill_amount_inr"]
        else:
            df["_score"] = df["pred_final_bill_amount_inr"]

        k = max(1, min(int(budget_inspections), int(len(df))))
        top_df = df.sort_values("_score", ascending=False).head(k)

        total_assess = float(top_df["pred_final_bill_amount_inr"].sum())
        est_recovery = total_assess * recovery_rate
        # Conservative / optimistic recovery band (+/- 20% around assumed realization rate)
        low_rate = max(0.05, recovery_rate * 0.8)
        high_rate = min(0.95, recovery_rate * 1.2)
        total_cost = k * cost_per_inspection_inr
        net_est = est_recovery - total_cost
        roi = (est_recovery / total_cost) if total_cost > 0 else None

        by_sec = (
            top_df.groupby(["section", "division"], as_index=False)
            .agg(
                recommended_inspections=("pred_irregularity", "count"),
                expected_assessment_inr=("pred_final_bill_amount_inr", "sum"),
                top_irregularity=("pred_irregularity", lambda s: s.mode().iloc[0]),
                avg_confidence=("pred_confidence", "mean"),
            )
            .sort_values("expected_assessment_inr", ascending=False)
        )
        by_sec["expected_assessment_lakhs"] = np.round(by_sec["expected_assessment_inr"] / 1e5, 2)
        by_sec["est_recovery_lakhs"] = np.round(by_sec["expected_assessment_inr"] * recovery_rate / 1e5, 2)
        by_sec["avg_confidence"] = by_sec["avg_confidence"].apply(lambda v: round(float(v), 4) if pd.notna(v) else None)

        cls_mix = {c: int((top_df["pred_irregularity"] == c).sum()) for c in ALL_IRREGULARITY_CLASSES}

        self.log_audit("revenue_simulation", {
            "budget_inspections": k,
            "recovery_rate": recovery_rate,
            "cost_per_inspection_inr": cost_per_inspection_inr,
            "strategy": strategy,
            "division": division or "ALL",
        })

        return {
            "data_available": True,
            "assumptions": {
                "budget_inspections": k,
                "available_pool": int(len(df)),
                "recovery_rate_pct": round(recovery_rate * 100.0, 1),
                "recovery_band_pct": [round(low_rate * 100.0, 1), round(high_rate * 100.0, 1)],
                "cost_per_inspection_inr": cost_per_inspection_inr,
                "strategy": strategy,
                "division": division or "All Divisions",
                "disclaimer": "Assessment is NOT equal to recovered revenue. Actual realization depends on legal adjudication, billing settlement, and field verification.",
            },
            "results": {
                "expected_assessment_inr": round(total_assess, 2),
                "expected_assessment_lakhs": round(total_assess / 1e5, 2),
                "potential_recovery_inr": round(est_recovery, 2),
                "potential_recovery_lakhs": round(est_recovery / 1e5, 2),
                "recovery_low_lakhs": round(total_assess * low_rate / 1e5, 2),
                "recovery_high_lakhs": round(total_assess * high_rate / 1e5, 2),
                "total_inspection_cost_inr": round(total_cost, 2),
                "total_inspection_cost_lakhs": round(total_cost / 1e5, 2),
                "net_potential_benefit_lakhs": round(net_est / 1e5, 2),
                "recovery_to_cost_ratio": round(roi, 2) if roi is not None else None,
                "avg_assessment_per_inspection_inr": round(total_assess / k, 2),
                "avg_confidence": round(float(top_df["pred_confidence"].mean()), 4) if top_df["pred_confidence"].notna().any() else None,
            },
            "class_mix": cls_mix,
            "recommended_sections": by_sec.head(20).to_dict(orient="records"),
        }

    # ------------------------------------------------------------------
    # Module 7: Model Performance & Explainability
    # ------------------------------------------------------------------
    def get_model_performance(self) -> dict[str, Any]:
        ev = self.load_evaluation()
        return {
            "evaluation_available": ev is not None,
            "updated_at": ev.get("updated_at") if ev else None,
            "feeder": ev.get("feeder") if ev else None,
            "inspection": ev.get("inspection") if ev else None,
            "limitations": [
                {
                    "title": "Severe Class Imbalance (Rare Irregularity Classes)",
                    "detail": "Classes such as UUE, FSMTR, and minority theft categories have substantially fewer labeled examples than dominant classes, leading to lower per-class recall and wider confidence intervals.",
                },
                {
                    "title": "Inspection Selection Bias",
                    "detail": "Historical inspection datasets reflect targeted vigilance dispatches rather than uniform random sampling. Model outputs estimate expected findings given an inspection, not true area-wide theft prevalence.",
                },
                {
                    "title": "Unseen Feeder / Consumer Generalization",
                    "detail": "Validation respects the 70/15/15 split on unseen feeders and unseen consumers without target leakage. Feeders unmatched in S1 feeder_master rely on feeder_name SVD and monthly input distributions.",
                },
                {
                    "title": "Human Verification Mandatory (Zero Auto-Penalties)",
                    "detail": "All AI scores are investigative recommendations only. Under Electricity Act Section 126 / Section 135, physical inspection and due legal process are strictly required before any assessment or penalty.",
                },
            ],
        }

    # ------------------------------------------------------------------
    # Module 8: Data Management & Quality
    # ------------------------------------------------------------------
    def get_data_status(self) -> dict[str, Any]:
        dq = self.load_quality()
        fdf = self.load_feeders()
        idf = self.load_inspections()
        return {
            "out_dir": str(self.out_dir),
            "duckdb_installed": HAS_DUCKDB,
            "last_loaded": self._last_loaded,
            "artifacts": {
                "dashboard_p3_feeders.parquet": {
                    "exists": self.feed_path.exists(),
                    "rows": int(len(fdf)) if fdf is not None else 0,
                    "has_revenue_cols": bool(fdf is not None and fdf["pred_amount_billed_inr"].notna().any()),
                    "has_shap_cols": bool(fdf is not None and "shap_top_features" in fdf.columns),
                },
                "dashboard_p3_inspections.parquet": {
                    "exists": self.insp_path.exists(),
                    "rows": int(len(idf)) if idf is not None else 0,
                    "has_confidence_cols": bool(idf is not None and idf["pred_confidence"].notna().any()),
                    "has_shap_cols": bool(idf is not None and "shap_top_features" in idf.columns),
                },
                "model_evaluation.json": {"exists": self.eval_path.exists()},
                "data_quality.json": {"exists": self.quality_path.exists()},
            },
            "quality": dq,
            "prediction_history": self.get_prediction_history(30),
            "audit_log": self.get_audit_log(40),
        }

    # ------------------------------------------------------------------
    # Module 4: Reports & Export DataFrames
    # ------------------------------------------------------------------
    def get_report_dataframe(
        self,
        report_type: str,
        month: str = "",
        circle: str = "",
        division: str = "",
        sub_division: str = "",
        section: str = "",
    ) -> tuple[pd.DataFrame | None, str]:
        fdf = self.load_feeders()
        idf = self.load_inspections()

        if report_type in {"monthly_feeder_audit", "top_15_feeders", "circle_atc", "division_atc", "feeder_full"}:
            if fdf is None:
                return None, "Feeder prediction parquet not available"
            df = fdf.copy()
            if month:
                df = df[df["month"] == month]
            if circle:
                df = df[df["circle"] == circle]
            if division:
                df = df[df["division"] == division]

            if report_type == "top_15_feeders":
                out = df.sort_values("atc_loss_pct", ascending=False).head(15)[
                    ["feeder_mask_id", "feeder_name", "month", "circle", "division",
                     "input_energy_kwh", "pred_billed_energy_kwh", "energy_loss_kwh",
                     "pred_amount_billed_inr", "pred_amount_collected_inr", "revenue_gap_inr",
                     "billing_eff_pct", "collection_eff_pct", "atc_loss_pct"]
                ]
                return out, "Top 15 High-Loss Feeders (Predicted)"

            if report_type == "circle_atc":
                out = df.groupby("circle", as_index=False).agg(
                    feeder_months=("feeder_mask_id", "count"),
                    total_input_kwh=("input_energy_kwh", "sum"),
                    total_pred_billed_kwh=("pred_billed_energy_kwh", "sum"),
                    avg_billing_eff_pct=("billing_eff_pct", "mean"),
                    avg_collection_eff_pct=("collection_eff_pct", "mean"),
                    avg_atc_loss_pct=("atc_loss_pct", "mean"),
                ).sort_values("avg_atc_loss_pct", ascending=False).round(2)
                return out, "Circle-Wise AT&C Loss Report (Predicted)"

            if report_type == "division_atc":
                out = df.groupby("division", as_index=False).agg(
                    feeder_months=("feeder_mask_id", "count"),
                    total_input_kwh=("input_energy_kwh", "sum"),
                    total_pred_billed_kwh=("pred_billed_energy_kwh", "sum"),
                    avg_billing_eff_pct=("billing_eff_pct", "mean"),
                    avg_collection_eff_pct=("collection_eff_pct", "mean"),
                    avg_atc_loss_pct=("atc_loss_pct", "mean"),
                ).sort_values("avg_atc_loss_pct", ascending=False).round(2)
                return out, "Division-Wise AT&C Loss Report (Predicted)"

            if report_type == "monthly_feeder_audit":
                out = df.groupby("month", as_index=False).agg(
                    feeders_audited=("feeder_mask_id", "count"),
                    total_input_kwh=("input_energy_kwh", "sum"),
                    total_pred_billed_kwh=("pred_billed_energy_kwh", "sum"),
                    total_energy_loss_kwh=("energy_loss_kwh", "sum"),
                    avg_billing_eff_pct=("billing_eff_pct", "mean"),
                    avg_collection_eff_pct=("collection_eff_pct", "mean"),
                    avg_atc_loss_pct=("atc_loss_pct", "mean"),
                ).sort_values("month").round(2)
                return out, "Monthly Feeder Energy Audit (Predicted)"

            cols = [c for c in [
                "feeder_mask_id", "feeder_name", "month", "circle", "division", "substation",
                "input_energy_kwh", "pred_billed_energy_kwh", "energy_loss_kwh",
                "pred_amount_billed_inr", "pred_amount_collected_inr", "revenue_gap_inr",
                "billing_eff_pct", "collection_eff_pct", "atc_loss_pct",
            ] if c in df.columns]
            return df.sort_values("atc_loss_pct", ascending=False)[cols], "Complete Feeder Audit (Predicted)"

        # Inspection-based reports
        if idf is None:
            return None, "Inspection prediction parquet not available"
        df = idf.copy()
        if month:
            df = df[df["month_ym"] == month[:7]]
        if circle:
            df = df[df["circle_name"] == circle]
        if division:
            df = df[df["division"] == division]
        if sub_division:
            df = df[df["sub_division"] == sub_division]
        if section:
            df = df[df["section"] == section]

        if report_type in {"top_15_areas", "section_inspections", "subdivision_performance"}:
            grp = "sub_division" if report_type == "subdivision_performance" else "section"
            out = df.groupby(grp, as_index=False).agg(
                division=("division", "first"),
                n_targets=("pred_irregularity", "count"),
                top_pred_irregularity=("pred_irregularity", lambda s: s.mode().iloc[0] if len(s) else "UNKNOWN"),
                pred_total_assessment_inr=("pred_final_bill_amount_inr", "sum"),
                pred_avg_assessment_inr=("pred_final_bill_amount_inr", "mean"),
            ).sort_values("pred_total_assessment_inr", ascending=False).round(2)
            out["pred_assessment_lakhs"] = np.round(out["pred_total_assessment_inr"] / 1e5, 2)
            if report_type == "top_15_areas":
                return out.head(15), "Top 15 High-Priority Inspection Areas (Predicted)"
            title = "Sub-Division Performance (Predicted)" if grp == "sub_division" else "Section-Wise Inspection Analysis (Predicted)"
            return out, title

        if report_type == "irregularity_distribution":
            out = df.groupby("pred_irregularity", as_index=False).agg(
                predicted_cases=("pred_final_bill_amount_inr", "count"),
                total_pred_assessment_inr=("pred_final_bill_amount_inr", "sum"),
                avg_pred_assessment_inr=("pred_final_bill_amount_inr", "mean"),
            ).sort_values("predicted_cases", ascending=False).round(2)
            return out, "Irregularity Distribution Report (Predicted)"

        cols = [c for c in [
            "consumer_id_masked", "inspection_date", "circle_name", "division",
            "sub_division", "section", "pred_irregularity", "pred_confidence",
            "pred_final_bill_amount_inr",
        ] if c in df.columns]
        return df.sort_values("pred_final_bill_amount_inr", ascending=False)[cols], "Inspection Predictions Export (Masked IDs)"
