import os
import csv
import io
import sqlite3
import uuid
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_from_directory

from scripts.ingest import DB_PATH, connect, init_db, normalize_email, normalize_name_key, normalize_phone, title_name, utc_now

ROOT = Path(__file__).resolve().parent
UPLOAD_DIR = ROOT / "uploads"
ALLOWED_EXTENSIONS = {".wav", ".mp3", ".m4a", ".ogg", ".webm", ".aac", ".flac"}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 50 * 1024 * 1024


def db():
    conn = connect(DB_PATH)
    init_db(conn)
    return conn


def find_or_create_person(conn, name, phone):
    normalized_name = title_name(name)
    normalized_phone = normalize_phone(phone)
    row = None
    if normalized_phone:
        row = conn.execute("SELECT * FROM people WHERE phone = ?", (normalized_phone,)).fetchone()
    if row:
        return row["id"]

    now = utc_now()
    cursor = conn.execute(
        """
        INSERT INTO people
        (full_name, name_key, phone, created_at, updated_at)
        VALUES (?, ?, ?, ?, ?)
        """,
        (normalized_name, normalize_name_key(normalized_name), normalized_phone or phone, now, now),
    )
    return cursor.lastrowid


def parse_float_field(name):
    value = request.form.get(name)
    if value in (None, ""):
        return None
    try:
        return float(value)
    except ValueError:
        return None


def parse_int_field(name):
    value = parse_float_field(name)
    return int(value) if value is not None else None


def list_submissions(conn):
    rows = conn.execute(
        """
        SELECT a.*, p.full_name AS canonical_person_name
        FROM audio_submissions a
        LEFT JOIN people p ON p.id = a.person_id
        ORDER BY a.created_at DESC, a.id DESC
        """
    ).fetchall()
    return [dict(row) for row in rows]


@app.route("/")
def index():
    conn = db()
    people_count = conn.execute("SELECT COUNT(*) AS c FROM people").fetchone()["c"]
    audio_count = conn.execute("SELECT COUNT(*) AS c FROM audio_submissions").fetchone()["c"]
    submissions = list_submissions(conn)
    conn.close()
    return render_template(
        "index.html",
        people_count=people_count,
        audio_count=audio_count,
        submissions=submissions,
    )


@app.route("/submit-audio", methods=["POST"])
def submit_audio():
    name = (request.form.get("name") or "").strip()
    phone = (request.form.get("phone") or "").strip()
    audio = request.files.get("audio")
    if not name or not phone or not audio:
        return jsonify({"ok": False, "error": "Name, phone, and audio are required."}), 400

    original_name = audio.filename or "recording.webm"
    ext = Path(original_name).suffix.lower() or ".webm"
    if ext not in ALLOWED_EXTENSIONS:
        return jsonify({"ok": False, "error": f"Unsupported audio type: {ext}"}), 400

    UPLOAD_DIR.mkdir(exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{ext}"
    stored_path = UPLOAD_DIR / stored_name
    audio.save(stored_path)

    conn = db()
    person_id = find_or_create_person(conn, name, phone)
    conn.execute(
        """
        INSERT INTO audio_submissions
        (person_id, name, phone, filename, original_filename, mime_type, file_size_bytes,
         duration_seconds, sample_rate_hz, bitrate_kbps, loudness_db, quality_label,
         quality_notes, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            person_id,
            title_name(name),
            normalize_phone(phone) or phone,
            stored_name,
            original_name,
            audio.mimetype,
            stored_path.stat().st_size,
            parse_float_field("duration_seconds"),
            parse_int_field("sample_rate_hz"),
            parse_float_field("bitrate_kbps"),
            parse_float_field("loudness_db"),
            request.form.get("quality_label"),
            request.form.get("quality_notes"),
            utc_now(),
        ),
    )
    conn.commit()
    conn.close()
    return jsonify({"ok": True})


@app.route("/uploads/<path:filename>")
def uploaded_file(filename):
    return send_from_directory(UPLOAD_DIR, filename)


@app.route("/api/submissions")
def api_submissions():
    conn = db()
    rows = list_submissions(conn)
    conn.close()
    return jsonify({"submissions": rows})


def check_duplicate_row(conn, row):
    name = row.get("name") or row.get("Full Name") or row.get("worker_name") or row.get("Name") or ""
    email = normalize_email(row.get("email") or row.get("Email") or row.get("email_id"))
    phone = normalize_phone(row.get("phone") or row.get("Phone") or row.get("Phone Number"))
    city = row.get("city") or row.get("City") or row.get("location") or ""

    if email:
        match = conn.execute("SELECT * FROM people WHERE email = ?", (email,)).fetchone()
        if match:
            return {"input": row, "match_type": "email", "person": dict(match)}
    if phone:
        match = conn.execute("SELECT * FROM people WHERE phone = ?", (phone,)).fetchone()
        if match:
            return {"input": row, "match_type": "phone", "person": dict(match)}
    if name and city:
        match = conn.execute(
            "SELECT * FROM people WHERE name_key = ? AND lower(city) = lower(?)",
            (normalize_name_key(name), city.strip()),
        ).fetchone()
        if match:
            return {"input": row, "match_type": "name_city", "person": dict(match)}
    return None


@app.route("/api/check-duplicates", methods=["POST"])
def api_check_duplicates():
    payload = request.get_json(silent=True) or {}
    rows = payload.get("rows")
    if rows is None and isinstance(payload, list):
        rows = payload
    if not isinstance(rows, list):
        return jsonify({"ok": False, "error": "Send JSON as {'rows': [...]}."}), 400

    conn = db()
    duplicates = []
    for row in rows:
        if isinstance(row, dict):
            duplicate = check_duplicate_row(conn, row)
            if duplicate:
                duplicates.append(duplicate)
    conn.close()
    return jsonify({"ok": True, "duplicate_count": len(duplicates), "duplicates": duplicates})


@app.route("/api/check-duplicates-csv", methods=["POST"])
def api_check_duplicates_csv():
    upload = request.files.get("file") or request.files.get("csv")
    if upload:
        csv_text = upload.read().decode("utf-8-sig")
    else:
        csv_text = request.get_data(as_text=True)

    if not csv_text.strip():
        return jsonify({"ok": False, "error": "Send CSV content in the request body or as a file field."}), 400

    try:
        rows = list(csv.DictReader(io.StringIO(csv_text)))
    except csv.Error as exc:
        return jsonify({"ok": False, "error": f"Invalid CSV: {exc}"}), 400

    conn = db()
    duplicates = []
    for row in rows:
        duplicate = check_duplicate_row(conn, row)
        if duplicate:
            duplicates.append(duplicate)
    conn.close()
    return jsonify(
        {
            "ok": True,
            "row_count": len(rows),
            "duplicate_count": len(duplicates),
            "duplicates": duplicates,
        }
    )


@app.route("/health")
def health():
    exists = DB_PATH.exists()
    return jsonify({"ok": True, "database_exists": exists})


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=True)
