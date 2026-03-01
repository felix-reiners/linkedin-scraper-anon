# tests/test_api.py
import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, MagicMock, AsyncMock
import tempfile
import os


@pytest.fixture
def client(tmp_path):
    # Set temp DB path before importing app
    os.environ["SCRAPER_DB_PATH"] = str(tmp_path / "test.db")

    # Create logs directory so logging doesn't fail
    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(exist_ok=True)

    # Change to tmp_path so log file goes there
    original_cwd = os.getcwd()
    os.chdir(tmp_path)

    try:
        # Mock the scraper to avoid actually starting a browser
        with patch("app.main.LinkedInScraper") as mock_scraper_class:
            mock_scraper = MagicMock()
            mock_scraper.start = AsyncMock()
            mock_scraper.stop = AsyncMock()
            mock_scraper_class.return_value = mock_scraper

            # Mock the ScrapeWorker to prevent background tasks from actually running
            with patch("app.main.ScrapeWorker") as mock_worker_class:
                mock_worker = MagicMock()
                mock_worker.process_job = AsyncMock()
                mock_worker_class.return_value = mock_worker

                # Import after setting env and patching
                from app.main import app

                # Use context manager to trigger lifespan events
                with TestClient(app) as test_client:
                    yield test_client
    finally:
        os.chdir(original_cwd)


def test_health_check(client):
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_start_scrape_job(client):
    response = client.post("/scrape/start", json={
        "urls": ["https://www.linkedin.com/jobs/view/123"],
        "webhook_url": "http://localhost:5678/webhook"
    })
    assert response.status_code == 200
    data = response.json()
    assert "job_id" in data
    assert data["total_urls"] == 1
    assert data["status"] == "started"


def test_get_job_status(client):
    # First create a job
    create_response = client.post("/scrape/start", json={
        "urls": ["https://www.linkedin.com/jobs/view/123"],
        "webhook_url": "http://localhost:5678/webhook"
    })
    job_id = create_response.json()["job_id"]

    # Then get status
    response = client.get(f"/scrape/status/{job_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["job_id"] == job_id
    assert data["total"] == 1


def test_get_job_status_not_found(client):
    response = client.get("/scrape/status/nonexistent")
    assert response.status_code == 404
