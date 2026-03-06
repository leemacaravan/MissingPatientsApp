from flask import Flask, render_template, request, send_file, flash, redirect, url_for
import pandas as pd
from datetime import date
import io
import os
import re

app = Flask(__name__)
app.secret_key = os.urandom(24)  # For flash messages
app.config['MAX_CONTENT_LENGTH'] = 16 * 1024 * 1024  # 16MB max file size

# ---- Column name candidates ----
ID_COL_CANDIDATES = ["Patient Identifier", "Patient Record Number", "Patient Record Number (MRN)", "Patient ID"]
INSURANCE_ID_COL_CANDIDATES = ["Patient Identifier", "Patient Record Number", "Patient Record Number (MRN)", "Patient ID", "Patient"]
DOB_COL_CANDIDATES = ["Date of Birth", "DOB", "Birth Date"]
ANY_VISIT_COL_CANDIDATES = ["Most Recent Visit Date", "Last Visit Date", "Recent Visit Date"]
WELL_VISIT_COL_CANDIDATES = ["Most Recent Visit Date", "Last Visit Date", "Recent Visit Date", "Well Visit Date"]

CONTACT_COLS = [
    "Patient Last Name", "Patient First Name",
    "Sex",
    "Preferred Method of Communication",
    "Home Phone", "Mobile Phone", "Office Phone", "Email Address",
    "Active"
]
# Alternate column names used by some exports (e.g. "First name" / "Last name") so missing CSV includes names
NAME_COLS = [
    "Patient Last Name", "Patient First Name", "Patient Middle Name",
    "Last name", "First name", "Middle name",
]
OUTPUT_CONTACT_AND_NAMES = list(dict.fromkeys(CONTACT_COLS + NAME_COLS))  # order preserved, no dupes

def find_col(df, candidates):
    """Find the first column that exists in the dataframe"""
    for c in candidates:
        if c in df.columns:
            return c
    raise KeyError(f"Missing required column. Tried: {candidates}\nFound columns: {list(df.columns)}")


def find_col_optional(df, candidates):
    """Find the first column that exists, or return None"""
    for c in candidates:
        if c in df.columns:
            return c
    return None


def _normalize_name_key(last: str, first: str) -> str:
    """Build a key for name-based matching: 'LAST,FIRST' normalized."""
    l = str(last or "").strip().upper().replace("  ", " ")
    f = str(first or "").strip().upper().replace("  ", " ")
    return f"{l},{f}" if (l or f) else ""


def _normalize_patient_cell(val: str) -> tuple[str | None, str | None]:
    """
    If value looks like 'Last, First' return (last, first). If like 'First Last' (no comma), return (last, first).
    Otherwise return (None, None) so caller treats as ID only.
    """
    val = (val or "").strip()
    if not val or len(val) < 2:
        return (None, None)
    if "," in val:
        parts = val.split(",", 1)
        return (parts[0].strip().upper(), parts[1].strip().upper())
    # "First Last" (e.g. "John Smith") -> last word = last name, rest = first name
    words = val.upper().split()
    if len(words) >= 2:
        return (words[-1], " ".join(words[:-1]))
    return (None, None)


def parse_insurance_csv(file, default_name: str) -> tuple[str, set[str], set[str]]:
    """
    Parse an insurance payer list CSV.
    Returns (insurance_name, set of normalized patient IDs, set of normalized name keys 'LAST,FIRST').
    Handles "Payer List for HEALTH FIRST" header format.
    Payer "Patient" column is often names (Last, First); we use both ID and name for matching.
    """
    raw = file.read()
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", errors="replace")
    file.seek(0)

    first_line = raw.split("\n")[0] if raw else ""
    m = re.search(r"Payer List for (.+)", first_line, re.I)
    insurance_name = m.group(1).strip() if m else default_name
    skip = 1 if m else 0
    df = pd.read_csv(io.StringIO(raw), dtype=str, skiprows=skip)

    id_col = find_col_optional(df, INSURANCE_ID_COL_CANDIDATES)
    if id_col is None:
        return insurance_name, set(), set()

    id_set = set()
    name_key_set = set()
    for v in df[id_col].dropna():
        v = (v or "").strip()
        if not v:
            continue
        # Always add normalized value as ID (for MRN-style columns)
        id_set.add(str(v).strip().upper())
        # If value looks like "Last, First", also add for name matching
        last_first = _normalize_patient_cell(v)
        if last_first[0] is not None and last_first[1] is not None:
            name_key_set.add(f"{last_first[0]},{last_first[1]}")

    return insurance_name, id_set, name_key_set

def normalize_id(series: pd.Series) -> pd.Series:
    """Normalize patient IDs for matching"""
    return series.astype(str).str.strip().str.upper()

def parse_pf_date(series: pd.Series) -> pd.Series:
    # PF exports are usually MM/DD/YYYY; coerce invalids to NaT
    return pd.to_datetime(series, errors="coerce")

def age_months(dob: pd.Timestamp, today: pd.Timestamp) -> int | None:
    if pd.isna(dob):
        return None
    # month-based age: years*12 + months, adjusted if day-of-month not reached
    years = today.year - dob.year
    months = today.month - dob.month
    total = years * 12 + months
    if today.day < dob.day:
        total -= 1
    return max(total, 0)

def interval_months_for_age(age_m: int) -> int | None:
    """
    Your schedule:
    0-6 months: every 2 months
    6-18 months: every 3 months
    18 months-3 years: every 6 months
    3-17 years: annual (12 months)
    18-21 years: annual (12 months)
    """
    if age_m is None:
        return None
    if age_m < 0:
        return None
    if age_m < 6:
        return 2
    if age_m < 18:
        return 3
    if age_m < 36:
        return 6
    if age_m < 18 * 12:
        return 12
    if age_m < 22 * 12:  # up to <264 months ~ under 22
        return 12
    return None  # outside your 0–21 target

def bucket_for_age(age_m: int) -> str:
    if age_m is None:
        return "Unknown age"
    if age_m < 6:
        return "0–6 months"
    if age_m < 18:
        return "6–18 months"
    if age_m < 36:
        return "18–36 months"
    if age_m < 18 * 12:
        return "3–17 years"
    if age_m < 22 * 12:
        return "18–21 years"
    return "Out of scope"

def _insurance_for_row(row, normalized_id, id_to_insurance, name_to_insurance, last_col, first_col):
    """Resolve insurance: try ID match first, then name key 'LAST,FIRST'."""
    ins = id_to_insurance.get(normalized_id, [])
    if not ins and name_to_insurance and last_col and first_col and last_col in row.index and first_col in row.index:
        key = _normalize_name_key(row.get(last_col), row.get(first_col))
        if key:
            ins = name_to_insurance.get(key, [])
    return "; ".join(sorted(set(ins))) if ins else ""


def _add_insurance_and_sort(outreach, active_id_col, id_to_insurance, name_to_insurance):
    """Add Insurance column (match by ID, then by Last,First name) and sort (HEALTH FIRST first)."""
    outreach = outreach.copy()
    outreach["normalized_id"] = normalize_id(outreach[active_id_col])
    last_col = find_col_optional(outreach, ["Patient Last Name", "Last name"])
    first_col = find_col_optional(outreach, ["Patient First Name", "First name"])
    outreach["Insurance"] = outreach.apply(
        lambda row: _insurance_for_row(
            row, row["normalized_id"], id_to_insurance, name_to_insurance, last_col, first_col
        ),
        axis=1,
    )
    outreach = outreach.drop(columns=["normalized_id"], errors="ignore")

    cols = [active_id_col] + [c for c in OUTPUT_CONTACT_AND_NAMES if c in outreach.columns] + [
        "Insurance", "Bucket", "AgeMonths", "LastWellVisitDate", "AnyMostRecentVisitDate",
        "IntervalMonths", "DueDate", "Status"
    ]
    cols = [c for c in cols if c in outreach.columns]

    # Sort: HEALTH FIRST first, then other insurances, then no insurance
    outreach["_ins_sort"] = outreach["Insurance"].apply(
        lambda x: (0 if "HEALTH FIRST" in str(x).upper() else 1) if x else 2
    )
    sort_cols = ["_ins_sort", "Status", "Bucket"]
    last_name_col = find_col_optional(outreach, ["Patient Last Name", "Last name"])
    first_name_col = find_col_optional(outreach, ["Patient First Name", "First name"])
    if last_name_col:
        sort_cols.append(last_name_col)
    if first_name_col:
        sort_cols.append(first_name_col)
    if not last_name_col and not first_name_col:
        sort_cols.append(active_id_col)
    # Sort while _ins_sort is still in the dataframe, then keep only output cols (excludes _ins_sort)
    outreach = outreach.sort_values(sort_cols, na_position="last")
    return outreach[cols]


def add_insurance_to_existing_list(df: pd.DataFrame, id_to_insurance: dict, name_to_insurance: dict) -> pd.DataFrame:
    """
    Add Insurance column to an existing missing-patients CSV (match by ID, then by Last,First name) and sort.
    """
    id_col = find_col_optional(df, ID_COL_CANDIDATES)
    if id_col is None:
        raise KeyError(
            f"No recognized ID column in this CSV. Tried: {ID_COL_CANDIDATES}. "
            f"Found columns: {list(df.columns)}"
        )
    df = df.copy()
    df["normalized_id"] = normalize_id(df[id_col].astype(str))
    last_col = find_col_optional(df, ["Patient Last Name", "Last name"])
    first_col = find_col_optional(df, ["Patient First Name", "First name"])
    df["Insurance"] = df.apply(
        lambda row: _insurance_for_row(
            row, row["normalized_id"], id_to_insurance, name_to_insurance, last_col, first_col
        ),
        axis=1,
    )
    df = df.drop(columns=["normalized_id"], errors="ignore")

    # Insert Insurance after ID column if not already present
    if "Insurance" in df.columns:
        cols = [c for c in df.columns if c != "Insurance"]
        idx = cols.index(id_col) + 1 if id_col in cols else 0
        cols.insert(idx, "Insurance")
        df = df[cols]
    else:
        cols = list(df.columns)
        idx = cols.index(id_col) + 1 if id_col in cols else 0
        cols.insert(idx, "Insurance")
        df = df[cols]

    df["_ins_sort"] = df["Insurance"].apply(
        lambda x: (0 if "HEALTH FIRST" in str(x).upper() else 1) if x else 2
    )
    sort_cols = ["_ins_sort"]
    if "Status" in df.columns:
        sort_cols.append("Status")
    if "Bucket" in df.columns:
        sort_cols.append("Bucket")
    last_name_col = find_col_optional(df, ["Patient Last Name", "Last name"])
    first_name_col = find_col_optional(df, ["Patient First Name", "First name"])
    if last_name_col:
        sort_cols.append(last_name_col)
    if first_name_col:
        sort_cols.append(first_name_col)
    if id_col not in sort_cols:
        sort_cols.append(id_col)
    df = df.sort_values(sort_cols, na_position="last")
    return df.drop(columns=["_ins_sort"], errors="ignore")


def _build_insurance_lookup(insurance_files) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """
    Build (id_to_insurance, name_to_insurance) from optional insurance CSVs.
    name_to_insurance uses key 'LAST,FIRST' for payer lists that have a Patient name column.
    """
    id_to_insurance: dict[str, list[str]] = {}
    name_to_insurance: dict[str, list[str]] = {}
    for f in insurance_files or []:
        if not f or not getattr(f, "filename", None):
            continue
        name = os.path.splitext(f.filename)[0].replace("_", " ").replace("-", " ").title()
        try:
            ins_name, id_set, name_key_set = parse_insurance_csv(f, name)
            for nid in id_set:
                id_to_insurance.setdefault(nid, []).append(ins_name)
            for nk in name_key_set:
                name_to_insurance.setdefault(nk, []).append(ins_name)
        except Exception:
            continue
    return id_to_insurance, name_to_insurance


def process_csvs(active_file, well_files, today_str=None, insurance_files=None):
    """Process active roster and one or more well-visit CSVs; return results DataFrame.
    well_files: single file or list of files (union of well visits, max date used when present).
    """
    today = pd.to_datetime(today_str).normalize() if today_str else pd.to_datetime(date.today())
    id_to_insurance, name_to_insurance = _build_insurance_lookup(insurance_files)

    # --- Load active roster ---
    active = pd.read_csv(active_file, dtype=str).copy()
    
    # Find column names
    active_id_col = find_col(active, ID_COL_CANDIDATES)
    active_dob_col = find_col(active, DOB_COL_CANDIDATES)

    # The "any visit date" column is helpful but not strictly required –
    # some exports don't contain it. Treat it as optional.
    try:
        active_visit_col = find_col(active, ANY_VISIT_COL_CANDIDATES)
    except KeyError:
        active_visit_col = None
    
    # Keep only Active == True-ish if present
    if "Active" in active.columns:
        active["Active_norm"] = active["Active"].astype(str).str.strip().str.lower()
        active = active[active["Active_norm"].isin(["true", "yes", "1"])].copy()

    active[active_dob_col] = parse_pf_date(active.get(active_dob_col))
    if active_visit_col is not None:
        active["AnyMostRecentVisitDate"] = parse_pf_date(active.get(active_visit_col))

    # --- Load well-visits: one or more CSVs (union of patients, max date when dates present) ---
    def load_one_well(file) -> tuple[pd.DataFrame | None, set]:
        """Load one well-visit CSV. Returns (well_last with dates or None, set of normalized_ids)."""
        well = pd.read_csv(file, dtype=str).copy()
        well_id_col = find_col(well, ID_COL_CANDIDATES)
        well["_normalized_id"] = normalize_id(well[well_id_col])
        well_ids = set(well["_normalized_id"].dropna().tolist())
        try:
            well_visit_col = find_col(well, WELL_VISIT_COL_CANDIDATES)
            well[well_visit_col] = parse_pf_date(well.get(well_visit_col))
            well_last = (
                well[["_normalized_id", well_visit_col]]
                .dropna(subset=["_normalized_id"])
                .groupby("_normalized_id", as_index=False)[well_visit_col]
                .max()
                .rename(columns={well_visit_col: "LastWellVisitDate", "_normalized_id": "normalized_id"})
            )
            well_last["HasWellFlag"] = True
            return well_last, well_ids
        except KeyError:
            return None, well_ids

    well_files = well_files if isinstance(well_files, list) else [well_files]
    all_well_ids = set()
    well_last_parts = []
    for f in well_files:
        part, ids = load_one_well(f)
        all_well_ids |= ids
        if part is not None:
            well_last_parts.append(part)

    if not well_last_parts:
        # No file had a visit-date column: treat as "in well list if in any file"
        active["normalized_id"] = normalize_id(active[active_id_col])
        missing_mask = ~active["normalized_id"].isin(all_well_ids)
        df = active[missing_mask].copy()
        df["AgeMonths"] = df[active_dob_col].apply(lambda d: age_months(d, today))
        df["Bucket"] = df["AgeMonths"].apply(bucket_for_age)
        df["IntervalMonths"] = df["AgeMonths"].apply(interval_months_for_age)
        df["LastWellVisitDate"] = pd.NaT
        df["DueDate"] = pd.NaT
        df["Status"] = "MISSING_WELL_VISIT_IN_EXPORT"
        outreach = df[df["Status"].isin(["MISSING_WELL_VISIT_IN_EXPORT", "OVERDUE", "DUE_SOON"])].copy()
        outreach = _add_insurance_and_sort(outreach, active_id_col, id_to_insurance, name_to_insurance)
        return outreach

    # Combine all well_last: max LastWellVisitDate per id, and include ids that only had no-date files
    well_last = pd.concat(well_last_parts, ignore_index=True)
    well_last = well_last.groupby("normalized_id", as_index=False).agg(
        {"LastWellVisitDate": "max", "HasWellFlag": "first"}
    )
    ids_without_date = all_well_ids - set(well_last["normalized_id"])
    if ids_without_date:
        extra = pd.DataFrame({
            "normalized_id": list(ids_without_date),
            "LastWellVisitDate": pd.NaT,
            "HasWellFlag": True,
        })
        well_last = pd.concat([well_last, extra], ignore_index=True)

    # --- Merge ---
    active["normalized_id"] = normalize_id(active[active_id_col])
    df = active.merge(well_last, how="left", on="normalized_id")
    df["HasWellFlag"] = df["HasWellFlag"].fillna(False)

    # --- Compute age + schedule ---
    df["AgeMonths"] = df[active_dob_col].apply(lambda d: age_months(d, today))
    df["Bucket"] = df["AgeMonths"].apply(bucket_for_age)
    df["IntervalMonths"] = df["AgeMonths"].apply(interval_months_for_age)

    # --- Due date logic (based on LAST WELL visit) ---
    # If HasWellFlag is False, they're missing a well visit in your exported range.
    df["DueDate"] = pd.NaT
    has_schedule = df["IntervalMonths"].notna()
    has_well_date = df["LastWellVisitDate"].notna() & has_schedule
    df.loc[has_well_date, "DueDate"] = df.loc[has_well_date, "LastWellVisitDate"] + pd.to_timedelta(
        df.loc[has_well_date, "IntervalMonths"] * 30, unit="D"
    )

    # --- Status ---
    df["Status"] = "OK"
    df.loc[~has_schedule, "Status"] = "OUT_OF_SCOPE"
    # In scope but not present in the well-visits export
    df.loc[has_schedule & ~df["HasWellFlag"], "Status"] = "MISSING_WELL_VISIT_IN_EXPORT"
    # Present in well-visits export but with no usable date
    df.loc[has_schedule & df["HasWellFlag"] & df["LastWellVisitDate"].isna(), "Status"] = "OK"
    # Only rows with a real last well visit date can be DUE or OVERDUE
    df.loc[has_well_date & (df["DueDate"] < today), "Status"] = "OVERDUE"
    df.loc[has_well_date & (df["DueDate"] >= today) & (df["DueDate"] <= today + pd.Timedelta(days=30)), "Status"] = "DUE_SOON"

    # --- Output: only patients you need to reach out to ---
    outreach = df[df["Status"].isin(["MISSING_WELL_VISIT_IN_EXPORT", "OVERDUE", "DUE_SOON"])].copy()
    outreach = _add_insurance_and_sort(outreach, active_id_col, id_to_insurance, name_to_insurance)
    return outreach

@app.route('/')
def index():
    return render_template('index.html')

@app.route('/upload', methods=['POST'])
def upload():
    if 'active_file' not in request.files:
        flash('Please upload an Active Patients CSV.')
        return redirect(url_for('index'))

    active_file = request.files['active_file']
    well_files = request.files.getlist('well_files')

    if active_file.filename == '':
        flash('Please select an Active Patients CSV.')
        return redirect(url_for('index'))

    well_files = [f for f in well_files if f and f.filename and f.filename.endswith('.csv')]
    if not well_files:
        flash('Please select at least one Well Visits CSV.')
        return redirect(url_for('index'))

    if not active_file.filename.endswith('.csv'):
        flash('Please upload CSV files only.')
        return redirect(url_for('index'))

    try:
        insurance_files = request.files.getlist("insurance_files")
        insurance_files = [f for f in insurance_files if f and f.filename and f.filename.endswith(".csv")]

        today_str = request.form.get("today_date") or None
        result_df = process_csvs(active_file, well_files, today_str, insurance_files=insurance_files)
        
        # Convert to CSV in memory
        output = io.StringIO()
        result_df.to_csv(output, index=False)
        output.seek(0)
        
        # Store in session or return as download
        return send_file(
            io.BytesIO(output.getvalue().encode('utf-8')),
            mimetype='text/csv',
            as_attachment=True,
            download_name='missing_patients.csv'
        )
    except Exception as e:
        flash(f'Error processing files: {str(e)}')
        return redirect(url_for('index'))


@app.route("/add-insurance", methods=["POST"])
def add_insurance():
    """Add insurance column to an existing missing-patients CSV (no active/well re-run)."""
    missing_file = request.files.get("missing_file")
    if not missing_file or not missing_file.filename or not missing_file.filename.endswith(".csv"):
        flash("Please upload a CSV file (your saved missing patients list).")
        return redirect(url_for("index"))

    insurance_files = request.files.getlist("insurance_files")
    insurance_files = [f for f in insurance_files if f and f.filename and f.filename.endswith(".csv")]
    if not insurance_files:
        flash("Please upload at least one Insurance Payer List CSV.")
        return redirect(url_for("index"))

    try:
        df = pd.read_csv(missing_file, dtype=str)
        id_to_insurance, name_to_insurance = _build_insurance_lookup(insurance_files)
        result_df = add_insurance_to_existing_list(df, id_to_insurance, name_to_insurance)

        output = io.StringIO()
        result_df.to_csv(output, index=False)
        output.seek(0)
        return send_file(
            io.BytesIO(output.getvalue().encode("utf-8")),
            mimetype="text/csv",
            as_attachment=True,
            download_name="missing_patients_with_insurance.csv",
        )
    except Exception as e:
        flash(f"Error adding insurance: {str(e)}")
        return redirect(url_for("index"))


if __name__ == '__main__':
    app.run(debug=True, port=5000)

