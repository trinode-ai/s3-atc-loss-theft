"""Live inference service for custom Feeder (Task 3b) and Inspection (Task 3a) inputs.

Loads serialized model bundles from OUT_DIR/models/ (strictly excluded from git)
and runs the exact trained LightGBM + CatBoost ensembles + native TreeSHAP.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd

from data_service import (
    ALL_IRREGULARITY_CLASSES,
    IRREGULARITY_DESCRIPTIONS,
    SHAP_FEATURE_LABELS,
)


def _format_shap(shap_row: np.ndarray, feature_names: list[str], top_k: int = 6) -> list[dict[str, Any]]:
    vals = shap_row[: len(feature_names)]
    idx = np.argsort(-np.abs(vals))[:top_k]
    out = []
    for j in idx:
        v = float(vals[int(j)])
        if abs(v) <= 1e-6:
            continue
        feat = feature_names[int(j)]
        label = SHAP_FEATURE_LABELS.get(feat, feat.replace("_", " ").title())
        if feat.startswith("fn_svd_"):
            label = f"Feeder Name Pattern Component #{feat.split('_')[-1]}"
        elif "_prior_" in feat:
            label = f"{feat.split('_')[0].title()} Historical Class Prior #{feat.split('_')[-1]}"
        out.append({"feature": feat, "label": label, "shap": round(v, 5)})
    return out


class InferenceService:
    def __init__(self, out_dir: Path) -> None:
        self.models_dir = out_dir / "models"
        self._feeder_bundle: dict[str, Any] | None = None
        self._insp_bundle: dict[str, Any] | None = None

    @property
    def feeder_bundle_path(self) -> Path:
        return self.models_dir / "feeder_v3_bundle.joblib"

    @property
    def insp_bundle_path(self) -> Path:
        return self.models_dir / "inspection_v2_bundle.joblib"

    def refresh(self) -> None:
        self._feeder_bundle = None
        self._insp_bundle = None

    def _load_feeder(self) -> dict[str, Any] | None:
        if self._feeder_bundle is not None:
            return self._feeder_bundle
        if not self.feeder_bundle_path.exists():
            return None
        self._feeder_bundle = joblib.load(self.feeder_bundle_path)
        return self._feeder_bundle

    def _load_insp(self) -> dict[str, Any] | None:
        if self._insp_bundle is not None:
            return self._insp_bundle
        if not self.insp_bundle_path.exists():
            return None
        self._insp_bundle = joblib.load(self.insp_bundle_path)
        return self._insp_bundle

    def status(self) -> dict[str, Any]:
        fb = self._load_feeder()
        ib = self._load_insp()
        return {
            "feeder_model_ready": fb is not None,
            "inspection_model_ready": ib is not None,
            "feeder_options": {
                "circles": sorted(fb["cat_categories"].get("circle", [])) if fb else [],
                "divisions": sorted(fb["cat_categories"].get("division", [])) if fb else [],
                "substations": sorted(fb["cat_categories"].get("substation", []))[:120] if fb else [],
                "feeder_prefixes": sorted(fb["cat_categories"].get("feeder_prefix", []))[:60] if fb else [],
            },
            "inspection_options": {
                "circles": sorted(ib["cat_categories"].get("circle_name", [])) if ib else [],
                "divisions": sorted(ib["cat_categories"].get("division", [])) if ib else [],
                "sub_divisions": sorted(ib["cat_categories"].get("sub_division", []))[:120] if ib else [],
                "sections": sorted(ib["cat_categories"].get("section", []))[:200] if ib else [],
                "classes": ib.get("classes", ALL_IRREGULARITY_CLASSES) if ib else ALL_IRREGULARITY_CLASSES,
            },
        }

    def predict_feeder(self, payload: dict[str, Any]) -> dict[str, Any]:
        b = self._load_feeder()
        if b is None:
            return {
                "model_ready": False,
                "error": "Feeder live model bundle not found. Run ml/04_train_v3.py first.",
            }

        feeder_name = str(payload.get("feeder_name") or "11KV_FEEDER").strip()
        feeder_code = str(payload.get("feeder_mask_id") or "FDR_0000").strip()
        month_str = str(payload.get("month") or "2026-07-01").strip()
        if len(month_str) == 7:
            month_str = f"{month_str}-01"
        dt = pd.to_datetime(month_str, errors="coerce")
        month_num = int(dt.month) if pd.notna(dt) else 7

        inp_kwh = max(float(payload.get("input_energy_kwh") or 100000.0), 1.0)
        feeder_inp_mean = max(float(payload.get("feeder_inp_mean") or inp_kwh), 1.0)
        feeder_inp_std = max(float(payload.get("feeder_inp_std") or 0.0), 0.0)

        circle = str(payload.get("circle") or "UNMATCHED").strip()
        division = str(payload.get("division") or "UNMATCHED").strip()
        substation = str(payload.get("substation") or "UNMATCHED").strip()
        feeder_prefix = str(payload.get("feeder_prefix") or feeder_code[:4]).strip()

        # Monthly z-score using training distribution
        mon_stats = b.get("mon_stats", {})
        g_mean = float(b.get("global_inp_mean", inp_kwh))
        g_std = float(b.get("global_inp_std", 1.0))
        ms = mon_stats.get(pd.Timestamp(dt), None) if pd.notna(dt) else None
        m_mean = float(ms["mon_inp_mean"]) if ms and not pd.isna(ms.get("mon_inp_mean")) else g_mean
        m_std = float(max(ms["mon_inp_std"], 1.0)) if ms and not pd.isna(ms.get("mon_inp_std")) else g_std

        svd_arr = b["svd"].transform(b["vec"].transform([feeder_name])).astype("float32")[0]

        def _opt_float(key: str) -> float:
            val = payload.get(key)
            if val is None or val == "":
                return float("nan")
            return float(val)

        s1_kwh_sum = _opt_float("s1_kwh_sum")
        s1_kwh_mean = _opt_float("s1_kwh_mean")
        s1_kwh_max = _opt_float("s1_kwh_max")
        s1_kwh_std = _opt_float("s1_kwh_std")
        s1_zero_rate = _opt_float("s1_zero_rate")
        s1_peak_mean = _opt_float("s1_peak_mean")
        s1_kwh_exp_sum = _opt_float("s1_kwh_exp_sum")
        s1_n_slots = _opt_float("s1_n_slots")

        s1_to_inp = (s1_kwh_sum / inp_kwh) if not np.isnan(s1_kwh_sum) else float("nan")
        s1_p2m = (s1_peak_mean / max(s1_kwh_mean, 0.01)) if (not np.isnan(s1_peak_mean) and not np.isnan(s1_kwh_mean)) else float("nan")

        pm = b["prior_maps"]
        g_eff = float(pm["global_mean"])
        row_dict: dict[str, Any] = {
            "month_num": np.int32(month_num),
            "input_energy_kwh": np.float32(inp_kwh),
            "log_input_kwh": np.float32(np.log1p(inp_kwh)),
            "feeder_prefix": feeder_prefix,
            "inp_z_month": np.float32((inp_kwh - m_mean) / max(m_std, 1.0)),
            "feeder_inp_mean": np.float32(feeder_inp_mean),
            "feeder_inp_std": np.float32(feeder_inp_std),
            "feeder_inp_rel": np.float32(inp_kwh / max(feeder_inp_mean, 1.0)),
            "circle": circle,
            "division": division,
            "substation": substation,
            "s1_kwh_sum": np.float32(s1_kwh_sum),
            "s1_kwh_mean": np.float32(s1_kwh_mean),
            "s1_kwh_max": np.float32(s1_kwh_max),
            "s1_kwh_std": np.float32(s1_kwh_std),
            "s1_zero_rate": np.float32(s1_zero_rate),
            "s1_peak_mean": np.float32(s1_peak_mean),
            "s1_kwh_exp_sum": np.float32(s1_kwh_exp_sum),
            "s1_n_slots": np.float32(s1_n_slots),
            "s1_to_input_ratio": np.float32(s1_to_inp),
            "s1_peak_to_mean": np.float32(s1_p2m),
            "circle_eff_prior": np.float32(pm.get("circle", {}).get(circle, g_eff)),
            "division_eff_prior": np.float32(pm.get("division", {}).get(division, g_eff)),
        }
        for i, val in enumerate(svd_arr):
            row_dict[f"fn_svd_{i}"] = np.float32(val)

        feat_names = b["feature_names"]
        X_cb = pd.DataFrame([{k: row_dict.get(k, np.nan) for k in feat_names}])
        X_lgb = X_cb.copy()
        for c in b["cat_cols"]:
            X_lgb[c] = pd.Categorical(X_lgb[c], categories=b["cat_categories"][c])

        pred_eff = float(np.clip(b["reg_lgb"].predict(X_lgb)[0], 0.05, 1.15))
        if b.get("cb") is not None:
            cb_eff = float(np.clip(b["cb"].predict(X_cb)[0], 0.05, 1.15))
            pred_eff = 0.5 * pred_eff + 0.5 * cb_eff

        pred_bill_kwh = round(pred_eff * inp_kwh, 2)
        energy_loss_kwh = round(max(inp_kwh - pred_bill_kwh, 0.0), 2)
        pred_ab = round(float(np.clip(b["reg_ab"].predict(X_lgb)[0], 1.0, None)), 2)
        pred_ac = round(float(np.clip(b["reg_ac"].predict(X_lgb)[0], 0.0, None)), 2)
        coll_eff = min(pred_ac / max(pred_ab, 1.0), 1.0)
        atc_loss_pct = round((1.0 - pred_eff * coll_eff) * 100.0, 2)
        billing_eff_pct = round(pred_eff * 100.0, 2)
        coll_eff_pct = round(coll_eff * 100.0, 2)
        rev_gap = round(max(pred_ab - pred_ac, 0.0), 2)

        shap_vals = np.asarray(b["reg_lgb"].predict(X_lgb, pred_contrib=True))[0]
        shap_items = _format_shap(shap_vals, feat_names, top_k=6)

        billing_def = max(100.0 - billing_eff_pct, 0.0)
        coll_def = max(100.0 - coll_eff_pct, 0.0)
        primary_driver = "Billing Loss (Unmetered / Energy Gap)" if billing_def >= coll_def else "Collection Loss (Arrears / Realization)"

        return {
            "model_ready": True,
            "inputs": {
                "feeder_name": feeder_name,
                "feeder_mask_id": feeder_code,
                "month": month_str,
                "circle": circle,
                "division": division,
                "substation": substation,
                "input_energy_kwh": inp_kwh,
            },
            "prediction": {
                "pred_billed_energy_kwh": pred_bill_kwh,
                "energy_loss_kwh": energy_loss_kwh,
                "pred_amount_billed_inr": pred_ab,
                "pred_amount_collected_inr": pred_ac,
                "revenue_gap_inr": rev_gap,
                "billing_eff_pct": billing_eff_pct,
                "collection_eff_pct": coll_eff_pct,
                "atc_loss_pct": atc_loss_pct,
                "severity": "critical" if atc_loss_pct >= 35 else ("high" if atc_loss_pct >= 25 else ("elevated" if atc_loss_pct >= 15 else "normal")),
                "primary_driver": primary_driver,
            },
            "shap_contributions": shap_items,
        }

    def predict_inspection(self, payload: dict[str, Any]) -> dict[str, Any]:
        b = self._load_insp()
        if b is None:
            return {
                "model_ready": False,
                "error": "Inspection live model bundle not found. Run ml/03_train_v2.py first.",
            }

        date_str = str(payload.get("inspection_date") or "2026-07-15").strip()
        ts = pd.to_datetime(date_str, errors="coerce")
        month = int(ts.month) if pd.notna(ts) else 7
        dow = int(ts.dayofweek) if pd.notna(ts) else 2
        day = int(ts.day) if pd.notna(ts) else 15
        is_weekend = 1 if dow in (5, 6) else 0

        circle = str(payload.get("circle_name") or "MISSING").strip()
        division = str(payload.get("division") or "MISSING").strip()
        sub_div = str(payload.get("sub_division") or "MISSING").strip()
        section = str(payload.get("section") or "MISSING").strip()
        div_sec = f"{division}__{section}"

        sec_day = max(float(payload.get("sec_day_insp") or 3.0), 1.0)
        sec_mon = max(float(payload.get("sec_mon_insp") or 25.0), 1.0)
        div_mon = max(float(payload.get("div_mon_insp") or 120.0), 1.0)
        cons_cnt = max(float(payload.get("consumer_insp_count") or 1.0), 1.0)

        row_dict: dict[str, Any] = {
            "month": np.int32(month),
            "dow": np.int32(dow),
            "day": np.int32(day),
            "is_weekend": np.int32(is_weekend),
            "circle_name": circle,
            "division": division,
            "sub_division": sub_div,
            "section": section,
            "div_sec": div_sec,
            "sec_day_insp": np.float32(sec_day),
            "sec_mon_insp": np.float32(sec_mon),
            "div_mon_insp": np.float32(div_mon),
            "consumer_insp_count": np.float32(cons_cnt),
        }

        pm = b["prior_maps"]
        classes = b["classes"]
        for grp, grp_val in [("section", section), ("division", division)]:
            for idx_c, cls_name in enumerate(classes):
                g_prior = float(pm["global"].get(cls_name, 0.0))
                val = float(pm[grp].get(idx_c, {}).get(grp_val, g_prior))
                row_dict[f"{grp}_prior_{idx_c}"] = np.float32(val)

        feat_names = b["feature_names"]
        X_cb = pd.DataFrame([{k: row_dict.get(k, 0.0) for k in feat_names}])
        X_lgb = X_cb.copy()
        for c in b["cat_cols"]:
            X_lgb[c] = pd.Categorical(X_lgb[c], categories=b["cat_categories"][c])

        probs = b["lgb_clf"].predict_proba(X_lgb)[0].astype("float64")
        if b.get("cb") is not None:
            cb_probs = b["cb"].predict_proba(X_cb)[0].astype("float64")
            cb_map = {str(c): i for i, c in enumerate(b["cb"].classes_)}
            aligned = np.array([cb_probs[cb_map[c]] for c in classes], dtype="float64")
            probs = 0.5 * probs + 0.5 * aligned

        mults = np.asarray(b["mults"], dtype="float64")
        pred_idx = int((probs * mults).argmax())
        pred_cls = str(classes[pred_idx])
        confidence = round(float(probs.max()), 4)
        pred_amt = round(float(np.clip(np.expm1(b["amt_reg"].predict(X_lgb)[0]), 0.0, None)), 2)

        shap_vals = np.asarray(b["amt_reg"].predict(X_lgb, pred_contrib=True))[0]
        shap_items = _format_shap(shap_vals, feat_names, top_k=6)

        class_probs = []
        for cls in ALL_IRREGULARITY_CLASSES:
            pr = float(probs[classes.index(cls)]) if cls in classes else 0.0
            class_probs.append({
                "class": cls,
                "description": IRREGULARITY_DESCRIPTIONS[cls],
                "probability": round(pr, 4),
            })

        return {
            "model_ready": True,
            "inputs": {
                "inspection_date": date_str,
                "circle_name": circle,
                "division": division,
                "sub_division": sub_div,
                "section": section,
            },
            "prediction": {
                "pred_irregularity": pred_cls,
                "irregularity_description": IRREGULARITY_DESCRIPTIONS.get(pred_cls, pred_cls),
                "pred_confidence": confidence,
                "pred_final_bill_amount_inr": pred_amt,
                "class_probabilities": class_probs,
                "disclaimer": "Live AI prediction is an investigative recommendation only. Physical field verification under Electricity Act Sec. 126/135 is mandatory before any action.",
            },
            "shap_contributions": shap_items,
        }
