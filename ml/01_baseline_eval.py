"""Problem 3 schema check and baseline evaluation on Val."""

import numpy as np
import pandas as pd
from sklearn.metrics import accuracy_score, f1_score, mean_absolute_error

from config import FEED_TEST, FEED_TRAIN, FEED_VAL, INSP_TEST, INSP_TRAIN, INSP_VAL


def find_col(cols: list[str], candidates: list[str]) -> str:
    lower_map = {c.lower(): c for c in cols}
    for cand in candidates:
        if cand.lower() in lower_map:
            return lower_map[cand.lower()]
    raise KeyError(f"None of {candidates} found in {cols}")


def wape(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    denom = np.sum(np.abs(y_true))
    return float(np.sum(np.abs(y_true - y_pred)) / denom) if denom > 0 else 0.0


def main() -> None:
    insp_tr = pd.read_parquet(INSP_TRAIN)
    insp_va = pd.read_parquet(INSP_VAL)
    insp_te = pd.read_parquet(INSP_TEST)

    feed_tr = pd.read_parquet(FEED_TRAIN)
    feed_va = pd.read_parquet(FEED_VAL)
    feed_te = pd.read_parquet(FEED_TEST)

    print(f"Inspections: train={insp_tr.shape}, val={insp_va.shape}, test={insp_te.shape}")
    print("Inspections train cols:", list(insp_tr.columns))
    print("Inspections test cols :", list(insp_te.columns))
    print(f"Feeder monthly: train={feed_tr.shape}, val={feed_va.shape}, test={feed_te.shape}")
    print("Feeder train cols:", list(feed_tr.columns))
    print("Feeder test cols :", list(feed_te.columns))

    # 3a: Inspections baseline (most common irregularity per division)
    div_col = find_col(list(insp_tr.columns), ["division", "division_name", "div"])
    irr_col = find_col(list(insp_tr.columns), ["irregularity_found", "irregularity", "irregularity_type"])
    div_mode = insp_tr.groupby(div_col)[irr_col].agg(lambda s: s.dropna().mode().iloc[0]).to_dict()
    global_irr = insp_tr[irr_col].dropna().mode().iloc[0]
    pred_irr = insp_va[div_col].map(div_mode).fillna(global_irr).astype(str)
    valid_mask = insp_va[irr_col].notna()
    print(f"[Baseline 3a Val] Inspection Macro-F1={f1_score(insp_va.loc[valid_mask, irr_col].astype(str), pred_irr[valid_mask], average='macro'):.4f} | Acc={accuracy_score(insp_va.loc[valid_mask, irr_col].astype(str), pred_irr[valid_mask]):.4f}")

    # 3b: Feeder billed energy baseline (input_energy * 0.681)
    inp_col = find_col(list(feed_tr.columns), ["input_energy", "input_energy_kwh", "energy_input"])
    bill_col = find_col(list(feed_tr.columns), ["billed_energy", "billed_energy_kwh", "energy_billed"])
    y_true = feed_va[bill_col].values.astype("float64")
    y_inp = feed_va[inp_col].values.astype("float64")
    y_pred = y_inp * 0.681

    loss_true = 100.0 * (1.0 - y_true / np.maximum(y_inp, 1e-6))
    loss_pred = 100.0 * (1.0 - y_pred / np.maximum(y_inp, 1e-6))
    print(f"[Baseline 3b Val] Feeder WAPE={wape(y_true, y_pred):.4f} | Loss% MAE={mean_absolute_error(loss_true, loss_pred):.2f} pts")

    distinct_insp = insp_te[["consumer_id", "inspection_date"]].drop_duplicates().shape[0]
    print(f"[Test Keys] Inspections distinct={distinct_insp:,} (rows={len(insp_te):,}) | Feeders={len(feed_te):,}")


if __name__ == "__main__":
    main()
