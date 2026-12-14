# Trinode-AI — Problem 3: AT&C Loss Reduction & Power Theft Detection (`S3`)

## Structure
- `ml/` — Dual-task LightGBM + CatBoost GPU pipelines (3a Inspections + 3b Feeder Energy linked with S1 15-min feeder dynamics).
- `app/` — Flask Vigilance & Energy Audit Dashboard (Satyabrata & Trupti).

## Quickstart
```powershell
pip install -r requirements.txt
python ml/01_baseline_eval.py
```

**Data Security:** Never commit `.parquet`, `.csv`, model weights, or `local_outputs/` to GitHub.
