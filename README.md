# ConsultBae AI Automation Assignment

This repo contains a working solution for the ConsultBae take-home assignment:

- CSV ingestion and deduplication into SQLite.
- A Flask audio collection app with recording/upload, playback, and extracted audio metadata.
- An importable n8n duplicate-alert workflow.
- A data issues report, stuck log, and launch-readiness notes.

## Project Structure

```text
.
├── app.py
├── data/
├── n8n/
│   └── duplicate_alert_workflow.json
├── scripts/
│   └── ingest.py
├── static/
├── templates/
├── uploads/
├── source1_naukri_applicants.csv
├── source2_gig_workers.csv
└── source3_cbnexus_contacts.csv
```

## Setup

Use Python 3.10+.

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python scripts/ingest.py
python app.py
```

Open `http://127.0.0.1:5000`.

If `python -m venv` fails in a restricted environment, install dependencies into the local project folder and run with `PYTHONPATH`:

```bash
python -m pip install --target .venv\Lib\site-packages -r requirements.txt
$env:PYTHONPATH = ".venv\Lib\site-packages"
python scripts/ingest.py
python app.py
```

## Task 1: Merge Pipeline

Run:

```bash
python scripts/ingest.py
python scripts/data_report.py
```

The script creates `data/consultbae.db` and loads all three CSVs into these tables:

- `people`: one canonical row per person.
- `person_sources`: original source rows linked back to the canonical person.
- `skills` and `person_skills`: normalized skill tags.
- `ingest_issues`: data quality issues and resolutions.
- `audio_submissions`: audio app records.

Matching logic:

1. Normalize and match by email when present.
2. Normalize and match by Indian 10-digit phone when present.
3. Only use name+city as a fallback when no email or phone exists.

This is deliberately conservative. Email and phone are high-confidence identifiers; name+city can create false positives in Indian recruiting data, so it is only used as a last resort.

Current ingest result from the provided files:

- 105 raw source rows.
- 103 usable source rows.
- 2 skipped rows: one blank gig-worker row and one embedded header row in CBNexus.
- 60 canonical people.
- 17 email-based merges and 26 phone-based merges.
- 266 audit log entries covering normalization, parsed rates, CTC conversion, skipped rows, and recovered malformed rows.

## Task 2: n8n Automation

The workflow lives at:

```text
n8n/duplicate_alert_workflow.json
```

What it does:

1. Receives raw CSV content through an n8n webhook.
2. Calls the Flask API at `http://127.0.0.1:5000/api/check-duplicates-csv`.
3. If duplicates exist, sends a duplicate alert to a webhook URL.
4. Responds with the duplicate count and matched people.

Before the video demo:

1. Start the Flask app.
2. Open n8n.
3. Import `n8n/duplicate_alert_workflow.json`.
4. Replace `https://webhook.site/replace-with-your-alert-url` with a real webhook.site URL, Slack webhook, or another test webhook.
5. Execute the workflow and POST CSV content such as:

```csv
name,email,phone
Tanvi Gupta,tanvi.gupta31@example.com,+919000000254
```

That payload should return a duplicate alert because Tanvi exists in the merged database.

You can also test the same app endpoint directly:

```bash
curl -X POST http://127.0.0.1:5000/api/check-duplicates-csv ^
  -H "Content-Type: text/csv" ^
  --data-binary "name,email,phone
Tanvi Gupta,tanvi.gupta31@example.com,+919000000254"
```

## Task 3: Audio Collection App

The app supports:

- Name and phone entry.
- Browser recording through `MediaRecorder`.
- Audio upload.
- File storage under `uploads/`.
- A database row in `audio_submissions`.
- A second view listing submissions with play buttons.

Metadata extracted in the browser before submit:

- Duration.
- Sample rate.
- Estimated bitrate from file size and duration.
- Approximate loudness in dBFS using decoded PCM samples.
- Rough quality label based on duration and loudness.

The browser extraction keeps the app simple and avoids requiring ffmpeg for the assignment. For production, I would move audio inspection to a background worker using ffprobe/ffmpeg so metadata is consistent across browsers and file types.

## Task 4: Data Issues Report

Problems found and handling:

- Duplicate people across systems: merged by normalized email first, phone second.
- Same person duplicated inside a single file: merged when email or phone matches.
- Phone formats vary: stripped non-digits, removed India country code `91`, removed leading zero, stored last valid 10 digits.
- Email casing varies: lowercased and trimmed.
- Names vary by case and abbreviation: title-cased, and longer non-abbreviated names are preferred during merge.
- City casing and spelling vary: normalized values such as `GURGAON`, `Delhi NCR`, `New Delhi`, and trailing-space variants.
- Dates use multiple formats: parsed into ISO `YYYY-MM-DD`.
- Current CTC mixes annual rupee values and decimal LPA-style values: decimals under 100 are converted to annual INR by multiplying by 100000 and logged.
- Gig worker rates mix hourly and monthly units: parsed into amount plus unit.
- Status and verified values vary: normalized `Active`, `active`, `ACTIVE`, `Y`, `yes`, and `No`.
- One gig-worker row has missing identifying fields: skipped and logged.
- One gig-worker row is shifted/malformed: recovered by shifting values back into email, name, rate, location, status, and skills.
- One CBNexus embedded header row appears in the middle of the file: skipped and logged.
- Skill tags vary by case and spelling: normalized into canonical skill names.
- Some rows have only phone or only email: retained with available identifiers and source traceability.

The full audit trail is available in the `ingest_issues` and `person_sources` tables.

## Task 5: 5,000 Worker Launch Plan

The first things likely to break:

- Local disk storage fills up or becomes hard to back up.
- Flask sync request handling slows down during simultaneous uploads.
- Browser/mobile uploads fail on weak networks and users retry, creating duplicates.
- Metadata extraction varies by browser and unsupported audio codecs.
- SQLite write locks become visible under bursty submissions.
- Alerting and support load spike if workers do not know whether an upload succeeded.

Before launch I would change:

- Store audio in S3/R2/GCS with signed upload URLs.
- Move metadata extraction to an async worker queue using ffmpeg/ffprobe.
- Use Postgres instead of SQLite.
- Add idempotency keys based on phone plus file hash.
- Add upload progress, retry, and clear success receipts.
- Put the app behind a CDN and basic rate limits.
- Add dashboards for failed uploads, duplicate attempts, and worker completion.
- Add daily cost guardrails and lifecycle rules for raw audio storage.

## Stuck Log

1. Audio metadata was the riskiest part because browser recordings often produce WebM/Opus, while Python's standard library can only inspect WAV reliably. I chose browser-side `AudioContext.decodeAudioData` for the assignment and documented that production should use ffmpeg/ffprobe in a worker.
2. Deduplication had no shared ID across all three files. I rejected fuzzy-name matching as the primary strategy because names like common first/last combinations can collide. I used email, then phone, then conservative name+city fallback.
3. The no-code task could not be replaced by Python. I chose an n8n workflow that calls the Flask duplicate-check API, because it is simple to demo and still genuinely connects the no-code tool to the merged data.

## Demo Script

Keep the screen recording under 6 minutes:

1. Run `python scripts/ingest.py` and show the summary.
2. Run `python app.py` and open `http://127.0.0.1:5000`.
3. Upload or record audio, submit it, then show the list with playback and metadata.
4. Open n8n, import `n8n/duplicate_alert_workflow.json`, and run the duplicate payload.
5. Briefly explain the hardest decisions: conservative matching, browser metadata extraction, and n8n webhook design.
