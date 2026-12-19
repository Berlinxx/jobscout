import json
import re
import sqlite3
from datetime import datetime, timezone

from jobscout import paths


def get_conn():
    conn = sqlite3.connect(paths.get_db_path())
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


JOBS_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS jobs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        profile_id INTEGER NOT NULL,
        dedupe_key TEXT NOT NULL,
        title TEXT NOT NULL,
        company TEXT DEFAULT '',
        location TEXT DEFAULT '',
        shift_hint TEXT DEFAULT '',
        source TEXT DEFAULT '',
        url TEXT DEFAULT '',
        description TEXT DEFAULT '',
        match_score INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'new',
        found_at TEXT NOT NULL,
        salary TEXT DEFAULT '',
        UNIQUE(profile_id, dedupe_key),
        FOREIGN KEY(profile_id) REFERENCES profiles(id) ON DELETE CASCADE
    );
"""

JOB_COLUMNS = (
    "dedupe_key", "title", "company", "location", "shift_hint", "source",
    "url", "description", "match_score", "status", "found_at", "salary",
)


def _migrate_schema(conn):
    columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(profiles)").fetchall()
    }
    if "summary_for_ai_pack" not in columns:
        conn.execute(
            "ALTER TABLE profiles "
            "ADD COLUMN summary_for_ai_pack TEXT DEFAULT ''"
        )
    if "experience_level" not in columns:
        conn.execute(
            "ALTER TABLE profiles "
            "ADD COLUMN experience_level TEXT DEFAULT 'entry'"
        )

    job_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'jobs'"
    ).fetchone()
    if job_row is None:
        return
    job_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()
    }
    if "salary" not in job_columns:
        conn.execute("ALTER TABLE jobs ADD COLUMN salary TEXT DEFAULT ''")
        job_columns.add("salary")
    compact_sql = re.sub(r"\s+", "", str(job_row["sql"] or "")).lower()
    has_composite_unique = "unique(profile_id,dedupe_key)" in compact_sql
    if "profile_id" in job_columns and has_composite_unique:
        return

    # Rebuild the legacy jobs table so dedupe is per-profile and old rows keep a home.
    fallback_row = conn.execute("SELECT MIN(id) FROM profiles").fetchone()
    fallback_profile_id = fallback_row[0] if fallback_row is not None else None
    conn.execute("ALTER TABLE jobs RENAME TO jobs_legacy")
    conn.execute(JOBS_TABLE_SQL)
    common = [column for column in JOB_COLUMNS if column in job_columns]
    if common:
        column_list = ", ".join(("profile_id",) + tuple(common))
        if "profile_id" in job_columns:
            profile_expr = (
                "CASE WHEN profile_id IN (SELECT id FROM profiles) "
                "THEN profile_id ELSE ? END"
            )
            select_list = ", ".join((profile_expr,) + tuple(common))
            params = [fallback_profile_id]
            where = "WHERE COALESCE(profile_id, ?) IS NOT NULL"
            params.append(fallback_profile_id)
            conn.execute(
                f"INSERT OR IGNORE INTO jobs ({column_list}) "
                f"SELECT {select_list} FROM jobs_legacy {where}",
                params,
            )
        elif fallback_profile_id is not None:
            select_list = ", ".join(("?",) + tuple(common))
            conn.execute(
                f"INSERT OR IGNORE INTO jobs ({column_list}) "
                f"SELECT {select_list} FROM jobs_legacy",
                [fallback_profile_id],
            )
    conn.execute("DROP TABLE jobs_legacy")


def init_db():
    conn = get_conn()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS profiles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                include_keywords TEXT NOT NULL DEFAULT '[]',
                exclude_keywords TEXT NOT NULL DEFAULT '[]',
                remote_only INTEGER NOT NULL DEFAULT 1,
                shift_filter TEXT DEFAULT '',
                summary_for_ai_pack TEXT DEFAULT '',
                experience_level TEXT DEFAULT 'entry',
                updated_at TEXT NOT NULL
            );
            """
        )
        conn.execute(JOBS_TABLE_SQL)
        _migrate_schema(conn)
        conn.executescript(
            """
            CREATE INDEX IF NOT EXISTS idx_jobs_profile_score
                ON jobs(profile_id, match_score DESC);
            CREATE INDEX IF NOT EXISTS idx_jobs_match_score
                ON jobs(match_score DESC);
            CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
            """
        )
        conn.commit()
    finally:
        conn.close()


def seed_profiles():
    """No-op kept for compatibility: fresh databases start with no profiles."""
    return None


def _clean_name(name, label="Profile name"):
    cleaned = str(name or "").strip()
    if not cleaned:
        raise ValueError(f"{label} cannot be empty.")
    return cleaned[:120]


def _clean_keywords(values, label):
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"{label} must be a list of strings.")
    cleaned = []
    seen = set()
    for value in values:
        keyword = str(value).strip()
        key = keyword.lower()
        if keyword and key not in seen:
            cleaned.append(keyword)
            seen.add(key)
    return cleaned


def _clean_shift_filter(value):
    shift = str(value or "").strip().lower()
    if shift not in ("", "day", "night", "flexible"):
        raise ValueError("shift_filter must be '', 'day', 'night', or 'flexible'.")
    return shift


EXPERIENCE_LEVELS = ("any", "entry", "mid", "senior")

_EXPERIENCE_ALIASES = {
    "": "entry",
    "entry / junior": "entry",
    "entry/junior": "entry",
    "junior": "entry",
    "entry level": "entry",
    "mid level": "mid",
    "mid-level": "mid",
    "senior level": "senior",
    "senior-level": "senior",
}


def _clean_experience_level(value):
    level = str(value or "").strip().lower()
    level = _EXPERIENCE_ALIASES.get(level, level)
    if level not in EXPERIENCE_LEVELS:
        raise ValueError(
            "experience_level must be 'any', 'entry', 'mid', or 'senior'."
        )
    return level


def create_profile(
    name,
    include_keywords,
    exclude_keywords,
    remote_only,
    shift_filter,
    summary_for_ai_pack="",
    experience_level="entry",
):
    cleaned_name = _clean_name(name)
    include = _clean_keywords(include_keywords, "include_keywords")
    exclude = _clean_keywords(exclude_keywords, "exclude_keywords")
    shift = _clean_shift_filter(shift_filter)
    summary = str(summary_for_ai_pack or "").strip()
    level = _clean_experience_level(experience_level)
    conn = get_conn()
    try:
        existing = conn.execute(
            "SELECT id FROM profiles WHERE name = ? COLLATE NOCASE",
            (cleaned_name,),
        ).fetchone()
        if existing is not None:
            raise ValueError(f"Profile already exists: {cleaned_name!r}")
        conn.execute(
            """INSERT INTO profiles
               (name, include_keywords, exclude_keywords, remote_only,
                shift_filter, summary_for_ai_pack, experience_level, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                cleaned_name,
                json.dumps(include),
                json.dumps(exclude),
                1 if remote_only else 0,
                shift,
                summary,
                level,
                _now(),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return get_profile(cleaned_name)


def rename_profile(old_name, new_name):
    old_cleaned = str(old_name or "").strip()
    new_cleaned = _clean_name(new_name)
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT id FROM profiles WHERE name = ? COLLATE NOCASE",
            (old_cleaned,),
        ).fetchone()
        if row is None:
            raise ValueError(f"Profile not found: {old_cleaned!r}")
        conflict = conn.execute(
            "SELECT id FROM profiles WHERE name = ? COLLATE NOCASE AND id != ?",
            (new_cleaned, row["id"]),
        ).fetchone()
        if conflict is not None:
            raise ValueError(f"Profile already exists: {new_cleaned!r}")
        conn.execute(
            "UPDATE profiles SET name = ?, updated_at = ? WHERE id = ?",
            (new_cleaned, _now(), row["id"]),
        )
        conn.commit()
        return new_cleaned
    finally:
        conn.close()


def delete_profile(name):
    cleaned = str(name or "").strip()
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT id FROM profiles WHERE name = ? COLLATE NOCASE", (cleaned,)
        ).fetchone()
        if row is None:
            raise ValueError(f"Profile not found: {cleaned!r}")
        conn.execute("DELETE FROM jobs WHERE profile_id = ?", (row["id"],))
        conn.execute("DELETE FROM profiles WHERE id = ?", (row["id"],))
        conn.commit()
        return True
    finally:
        conn.close()


def get_profile(name):
    conn = get_conn()
    try:
        row = conn.execute(
            "SELECT * FROM profiles WHERE name = ? COLLATE NOCASE", (name,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise SystemExit(f"Profile not found: {name!r}. Run 'python cli.py init' first.")
    profile = dict(row)
    profile["include_keywords"] = json.loads(profile["include_keywords"])
    profile["exclude_keywords"] = json.loads(profile["exclude_keywords"])
    if profile.get("summary_for_ai_pack") is None:
        profile["summary_for_ai_pack"] = ""
    level = str(profile.get("experience_level") or "entry").strip().lower()
    profile["experience_level"] = (
        level if level in EXPERIENCE_LEVELS else "entry"
    )
    return profile


def update_profile_filters(
    name,
    include_keywords,
    exclude_keywords,
    remote_only,
    shift_filter,
    summary_for_ai_pack=None,
    experience_level=None,
    profile_name=None,
):
    sets = [
        "include_keywords = ?",
        "exclude_keywords = ?",
        "remote_only = ?",
        "shift_filter = ?",
        "updated_at = ?",
    ]
    params = [
        json.dumps(include_keywords),
        json.dumps(exclude_keywords),
        1 if remote_only else 0,
        shift_filter,
        _now(),
    ]
    if summary_for_ai_pack is not None:
        sets.append("summary_for_ai_pack = ?")
        params.append(str(summary_for_ai_pack).strip())
    if experience_level is not None:
        sets.append("experience_level = ?")
        params.append(_clean_experience_level(experience_level))
    params.append(name)
    conn = get_conn()
    try:
        cursor = conn.execute(
            f"UPDATE profiles SET {', '.join(sets)} "
            "WHERE name = ? COLLATE NOCASE",
            params,
        )
        conn.commit()
        if cursor.rowcount == 0:
            raise ValueError(f"Profile not found: {name!r}")
    finally:
        conn.close()


def _resolve_profile_id(profile_id, job=None):
    value = profile_id
    if value is None and isinstance(job, dict):
        value = job.get("profile_id")
    if value is None or value == "":
        raise ValueError("profile_id is required for job rows.")
    return int(value)


def insert_job(job: dict, profile_id=None) -> bool:
    pid = _resolve_profile_id(profile_id, job)
    company_norm = str(job.get("company", "") or "").strip().lower()
    title_norm = str(job.get("title", "") or "").strip().lower()
    new_url = str(job.get("url", "") or "").strip()
    new_salary = str(job.get("salary", "") or "").strip()
    columns = ("profile_id",) + JOB_COLUMNS
    values = [pid]
    for column in JOB_COLUMNS:
        if column == "match_score":
            values.append(job.get("match_score", 0))
        elif column == "status":
            values.append(job.get("status", "new"))
        elif column == "salary":
            values.append(new_salary)
        else:
            values.append(job.get(column, ""))
    conn = get_conn()
    try:
        if company_norm and title_norm:
            existing = conn.execute(
                "SELECT id, url, salary FROM jobs WHERE profile_id = ? "
                "AND lower(trim(company)) = ? AND lower(trim(title)) = ? LIMIT 1",
                (pid, company_norm, title_norm),
            ).fetchone()
            if existing is not None:
                old_url = str(existing["url"] or "").lower()
                old_salary = str(existing["salary"] or "").strip()
                updates = []
                params = []
                if "google.com/search" in old_url and new_url and "google.com/search" not in new_url.lower():
                    updates.append("url = ?")
                    params.append(new_url)
                if not old_salary and new_salary:
                    updates.append("salary = ?")
                    params.append(new_salary)
                if updates:
                    params.append(existing["id"])
                    conn.execute(
                        f"UPDATE jobs SET {', '.join(updates)} WHERE id = ?",
                        params,
                    )
                    conn.commit()
                return False
        cursor = conn.execute(
            f"INSERT OR IGNORE INTO jobs ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' for _ in columns)})",
            values,
        )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def upsert_job_score(dedupe_key, score, profile_id=None):
    conn = get_conn()
    try:
        if profile_id is not None:
            conn.execute(
                "UPDATE jobs SET match_score = ? "
                "WHERE dedupe_key = ? AND profile_id = ?",
                (score, dedupe_key, int(profile_id)),
            )
        else:
            conn.execute(
                "UPDATE jobs SET match_score = ? WHERE dedupe_key = ?",
                (score, dedupe_key),
            )
        conn.commit()
    finally:
        conn.close()


def list_jobs(profile_name=None, limit=20, profile_id=None) -> list[dict]:
    if profile_name is not None:
        profile = get_profile(profile_name)
        profile_id = profile["id"]
    conn = get_conn()
    try:
        if profile_id is not None:
            rows = conn.execute(
                "SELECT * FROM jobs WHERE profile_id = ? "
                "ORDER BY match_score DESC, found_at DESC LIMIT ?",
                (int(profile_id), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY match_score DESC, found_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def count_jobs(profile_id=None) -> int:
    """Count stored jobs, optionally for one profile."""
    conn = get_conn()
    try:
        if profile_id is not None:
            row = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE profile_id = ?",
                (int(profile_id),),
            ).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()
        return int(row[0] or 0)
    finally:
        conn.close()


def clear_jobs(profile_id=None):
    conn = get_conn()
    try:
        if profile_id is not None:
            conn.execute(
                "DELETE FROM jobs WHERE profile_id = ?", (int(profile_id),)
            )
        else:
            conn.execute("DELETE FROM jobs")
        conn.commit()
    finally:
        conn.close()


def set_job_status(job_id, status, profile_id=None):
    """Set a job's status. Returns True when a row changed."""
    if status not in ("new", "saved", "applied", "hidden"):
        raise ValueError(f"Invalid job status: {status!r}")
    conn = get_conn()
    try:
        if profile_id is not None:
            cursor = conn.execute(
                "UPDATE jobs SET status = ? WHERE id = ? AND profile_id = ?",
                (status, job_id, int(profile_id)),
            )
        else:
            cursor = conn.execute(
                "UPDATE jobs SET status = ? WHERE id = ?", (status, job_id)
            )
        conn.commit()
        return cursor.rowcount == 1
    finally:
        conn.close()


def list_jobs_filtered(
    search=None, statuses=None, limit=500, profile_id=None
):
    """List jobs, newest/highest score first, with optional LIKE search and status filter."""
    clauses = []
    params = []
    if profile_id is not None:
        clauses.append("profile_id = ?")
        params.append(int(profile_id))
    if statuses is not None:
        statuses = list(statuses)
        if statuses:
            placeholders = ", ".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(statuses)
        else:
            clauses.append("1 = 0")
    if search is not None:
        escaped_search = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        clauses.append(
            "(title LIKE ? ESCAPE '\\' OR company LIKE ? ESCAPE '\\' "
            "OR location LIKE ? ESCAPE '\\' OR source LIKE ? ESCAPE '\\' "
            "OR description LIKE ? ESCAPE '\\')"
        )
        search_pattern = f"%{escaped_search}%"
        params.extend([search_pattern] * 5)
    query = "SELECT * FROM jobs"
    if clauses:
        query += " WHERE " + " AND ".join(clauses)
    query += " ORDER BY match_score DESC, found_at DESC LIMIT ?"
    params.append(limit)

    conn = get_conn()
    try:
        rows = conn.execute(query, params).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def clear_profile_jobs(profile_id: int) -> int:
    """Delete all stored jobs for the given profile_id only; returns deleted row count."""
    conn = get_conn()
    try:
        cursor = conn.execute(
            "DELETE FROM jobs WHERE profile_id = ?",
            (int(profile_id),),
        )
        conn.commit()
        return int(cursor.rowcount or 0)
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    seed_profiles()
    conn = get_conn()
    try:
        profile_count = conn.execute("SELECT COUNT(*) FROM profiles").fetchone()[0]
        job_count = conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0]
    finally:
        conn.close()
    print(f"Profiles: {profile_count}; jobs: {job_count}")
