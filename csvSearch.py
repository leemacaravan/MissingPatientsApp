import argparse
import pandas as pd
import re
import numpy as np

def find_col(df, candidates):
    for c in candidates:
        if c in df.columns:
            return c
    raise KeyError(f"Missing required column. Tried: {candidates}\nFound columns: {list(df.columns)}")

def normalize_id(series: pd.Series) -> pd.Series:
    return series.astype(str).str.strip().str.upper()

def parse_age_years(age_series: pd.Series) -> pd.Series:
    # Handles "4 yrs", "4 years", "4", etc.
    def f(x):
        if pd.isna(x): return np.nan
        m = re.search(r"(\d+)", str(x))
        return float(m.group(1)) if m else np.nan
    return age_series.apply(f)

def main(active_csv: str, well_csv: str, out_csv: str, filter_age_years: int | None):
    active = pd.read_csv(active_csv, dtype=str)
    well = pd.read_csv(well_csv, dtype=str)

    active_id_col = find_col(active, ["Patient Identifier", "Patient Record Number", "Patient ID"])
    well_id_col   = find_col(well,   ["Patient Identifier", "Patient Record Number", "Patient Record Number (MRN)", "Patient ID"])

    active_ids = set(normalize_id(active[active_id_col]))
    well_ids   = set(normalize_id(well[well_id_col]))

    # Missing = in active roster but NOT in the "well/physical within X window" roster
    missing_ids = active_ids - well_ids
    missing = active[normalize_id(active[active_id_col]).isin(missing_ids)].copy()

    # Keep only truly active patients if column exists
    if "Active" in missing.columns:
        missing = missing[missing["Active"].astype(str).str.strip().str.lower().isin(["yes", "true", "1"])].copy()

    # Optional: filter to a specific age (ex: 4-year-olds)
    if filter_age_years is not None and "Age" in missing.columns:
        missing["AgeYears"] = parse_age_years(missing["Age"])
        missing = missing[missing["AgeYears"] == filter_age_years].copy()

    # Add flags
    missing["Flag"] = "MISSING_PHYSICAL_IN_WINDOW"
    missing["Rule"] = "3–17: annual physical (12 months)"

    # Choose useful output columns if present
    preferred_cols = [
        "Patient Last Name","Patient First Name", active_id_col,
        "Date of Birth","Age","Most Recent Visit Date",
        "Preferred Method of Communication","Home Phone","Mobile Phone","Email Address",
        "Flag","Rule"
    ]
    out_cols = [c for c in preferred_cols if c in missing.columns]
    missing[out_cols].to_csv(out_csv, index=False)

    print(f"Active roster rows: {len(active):,}")
    print(f"Well roster rows:   {len(well):,}")
    print(f"Missing (active):   {len(missing):,}")
    print(f"Wrote: {out_csv}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--active", required=True, help="Active Patients CSV")
    parser.add_argument("--well", required=True, help="Well/Physical Patients CSV (filtered)")
    parser.add_argument("--out", default="missing_physical.csv", help="Output CSV")
    parser.add_argument("--age", type=int, default=None, help="Optional: filter to specific age in years (e.g., 4)")
    args = parser.parse_args()
    main(args.active, args.well, args.out, args.age)
