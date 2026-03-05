# tests/test_search_worker.py
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from app.search_worker import SearchWorker
from app.search_navigator import LinkedInSearchNavigator, BlockedError, SearchResult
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
        link="https://www.linkedin.com/jobs/view/111/",
        source="linkedin",
        posted_at="2026-01-20",
        salary="Unknown",
        job_type="Full-time",
        remote_status="Remote",
    ))
    scraper.get_random_delay = MagicMock(return_value=0.01)
    return scraper


@pytest.fixture
def mock_navigator():
    nav = AsyncMock(spec=LinkedInSearchNavigator)
    nav.search = AsyncMock(return_value=[
        SearchResult(url="https://www.linkedin.com/jobs/view/111/", title="Job 1", company="Co 1", location="Munich"),
        SearchResult(url="https://www.linkedin.com/jobs/view/222/", title="Job 2", company="Co 2", location="Berlin"),
    ])
    nav.get_search_delay = MagicMock(return_value=0.01)
    return nav


@pytest.mark.asyncio
async def test_search_worker_processes_keywords(mock_db, mock_scraper, mock_navigator):
    search_id = mock_db.create_search(
        keywords=["Product Manager"],
        location="Munich",
        webhook_url="http://localhost:5678/webhook",
    )

    worker = SearchWorker(mock_db, mock_scraper, mock_navigator)

    with patch.object(worker, '_send_webhook', new_callable=AsyncMock) as mock_webhook:
        mock_webhook.return_value = True
        await worker.process_search(search_id)

    search = mock_db.get_search(search_id)
    assert search.status == "completed"
    assert search.completed_keywords == 1
    assert search.urls_found == 2
    assert search.urls_scraped == 2


@pytest.mark.asyncio
async def test_search_worker_filters_seen_urls(mock_db, mock_scraper, mock_navigator):
    search_id = mock_db.create_search(
        keywords=["PM"],
        location="Munich",
        webhook_url="http://localhost:5678/webhook",
    )

    # Pre-mark one URL as seen
    mock_db.mark_url_seen("https://www.linkedin.com/jobs/view/111/", "prev_search", "")

    worker = SearchWorker(mock_db, mock_scraper, mock_navigator)

    with patch.object(worker, '_send_webhook', new_callable=AsyncMock) as mock_webhook:
        mock_webhook.return_value = True
        await worker.process_search(search_id)

    search = mock_db.get_search(search_id)
    assert search.urls_found == 2  # Both found
    assert search.urls_scraped == 1  # Only new one scraped
    assert mock_scraper.scrape_job.call_count == 1


@pytest.mark.asyncio
async def test_search_worker_handles_block(mock_db, mock_scraper, mock_navigator):
    search_id = mock_db.create_search(
        keywords=["PM", "Developer"],
        location="Munich",
        webhook_url="http://localhost:5678/webhook",
    )

    # First keyword raises BlockedError
    mock_navigator.search = AsyncMock(side_effect=BlockedError("Captcha detected"))

    worker = SearchWorker(mock_db, mock_scraper, mock_navigator)
    await worker.process_search(search_id)

    search = mock_db.get_search(search_id)
    assert search.status == "blocked"
    assert search.completed_keywords == 0
    # Should NOT have attempted second keyword
    assert mock_navigator.search.call_count == 1


@pytest.mark.asyncio
async def test_search_worker_continues_on_non_block_error(mock_db, mock_scraper, mock_navigator):
    search_id = mock_db.create_search(
        keywords=["PM", "Developer"],
        location="Munich",
        webhook_url="http://localhost:5678/webhook",
    )

    # First keyword fails with non-block error, second succeeds
    mock_navigator.search = AsyncMock(side_effect=[
        Exception("Timeout"),
        [SearchResult(url="https://www.linkedin.com/jobs/view/333/", title="Job", company="Co", location="Munich")],
    ])

    worker = SearchWorker(mock_db, mock_scraper, mock_navigator)

    with patch.object(worker, '_send_webhook', new_callable=AsyncMock) as mock_webhook:
        mock_webhook.return_value = True
        await worker.process_search(search_id)

    search = mock_db.get_search(search_id)
    assert search.status == "completed"
    assert search.completed_keywords == 2  # Both counted
    assert search.urls_scraped == 1


@pytest.mark.asyncio
async def test_search_worker_stop_request(mock_db, mock_scraper, mock_navigator):
    search_id = mock_db.create_search(
        keywords=["PM", "Developer", "Designer"],
        location="Munich",
        webhook_url="http://localhost:5678/webhook",
    )

    call_count = 0
    original_search = mock_navigator.search

    async def search_and_stop(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            worker.request_stop()
        return await original_search(*args, **kwargs)

    mock_navigator.search = search_and_stop

    worker = SearchWorker(mock_db, mock_scraper, mock_navigator)

    with patch.object(worker, '_send_webhook', new_callable=AsyncMock) as mock_webhook:
        mock_webhook.return_value = True
        await worker.process_search(search_id)

    search = mock_db.get_search(search_id)
    assert search.status == "stopped"
    # Should have processed first keyword but stopped before second
    assert call_count == 1


@pytest.mark.asyncio
async def test_search_worker_nonexistent_search(mock_db, mock_scraper, mock_navigator):
    worker = SearchWorker(mock_db, mock_scraper, mock_navigator)
    await worker.process_search("nonexistent")
    mock_navigator.search.assert_not_called()


@pytest.mark.asyncio
async def test_search_worker_marks_urls_seen(mock_db, mock_scraper, mock_navigator):
    search_id = mock_db.create_search(
        keywords=["PM"],
        location="Munich",
        webhook_url="http://localhost:5678/webhook",
    )

    worker = SearchWorker(mock_db, mock_scraper, mock_navigator)

    with patch.object(worker, '_send_webhook', new_callable=AsyncMock) as mock_webhook:
        mock_webhook.return_value = True
        await worker.process_search(search_id)

    # Both URLs should now be marked as seen
    assert mock_db.is_url_seen("https://www.linkedin.com/jobs/view/111/", "")
    assert mock_db.is_url_seen("https://www.linkedin.com/jobs/view/222/", "")
