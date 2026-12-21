import json
import sqlite3
from pathlib import Path

DB_PATH = Path("/Users/ayushaman/engineer-trainer-ai/portal.db")


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS candidates (
                email TEXT PRIMARY KEY,
                name TEXT,
                prior_background TEXT,
                target_stack TEXT,
                experience_level TEXT,
                plan_json TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS day_progress (
                email TEXT,
                day_num INTEGER,
                detailed_content TEXT,
                questions_json TEXT,
                last_score REAL DEFAULT 0,
                passed INTEGER DEFAULT 0,
                PRIMARY KEY (email, day_num)
            );
            """
        )


def upsert_candidate(email: str, name: str, bg: str, stack: str, level: str, plan: list[dict]):
    email = email.strip().lower()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO candidates (email, name, prior_background, target_stack, experience_level, plan_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(email) DO UPDATE SET
                name=excluded.name,
                prior_background=excluded.prior_background,
                target_stack=excluded.target_stack,
                experience_level=excluded.experience_level,
                plan_json=excluded.plan_json
            """,
            (email, name.strip(), bg, stack, level, json.dumps(plan)),
        )


def get_candidate(email: str):
    email = email.strip().lower()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM candidates WHERE email = ?", (email,)).fetchone()
        return dict(row) if row else None


def get_day_progress(email: str, day_num: int):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM day_progress WHERE email = ? AND day_num = ?",
            (email.strip().lower(), day_num),
        ).fetchone()
        return dict(row) if row else None


def save_day_content(email: str, day_num: int, content: str):
    email = email.strip().lower()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO day_progress (email, day_num, detailed_content)
            VALUES (?, ?, ?)
            ON CONFLICT(email, day_num) DO UPDATE SET detailed_content=excluded.detailed_content
            """,
            (email, day_num, content),
        )


def save_day_questions(email: str, day_num: int, questions: list[dict]):
    email = email.strip().lower()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO day_progress (email, day_num, questions_json)
            VALUES (?, ?, ?)
            ON CONFLICT(email, day_num) DO UPDATE SET questions_json=excluded.questions_json
            """,
            (email, day_num, json.dumps(questions)),
        )


def record_assessment_result(email: str, day_num: int, score_pct: float, pass_mark: float = 90.0):
    passed = 1 if score_pct >= pass_mark else 0
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE day_progress
            SET last_score = ?, passed = CASE WHEN ? = 1 THEN 1 ELSE passed END
            WHERE email = ? AND day_num = ?
            """,
            (score_pct, passed, email.strip().lower(), day_num),
        )
    return bool(passed)
