"""Problem 3: Dual-task LightGBM + CatBoost GPU for (3a) Inspections & (3b) S1-linked Feeder AT&C Loss."""

import duckdb
import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, f1_score, mean_absolute_error

from config import (
    FEED_TEST, FEED_TRAIN, FEED_VAL,
    INSP_TEST, INSP_TRAIN, INSP_VAL,
    OUT_DIR, S1_DATA_DIR, TEAM_ID,
)

try:
    from catboost import CatBoostClassifier, CatBoostRegressor
    HAS_CATBOOST = True
except ImportError:
    HAS_CATBOOST = False


def wape(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    denom = np.sum(np.abs(y_true))
    return float(np.sum(np.abs(y_true - y_pred)) / denom) if denom > 0 else 0.0


# ---------------------------------------------------------------------------
# Task 3a: Enforcement Inspections
# ---------------------------------------------------------------------------
INSP_CAT_COLS = ["circle_name", "division", "sub_division", "section", "div_sec"]


def build_insp_features(df: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    ts = pd.to_datetime(df["inspection_date"], errors="coerce")
    out["month"] = ts.dt.month.fillna(1).astype("int32")
    out["dow"] = ts.dt.dayofweek.fillna(0).astype("int32")
    out["day"] = ts.dt.day.fillna(15).astype("int32")
    out["is_weekend"] = out["dow"].isin([5, 6]).astype("int32")

    for c in ["circle_name", "division", "sub_division", "section"]:
        out[c] = df[c].fillna("MISSING").astype(str)
    out["div_sec"] = out["division"] + "__" + out["section"]

    day_str = ts.dt.date.astype(str)
    mon_str = ts.dt.to_period("M").astype(str)
    out["sec_day_insp"] = df.groupby([out["section"], day_str])["consumer_id"].transform("count").astype("float32")
    out["sec_mon_insp"] = df.groupby([out["section"], mon_str])["consumer_id"].transform("count").astype("float32")
    out["div_mon_insp"] = df.groupby([out["division"], mon_str])["consumer_id"].transform("count").astype("float32")
    out["consumer_insp_count"] = df.groupby(df["consumer_id"])["inspection_date"].transform("count").astype("float32")
    return out


def tune_macro_f1_multipliers(probs: np.ndarray, y_true: np.ndarray, classes: np.ndarray) -> np.ndarray:
    mults = np.ones(len(classes), dtype="float64")
    best_s = f1_score(y_true, classes[probs.argmax(axis=1)], average="macro")
    grid = [0.4, 0.7, 1.0, 1.5, 2.0, 3.0, 5.0, 8.0, 12.0]
    for _ in range(2):
        for i in range(len(classes)):
            best_g = mults[i]
            for g in grid:
                cand = mults.copy()
                cand[i] = g
                s = f1_score(y_true, classes[(probs * cand).argmax(axis=1)], average="macro")
                if s > best_s:
                    best_s = s
                    best_g = g
            mults[i] = best_g
    return mults


def run_task_3a() -> None:
    print("=== Task 3a: Enforcement Inspections ===")
    tr = pd.read_parquet(INSP_TRAIN)
    va = pd.read_parquet(INSP_VAL)
    te = pd.read_parquet(INSP_TEST)

    tr = tr[tr["irregularity_found"].notna()].reset_index(drop=True)
    va = va[va["irregularity_found"].notna()].reset_index(drop=True)

    X_tr = build_insp_features(tr)
    X_va = build_insp_features(va)
    X_te = build_insp_features(te)

    y_tr = tr["irregularity_found"].astype(str).values
    y_va = va["irregularity_found"].astype(str).values

    X_tr_l, X_va_l, X_te_l = X_tr.copy(), X_va.copy(), X_te.copy()
    for c in INSP_CAT_COLS:
        X_tr_l[c] = X_tr_l[c].astype("category")
        X_va_l[c] = pd.Categorical(X_va_l[c], categories=X_tr_l[c].cat.categories)
        X_te_l[c] = pd.Categorical(X_te_l[c], categories=X_tr_l[c].cat.categories)

    lgb_clf = lgb.LGBMClassifier(
        objective="multiclass", n_estimators=600, learning_rate=0.05,
        num_leaves=63, subsample=0.8, colsample_bytree=0.8, n_jobs=-1, random_state=42,
    )
    lgb_clf.fit(X_tr_l, y_tr, eval_set=[(X_va_l, y_va)], callbacks=[lgb.early_stopping(50, verbose=False)])
    classes = lgb_clf.classes_
    probs_va = lgb_clf.predict_proba(X_va_l)
    probs_te = lgb_clf.predict_proba(X_te_l)

    if HAS_CATBOOST:
        print("[3a] Training CatBoost GPU...")
        cb = CatBoostClassifier(
            loss_function="MultiClass", iterations=800, learning_rate=0.06,
            depth=6, task_type="GPU", random_seed=42, verbose=200,
        )
        cb.fit(X_tr, y_tr, cat_features=INSP_CAT_COLS, eval_set=(X_va, y_va), early_stopping_rounds=60)
        cb_map = {c: i for i, c in enumerate(cb.classes_)}
        cb_va = cb.predict_proba(X_va)
        cb_te = cb.predict_proba(X_te)
        probs_va = 0.5 * probs_va + 0.5 * np.column_stack([cb_va[:, cb_map[c]] for c in classes])
        probs_te = 0.5 * probs_te + 0.5 * np.column_stack([cb_te[:, cb_map[c]] for c in classes])

    mults = tune_macro_f1_multipliers(probs_va, y_va, classes)
    pred_va = classes[(probs_va * mults).argmax(axis=1)]
    print(f"[Val 3a] Macro-F1={f1_score(y_va, pred_va, average='macro'):.4f} | Acc={accuracy_score(y_va, pred_va):.4f}")

    # Optional final bill amount regressor
    amt_tr = np.clip(tr["final_net_bill_amoun"].fillna(0).values, 0.0, None)
    amt_va = np.clip(va["final_net_bill_amoun"].fillna(0).values, 0.0, None)
    amt_reg = lgb.LGBMRegressor(objective="regression_l1", n_estimators=500, learning_rate=0.05, num_leaves=47, n_jobs=-1, random_state=42)
    amt_reg.fit(X_tr_l, np.log1p(amt_tr), eval_set=[(X_va_l, np.log1p(amt_va))], callbacks=[lgb.early_stopping(40, verbose=False)])
    amt_pred_va = np.clip(np.expm1(amt_reg.predict(X_va_l)), 0.0, None)
    print(f"[Val 3a Amount] WAPE={wape(amt_va, amt_pred_va):.4f} | MAE=INR {mean_absolute_error(amt_va, amt_pred_va):.0f}")

    # Deduplicate to 10,133 distinct (consumer_id, inspection_date) keys
    te_out = pd.DataFrame({
        "consumer_id": te["consumer_id"],
        "inspection_date": pd.to_datetime(te["inspection_date"]).dt.strftime("%Y-%m-%d"),
        "pred_irregularity": classes[(probs_te * mults).argmax(axis=1)],
        "pred_final_bill_amount_inr": np.round(np.clip(np.expm1(amt_reg.predict(X_te_l)), 0.0, None), 2),
        "division": te["division"],
        "section": te["section"],
    })
    te_dedup = te_out.drop_duplicates(subset=["consumer_id", "inspection_date"]).copy()
    sub_3a = te_dedup[["consumer_id", "inspection_date", "pred_irregularity", "pred_final_bill_amount_inr"]]
    out_3a = OUT_DIR / f"{TEAM_ID}_S3_inspections_predictions.csv"
    sub_3a.to_csv(out_3a, index=False)
    print(f"Saved {len(sub_3a):,} distinct inspection rows to {out_3a}")
    te_dedup.to_parquet(OUT_DIR / "dashboard_p3_inspections.parquet", index=False)


# ---------------------------------------------------------------------------
# Task 3b: Feeder Monthly Energy (Linked with Problem 1 15-min Feeder Data)
# ---------------------------------------------------------------------------
def build_s1_monthly_agg() -> pd.DataFrame:
    """Aggregate Problem 1 15-min feeder readings by (last 6 chars of METER_CODE, month)."""
    s1_train = str(S1_DATA_DIR / "train" / "feeder_load_survey" / "*.parquet")
    s1_val = str(S1_DATA_DIR / "val" / "feeder_load_survey" / "*.parquet")
    con = duckdb.connect()
    try:
        df_s1 = con.sql(f"""
            WITH all_s1 AS (
                SELECT METER_CODE, CAST(INTERVAL_END_TIME AS TIMESTAMP) AS ts,
                       "Int-kWh-I" AS kwh_i, "Int-kWh-E" AS kwh_e
                FROM read_parquet('{s1_train}')
                UNION ALL
                SELECT METER_CODE, CAST(INTERVAL_END_TIME AS TIMESTAMP) AS ts,
                       "Int-kWh-I" AS kwh_i, "Int-kWh-E" AS kwh_e
                FROM read_parquet('{s1_val}')
            )
            SELECT
                RIGHT(METER_CODE, 6) AS feeder6,
                STRFTIME(DATE_TRUNC('month', ts), '%Y-%m') AS month_ym,
                SUM(kwh_i)::FLOAT AS s1_kwh_sum,
                AVG(kwh_i)::FLOAT AS s1_kwh_mean,
                STDDEV_SAMP(kwh_i)::FLOAT AS s1_kwh_std,
                AVG(CASE WHEN kwh_i <= 0.0001 THEN 1.0 ELSE 0.0 END)::FLOAT AS s1_zero_rate,
                SUM(COALESCE(kwh_e, 0.0))::FLOAT AS s1_kwh_exp_sum,
                COUNT(*)::INT AS s1_n_slots
            FROM all_s1
            GROUP BY 1, 2
        """).df()
        return df_s1
    except Exception as exc:
        print(f"[Warn] S1 link skipped ({exc})")
        return pd.DataFrame(columns=["feeder6", "month_ym", "s1_kwh_sum", "s1_kwh_mean", "s1_kwh_std", "s1_zero_rate", "s1_kwh_exp_sum", "s1_n_slots"])


def build_feeder_features(df: pd.DataFrame, s1_agg: pd.DataFrame) -> pd.DataFrame:
    out = pd.DataFrame(index=df.index)
    dt = pd.to_datetime(df["month"])
    out["month_num"] = dt.dt.month.astype("int32")
    out["input_energy_kwh"] = df["input_energy_kwh"].astype("float32")
    out["log_input_kwh"] = np.log1p(np.clip(df["input_energy_kwh"].values, 0.0, None)).astype("float32")
    out["feeder6"] = df["feeder_mask_id"].astype(str).str[-6:]
    out["feeder_prefix"] = df["feeder_mask_id"].astype(str).str[:4]
    out["month_ym"] = dt.dt.strftime("%Y-%m")

    merged = out.merge(s1_agg, on=["feeder6", "month_ym"], how="left")
    merged["s1_to_input_ratio"] = (merged["s1_kwh_sum"] / np.maximum(merged["input_energy_kwh"], 1.0)).astype("float32")
    merged = merged.drop(columns=["feeder6", "month_ym"])
    return merged


def run_task_3b() -> None:
    print("\n=== Task 3b: Feeder Monthly Energy & AT&C Loss (S1-Linked) ===")
    tr = pd.read_parquet(FEED_TRAIN)
    va = pd.read_parquet(FEED_VAL)
    te = pd.read_parquet(FEED_TEST)

    s1_agg = build_s1_monthly_agg()
    X_tr = build_feeder_features(tr, s1_agg)
    X_va = build_feeder_features(va, s1_agg)
    X_te = build_feeder_features(te, s1_agg)

    X_tr["feeder_prefix"] = X_tr["feeder_prefix"].astype("category")
    X_va["feeder_prefix"] = pd.Categorical(X_va["feeder_prefix"], categories=X_tr["feeder_prefix"].cat.categories)
    X_te["feeder_prefix"] = pd.Categorical(X_te["feeder_prefix"], categories=X_tr["feeder_prefix"].cat.categories)

    # Predict billing efficiency ratio = billed_energy / input_energy (clean generalization to unseen feeders)
    inp_tr = np.maximum(tr["input_energy_kwh"].values, 1.0)
    inp_va = np.maximum(va["input_energy_kwh"].values, 1.0)
    inp_te = np.maximum(te["input_energy_kwh"].values, 1.0)

    eff_tr = np.clip(tr["billed_energy_kwh"].values / inp_tr, 0.05, 1.15)
    eff_va = np.clip(va["billed_energy_kwh"].values / inp_va, 0.05, 1.15)

    reg_eff = lgb.LGBMRegressor(objective="regression_l1", n_estimators=600, learning_rate=0.04, num_leaves=31, n_jobs=-1, random_state=42)
    reg_eff.fit(X_tr, eff_tr, eval_set=[(X_va, eff_va)], callbacks=[lgb.early_stopping(50, verbose=False)])

    pred_eff_va = np.clip(reg_eff.predict(X_va), 0.05, 1.15)
    pred_bill_va = pred_eff_va * inp_va
    y_bill_va = va["billed_energy_kwh"].values

    loss_true = 100.0 * (1.0 - y_bill_va / inp_va)
    loss_pred = 100.0 * (1.0 - pred_bill_va / inp_va)
    print(f"[Val 3b] Feeder WAPE={wape(y_bill_va, pred_bill_va):.4f} | Loss% MAE={mean_absolute_error(loss_true, loss_pred):.2f} pts")

    # Also predict amount_billed_inr and amount_collected_inr for full AT&C loss decomposition
    amt_b_tr = tr["amount_billed_inr"].values
    amt_c_tr = tr["amount_collected_inr"].values
    reg_ab = lgb.LGBMRegressor(objective="regression_l1", n_estimators=400, learning_rate=0.05, num_leaves=31, n_jobs=-1, random_state=42)
    reg_ac = lgb.LGBMRegressor(objective="regression_l1", n_estimators=400, learning_rate=0.05, num_leaves=31, n_jobs=-1, random_state=42)
    reg_ab.fit(X_tr, amt_b_tr)
    reg_ac.fit(X_tr, amt_c_tr)

    pred_eff_te = np.clip(reg_eff.predict(X_te), 0.05, 1.15)
    pred_bill_te = np.round(pred_eff_te * inp_te, 2)
    pred_ab_te = np.clip(reg_ab.predict(X_te), 1.0, None)
    pred_ac_te = np.clip(reg_ac.predict(X_te), 0.0, None)
    coll_eff_te = np.minimum(pred_ac_te / pred_ab_te, 1.0)
    atc_loss_te = np.round((1.0 - pred_eff_te * coll_eff_te) * 100.0, 2)

    sub_3b = pd.DataFrame({
        "feeder_mask_id": te["feeder_mask_id"],
        "month": pd.to_datetime(te["month"]).dt.strftime("%Y-%m-%d"),
        "pred_billed_energy_kwh": pred_bill_te,
    })
    out_3b = OUT_DIR / f"{TEAM_ID}_S3_feeders_predictions.csv"
    sub_3b.to_csv(out_3b, index=False)
    print(f"Saved {len(sub_3b):,} feeder rows to {out_3b}")

    audit_df = pd.DataFrame({
        "feeder_mask_id": te["feeder_mask_id"],
        "feeder_name": te["feeder_name"],
        "month": pd.to_datetime(te["month"]).dt.strftime("%Y-%m-%d"),
        "input_energy_kwh": te["input_energy_kwh"],
        "pred_billed_energy_kwh": pred_bill_te,
        "billing_eff_pct": np.round(pred_eff_te * 100.0, 2),
        "collection_eff_pct": np.round(coll_eff_te * 100.0, 2),
        "atc_loss_pct": atc_loss_te,
        "energy_loss_kwh": np.round(np.maximum(inp_te - pred_bill_te, 0.0), 2),
    })
    audit_df.to_parquet(OUT_DIR / "dashboard_p3_feeders.parquet", index=False)
    print(f"Saved UI feeder audit artifact to {OUT_DIR / 'dashboard_p3_feeders.parquet'}")


def main() -> None:
    run_task_3a()
    run_task_3b()


if __name__ == "__main__":
    main()
