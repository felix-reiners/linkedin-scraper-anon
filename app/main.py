# app/main.py
import asyncio
import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, BackgroundTasks

from app.db import Database
from app.scraper import LinkedInScraper
from app.worker import ScrapeWorker
from app.search_navigator import LinkedInSearchNavigator
from app.search_worker import SearchWorker
from app.models import (
    ScrapeRequest,
    ScrapeResponse,
    ScrapeStatusResponse,
    SearchRequest,
    SearchResponse,
    SearchStatusResponse,
    FailedUrl,
)

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("logs/scraper.log"),
    ]
)
logger = logging.getLogger(__name__)

# Global instances
db: Optional[Database] = None
scraper: Optional[LinkedInScraper] = None
navigator: Optional[LinkedInSearchNavigator] = None
active_workers: dict[str, ScrapeWorker] = {}
active_search_workers: dict[str, SearchWorker] = {}
search_lock = asyncio.Lock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    global db, scraper, navigator

    # Startup
    db_path = os.environ.get("SCRAPER_DB_PATH", "data/scraper.db")
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    os.makedirs("logs", exist_ok=True)

    db = Database(db_path)
    scraper = LinkedInScraper()
    await scraper.start()
    navigator = LinkedInSearchNavigator(scraper.browser)

    logger.info("Application started")

    yield

    # Shutdown
    await scraper.stop()
    db.close()
    logger.info("Application stopped")


app = FastAPI(
    title="LinkedIn Job Scraper",
    description="Scrape LinkedIn job postings via direct URLs",
    version="0.1.0",
    lifespan=lifespan
)


@app.get("/health")
async def health_check():
    return {"status": "healthy"}


@app.post("/scrape/start", response_model=ScrapeResponse)
async def start_scrape(request: ScrapeRequest, background_tasks: BackgroundTasks):
    job_id = db.create_job(urls=request.urls, webhook_url=request.webhook_url)

    # Start background processing
    worker = ScrapeWorker(db, scraper)
    active_workers[job_id] = worker
    background_tasks.add_task(run_worker, job_id, worker)

    logger.info(f"Started job {job_id} with {len(request.urls)} URLs")

    return ScrapeResponse(
        job_id=job_id,
        total_urls=len(request.urls),
        status="started"
    )


async def run_worker(job_id: str, worker: ScrapeWorker):
    try:
        await worker.process_job(job_id)
    finally:
        active_workers.pop(job_id, None)


@app.get("/scrape/status/{job_id}", response_model=ScrapeStatusResponse)
async def get_status(job_id: str):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    # Estimate remaining time
    remaining = None
    if job.status == "running" and job.completed_urls > 0:
        avg_time = 25  # Average delay (10-40s) + processing
        remaining_urls = job.total_urls - job.completed_urls - job.failed_urls
        remaining = (remaining_urls * avg_time) / 60

    return ScrapeStatusResponse(
        job_id=job.job_id,
        status=job.status,
        total=job.total_urls,
        completed=job.completed_urls,
        failed=job.failed_urls,
        estimated_remaining_minutes=remaining
    )


@app.post("/scrape/stop/{job_id}")
async def stop_scrape(job_id: str):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    worker = active_workers.get(job_id)
    if worker:
        worker.request_stop()
        return {"message": f"Stop requested for job {job_id}"}

    return {"message": f"Job {job_id} is not currently running"}


@app.post("/scrape/resume/{job_id}", response_model=ScrapeResponse)
async def resume_scrape(job_id: str, background_tasks: BackgroundTasks):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    if job.status == "running":
        raise HTTPException(status_code=400, detail="Job is already running")

    pending = db.get_pending_urls(job_id)
    if not pending:
        raise HTTPException(status_code=400, detail="No pending URLs to process")

    worker = ScrapeWorker(db, scraper)
    active_workers[job_id] = worker
    background_tasks.add_task(run_worker, job_id, worker)

    logger.info(f"Resumed job {job_id} with {len(pending)} pending URLs")

    return ScrapeResponse(
        job_id=job_id,
        total_urls=len(pending),
        status="resumed"
    )


@app.get("/scrape/failed/{job_id}")
async def get_failed_urls(job_id: str) -> list[FailedUrl]:
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    failed = db.get_failed_urls(job_id)
    return [
        FailedUrl(
            url=f.url,
            error_type=f.error_type or "unknown",
            error_message=f.error_message or "",
            timestamp="",  # TODO: add timestamp to db
            retry_count=f.retry_count
        )
        for f in failed
    ]


@app.post("/scrape/retry-failed/{job_id}", response_model=ScrapeResponse)
async def retry_failed(job_id: str, background_tasks: BackgroundTasks):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")

    failed = db.get_failed_urls(job_id)
    if not failed:
        raise HTTPException(status_code=400, detail="No failed URLs to retry")

    # Reset failed URLs to pending
    db.reset_failed_urls(job_id)

    worker = ScrapeWorker(db, scraper)
    active_workers[job_id] = worker
    background_tasks.add_task(run_worker, job_id, worker)

    logger.info(f"Retrying {len(failed)} failed URLs for job {job_id}")

    return ScrapeResponse(
        job_id=job_id,
        total_urls=len(failed),
        status="retrying"
    )


# --- Search endpoints ---


@app.post("/search/start", response_model=SearchResponse)
async def start_search(request: SearchRequest, background_tasks: BackgroundTasks):
    # Enforce max_keywords limit
    keywords = request.keywords[:request.max_keywords]

    search_id = db.create_search(
        keywords=keywords,
        location=request.location,
        webhook_url=request.webhook_url,
        profile_id=request.profile_id,
        date_posted=request.date_posted,
        job_type=request.job_type,
        experience_level=request.experience_level,
        distance=request.distance,
        max_pages=request.max_pages,
    )

    worker = SearchWorker(db, scraper, navigator)
    active_search_workers[search_id] = worker
    background_tasks.add_task(run_search_worker, search_id, worker)

    logger.info(f"Started search {search_id} with {len(keywords)} keywords")

    return SearchResponse(
        search_id=search_id,
        total_keywords=len(keywords),
        status="started",
    )


async def run_search_worker(search_id: str, worker: SearchWorker):
    async with search_lock:
        try:
            await worker.process_search(search_id)
        finally:
            active_search_workers.pop(search_id, None)


@app.get("/search/status/{search_id}", response_model=SearchStatusResponse)
async def get_search_status(search_id: str):
    search = db.get_search(search_id)
    if not search:
        raise HTTPException(status_code=404, detail="Search not found")

    return SearchStatusResponse(
        search_id=search.search_id,
        status=search.status,
        total_keywords=search.total_keywords,
        completed_keywords=search.completed_keywords,
        urls_found=search.urls_found,
        urls_scraped=search.urls_scraped,
        urls_failed=search.urls_failed,
    )


@app.post("/search/stop/{search_id}")
async def stop_search(search_id: str):
    search = db.get_search(search_id)
    if not search:
        raise HTTPException(status_code=404, detail="Search not found")

    worker = active_search_workers.get(search_id)
    if worker:
        worker.request_stop()
        return {"message": f"Stop requested for search {search_id}"}

    return {"message": f"Search {search_id} is not currently running"}
