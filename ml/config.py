"""Shared local paths for Problem 3 (kept strictly outside git)."""

import os
from pathlib import Path

DATA_DIR = Path(os.getenv("S3_DATA_DIR", r"D:\OIE\statement_3"))
S1_DATA_DIR = Path(os.getenv("S1_DATA_DIR", r"D:\OIE\statement_1"))
OUT_DIR = Path(os.getenv("S3_OUT_DIR", r"D:\OIE\local_outputs\P3"))
OUT_DIR.mkdir(parents=True, exist_ok=True)

INSP_TRAIN = str(DATA_DIR / "train" / "enforcement_inspections.parquet")
INSP_VAL = str(DATA_DIR / "val" / "enforcement_inspections.parquet")
INSP_TEST = str(DATA_DIR / "test" / "enforcement_inspections.parquet")

FEED_TRAIN = str(DATA_DIR / "train" / "feeder_energy_monthly.parquet")
FEED_VAL = str(DATA_DIR / "val" / "feeder_energy_monthly.parquet")
FEED_TEST = str(DATA_DIR / "test" / "feeder_energy_monthly.parquet")

TEAM_ID = os.getenv("TEAM_ID", "Trinode-AI")
