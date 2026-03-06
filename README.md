# Missing Patients Tracker

**Repo:** [github.com/leemacaravan/MissingPatientsApp](https://github.com/leemacaravan/MissingPatientsApp)

A **Flask web app** that helps clinical practices identify patients who are due or overdue for well-child visits. It compares an active patient roster to well-visit exports, optionally tags patients by insurance (e.g., HEALTH FIRST), and outputs a CSV ready for outreach.

---

## What it does

- **Find missing patients:** Upload your Active Patients CSV and one or more Well Visits CSVs. The app finds patients who are active but not in the well-visits list (or overdue based on age-based schedules).
- **Age-based schedule:** Uses a standard pediatric well-visit schedule (e.g., 0–6 months every 2 months, 3–17 years annual).
- **Insurance tagging:** Optionally upload Insurance Payer List CSVs (e.g., “Payer List for HEALTH FIRST”). Patients are tagged with their insurance, and HEALTH FIRST patients are sorted to the top for priority outreach.
- **Add insurance to a saved list:** If you’ve already run the app and saved the missing-patients CSV, you can re-upload that file plus insurance payer lists to add an Insurance column and re-sort—no need to re-upload active or well-visits.

All processing is **in-memory**; no patient data is stored on the server.

---

## Features

| Feature | Description |
|--------|-------------|
| **Multiple well-visit files** | Upload several well-visit CSVs; the app combines them (union of patients, max date when dates exist). |
| **Flexible column names** | Supports common export column names (e.g., “Patient Record Number”, “Patient Identifier”, “DOB”, “First name” / “Last name”). |
| **With or without visit dates** | Works whether well-visit exports include a visit-date column or only a list of patients who had a visit. |
| **Insurance by ID or name** | Matches insurance payer lists by patient ID or by “Last, First” / “First Last” name when the payer list has a Patient name column. |
| **Two workflows** | Tab 1: Find missing patients (active + well + optional insurance). Tab 2: Add insurance to an existing missing-patients CSV. |

---

## Tech stack

- **Python 3**
- **Flask** – web server and file upload handling
- **pandas** – CSV parsing, merging, and date logic

---

## Setup

### 1. Clone the repo

```bash
git clone https://github.com/leemacaravan/MissingPatientsApp.git
cd MissingPatientsApp
```

### 2. Create a virtual environment (recommended)

```bash
python3 -m venv venv
source venv/bin/activate   # On Windows: venv\Scripts\activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Run the app

```bash
python app.py
```

Then open **http://127.0.0.1:5000** in your browser.

---

## Usage

### Tab 1: Find Missing Patients

1. **Active Patients CSV** (required) – Your full active patient roster (e.g., from your EMR). Must include a patient ID column and date of birth; “Active” filter is applied if that column exists.
2. **Well Visits CSV(s)** (required) – One or more exports of patients who had a well visit in your chosen window. All files are combined; a patient counts as “had well visit” if they appear in any file.
3. **Insurance Payer Lists** (optional) – One CSV per insurance (e.g., “Payer List for HEALTH FIRST”). The app adds an **Insurance** column and sorts so HEALTH FIRST patients appear first.
4. **Reference Date** (optional) – Defaults to today; used for age and due-date calculations.

Click **Find Missing Patients** to download `missing_patients.csv` with columns such as: patient ID, name (if present), Insurance, Bucket, AgeMonths, LastWellVisitDate, DueDate, Status (e.g., MISSING_WELL_VISIT_IN_EXPORT, OVERDUE, DUE_SOON).

### Tab 2: Add Insurance to Saved List

1. **Saved Missing Patients CSV** – A previously downloaded missing-patients CSV from this app.
2. **Insurance Payer Lists** – One or more payer list CSVs.

Click **Add Insurance & Download** to get a new CSV with the **Insurance** column filled and HEALTH FIRST patients first.

---

## Expected CSV formats

- **Active / Well Visits:** Must have a patient ID column (e.g., “Patient Record Number”, “Patient Identifier”) and DOB (“Date of Birth” or “DOB”). Well-visit files may optionally have a visit-date column (e.g., “Most Recent Visit Date”).
- **Insurance payer lists:** Often have a title row like “Payer List for HEALTH FIRST” and a “Patient” column (IDs or “Last, First” names). The app matches by ID first, then by name.

---

## Project structure

```
MissingPatientsApp/
├── app.py              # Flask app, CSV processing, insurance matching
├── csvSearch.py        # CLI script (optional) for missing-patient logic
├── requirements.txt
├── README.md
├── .gitignore
└── templates/
    └── index.html      # Single-page UI with two tabs
```

---

## Privacy and deployment

- **No PHI stored:** All processing is in-memory; nothing is written to disk except the CSV you download.
- **Secret key:** The app uses a random `secret_key` per process (for Flask flash messages). For production, set `SECRET_KEY` in the environment and read it in `app.py` instead of `os.urandom(24)`.

---

## License

MIT (or your chosen license).
