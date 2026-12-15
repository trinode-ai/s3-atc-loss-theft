"""Problem 3 v3: Task 3b upgraded with S1 feeder_master (circle/division/substation) + S1 15-min feeder_load_survey join."""

import duckdb
import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import mean_absolute_error

from config import FEED_TEST, FEED_TRAIN, FEED_VAL, OUT_DIR, S1_DATA_DIR, TEAM_ID

try:
    from catboost import CatBoostRegressor
    HAS_CATBOOST = True
except ImportError:
    HAS_CATBOOST = False


def wape(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    denom = np.sum(np.abs(y_true))
    return float(np.sum(np.abs(y_true - y_pred)) / denom) if denom > 0 else 0.0


def load_s1_bridge() -> tuple[pd.DataFrame, pd.DataFrame]:
    """Load S1 feeder_master (by feeder6) and monthly S1 15-min aggregates (by METER_CODE, month_ym)."""
    fm_path = str(S1_DATA_DIR / "reference" / "feeder_master.parquet")
    s1_train = str(S1_DATA_DIR / "train" / "feeder_load_survey" / "*.parquet")
    s1_val = str(S1_DATA_DIR / "val" / "feeder_load_survey" / "*.parquet")

    con = duckdb.connect()
    fm = con.sql(f"""
        SELECT
            RIGHT(CAST(feeder_mask_id AS VARCHAR), 6) AS feeder6,
            ANY_VALUE(circle) AS circle,
            ANY_VALUE(division) AS division,
            ANY_VALUE(substation) AS substation,
            ANY_VALUE(METER_CODE) AS METER_CODE
        FROM read_parquet('{fm_path}')
        GROUP BY 1
    """).df()

    s1_mon = con.sql(f"""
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
            METER_CODE,
            STRFTIME(DATE_TRUNC('month', ts), '%Y-%m') AS month_ym,
            SUM(kwh_i)::FLOAT AS s1_kwh_sum,
            AVG(kwh_i)::FLOAT AS s1_kwh_mean,
            MAX(kwh_i)::FLOAT AS s1_kwh_max,
            STDDEV_SAMP(kwh_i)::FLOAT AS s1_kwh_std,
            AVG(CASE WHEN kwh_i <= 0.0001 THEN 1.0 ELSE 0.0 END)::FLOAT AS s1_zero_rate,
            AVG(CASE WHEN EXTRACT(hour FROM ts) BETWEEN 18 AND 22 THEN kwh_i ELSE NULL END)::FLOAT AS s1_peak_mean,
            SUM(COALESCE(kwh_e, 0.0))::FLOAT AS s1_kwh_exp_sum,
            COUNT(*)::INT AS s1_n_slots
        FROM all_s1
        GROUP BY 1, 2
    """).df()
    return fm, s1_mon


def build_features(
    tr: pd.DataFrame,
    va: pd.DataFrame,
    te: pd.DataFrame,
    fm: pd.DataFrame,
    s1_mon: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), max_features=300)
    svd = TruncatedSVD(n_components=12, random_state=42)
    tr_svd = svd.fit_transform(vec.fit_transform(tr["feeder_name"].fillna("").astype(str))).astype("float32")
    va_svd = svd.transform(vec.transform(va["feeder_name"].fillna("").astype(str))).astype("float32")
    te_svd = svd.transform(vec.transform(te["feeder_name"].fillna("").astype(str))).astype("float32")

    all_df = pd.concat([tr[["month", "input_energy_kwh"]], va[["month", "input_energy_kwh"]], te[["month", "input_energy_kwh"]]], ignore_index=True)
    mon_stats = all_df.groupby("month")["input_energy_kwh"].agg(["mean", "std"]).rename(columns={"mean": "mon_inp_mean", "std": "mon_inp_std"})

    def make_df(df: pd.DataFrame, svd_arr: np.ndarray) -> pd.DataFrame:
        out = pd.DataFrame(index=df.index)
        dt = pd.to_datetime(df["month"])
        out["month_num"] = dt.dt.month.astype("int32")
        out["month_ym"] = dt.dt.strftime("%Y-%m")
        out["input_energy_kwh"] = df["input_energy_kwh"].astype("float32")
        out["log_input_kwh"] = np.log1p(np.clip(df["input_energy_kwh"].values, 0.0, None)).astype("float32")
        out["feeder6"] = df["feeder_mask_id"].astype(str).str[-6:]
        out["feeder_prefix"] = df["feeder_mask_id"].astype(str).str[:4]

        m = df[["month"]].merge(mon_stats, on="month", how="left")
        out["inp_z_month"] = ((out["input_energy_kwh"].values - m["mon_inp_mean"].values) / np.maximum(m["mon_inp_std"].values, 1.0)).astype("float32")

        f_mean = df.groupby("feeder_mask_id")["input_energy_kwh"].transform("mean").astype("float32")
        f_std = df.groupby("feeder_mask_id")["input_energy_kwh"].transform("std").fillna(0.0).astype("float32")
        out["feeder_inp_mean"] = f_mean
        out["feeder_inp_std"] = f_std
        out["feeder_inp_rel"] = (out["input_energy_kwh"] / np.maximum(f_mean, 1.0)).astype("float32")

        # Join S1 feeder_master & S1 15-min monthly stats
        out = out.merge(fm, on="feeder6", how="left")
        out = out.merge(s1_mon, on=["METER_CODE", "month_ym"], how="left")
        out["s1_to_input_ratio"] = (out["s1_kwh_sum"] / np.maximum(out["input_energy_kwh"], 1.0)).astype("float32")
        out["s1_peak_to_mean"] = (out["s1_peak_mean"] / np.maximum(out["s1_kwh_mean"], 0.01)).astype("float32")

        for c in ["circle", "division", "substation"]:
            out[c] = out[c].fillna("UNMATCHED").astype(str)

        for i in range(svd_arr.shape[1]):
            out[f"fn_svd_{i}"] = svd_arr[:, i]

        return out.drop(columns=["feeder6", "month_ym", "METER_CODE"])

    return make_df(tr, tr_svd), make_df(va, va_svd), make_df(te, te_svd)


def add_smoothed_eff_priors(X_tr: pd.DataFrame, eff_tr: np.ndarray, X_va: pd.DataFrame, X_te: pd.DataFrame, alpha: float = 15.0):
    global_mean = float(np.mean(eff_tr))
    tmp = pd.DataFrame({"circle": X_tr["circle"].values, "division": X_tr["division"].values, "eff": eff_tr})
    for col in ["circle", "division"]:
        stats = tmp.groupby(col)["eff"].agg(["count", "sum"])
        smoothed = ((stats["sum"] + alpha * global_mean) / (stats["count"] + alpha)).to_dict()
        X_tr[f"{col}_eff_prior"] = X_tr[col].map(smoothed).fillna(global_mean).astype("float32")
        X_va[f"{col}_eff_prior"] = X_va[col].map(smoothed).fillna(global_mean).astype("float32")
        X_te[f"{col}_eff_prior"] = X_te[col].map(smoothed).fillna(global_mean).astype("float32")
    return X_tr, X_va, X_te


def main() -> None:
    print("Loading S3 feeder monthly & S1 bridge...")
    tr = pd.read_parquet(FEED_TRAIN)
    va = pd.read_parquet(FEED_VAL)
    te = pd.read_parquet(FEED_TEST)

    fm, s1_mon = load_s1_bridge()
    X_tr, X_va, X_te = build_features(tr, va, te, fm, s1_mon)
    matched_pct = (X_va["circle"] != "UNMATCHED").mean() * 100
    print(f"[S1 Bridge] Val matched via feeder_master: {matched_pct:.1f}%")

    inp_tr = np.maximum(tr["input_energy_kwh"].values, 1.0)
    inp_va = np.maximum(va["input_energy_kwh"].values, 1.0)
    inp_te = np.maximum(te["input_energy_kwh"].values, 1.0)
    eff_tr = np.clip(tr["billed_energy_kwh"].values / inp_tr, 0.05, 1.15)
    eff_va = np.clip(va["billed_energy_kwh"].values / inp_va, 0.05, 1.15)

    X_tr, X_va, X_te = add_smoothed_eff_priors(X_tr, eff_tr, X_va, X_te)

    cat_cols = ["feeder_prefix", "circle", "division", "substation"]
    X_tr_l, X_va_l, X_te_l = X_tr.copy(), X_va.copy(), X_te.copy()
    for c in cat_cols:
        X_tr_l[c] = X_tr_l[c].astype("category")
        X_va_l[c] = pd.Categorical(X_va_l[c], categories=X_tr_l[c].cat.categories)
        X_te_l[c] = pd.Categorical(X_te_l[c], categories=X_tr_l[c].cat.categories)

    reg_lgb = lgb.LGBMRegressor(
        objective="regression_l1", n_estimators=900, learning_rate=0.03,
        num_leaves=31, subsample=0.8, colsample_bytree=0.8, reg_lambda=5.0, n_jobs=-1, random_state=42,
    )
    reg_lgb.fit(X_tr_l, eff_tr, eval_set=[(X_va_l, eff_va)], callbacks=[lgb.early_stopping(60, verbose=False)])
    pred_eff_va = np.clip(reg_lgb.predict(X_va_l), 0.05, 1.15)
    pred_eff_te = np.clip(reg_lgb.predict(X_te_l), 0.05, 1.15)

    if HAS_CATBOOST:
        cb = CatBoostRegressor(
            loss_function="MAE", iterations=1200, learning_rate=0.04,
            depth=6, task_type="GPU", random_seed=42, verbose=300,
        )
        cb.fit(X_tr, eff_tr, cat_features=cat_cols, eval_set=(X_va, eff_va), early_stopping_rounds=60)
        pred_eff_va = 0.5 * pred_eff_va + 0.5 * np.clip(cb.predict(X_va), 0.05, 1.15)
        pred_eff_te = 0.5 * pred_eff_te + 0.5 * np.clip(cb.predict(X_te), 0.05, 1.15)

    pred_bill_va = pred_eff_va * inp_va
    y_bill_va = va["billed_energy_kwh"].values
    loss_true = 100.0 * (1.0 - y_bill_va / inp_va)
    loss_pred = 100.0 * (1.0 - pred_bill_va / inp_va)
    print(f"[Val 3b v3 (S1-Linked)] Feeder WAPE={wape(y_bill_va, pred_bill_va):.4f} | Loss% MAE={mean_absolute_error(loss_true, loss_pred):.2f} pts")

    reg_ab = lgb.LGBMRegressor(objective="regression_l1", n_estimators=500, learning_rate=0.04, num_leaves=31, n_jobs=-1, random_state=42)
    reg_ac = lgb.LGBMRegressor(objective="regression_l1", n_estimators=500, learning_rate=0.04, num_leaves=31, n_jobs=-1, random_state=42)
    reg_ab.fit(X_tr_l, tr["amount_billed_inr"].values)
    reg_ac.fit(X_tr_l, tr["amount_collected_inr"].values)

    pred_bill_te = np.round(pred_eff_te * inp_te, 2)
    pred_ab_te = np.clip(reg_ab.predict(X_te_l), 1.0, None)
    pred_ac_te = np.clip(reg_ac.predict(X_te_l), 0.0, None)
    coll_eff_te = np.minimum(pred_ac_te / pred_ab_te, 1.0)
    atc_loss_te = np.round((1.0 - pred_eff_te * coll_eff_te) * 100.0, 2)

    pd.DataFrame({
        "feeder_mask_id": te["feeder_mask_id"],
        "month": pd.to_datetime(te["month"]).dt.strftime("%Y-%m-%d"),
        "pred_billed_energy_kwh": pred_bill_te,
    }).to_csv(OUT_DIR / f"{TEAM_ID}_S3_feeders_predictions.csv", index=False)

    pd.DataFrame({
        "feeder_mask_id": te["feeder_mask_id"],
        "feeder_name": te["feeder_name"],
        "month": pd.to_datetime(te["month"]).dt.strftime("%Y-%m-%d"),
        "input_energy_kwh": te["input_energy_kwh"],
        "pred_billed_energy_kwh": pred_bill_te,
        "billing_eff_pct": np.round(pred_eff_te * 100.0, 2),
        "collection_eff_pct": np.round(coll_eff_te * 100.0, 2),
        "atc_loss_pct": atc_loss_te,
        "energy_loss_kwh": np.round(np.maximum(inp_te - pred_bill_te, 0.0), 2),
    }).to_parquet(OUT_DIR / "dashboard_p3_feeders.parquet", index=False)
    print("Saved v3 S1-linked 3b predictions & UI artifact.")


if __name__ == "__main__":
    main()
