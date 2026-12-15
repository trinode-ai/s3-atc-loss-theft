"""Privacy-safe check of S1 <-> S3 feeder_master join rate (prints column names & % match only)."""

import duckdb
import pandas as pd
from config import FEED_TRAIN, S1_DATA_DIR

fm = pd.read_parquet(S1_DATA_DIR / "reference" / "feeder_master.parquet")
print("S1 feeder_master columns:", list(fm.columns), "| shape:", fm.shape)

s3 = pd.read_parquet(FEED_TRAIN)
s3_f6 = set(s3["feeder_mask_id"].astype(str).str[-6:])

for col in fm.columns:
    vals = fm[col].dropna().astype(str)
    match_full = vals.isin(s3_f6).mean() * 100
    match_last6 = vals.str[-6:].isin(s3_f6).mean() * 100
    if match_full > 0 or match_last6 > 0:
        print(f"Column '{col}': full match={match_full:.1f}% | last6 match={match_last6:.1f}%")
