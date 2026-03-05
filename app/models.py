from enum import Enum
from pydantic import BaseModel
from typing import Optional


class JobStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    STOPPED = "stopped"


class ScrapeRequest(BaseModel):
    urls: list[str]
    webhook_url: str


class ScrapeResponse(BaseModel):
    job_id: str
    total_urls: int
    status: str


class ScrapeStatusResponse(BaseModel):
    job_id: str
    status: str
    total: int
    completed: int
    failed: int
    estimated_remaining_minutes: Optional[float] = None


class JobResult(BaseModel):
    title: str
    company_name: str
    location: str
    description: str
    link: str
    source: str
    posted_at: str
    salary: str
    job_type: str
    remote_status: str


class FailedUrl(BaseModel):
    url: str
    error_type: str
    error_message: str
    timestamp: str
    retry_count: int


# --- Search models ---


class SearchRequest(BaseModel):
    keywords: list[str]
    location: str
    webhook_url: str
    profile_id: str = ""  # caller's profile ID for per-profile dedup
    date_posted: str = "r604800"  # r3600=1h, r86400=24h, r604800=7d, r2592000=30d
    job_type: str = "full-time"
    experience_level: str = "mid-senior,associate,director"
    distance: str = "25"
    max_keywords: int = 5
    max_pages: int = 5


class SearchResponse(BaseModel):
    search_id: str
    total_keywords: int
    status: str


class SearchStatusResponse(BaseModel):
    search_id: str
    status: str
    total_keywords: int
    completed_keywords: int
    urls_found: int
    urls_scraped: int
    urls_failed: int
