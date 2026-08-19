import csv
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DB_PATH = ROOT / "data" / "consultbae.db"
SOURCE_FILES = {
    "naukri_applicants": ROOT / "source1_naukri_applicants.csv",
    "gig_workers": ROOT / "source2_gig_workers.csv",
    "cbnexus_contacts": ROOT / "source3_cbnexus_contacts.csv",
}

CITY_ALIASES = {
    "gurgaon": "Gurgaon",
    "gurugram": "Gurgaon",
    "delhi ncr": "New Delhi",
    "new delhi": "New Delhi",
    "delhi": "New Delhi",
    "noida": "Noida",
    "pune": "Pune",
    "bengaluru": "Bengaluru",
    "bangalore": "Bengaluru",
}

SKILL_ALIASES = {
    "rest apis": "REST APIs",
    "fastapi": "FastAPI",
    "mongodb": "MongoDB",
    "mysql": "MySQL",
    "sql": "SQL",
    "n8n": "n8n",
    "zapier": "Zapier",
    "langchain": "LangChain",
    "web scraping": "Web Scraping",
    "selenium": "Selenium",
    "docker": "Docker",
    "react": "React",
    "python": "Python",
    "javascript": "JavaScript",
    "pandas": "Pandas",
}

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def utc_now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def title_name(value):
    value = " ".join((value or "").strip().split())
    if not value:
        return ""
    parts = []
    for part in value.split(" "):
        if len(part) == 2 and part[1] == ".":
            parts.append(part.upper())
        else:
            parts.append(part[:1].upper() + part[1:].lower())
    return " ".join(parts)


def normalize_name_key(value):
    value = (value or "").lower().strip()
    value = re.sub(r"[^a-z\s]", " ", value)
    return " ".join(value.split())


def normalize_email(value):
    email = (value or "").strip().lower()
    if not email:
        return None
    return email if EMAIL_RE.match(email) else None


def normalize_phone(value):
    digits = re.sub(r"\D", "", value or "")
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) > 10 and digits.startswith("91"):
        digits = digits[-10:]
    return digits if len(digits) == 10 else None


def normalize_city(value):
    cleaned = " ".join((value or "").strip().lower().split())
    return CITY_ALIASES.get(cleaned, title_name(cleaned))


def normalize_status(value):
    cleaned = (value or "").strip().lower()
    if not cleaned:
        return None
    if cleaned in {"active", "yes", "y", "verified"}:
        return "active"
    if cleaned in {"inactive", "no", "n"}:
        return "inactive"
    return cleaned


def parse_bool(value):
    cleaned = (value or "").strip().lower()
    if cleaned in {"y", "yes", "true", "1"}:
        return 1
    if cleaned in {"n", "no", "false", "0"}:
        return 0
    return None


def parse_float(value):
    try:
        if value is None or str(value).strip() == "":
            return None
        return float(str(value).replace(",", "").strip())
    except ValueError:
        return None


def parse_int(value):
    parsed = parse_float(value)
    return int(parsed) if parsed is not None else None


def normalize_ctc(value):
    parsed = parse_float(value)
    if parsed is None:
        return None, None
    if parsed < 100:
        return int(round(parsed * 100000)), "decimal_lpa_to_annual_inr"
    return int(round(parsed)), "as_annual_inr"


def parse_rate(value):
    raw = (value or "").strip().lower()
    if not raw:
        return None, None
    amount = parse_float(re.sub(r"[^0-9.]", "", raw))
    if amount is None:
        return None, None
    if "month" in raw or "/mo" in raw:
        if "k" in raw:
            amount *= 1000
        return amount, "month"
    if "hr" in raw or "hour" in raw:
        return amount, "hour"
    return amount, "unknown"


def looks_like_rate(value):
    return parse_rate(value)[0] is not None


def is_embedded_header(row):
    return all((row.get(key) or "").strip() == key for key in row.keys())


def log_if_changed(conn, source, row_number, field_name, original_value, normalized_value, resolution):
    original = "" if original_value is None else str(original_value).strip()
    normalized = "" if normalized_value is None else str(normalized_value).strip()
    if original and normalized and original != normalized:
        log_issue(conn, source, row_number, field_name, "Normalized value", original, resolution)


def parse_date(value):
    raw = (value or "").strip()
    if not raw:
        return None
    formats = ["%d-%m-%Y", "%Y-%m-%d", "%d %b %Y", "%m/%d/%Y", "%d/%m/%Y"]
    for fmt in formats:
        try:
            return datetime.strptime(raw, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def normalize_skills(value):
    skills = []
    for raw_skill in (value or "").split(","):
        key = " ".join(raw_skill.strip().lower().split())
        if key:
            skills.append(SKILL_ALIASES.get(key, title_name(key)))
    return sorted(set(skills))


def connect(db_path=DB_PATH):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS people (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            name_key TEXT,
            email TEXT,
            phone TEXT,
            city TEXT,
            experience_years REAL,
            current_ctc_annual_inr INTEGER,
            applied_date TEXT,
            gig_rate_amount REAL,
            gig_rate_unit TEXT,
            status TEXT,
            verified INTEGER,
            projects_completed INTEGER,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS person_sources (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
            source_name TEXT NOT NULL,
            source_row_number INTEGER NOT NULL,
            match_method TEXT NOT NULL,
            raw_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS skills (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE
        );

        CREATE TABLE IF NOT EXISTS person_skills (
            person_id INTEGER NOT NULL REFERENCES people(id) ON DELETE CASCADE,
            skill_id INTEGER NOT NULL REFERENCES skills(id) ON DELETE CASCADE,
            PRIMARY KEY (person_id, skill_id)
        );

        CREATE TABLE IF NOT EXISTS ingest_issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_name TEXT NOT NULL,
            source_row_number INTEGER NOT NULL,
            field_name TEXT,
            issue TEXT NOT NULL,
            original_value TEXT,
            resolution TEXT,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS audio_submissions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            person_id INTEGER REFERENCES people(id) ON DELETE SET NULL,
            name TEXT NOT NULL,
            phone TEXT NOT NULL,
            filename TEXT NOT NULL,
            original_filename TEXT,
            mime_type TEXT,
            file_size_bytes INTEGER,
            duration_seconds REAL,
            sample_rate_hz INTEGER,
            bitrate_kbps REAL,
            loudness_db REAL,
            quality_label TEXT,
            quality_notes TEXT,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.commit()


def reset_db(conn):
    conn.executescript(
        """
        DROP TABLE IF EXISTS audio_submissions;
        DROP TABLE IF EXISTS person_skills;
        DROP TABLE IF EXISTS skills;
        DROP TABLE IF EXISTS person_sources;
        DROP TABLE IF EXISTS ingest_issues;
        DROP TABLE IF EXISTS people;
        """
    )
    init_db(conn)


def log_issue(conn, source, row_number, field_name, issue, original_value, resolution):
    conn.execute(
        """
        INSERT INTO ingest_issues
        (source_name, source_row_number, field_name, issue, original_value, resolution, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (source, row_number, field_name, issue, original_value, resolution, utc_now()),
    )


def find_person(conn, email, phone, name_key, city):
    if email:
        row = conn.execute("SELECT * FROM people WHERE email = ?", (email,)).fetchone()
        if row:
            return row, "email"
    if phone:
        row = conn.execute("SELECT * FROM people WHERE phone = ?", (phone,)).fetchone()
        if row:
            return row, "phone"
    if name_key and city:
        row = conn.execute(
            "SELECT * FROM people WHERE name_key = ? AND city = ? AND email IS NULL AND phone IS NULL",
            (name_key, city),
        ).fetchone()
        if row:
            return row, "name_city"
    return None, "new"


def choose_name(existing, incoming):
    if not existing:
        return incoming
    if not incoming:
        return existing
    if "." in existing and "." not in incoming:
        return incoming
    if len(incoming) > len(existing):
        return incoming
    return existing


def upsert_person(conn, normalized):
    row, match_method = find_person(
        conn,
        normalized.get("email"),
        normalized.get("phone"),
        normalized.get("name_key"),
        normalized.get("city"),
    )
    now = utc_now()
    if row is None:
        cursor = conn.execute(
            """
            INSERT INTO people
            (full_name, name_key, email, phone, city, experience_years, current_ctc_annual_inr,
             applied_date, gig_rate_amount, gig_rate_unit, status, verified, projects_completed,
             created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                normalized["full_name"],
                normalized["name_key"],
                normalized.get("email"),
                normalized.get("phone"),
                normalized.get("city"),
                normalized.get("experience_years"),
                normalized.get("current_ctc_annual_inr"),
                normalized.get("applied_date"),
                normalized.get("gig_rate_amount"),
                normalized.get("gig_rate_unit"),
                normalized.get("status"),
                normalized.get("verified"),
                normalized.get("projects_completed"),
                now,
                now,
            ),
        )
        return cursor.lastrowid, match_method

    updated = {
        "full_name": choose_name(row["full_name"], normalized.get("full_name")),
        "name_key": row["name_key"] or normalized.get("name_key"),
        "email": row["email"] or normalized.get("email"),
        "phone": row["phone"] or normalized.get("phone"),
        "city": row["city"] or normalized.get("city"),
        "experience_years": row["experience_years"] if row["experience_years"] is not None else normalized.get("experience_years"),
        "current_ctc_annual_inr": row["current_ctc_annual_inr"] if row["current_ctc_annual_inr"] is not None else normalized.get("current_ctc_annual_inr"),
        "applied_date": row["applied_date"] or normalized.get("applied_date"),
        "gig_rate_amount": row["gig_rate_amount"] if row["gig_rate_amount"] is not None else normalized.get("gig_rate_amount"),
        "gig_rate_unit": row["gig_rate_unit"] or normalized.get("gig_rate_unit"),
        "status": row["status"] or normalized.get("status"),
        "verified": row["verified"] if row["verified"] is not None else normalized.get("verified"),
        "projects_completed": row["projects_completed"] if row["projects_completed"] is not None else normalized.get("projects_completed"),
    }
    conn.execute(
        """
        UPDATE people
        SET full_name = ?, name_key = ?, email = ?, phone = ?, city = ?, experience_years = ?,
            current_ctc_annual_inr = ?, applied_date = ?, gig_rate_amount = ?, gig_rate_unit = ?,
            status = ?, verified = ?, projects_completed = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            updated["full_name"],
            updated["name_key"],
            updated["email"],
            updated["phone"],
            updated["city"],
            updated["experience_years"],
            updated["current_ctc_annual_inr"],
            updated["applied_date"],
            updated["gig_rate_amount"],
            updated["gig_rate_unit"],
            updated["status"],
            updated["verified"],
            updated["projects_completed"],
            now,
            row["id"],
        ),
    )
    return row["id"], match_method


def add_skills(conn, person_id, skills):
    for skill in skills:
        conn.execute("INSERT OR IGNORE INTO skills (name) VALUES (?)", (skill,))
        skill_id = conn.execute("SELECT id FROM skills WHERE name = ?", (skill,)).fetchone()["id"]
        conn.execute(
            "INSERT OR IGNORE INTO person_skills (person_id, skill_id) VALUES (?, ?)",
            (person_id, skill_id),
        )


def add_source(conn, person_id, source, row_number, row, match_method):
    conn.execute(
        """
        INSERT INTO person_sources
        (person_id, source_name, source_row_number, match_method, raw_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (person_id, source, row_number, match_method, json.dumps(row, ensure_ascii=True), utc_now()),
    )


def normalize_row(source, row, row_number, conn):
    if is_embedded_header(row):
        log_issue(conn, source, row_number, None, "Embedded header row", json.dumps(row, ensure_ascii=True), "Skipped row")
        return None

    if not any((value or "").strip() for value in row.values()):
        log_issue(conn, source, row_number, None, "Blank row", "", "Skipped row")
        return None

    if source == "naukri_applicants":
        name = title_name(row.get("Full Name"))
        email = normalize_email(row.get("Email"))
        phone = normalize_phone(row.get("Phone"))
        city = normalize_city(row.get("City"))
        ctc, ctc_resolution = normalize_ctc(row.get("Current CTC"))
        applied_date = parse_date(row.get("Applied Date"))
        skills = normalize_skills(row.get("Skills"))
        log_if_changed(conn, source, row_number, "Full Name", row.get("Full Name"), name, f"Stored as {name}")
        log_if_changed(conn, source, row_number, "Email", row.get("Email"), email, f"Stored as {email}")
        log_if_changed(conn, source, row_number, "Phone", row.get("Phone"), phone, f"Stored as {phone}")
        log_if_changed(conn, source, row_number, "City", row.get("City"), city, f"Mapped to {city}")
        log_if_changed(conn, source, row_number, "Applied Date", row.get("Applied Date"), applied_date, f"Parsed as {applied_date}")
        if row.get("Email") and not email:
            log_issue(conn, source, row_number, "Email", "Invalid email", row.get("Email"), "Stored as NULL")
        if row.get("Phone") and not phone:
            log_issue(conn, source, row_number, "Phone", "Invalid phone", row.get("Phone"), "Stored as NULL")
        if row.get("Applied Date") and not applied_date:
            log_issue(conn, source, row_number, "Applied Date", "Unsupported date format", row.get("Applied Date"), "Stored as NULL")
        if ctc_resolution == "decimal_lpa_to_annual_inr":
            log_issue(conn, source, row_number, "Current CTC", "Decimal CTC appears to be LPA", row.get("Current CTC"), f"Converted to {ctc} annual INR")
        return {
            "full_name": name,
            "name_key": normalize_name_key(name),
            "email": email,
            "phone": phone,
            "city": city,
            "experience_years": parse_float(row.get("Experience (Years)")),
            "current_ctc_annual_inr": ctc,
            "applied_date": applied_date,
            "skills": skills,
        }

    if source == "gig_workers":
        if (
            not normalize_email(row.get("email_id"))
            and normalize_email(row.get("worker_name"))
            and looks_like_rate(row.get("location"))
        ):
            log_issue(conn, source, row_number, None, "Shifted/malformed row", json.dumps(row, ensure_ascii=True), "Recovered by shifting fields into expected columns")
            row = {
                "email_id": row.get("worker_name"),
                "worker_name": row.get("rate"),
                "rate": row.get("location"),
                "location": row.get("status"),
                "status": row.get("skill_tags"),
                "skill_tags": row.get("email_id"),
            }

        name = title_name(row.get("worker_name"))
        email = normalize_email(row.get("email_id"))
        city = normalize_city(row.get("location"))
        rate_amount, rate_unit = parse_rate(row.get("rate"))
        status = normalize_status(row.get("status"))
        skills = normalize_skills(row.get("skill_tags"))
        if not name or not email:
            log_issue(conn, source, row_number, "worker_name/email_id", "Missing primary identifying data", json.dumps(row, ensure_ascii=True), "Skipped row")
            return None
        log_if_changed(conn, source, row_number, "worker_name", row.get("worker_name"), name, f"Stored as {name}")
        log_if_changed(conn, source, row_number, "email_id", row.get("email_id"), email, f"Stored as {email}")
        log_if_changed(conn, source, row_number, "location", row.get("location"), city, f"Mapped to {city}")
        log_if_changed(conn, source, row_number, "status", row.get("status"), status, f"Stored as {status}")
        if row.get("rate") and rate_amount is not None:
            log_issue(conn, source, row_number, "rate", "Parsed rate", row.get("rate"), f"Stored amount={rate_amount:g}, unit={rate_unit}")
        return {
            "full_name": name,
            "name_key": normalize_name_key(name),
            "email": email,
            "city": city,
            "gig_rate_amount": rate_amount,
            "gig_rate_unit": rate_unit,
            "status": status,
            "skills": skills,
        }

    if source == "cbnexus_contacts":
        name = title_name(row.get("Name"))
        phone = normalize_phone(row.get("Phone Number"))
        city = normalize_city(row.get("City"))
        verified = parse_bool(row.get("Verified"))
        log_if_changed(conn, source, row_number, "Name", row.get("Name"), name, f"Stored as {name}")
        log_if_changed(conn, source, row_number, "Phone Number", row.get("Phone Number"), phone, f"Stored as {phone}")
        log_if_changed(conn, source, row_number, "City", row.get("City"), city, f"Mapped to {city}")
        if verified is not None:
            log_if_changed(conn, source, row_number, "Verified", row.get("Verified"), verified, f"Stored as boolean {verified}")
        if row.get("Phone Number") and not phone:
            log_issue(conn, source, row_number, "Phone Number", "Invalid phone", row.get("Phone Number"), "Stored as NULL")
        if verified is None:
            log_issue(conn, source, row_number, "Verified", "Unknown boolean value", row.get("Verified"), "Stored as NULL")
        return {
            "full_name": name,
            "name_key": normalize_name_key(name),
            "phone": phone,
            "city": city,
            "verified": verified,
            "projects_completed": parse_int(row.get("Projects Completed")),
        }

    raise ValueError(f"Unsupported source: {source}")


def ingest(reset=True):
    DB_PATH.parent.mkdir(exist_ok=True)
    conn = connect()
    if reset:
        reset_db(conn)
    else:
        init_db(conn)

    source_rows = 0
    skipped_rows = 0
    for source, path in SOURCE_FILES.items():
        with path.open(newline="", encoding="utf-8-sig") as handle:
            for row_number, row in enumerate(csv.DictReader(handle), start=2):
                source_rows += 1
                normalized = normalize_row(source, row, row_number, conn)
                if normalized is None:
                    skipped_rows += 1
                    continue
                skills = normalized.pop("skills", [])
                person_id, match_method = upsert_person(conn, normalized)
                add_source(conn, person_id, source, row_number, row, match_method)
                add_skills(conn, person_id, skills)
    conn.commit()

    summary = {
        "source_rows": source_rows,
        "skipped_rows": skipped_rows,
        "people": conn.execute("SELECT COUNT(*) AS c FROM people").fetchone()["c"],
        "source_links": conn.execute("SELECT COUNT(*) AS c FROM person_sources").fetchone()["c"],
        "skills": conn.execute("SELECT COUNT(*) AS c FROM skills").fetchone()["c"],
        "issues": conn.execute("SELECT COUNT(*) AS c FROM ingest_issues").fetchone()["c"],
        "database": str(DB_PATH),
    }
    conn.close()
    return summary


if __name__ == "__main__":
    print(json.dumps(ingest(reset=True), indent=2))
