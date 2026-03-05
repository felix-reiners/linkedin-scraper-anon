# app/db.py
import json
import logging
import sqlite3
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Optional

logger = logging.getLogger(__name__)


@dataclass
class ScrapeJob:
    job_id: str
    status: str
    total_urls: int
    completed_urls: int
    failed_urls: int
    webhook_url: str
    created_at: str


@dataclass
class UrlRecord:
    url: str
    status: str
    result_json: Optional[str] = None
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    retry_count: int = 0


@dataclass
class SearchJob:
    search_id: str
    status: str
    keywords: list[str]
    location: str
    webhook_url: str
    profile_id: str
    date_posted: str
    job_type: str
    experience_level: str
    distance: str
    max_pages: int
    total_keywords: int
    completed_keywords: int
    urls_found: int
    urls_scraped: int
    urls_failed: int
    created_at: str


class Database:
    def __init__(self, db_path: str = "data/scraper.db"):
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_tables()

    def _init_tables(self):
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'pending',
                webhook_url TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS urls (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                url TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                result_json TEXT,
                error_type TEXT,
                error_message TEXT,
                retry_count INTEGER DEFAULT 0,
                updated_at TEXT,
                FOREIGN KEY (job_id) REFERENCES jobs(job_id)
            );

            CREATE INDEX IF NOT EXISTS idx_urls_job_status ON urls(job_id, status);

            CREATE TABLE IF NOT EXISTS searches (
                search_id TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'pending',
                keywords_json TEXT NOT NULL,
                location TEXT NOT NULL,
                webhook_url TEXT NOT NULL,
                date_posted TEXT,
                job_type TEXT,
                experience_level TEXT,
                distance TEXT,
                max_pages INTEGER NOT NULL DEFAULT 5,
                total_keywords INTEGER NOT NULL DEFAULT 0,
                completed_keywords INTEGER NOT NULL DEFAULT 0,
                urls_found INTEGER NOT NULL DEFAULT 0,
                urls_scraped INTEGER NOT NULL DEFAULT 0,
                urls_failed INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS seen_urls (
                url TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                search_id TEXT NOT NULL,
                discovered_at TEXT NOT NULL,
                PRIMARY KEY (url, profile_id)
            );

            CREATE INDEX IF NOT EXISTS idx_seen_urls_discovered ON seen_urls(discovered_at);
        """)
        self.conn.commit()

        # Migrations
        self._run_migrations()

    def _run_migrations(self):
        """Run schema migrations for existing databases."""
        # Add max_pages to searches if missing
        try:
            self.conn.execute("ALTER TABLE searches ADD COLUMN max_pages INTEGER NOT NULL DEFAULT 5")
            self.conn.commit()
        except Exception:
            pass

        # Add profile_id to searches if missing
        try:
            self.conn.execute("ALTER TABLE searches ADD COLUMN profile_id TEXT NOT NULL DEFAULT ''")
            self.conn.commit()
        except Exception:
            pass

        # Migrate seen_urls: if old schema (url-only PK), recreate with (url, profile_id) PK
        cols = {row[1] for row in self.conn.execute("PRAGMA table_info(seen_urls)").fetchall()}
        if "profile_id" not in cols:
            # Old table — drop all rows (n8n-era data, invalid) and recreate
            self.conn.execute("DROP TABLE IF EXISTS seen_urls")
            self.conn.executescript("""
                CREATE TABLE seen_urls (
                    url TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    search_id TEXT NOT NULL,
                    discovered_at TEXT NOT NULL,
                    PRIMARY KEY (url, profile_id)
                );
                CREATE INDEX IF NOT EXISTS idx_seen_urls_discovered ON seen_urls(discovered_at);
            """)
            self.conn.commit()
            logger.info("Migrated seen_urls table: added profile_id, cleared legacy data")

        # TTL cleanup on startup
        cleaned = self.cleanup_old_seen_urls()
        if cleaned > 0:
            logger.info(f"Startup TTL cleanup: removed {cleaned} expired seen_urls entries")

    def create_job(self, urls: list[str], webhook_url: str) -> str:
        job_id = uuid.uuid4().hex[:8]
        now = datetime.utcnow().isoformat()

        self.conn.execute(
            "INSERT INTO jobs (job_id, webhook_url, created_at) VALUES (?, ?, ?)",
            (job_id, webhook_url, now)
        )

        for url in urls:
            self.conn.execute(
                "INSERT INTO urls (job_id, url) VALUES (?, ?)",
                (job_id, url)
            )

        self.conn.commit()
        return job_id

    def get_job(self, job_id: str) -> Optional[ScrapeJob]:
        row = self.conn.execute(
            "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
        ).fetchone()

        if not row:
            return None

        stats = self.conn.execute("""
            SELECT
                COUNT(*) as total,
                SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) as completed,
                SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) as failed
            FROM urls WHERE job_id = ?
        """, (job_id,)).fetchone()

        return ScrapeJob(
            job_id=row["job_id"],
            status=row["status"],
            total_urls=stats["total"],
            completed_urls=stats["completed"],
            failed_urls=stats["failed"],
            webhook_url=row["webhook_url"],
            created_at=row["created_at"]
        )

    def update_job_status(self, job_id: str, status: str):
        self.conn.execute(
            "UPDATE jobs SET status = ? WHERE job_id = ?",
            (status, job_id)
        )
        self.conn.commit()

    def get_pending_urls(self, job_id: str) -> list[UrlRecord]:
        rows = self.conn.execute(
            "SELECT * FROM urls WHERE job_id = ? AND status = 'pending'",
            (job_id,)
        ).fetchall()
        return [UrlRecord(url=r["url"], status=r["status"]) for r in rows]

    def mark_url_completed(self, job_id: str, url: str, result_json: str):
        now = datetime.utcnow().isoformat()
        self.conn.execute(
            "UPDATE urls SET status = 'completed', result_json = ?, updated_at = ? WHERE job_id = ? AND url = ?",
            (result_json, now, job_id, url)
        )
        self.conn.commit()

    def mark_url_failed(self, job_id: str, url: str, error_type: str, error_message: str):
        now = datetime.utcnow().isoformat()
        self.conn.execute("""
            UPDATE urls
            SET status = 'failed', error_type = ?, error_message = ?,
                retry_count = retry_count + 1, updated_at = ?
            WHERE job_id = ? AND url = ?
        """, (error_type, error_message, now, job_id, url))
        self.conn.commit()

    def get_failed_urls(self, job_id: str) -> list[UrlRecord]:
        rows = self.conn.execute(
            "SELECT * FROM urls WHERE job_id = ? AND status = 'failed'",
            (job_id,)
        ).fetchall()
        return [
            UrlRecord(
                url=r["url"],
                status=r["status"],
                error_type=r["error_type"],
                error_message=r["error_message"],
                retry_count=r["retry_count"]
            )
            for r in rows
        ]

    def reset_failed_urls(self, job_id: str):
        self.conn.execute(
            "UPDATE urls SET status = 'pending' WHERE job_id = ? AND status = 'failed'",
            (job_id,)
        )
        self.conn.commit()

    # --- Search methods ---

    def create_search(self, keywords: list[str], location: str, webhook_url: str,
                      profile_id: str = "", date_posted: str = "", job_type: str = "",
                      experience_level: str = "", distance: str = "",
                      max_pages: int = 5) -> str:
        search_id = uuid.uuid4().hex[:8]
        now = datetime.utcnow().isoformat()
        self.conn.execute(
            """INSERT INTO searches (search_id, keywords_json, location, webhook_url, profile_id,
               date_posted, job_type, experience_level, distance, max_pages, total_keywords, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (search_id, json.dumps(keywords), location, webhook_url, profile_id,
             date_posted, job_type, experience_level, distance, max_pages, len(keywords), now)
        )
        self.conn.commit()
        return search_id

    def get_search(self, search_id: str) -> Optional[SearchJob]:
        row = self.conn.execute(
            "SELECT * FROM searches WHERE search_id = ?", (search_id,)
        ).fetchone()
        if not row:
            return None
        return SearchJob(
            search_id=row["search_id"],
            status=row["status"],
            keywords=json.loads(row["keywords_json"]),
            location=row["location"],
            webhook_url=row["webhook_url"],
            profile_id=row["profile_id"] if "profile_id" in row.keys() else "",
            date_posted=row["date_posted"],
            job_type=row["job_type"],
            experience_level=row["experience_level"],
            distance=row["distance"],
            max_pages=row["max_pages"],
            total_keywords=row["total_keywords"],
            completed_keywords=row["completed_keywords"],
            urls_found=row["urls_found"],
            urls_scraped=row["urls_scraped"],
            urls_failed=row["urls_failed"],
            created_at=row["created_at"],
        )

    def update_search_status(self, search_id: str, status: str):
        self.conn.execute(
            "UPDATE searches SET status = ? WHERE search_id = ?",
            (status, search_id)
        )
        self.conn.commit()

    def update_search_stats(self, search_id: str, completed_keywords: int = None,
                            urls_found: int = None, urls_scraped: int = None,
                            urls_failed: int = None):
        updates = []
        params = []
        if completed_keywords is not None:
            updates.append("completed_keywords = ?")
            params.append(completed_keywords)
        if urls_found is not None:
            updates.append("urls_found = ?")
            params.append(urls_found)
        if urls_scraped is not None:
            updates.append("urls_scraped = ?")
            params.append(urls_scraped)
        if urls_failed is not None:
            updates.append("urls_failed = ?")
            params.append(urls_failed)
        if not updates:
            return
        params.append(search_id)
        self.conn.execute(
            f"UPDATE searches SET {', '.join(updates)} WHERE search_id = ?",
            params
        )
        self.conn.commit()

    def is_url_seen(self, url: str, profile_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM seen_urls WHERE url = ? AND profile_id = ?", (url, profile_id)
        ).fetchone()
        return row is not None

    def mark_url_seen(self, url: str, search_id: str, profile_id: str):
        now = datetime.utcnow().isoformat()
        self.conn.execute(
            "INSERT OR IGNORE INTO seen_urls (url, profile_id, search_id, discovered_at) VALUES (?, ?, ?, ?)",
            (url, profile_id, search_id, now)
        )
        self.conn.commit()

    def cleanup_old_seen_urls(self, days: int = 30) -> int:
        cutoff = (datetime.utcnow() - timedelta(days=days)).isoformat()
        cursor = self.conn.execute(
            "DELETE FROM seen_urls WHERE discovered_at < ?", (cutoff,)
        )
        self.conn.commit()
        return cursor.rowcount

    def close(self):
        self.conn.close()
