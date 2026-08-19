import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.ingest import DB_PATH


def rows(conn, sql, params=()):
    conn.row_factory = sqlite3.Row
    return [dict(row) for row in conn.execute(sql, params)]


def print_section(title, data):
    print(f"\n## {title}")
    for item in data:
        print(item)


def main():
    if not Path(DB_PATH).exists():
        raise SystemExit("Database not found. Run `python scripts/ingest.py` first.")

    conn = sqlite3.connect(DB_PATH)
    print_section(
        "Counts",
        [
            {"people": conn.execute("SELECT COUNT(*) FROM people").fetchone()[0]},
            {"source_links": conn.execute("SELECT COUNT(*) FROM person_sources").fetchone()[0]},
            {"audio_submissions": conn.execute("SELECT COUNT(*) FROM audio_submissions").fetchone()[0]},
            {"issues": conn.execute("SELECT COUNT(*) FROM ingest_issues").fetchone()[0]},
        ],
    )
    print_section(
        "Source Rows Linked",
        rows(
            conn,
            """
            SELECT source_name, COUNT(*) AS rows_linked
            FROM person_sources
            GROUP BY source_name
            ORDER BY source_name
            """,
        ),
    )
    print_section(
        "Match Methods",
        rows(
            conn,
            """
            SELECT match_method, COUNT(*) AS count
            FROM person_sources
            GROUP BY match_method
            ORDER BY count DESC
            """,
        ),
    )
    print_section(
        "Issue Categories",
        rows(
            conn,
            """
            SELECT issue, COUNT(*) AS count
            FROM ingest_issues
            GROUP BY issue
            ORDER BY count DESC
            """,
        ),
    )
    print_section(
        "Top Skills",
        rows(
            conn,
            """
            SELECT s.name, COUNT(*) AS people_count
            FROM skills s
            JOIN person_skills ps ON ps.skill_id = s.id
            GROUP BY s.id
            ORDER BY people_count DESC, s.name
            LIMIT 10
            """,
        ),
    )


if __name__ == "__main__":
    main()
