"""
database.py - SQLite data layer for Scholarship Finder AI.

Contains:
  * shared constants (states, categories, statuses ...)
  * database initialisation (tables, foreign keys, seed data)
  * validated CRUD operations for every table
All SQL is parameterised. Dates are stored as ISO strings (YYYY-MM-DD).
"""
from __future__ import annotations

import csv
import os
import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DB_PATH = Path(os.getenv("DATABASE_PATH") or (BASE_DIR / "scholarship_finder.db"))
CSV_PATH = BASE_DIR / "scholarships.csv"

# --------------------------------------------------------------------------- #
# Shared constants
# --------------------------------------------------------------------------- #
STATES = [
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh", "Goa",
    "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka", "Kerala",
    "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland",
    "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura",
    "Uttar Pradesh", "Uttarakhand", "West Bengal",
    "Andaman and Nicobar Islands", "Chandigarh", "Dadra and Nagar Haveli and Daman and Diu",
    "Delhi", "Jammu and Kashmir", "Ladakh", "Lakshadweep", "Puducherry",
]
CATEGORIES = ["General", "EWS", "OBC", "SC", "ST"]
GENDERS = ["Female", "Male", "Other", "Prefer not to say"]
EDUCATION_LEVELS = [
    "Intermediate (Class 11-12)", "Diploma", "Undergraduate", "Postgraduate", "Doctorate",
]
# Current course -> course group (scholarships are matched on the group)
COURSE_GROUPS: dict[str, str] = {
    "Intermediate (MPC / BiPC / MEC / CEC)": "Intermediate",
    "Diploma (Engineering / Polytechnic)": "Technical",
    "B.Tech / B.E.": "Technical",
    "B.Pharm / Pharm.D": "Technical",
    "B.Arch": "Technical",
    "BBA / BCA": "Commerce & Management",
    "M.Tech / M.E.": "Technical",
    "MBA / MCA": "Technical",
    "MBBS / BDS / BAMS / BHMS": "Medical & Health",
    "B.Sc Nursing / Allied Health": "Medical & Health",
    "B.Sc": "Science",
    "M.Sc": "Science",
    "B.A": "Arts & Humanities",
    "M.A": "Arts & Humanities",
    "B.Com": "Commerce & Management",
    "M.Com": "Commerce & Management",
    "LLB / LLM": "Law",
    "B.Ed / M.Ed": "Education",
    "B.Sc Agriculture / Allied": "Agriculture",
    "PhD / Research": "Research",
    "Other": "Other",
}
COURSES = list(COURSE_GROUPS.keys())
COURSE_GROUP_NAMES = sorted(set(COURSE_GROUPS.values()))
APPLICATION_STATUSES = ["Interested", "Not Started", "Applied", "Under Review", "Approved", "Rejected"]
DATA_STATUS_VERIFIED = "Verified"
DATA_STATUS_SAMPLE = "Sample - Unverified"
DATA_STATUSES = [DATA_STATUS_VERIFIED, DATA_STATUS_SAMPLE]
MARKS_PERCENT = "Percentage"
MARKS_CGPA = "CGPA (out of 10)"
MARKS_TYPES = [MARKS_PERCENT, MARKS_CGPA]
DEFAULT_DOCUMENTS = [
    "Aadhaar Card", "Income Certificate", "Caste Certificate",
    "Previous Academic Marks Memo", "Bonafide Certificate", "Bank Passbook",
    "Passport-size Photograph", "Admission / Fee Receipt",
]

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ValidationError(ValueError):
    """Raised for invalid user / admin input. Message is safe to show in the UI."""


class DatabaseError(RuntimeError):
    """Raised for unexpected database failures."""


# --------------------------------------------------------------------------- #
# Connection helpers
# --------------------------------------------------------------------------- #
@contextmanager
def get_conn():
    """Yield a connection with foreign keys on; commit on success, rollback on error."""
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        raise
    except sqlite3.Error as exc:  # pragma: no cover - unexpected failures
        conn.rollback()
        raise DatabaseError(f"Database error: {exc}") from exc
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _rows(rows: Iterable[sqlite3.Row]) -> list[dict]:
    return [dict(r) for r in rows]


def split_list(value: str | None, sep: str = ",") -> list[str]:
    """'a, b ,c' -> ['a','b','c'] (empty-safe)."""
    if not value:
        return []
    return [p.strip() for p in str(value).split(sep) if p.strip()]


def parse_iso_date(value: Any, field: str = "Date", required: bool = False) -> str | None:
    """Accept YYYY-MM-DD, DD-MM-YYYY, DD/MM/YYYY (or date objects). Return ISO string or None."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise ValidationError(f"{field} is required.")
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValidationError(f"{field} must be a valid date (YYYY-MM-DD).")


# --------------------------------------------------------------------------- #
# Schema
# --------------------------------------------------------------------------- #
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    full_name     TEXT NOT NULL,
    email         TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL DEFAULT 'student' CHECK (role IN ('student', 'admin')),
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS student_profiles (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id          INTEGER NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    full_name        TEXT NOT NULL,
    email            TEXT NOT NULL,
    dob              TEXT NOT NULL,
    state            TEXT NOT NULL,
    district         TEXT NOT NULL,
    gender           TEXT,
    category         TEXT NOT NULL,
    annual_income    REAL NOT NULL CHECK (annual_income >= 0),
    education_level  TEXT NOT NULL,
    current_course   TEXT NOT NULL,
    college_name     TEXT NOT NULL,
    marks_value      REAL NOT NULL CHECK (marks_value >= 0),
    marks_type       TEXT NOT NULL DEFAULT 'Percentage',
    admission_year   INTEGER NOT NULL,
    updated_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS scholarships (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    name             TEXT NOT NULL,
    provider         TEXT NOT NULL,
    description      TEXT,
    education_levels TEXT,
    courses          TEXT,
    categories       TEXT,
    states           TEXT,
    gender           TEXT,
    min_marks        REAL,
    max_income       REAL,
    amount_text      TEXT,
    start_date       TEXT,
    deadline         TEXT,
    documents        TEXT,
    official_url     TEXT NOT NULL,
    other_conditions TEXT,
    data_status      TEXT NOT NULL DEFAULT 'Sample - Unverified',
    source_note      TEXT,
    created_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (name, provider)
);

CREATE TABLE IF NOT EXISTS applications (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scholarship_id INTEGER NOT NULL REFERENCES scholarships(id) ON DELETE CASCADE,
    status         TEXT NOT NULL DEFAULT 'Interested'
                   CHECK (status IN ('Interested','Not Started','Applied','Under Review','Approved','Rejected')),
    notes          TEXT,
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, scholarship_id)
);

CREATE TABLE IF NOT EXISTS saved_scholarships (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scholarship_id INTEGER NOT NULL REFERENCES scholarships(id) ON DELETE CASCADE,
    saved_at       TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, scholarship_id)
);

CREATE TABLE IF NOT EXISTS document_checklists (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scholarship_id INTEGER NOT NULL REFERENCES scholarships(id) ON DELETE CASCADE,
    document_name  TEXT NOT NULL,
    is_completed   INTEGER NOT NULL DEFAULT 0 CHECK (is_completed IN (0, 1)),
    updated_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, scholarship_id, document_name)
);

CREATE TABLE IF NOT EXISTS notifications (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    scholarship_id INTEGER REFERENCES scholarships(id) ON DELETE CASCADE,
    kind           TEXT NOT NULL,
    message        TEXT NOT NULL,
    is_read        INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
    dedupe_key     TEXT NOT NULL,
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (user_id, dedupe_key)
);

CREATE INDEX IF NOT EXISTS idx_apps_user ON applications(user_id);
CREATE INDEX IF NOT EXISTS idx_saved_user ON saved_scholarships(user_id);
CREATE INDEX IF NOT EXISTS idx_notif_user ON notifications(user_id, is_read);
"""

_SCHOLARSHIP_COLUMNS = [
    "name", "provider", "description", "education_levels", "courses", "categories",
    "states", "gender", "min_marks", "max_income", "amount_text", "start_date",
    "deadline", "documents", "official_url", "other_conditions", "data_status", "source_note",
]


def init_db() -> None:
    """Create tables and load the sample scholarship dataset when the table is empty."""
    with get_conn() as conn:
        conn.executescript(SCHEMA)
    seed_scholarships_from_csv()


def seed_scholarships_from_csv(path: Path = CSV_PATH) -> int:
    """Insert rows from scholarships.csv if the scholarships table is empty. Returns rows added."""
    if not path.exists():
        return 0
    with get_conn() as conn:
        if conn.execute("SELECT COUNT(*) FROM scholarships").fetchone()[0] > 0:
            return 0
    added = 0
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            try:
                create_scholarship(row)
                added += 1
            except (ValidationError, sqlite3.IntegrityError):
                continue
    return added


# --------------------------------------------------------------------------- #
# Users
# --------------------------------------------------------------------------- #
def create_user(full_name: str, email: str, password_hash: str, role: str = "student") -> int:
    full_name = (full_name or "").strip()
    email = (email or "").strip().lower()
    if not 2 <= len(full_name) <= 100:
        raise ValidationError("Full name must be 2 to 100 characters.")
    if not EMAIL_RE.match(email) or len(email) > 254:
        raise ValidationError("Enter a valid email address.")
    if role not in ("student", "admin"):
        raise ValidationError("Invalid role.")
    try:
        with get_conn() as conn:
            cur = conn.execute(
                "INSERT INTO users (full_name, email, password_hash, role) VALUES (?, ?, ?, ?)",
                (full_name, email, password_hash, role),
            )
            return int(cur.lastrowid)
    except sqlite3.IntegrityError:
        raise ValidationError("An account with this email already exists.")


def get_user_by_email(email: str) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", ((email or "").strip().lower(),)).fetchone()
    return dict(row) if row else None


def get_user_by_id(user_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return dict(row) if row else None



def update_password_hash(user_id: int, password_hash: str) -> None:
    with get_conn() as conn:
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (password_hash, user_id))

def count_admins() -> int:
    with get_conn() as conn:
        return conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin'").fetchone()[0]


def list_students() -> list[dict]:
    """All student accounts joined with their (optional) profile."""
    sql = """
    SELECT u.id AS user_id, u.full_name, u.email, u.created_at,
           p.state, p.district, p.gender, p.category, p.annual_income, p.education_level,
           p.current_course, p.college_name, p.marks_value, p.marks_type, p.admission_year,
           (SELECT COUNT(*) FROM applications a WHERE a.user_id = u.id) AS applications,
           CASE WHEN p.id IS NULL THEN 0 ELSE 1 END AS has_profile
    FROM users u LEFT JOIN student_profiles p ON p.user_id = u.id
    WHERE u.role = 'student' ORDER BY u.created_at DESC
    """
    with get_conn() as conn:
        return _rows(conn.execute(sql).fetchall())


# --------------------------------------------------------------------------- #
# Student profiles
# --------------------------------------------------------------------------- #
def validate_profile(data: dict) -> dict:
    """Validate and normalise profile form data. Raises ValidationError."""
    clean: dict[str, Any] = {}
    name = (data.get("full_name") or "").strip()
    if not 2 <= len(name) <= 100:
        raise ValidationError("Full name must be 2 to 100 characters.")
    clean["full_name"] = name

    email = (data.get("email") or "").strip().lower()
    if not EMAIL_RE.match(email):
        raise ValidationError("Enter a valid email address.")
    clean["email"] = email

    dob = parse_iso_date(data.get("dob"), "Date of birth", required=True)
    age = (date.today() - date.fromisoformat(dob)).days / 365.25
    if age < 14 or age > 80:
        raise ValidationError("Date of birth must correspond to an age between 14 and 80.")
    clean["dob"] = dob

    if data.get("state") not in STATES:
        raise ValidationError("Select a valid state.")
    clean["state"] = data["state"]

    district = (data.get("district") or "").strip()
    if not 2 <= len(district) <= 60:
        raise ValidationError("District must be 2 to 60 characters.")
    clean["district"] = district

    gender = data.get("gender") or ""
    if gender and gender not in GENDERS:
        raise ValidationError("Select a valid gender option.")
    clean["gender"] = gender or None

    if data.get("category") not in CATEGORIES:
        raise ValidationError("Select a valid category.")
    clean["category"] = data["category"]

    try:
        income = float(data.get("annual_income"))
    except (TypeError, ValueError):
        raise ValidationError("Annual family income must be a number.")
    if income < 0 or income > 1_000_000_000:
        raise ValidationError("Annual family income must be between 0 and 1,000,000,000.")
    clean["annual_income"] = income

    if data.get("education_level") not in EDUCATION_LEVELS:
        raise ValidationError("Select a valid education level.")
    clean["education_level"] = data["education_level"]

    if data.get("current_course") not in COURSES:
        raise ValidationError("Select a valid course.")
    clean["current_course"] = data["current_course"]

    college = (data.get("college_name") or "").strip()
    if not 2 <= len(college) <= 150:
        raise ValidationError("College name must be 2 to 150 characters.")
    clean["college_name"] = college

    marks_type = data.get("marks_type") or MARKS_PERCENT
    if marks_type not in MARKS_TYPES:
        raise ValidationError("Select a valid marks type.")
    try:
        marks = float(data.get("marks_value"))
    except (TypeError, ValueError):
        raise ValidationError("Marks / CGPA must be a number.")
    upper = 100.0 if marks_type == MARKS_PERCENT else 10.0
    if not 0 <= marks <= upper:
        raise ValidationError(f"Marks must be between 0 and {upper:g} for {marks_type}.")
    clean["marks_type"] = marks_type
    clean["marks_value"] = marks

    try:
        year = int(data.get("admission_year"))
    except (TypeError, ValueError):
        raise ValidationError("Admission year must be a number.")
    if not 1990 <= year <= date.today().year + 1:
        raise ValidationError(f"Admission year must be between 1990 and {date.today().year + 1}.")
    clean["admission_year"] = year
    return clean


def get_profile(user_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM student_profiles WHERE user_id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def upsert_profile(user_id: int, data: dict) -> dict:
    """Validate and insert/update the student's profile (one profile per user)."""
    c = validate_profile(data)
    sql = """
    INSERT INTO student_profiles
        (user_id, full_name, email, dob, state, district, gender, category, annual_income,
         education_level, current_course, college_name, marks_value, marks_type, admission_year, updated_at)
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
    ON CONFLICT(user_id) DO UPDATE SET
        full_name=excluded.full_name, email=excluded.email, dob=excluded.dob, state=excluded.state,
        district=excluded.district, gender=excluded.gender, category=excluded.category,
        annual_income=excluded.annual_income, education_level=excluded.education_level,
        current_course=excluded.current_course, college_name=excluded.college_name,
        marks_value=excluded.marks_value, marks_type=excluded.marks_type,
        admission_year=excluded.admission_year, updated_at=CURRENT_TIMESTAMP
    """
    with get_conn() as conn:
        conn.execute(sql, (
            user_id, c["full_name"], c["email"], c["dob"], c["state"], c["district"], c["gender"],
            c["category"], c["annual_income"], c["education_level"], c["current_course"],
            c["college_name"], c["marks_value"], c["marks_type"], c["admission_year"],
        ))
    return get_profile(user_id)  # type: ignore[return-value]


# --------------------------------------------------------------------------- #
# Scholarships
# --------------------------------------------------------------------------- #
def _join(values: Any, sep: str = ",") -> str:
    if values is None:
        return ""
    if isinstance(values, str):
        values = split_list(values, sep)
    return (sep + " ").join(v.strip() for v in values if str(v).strip())


def _opt_number(value: Any, field: str, low: float, high: float | None = None) -> float | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        raise ValidationError(f"{field} must be a number.")
    if num <= 0:  # 0 / blank = "not specified"
        return None
    if num < low or (high is not None and num > high):
        raise ValidationError(f"{field} is out of range.")
    return num


def validate_scholarship(data: dict) -> dict:
    """Validate and normalise scholarship data (admin form or CSV row)."""
    c: dict[str, Any] = {}
    name = (data.get("name") or "").strip()
    provider = (data.get("provider") or "").strip()
    if not 3 <= len(name) <= 200:
        raise ValidationError("Scholarship name must be 3 to 200 characters.")
    if not 2 <= len(provider) <= 200:
        raise ValidationError("Provider must be 2 to 200 characters.")
    c["name"], c["provider"] = name, provider
    c["description"] = (data.get("description") or "").strip()[:3000]

    url = (data.get("official_url") or "").strip()
    if not re.match(r"^https?://[^\s]+\.[^\s]+$", url):
        raise ValidationError("Official URL must start with http:// or https:// and be a valid link.")
    c["official_url"] = url

    levels = split_list(data["education_levels"]) if isinstance(data.get("education_levels"), str) else list(data.get("education_levels") or [])
    if any(l not in EDUCATION_LEVELS for l in levels):
        raise ValidationError("Unknown education level in eligibility.")
    c["education_levels"] = _join(levels)

    courses = split_list(data["courses"]) if isinstance(data.get("courses"), str) else list(data.get("courses") or [])
    if any(x not in COURSE_GROUP_NAMES + ["Any"] for x in courses):
        raise ValidationError("Unknown course group in eligibility.")
    c["courses"] = _join(courses) or "Any"

    cats = split_list(data["categories"]) if isinstance(data.get("categories"), str) else list(data.get("categories") or [])
    if any(x not in CATEGORIES + ["All"] for x in cats):
        raise ValidationError("Unknown category in eligibility.")
    c["categories"] = _join(cats) or "All"

    states = split_list(data["states"]) if isinstance(data.get("states"), str) else list(data.get("states") or [])
    if any(x not in STATES + ["All"] for x in states):
        raise ValidationError("Unknown state in eligibility.")
    c["states"] = _join(states) or "All"

    gender = (data.get("gender") or "Any").strip() or "Any"
    if gender not in ("Any", "Female", "Male"):
        raise ValidationError("Gender eligibility must be Any, Female or Male.")
    c["gender"] = gender

    c["min_marks"] = _opt_number(data.get("min_marks"), "Minimum marks", 0, 100)
    c["max_income"] = _opt_number(data.get("max_income"), "Maximum income", 1, 1_000_000_000)
    c["amount_text"] = (data.get("amount_text") or "").strip()[:500]
    c["start_date"] = parse_iso_date(data.get("start_date"), "Application start date")
    c["deadline"] = parse_iso_date(data.get("deadline"), "Application deadline")
    if c["start_date"] and c["deadline"] and c["deadline"] < c["start_date"]:
        raise ValidationError("Deadline cannot be earlier than the application start date.")

    docs_raw = data.get("documents") or ""
    docs = split_list(docs_raw, ";") if isinstance(docs_raw, str) else [str(d).strip() for d in docs_raw]
    seen, unique_docs = set(), []
    for d in docs:
        d = d.replace(";", " ").strip()
        if d and d.lower() not in seen:
            seen.add(d.lower())
            unique_docs.append(d)
    c["documents"] = "; ".join(unique_docs)

    c["other_conditions"] = (data.get("other_conditions") or "").strip()[:1000]
    status = (data.get("data_status") or DATA_STATUS_SAMPLE).strip()
    if status not in DATA_STATUSES:
        raise ValidationError("Data status must be Verified or Sample - Unverified.")
    c["data_status"] = status
    c["source_note"] = (data.get("source_note") or "").strip()[:500]
    return c


def list_scholarships() -> list[dict]:
    with get_conn() as conn:
        return _rows(conn.execute("SELECT * FROM scholarships ORDER BY name COLLATE NOCASE").fetchall())


def get_scholarship(scholarship_id: int) -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM scholarships WHERE id = ?", (scholarship_id,)).fetchone()
    return dict(row) if row else None


def create_scholarship(data: dict) -> int:
    c = validate_scholarship(data)
    cols = ", ".join(_SCHOLARSHIP_COLUMNS)
    marks = ", ".join("?" for _ in _SCHOLARSHIP_COLUMNS)
    try:
        with get_conn() as conn:
            cur = conn.execute(
                f"INSERT INTO scholarships ({cols}) VALUES ({marks})",
                [c[col] for col in _SCHOLARSHIP_COLUMNS],
            )
            return int(cur.lastrowid)
    except sqlite3.IntegrityError:
        raise ValidationError("A scholarship with this name and provider already exists.")


def update_scholarship(scholarship_id: int, data: dict) -> None:
    c = validate_scholarship(data)
    assignments = ", ".join(f"{col} = ?" for col in _SCHOLARSHIP_COLUMNS)
    try:
        with get_conn() as conn:
            cur = conn.execute(
                f"UPDATE scholarships SET {assignments}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                [c[col] for col in _SCHOLARSHIP_COLUMNS] + [scholarship_id],
            )
            if cur.rowcount == 0:
                raise ValidationError("Scholarship not found.")
    except sqlite3.IntegrityError:
        raise ValidationError("Another scholarship already uses this name and provider.")


def delete_scholarship(scholarship_id: int) -> None:
    """Delete a scholarship; related saved/application/checklist/notification rows cascade."""
    with get_conn() as conn:
        conn.execute("DELETE FROM scholarships WHERE id = ?", (scholarship_id,))


# --------------------------------------------------------------------------- #
# Saved scholarships
# --------------------------------------------------------------------------- #
def save_scholarship(user_id: int, scholarship_id: int) -> bool:
    """Returns True if newly saved, False if it was already saved (no duplicates)."""
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO saved_scholarships (user_id, scholarship_id) VALUES (?, ?)",
            (user_id, scholarship_id),
        )
        return cur.rowcount > 0


def unsave_scholarship(user_id: int, scholarship_id: int) -> None:
    with get_conn() as conn:
        conn.execute(
            "DELETE FROM saved_scholarships WHERE user_id = ? AND scholarship_id = ?",
            (user_id, scholarship_id),
        )


def saved_ids(user_id: int) -> set[int]:
    with get_conn() as conn:
        return {r[0] for r in conn.execute(
            "SELECT scholarship_id FROM saved_scholarships WHERE user_id = ?", (user_id,))}


def list_saved(user_id: int) -> list[dict]:
    sql = """SELECT s.*, ss.saved_at FROM saved_scholarships ss
             JOIN scholarships s ON s.id = ss.scholarship_id
             WHERE ss.user_id = ? ORDER BY ss.saved_at DESC"""
    with get_conn() as conn:
        return _rows(conn.execute(sql, (user_id,)).fetchall())


# --------------------------------------------------------------------------- #
# Applications
# --------------------------------------------------------------------------- #
def add_application(user_id: int, scholarship_id: int, status: str = "Interested") -> bool:
    """Add to the application list. Returns False when it is already tracked."""
    if status not in APPLICATION_STATUSES:
        raise ValidationError("Invalid application status.")
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO applications (user_id, scholarship_id, status) VALUES (?, ?, ?)",
            (user_id, scholarship_id, status),
        )
        return cur.rowcount > 0


def update_application(user_id: int, scholarship_id: int, status: str | None = None,
                       notes: str | None = None) -> None:
    if status is not None and status not in APPLICATION_STATUSES:
        raise ValidationError("Invalid application status.")
    with get_conn() as conn:
        if status is not None:
            conn.execute(
                "UPDATE applications SET status = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE user_id = ? AND scholarship_id = ?", (status, user_id, scholarship_id))
        if notes is not None:
            conn.execute(
                "UPDATE applications SET notes = ?, updated_at = CURRENT_TIMESTAMP "
                "WHERE user_id = ? AND scholarship_id = ?", (notes.strip()[:1000], user_id, scholarship_id))


def remove_application(user_id: int, scholarship_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM applications WHERE user_id = ? AND scholarship_id = ?",
                     (user_id, scholarship_id))


def application_ids(user_id: int) -> set[int]:
    with get_conn() as conn:
        return {r[0] for r in conn.execute(
            "SELECT scholarship_id FROM applications WHERE user_id = ?", (user_id,))}


def list_applications(user_id: int) -> list[dict]:
    sql = """SELECT a.id AS application_id, a.status, a.notes, a.updated_at AS status_updated,
                    s.* FROM applications a JOIN scholarships s ON s.id = a.scholarship_id
             WHERE a.user_id = ? ORDER BY a.updated_at DESC"""
    with get_conn() as conn:
        return _rows(conn.execute(sql, (user_id,)).fetchall())


def list_all_applications() -> list[dict]:
    """Admin view of every application with student and scholarship names."""
    sql = """SELECT a.id, u.full_name AS student, u.email, s.name AS scholarship, a.status,
                    a.updated_at FROM applications a
             JOIN users u ON u.id = a.user_id JOIN scholarships s ON s.id = a.scholarship_id
             ORDER BY a.updated_at DESC"""
    with get_conn() as conn:
        return _rows(conn.execute(sql).fetchall())


# --------------------------------------------------------------------------- #
# Document checklists
# --------------------------------------------------------------------------- #
def get_checklist(user_id: int, scholarship_id: int, documents: list[str]) -> list[dict]:
    """Return [{'document_name', 'is_completed'}] for the scholarship's current document list."""
    with get_conn() as conn:
        conn.executemany(
            "INSERT OR IGNORE INTO document_checklists (user_id, scholarship_id, document_name) VALUES (?, ?, ?)",
            [(user_id, scholarship_id, d) for d in documents],
        )
        rows = conn.execute(
            "SELECT document_name, is_completed FROM document_checklists WHERE user_id = ? AND scholarship_id = ?",
            (user_id, scholarship_id),
        ).fetchall()
    state = {r["document_name"]: bool(r["is_completed"]) for r in rows}
    return [{"document_name": d, "is_completed": state.get(d, False)} for d in documents]


def set_document_status(user_id: int, scholarship_id: int, document_name: str, completed: bool) -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO document_checklists (user_id, scholarship_id, document_name, is_completed)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(user_id, scholarship_id, document_name)
               DO UPDATE SET is_completed = excluded.is_completed, updated_at = CURRENT_TIMESTAMP""",
            (user_id, scholarship_id, document_name, int(completed)),
        )


# --------------------------------------------------------------------------- #
# Notifications
# --------------------------------------------------------------------------- #
def add_notification(user_id: int, scholarship_id: int | None, kind: str, message: str, dedupe_key: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute(
            """INSERT OR IGNORE INTO notifications (user_id, scholarship_id, kind, message, dedupe_key)
               VALUES (?, ?, ?, ?, ?)""",
            (user_id, scholarship_id, kind, message, dedupe_key),
        )
        return cur.rowcount > 0


def list_notifications(user_id: int, unread_only: bool = False) -> list[dict]:
    sql = "SELECT * FROM notifications WHERE user_id = ?"
    if unread_only:
        sql += " AND is_read = 0"
    sql += " ORDER BY created_at DESC, id DESC"
    with get_conn() as conn:
        return _rows(conn.execute(sql, (user_id,)).fetchall())


def unread_count(user_id: int) -> int:
    with get_conn() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE user_id = ? AND is_read = 0", (user_id,)).fetchone()[0]


def mark_notifications_read(user_id: int, notification_id: int | None = None) -> None:
    with get_conn() as conn:
        if notification_id is None:
            conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ?", (user_id,))
        else:
            conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ? AND id = ?",
                         (user_id, notification_id))


def delete_notification(user_id: int, notification_id: int) -> None:
    with get_conn() as conn:
        conn.execute("DELETE FROM notifications WHERE user_id = ? AND id = ?", (user_id, notification_id))


# --------------------------------------------------------------------------- #
# Admin statistics
# --------------------------------------------------------------------------- #
def get_stats() -> dict:
    with get_conn() as conn:
        one = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
        status_rows = conn.execute("SELECT status, COUNT(*) AS n FROM applications GROUP BY status").fetchall()
        by_status = {r["status"]: r["n"] for r in status_rows}
        return {
            "students": one("SELECT COUNT(*) FROM users WHERE role = 'student'"),
            "scholarships": one("SELECT COUNT(*) FROM scholarships"),
            "applications": one("SELECT COUNT(*) FROM applications"),
            "approved": by_status.get("Approved", 0),
            # Pending = submitted and waiting for a decision
            "pending": by_status.get("Applied", 0) + by_status.get("Under Review", 0),
            "by_status": by_status,
        }
