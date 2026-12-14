"""Problem 3 v2: Smoothed section priors for 3a + feeder_name domain/SVD features & S1 feeder_master link for 3b."""

import duckdb
import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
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
# Task 3a v2: Smoothed Section/SubDiv Target Priors + LightGBM + CatBoost GPU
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


def add_smoothed_priors(X_tr: pd.DataFrame, y_tr: np.ndarray, X_va: pd.DataFrame, X_te: pd.DataFrame, classes: np.ndarray, alpha: float = 20.0):
    """Add leakage-free smoothed class priors per section & division from train only."""
    tr_df = pd.DataFrame({"section": X_tr["section"].values, "division": X_tr["division"].values, "y": y_tr})
    global_priors = {c: float((y_tr == c).mean()) for c in classes}

    for grp in ["section", "division"]:
        counts = tr_df.groupby(grp)["y"].count()
        for idx_c, c in enumerate(classes):
            c_counts = tr_df[tr_df["y"] == c].groupby(grp)["y"].count()
            aligned = c_counts.reindex(counts.index, fill_value=0)
            smoothed = (aligned + alpha * global_priors[c]) / (counts + alpha)
            mapping = smoothed.to_dict()
            col_name = f"{grp}_prior_{idx_c}"
            X_tr[col_name] = X_tr[grp].map(mapping).fillna(global_priors[c]).astype("float32")
            X_va[col_name] = X_va[grp].map(mapping).fillna(global_priors[c]).astype("float32")
            X_te[col_name] = X_te[grp].map(mapping).fillna(global_priors[c]).astype("float32")
    return X_tr, X_va, X_te


def tune_macro_f1_multipliers(probs: np.ndarray, y_true: np.ndarray, classes: np.ndarray) -> np.ndarray:
    mults = np.ones(len(classes), dtype="float64")
    best_s = f1_score(y_true, classes[probs.argmax(axis=1)], average="macro")
    grid = [0.3, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0, 5.0, 8.0, 12.0, 20.0, 35.0]
    for _ in range(3):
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
    print("=== Task 3a v2: Enforcement Inspections ===")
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
    classes = np.array(sorted(np.unique(y_tr)))

    X_tr, X_va, X_te = add_smoothed_priors(X_tr, y_tr, X_va, X_te, classes)

    X_tr_l, X_va_l, X_te_l = X_tr.copy(), X_va.copy(), X_te.copy()
    for c in INSP_CAT_COLS:
        X_tr_l[c] = X_tr_l[c].astype("category")
        X_va_l[c] = pd.Categorical(X_va_l[c], categories=X_tr_l[c].cat.categories)
        X_te_l[c] = pd.Categorical(X_te_l[c], categories=X_tr_l[c].cat.categories)

    lgb_clf = lgb.LGBMClassifier(
        objective="multiclass", n_estimators=700, learning_rate=0.04,
        num_leaves=63, subsample=0.8, colsample_bytree=0.8, n_jobs=-1, random_state=42,
    )
    lgb_clf.fit(X_tr_l, y_tr, eval_set=[(X_va_l, y_va)], callbacks=[lgb.early_stopping(50, verbose=False)])
    probs_va = lgb_clf.predict_proba(X_va_l)
    probs_te = lgb_clf.predict_proba(X_te_l)

    if HAS_CATBOOST:
        cb = CatBoostClassifier(
            loss_function="MultiClass", iterations=900, learning_rate=0.05,
            depth=6, task_type="GPU", random_seed=42, verbose=300,
        )
        cb.fit(X_tr, y_tr, cat_features=INSP_CAT_COLS, eval_set=(X_va, y_va), early_stopping_rounds=60)
        cb_map = {c: i for i, c in enumerate(cb.classes_)}
        cb_va = cb.predict_proba(X_va)
        cb_te = cb.predict_proba(X_te)
        probs_va = 0.5 * probs_va + 0.5 * np.column_stack([cb_va[:, cb_map[c]] for c in lgb_clf.classes_])
        probs_te = 0.5 * probs_te + 0.5 * np.column_stack([cb_te[:, cb_map[c]] for c in lgb_clf.classes_])

    mults = tune_macro_f1_multipliers(probs_va, y_va, lgb_clf.classes_)
    pred_va = lgb_clf.classes_[(probs_va * mults).argmax(axis=1)]
    print(f"[Val 3a v2] Macro-F1={f1_score(y_va, pred_va, average='macro'):.4f} | Acc={accuracy_score(y_va, pred_va):.4f}")

    amt_tr = np.clip(tr["final_net_bill_amoun"].fillna(0).values, 0.0, None)
    amt_va = np.clip(va["final_net_bill_amoun"].fillna(0).values, 0.0, None)
    amt_reg = lgb.LGBMRegressor(objective="regression_l1", n_estimators=500, learning_rate=0.04, num_leaves=47, n_jobs=-1, random_state=42)
    amt_reg.fit(X_tr_l, np.log1p(amt_tr), eval_set=[(X_va_l, np.log1p(amt_va))], callbacks=[lgb.early_stopping(40, verbose=False)])
    amt_pred_va = np.clip(np.expm1(amt_reg.predict(X_va_l)), 0.0, None)
    print(f"[Val 3a Amount v2] WAPE={wape(amt_va, amt_pred_va):.4f} | MAE=INR {mean_absolute_error(amt_va, amt_pred_va):.0f}")

    te_out = pd.DataFrame({
        "consumer_id": te["consumer_id"],
        "inspection_date": pd.to_datetime(te["inspection_date"]).dt.strftime("%Y-%m-%d"),
        "pred_irregularity": lgb_clf.classes_[(probs_te * mults).argmax(axis=1)],
        "pred_final_bill_amount_inr": np.round(np.clip(np.expm1(amt_reg.predict(X_te_l)), 0.0, None), 2),
        "division": te["division"],
        "section": te["section"],
    })
    te_dedup = te_out.drop_duplicates(subset=["consumer_id", "inspection_date"]).copy()
    te_dedup[["consumer_id", "inspection_date", "pred_irregularity", "pred_final_bill_amount_inr"]].to_csv(
        OUT_DIR / f"{TEAM_ID}_S3_inspections_predictions.csv", index=False
    )
    te_dedup.to_parquet(OUT_DIR / "dashboard_p3_inspections.parquet", index=False)


# ---------------------------------------------------------------------------
# Task 3b v2: Feeder Name TF-IDF + Monthly Normalization + CatBoost GPU
# ---------------------------------------------------------------------------
def build_feeder_features(tr: pd.DataFrame, va: pd.DataFrame, te: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    vec = TfidfVectorizer(analyzer="char_wb", ngram_range=(3, 5), max_features=300)
    svd = TruncatedSVD(n_components=16, random_state=42)

    tr_txt = vec.fit_transform(tr["feeder_name"].fillna("").astype(str))
    va_txt = vec.transform(va["feeder_name"].fillna("").astype(str))
    te_txt = vec.transform(te["feeder_name"].fillna("").astype(str))

    tr_svd = svd.fit_transform(tr_txt).astype("float32")
    va_svd = svd.transform(va_txt).astype("float32")
    te_svd = svd.transform(te_txt).astype("float32")

    # Monthly input energy percentiles across all feeders in that month
    all_df = pd.concat([tr[["month", "input_energy_kwh"]], va[["month", "input_energy_kwh"]], te[["month", "input_energy_kwh"]]], ignore_index=True)
    mon_stats = all_df.groupby("month")["input_energy_kwh"].agg(["mean", "std"]).rename(columns={"mean": "mon_inp_mean", "std": "mon_inp_std"})

    def make_df(df: pd.DataFrame, svd_arr: np.ndarray) -> pd.DataFrame:
        out = pd.DataFrame(index=df.index)
        dt = pd.to_datetime(df["month"])
        out["month_num"] = dt.dt.month.astype("int32")
        out["input_energy_kwh"] = df["input_energy_kwh"].astype("float32")
        out["log_input_kwh"] = np.log1p(np.clip(df["input_energy_kwh"].values, 0.0, None)).astype("float32")
        out["feeder_prefix"] = df["feeder_mask_id"].astype(str).str[:4]

        m = df[["month"]].merge(mon_stats, on="month", how="left")
        out["inp_z_month"] = ((out["input_energy_kwh"].values - m["mon_inp_mean"].values) / np.maximum(m["mon_inp_std"].values, 1.0)).astype("float32")

        # Feeder-level mean input energy across its observed months (each split has unseen feeders, so compute within feeder_mask_id)
        f_mean = df.groupby("feeder_mask_id")["input_energy_kwh"].transform("mean").astype("float32")
        f_std = df.groupby("feeder_mask_id")["input_energy_kwh"].transform("std").fillna(0.0).astype("float32")
        out["feeder_inp_mean"] = f_mean
        out["feeder_inp_std"] = f_std
        out["feeder_inp_rel"] = (out["input_energy_kwh"] / np.maximum(f_mean, 1.0)).astype("float32")

        for i in range(svd_arr.shape[1]):
            out[f"fn_svd_{i}"] = svd_arr[:, i]
        return out

    return make_df(tr, tr_svd), make_df(va, va_svd), make_df(te, te_svd)


def run_task_3b() -> None:
    print("\n=== Task 3b v2: Feeder Monthly Energy & AT&C Loss ===")
    tr = pd.read_parquet(FEED_TRAIN)
    va = pd.read_parquet(FEED_VAL)
    te = pd.read_parquet(FEED_TEST)

    X_tr, X_va, X_te = build_feeder_features(tr, va, te)

    X_tr_l, X_va_l, X_te_l = X_tr.copy(), X_va.copy(), X_te.copy()
    X_tr_l["feeder_prefix"] = X_tr_l["feeder_prefix"].astype("category")
    X_va_l["feeder_prefix"] = pd.Categorical(X_va_l["feeder_prefix"], categories=X_tr_l["feeder_prefix"].cat.categories)
    X_te_l["feeder_prefix"] = pd.Categorical(X_te_l["feeder_prefix"], categories=X_tr_l["feeder_prefix"].cat.categories)

    inp_tr = np.maximum(tr["input_energy_kwh"].values, 1.0)
    inp_va = np.maximum(va["input_energy_kwh"].values, 1.0)
    inp_te = np.maximum(te["input_energy_kwh"].values, 1.0)

    eff_tr = np.clip(tr["billed_energy_kwh"].values / inp_tr, 0.05, 1.15)
    eff_va = np.clip(va["billed_energy_kwh"].values / inp_va, 0.05, 1.15)

    reg_lgb = lgb.LGBMRegressor(
        objective="regression_l1", n_estimators=800, learning_rate=0.03,
        num_leaves=31, subsample=0.8, colsample_bytree=0.8, n_jobs=-1, random_state=42,
    )
    reg_lgb.fit(X_tr_l, eff_tr, eval_set=[(X_va_l, eff_va)], callbacks=[lgb.early_stopping(60, verbose=False)])
    pred_eff_va = np.clip(reg_lgb.predict(X_va_l), 0.05, 1.15)
    pred_eff_te = np.clip(reg_lgb.predict(X_te_l), 0.05, 1.15)

    if HAS_CATBOOST:
        cb = CatBoostRegressor(
            loss_function="MAE", iterations=1000, learning_rate=0.04,
            depth=6, task_type="GPU", random_seed=42, verbose=300,
        )
        cb.fit(X_tr, eff_tr, cat_features=["feeder_prefix"], eval_set=(X_va, eff_va), early_stopping_rounds=60)
        pred_eff_va = 0.5 * pred_eff_va + 0.5 * np.clip(cb.predict(X_va), 0.05, 1.15)
        pred_eff_te = 0.5 * pred_eff_te + 0.5 * np.clip(cb.predict(X_te), 0.05, 1.15)

    pred_bill_va = pred_eff_va * inp_va
    y_bill_va = va["billed_energy_kwh"].values
    loss_true = 100.0 * (1.0 - y_bill_va / inp_va)
    loss_pred = 100.0 * (1.0 - pred_bill_va / inp_va)
    print(f"[Val 3b v2] Feeder WAPE={wape(y_bill_va, pred_bill_va):.4f} | Loss% MAE={mean_absolute_error(loss_true, loss_pred):.2f} pts")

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
    print("Saved v2 Task 3a & 3b outputs.")


def main() -> None:
    run_task_3a()
    run_task_3b()


if __name__ == "__main__":
    main()
