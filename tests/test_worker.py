# tests/test_worker.py
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from app.worker import ScrapeWorker
from app.models import JobResult


@pytest.fixture
def mock_db(tmp_path):
    from app.db import Database
    db = Database(str(tmp_path / "test.db"))
    return db


@pytest.fixture
def mock_scraper():
    scraper = AsyncMock()
    scraper.scrape_job = AsyncMock(return_value=JobResult(
        title="Test Job",
        company_name="Test Co",
        location="Munich",
        description="Test desc",
        link="https://linkedin.com/jobs/view/1",
        source="linkedin",
        posted_at="2026-01-20",
        salary="Unknown",
        job_type="Full-time",
        remote_status="Remote"
    ))
    scraper.get_random_delay = MagicMock(return_value=0.1)
    return scraper


@pytest.mark.asyncio
async def test_worker_processes_url(mock_db, mock_scraper):
    job_id = mock_db.create_job(
        urls=["https://linkedin.com/jobs/view/1"],
        webhook_url="http://localhost:5678/webhook"
    )

    worker = ScrapeWorker(mock_db, mock_scraper)

    with patch.object(worker, '_send_webhook', new_callable=AsyncMock) as mock_webhook:
        mock_webhook.return_value = True
        await worker.process_job(job_id)

    job = mock_db.get_job(job_id)
    assert job.completed_urls == 1
    assert job.status == "completed"


@pytest.mark.asyncio
async def test_worker_handles_scrape_error(mock_db, mock_scraper):
    """Worker should mark URL as failed when scraping fails."""
    job_id = mock_db.create_job(
        urls=["https://linkedin.com/jobs/view/1"],
        webhook_url="http://localhost:5678/webhook"
    )

    mock_scraper.scrape_job = AsyncMock(side_effect=Exception("timeout error"))

    worker = ScrapeWorker(mock_db, mock_scraper)
    await worker.process_job(job_id)

    job = mock_db.get_job(job_id)
    assert job.failed_urls == 1
    assert job.status == "completed"

    failed = mock_db.get_failed_urls(job_id)
    assert len(failed) == 1
    assert failed[0].error_type == "timeout"


@pytest.mark.asyncio
async def test_worker_handles_webhook_failure(mock_db, mock_scraper):
    """Worker should mark URL as failed when webhook fails."""
    job_id = mock_db.create_job(
        urls=["https://linkedin.com/jobs/view/1"],
        webhook_url="http://localhost:5678/webhook"
    )

    worker = ScrapeWorker(mock_db, mock_scraper)

    with patch.object(worker, '_send_webhook', new_callable=AsyncMock) as mock_webhook:
        mock_webhook.return_value = False
        await worker.process_job(job_id)

    job = mock_db.get_job(job_id)
    assert job.failed_urls == 1
    assert job.status == "completed"


@pytest.mark.asyncio
async def test_worker_stop_request(mock_db, mock_scraper):
    """Worker should stop when stop is requested."""
    job_id = mock_db.create_job(
        urls=["https://linkedin.com/jobs/view/1", "https://linkedin.com/jobs/view/2"],
        webhook_url="http://localhost:5678/webhook"
    )

    worker = ScrapeWorker(mock_db, mock_scraper)

    async def scrape_and_stop(url):
        worker.request_stop()
        return JobResult(
            title="Test Job",
            company_name="Test Co",
            location="Munich",
            description="Test desc",
            link=url,
            source="linkedin",
            posted_at="2026-01-20",
            salary="Unknown",
            job_type="Full-time",
            remote_status="Remote"
        )

    mock_scraper.scrape_job = scrape_and_stop

    with patch.object(worker, '_send_webhook', new_callable=AsyncMock) as mock_webhook:
        mock_webhook.return_value = True
        await worker.process_job(job_id)

    job = mock_db.get_job(job_id)
    assert job.completed_urls == 1
    assert job.status == "stopped"


@pytest.mark.asyncio
async def test_worker_processes_multiple_urls(mock_db, mock_scraper):
    """Worker should process all URLs in sequence."""
    job_id = mock_db.create_job(
        urls=[
            "https://linkedin.com/jobs/view/1",
            "https://linkedin.com/jobs/view/2",
            "https://linkedin.com/jobs/view/3"
        ],
        webhook_url="http://localhost:5678/webhook"
    )

    worker = ScrapeWorker(mock_db, mock_scraper)

    with patch.object(worker, '_send_webhook', new_callable=AsyncMock) as mock_webhook:
        mock_webhook.return_value = True
        await worker.process_job(job_id)

    job = mock_db.get_job(job_id)
    assert job.completed_urls == 3
    assert job.status == "completed"
    assert mock_scraper.scrape_job.call_count == 3


@pytest.mark.asyncio
async def test_worker_classifies_errors():
    """Worker should classify errors correctly."""
    from app.worker import ScrapeWorker

    worker = ScrapeWorker(None, None)

    assert worker._classify_error(Exception("timeout error")) == "timeout"
    assert worker._classify_error(Exception("404 not found")) == "not_found"
    assert worker._classify_error(Exception("403 forbidden blocked")) == "blocked"
    assert worker._classify_error(Exception("captcha detected")) == "blocked"
    assert worker._classify_error(Exception("network connection failed")) == "network"
    assert worker._classify_error(Exception("some random error")) == "parse_error"


@pytest.mark.asyncio
async def test_worker_nonexistent_job(mock_db, mock_scraper):
    """Worker should handle nonexistent job gracefully."""
    worker = ScrapeWorker(mock_db, mock_scraper)
    await worker.process_job("nonexistent")

    # Should not raise, just return
    mock_scraper.scrape_job.assert_not_called()
