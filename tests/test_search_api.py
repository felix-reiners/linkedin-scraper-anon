# tests/test_search_api.py
import pytest
from fastapi.testclient import TestClient
from unittest.mock import patch, MagicMock, AsyncMock
import os


@pytest.fixture
def client(tmp_path):
    os.environ["SCRAPER_DB_PATH"] = str(tmp_path / "test.db")

    logs_dir = tmp_path / "logs"
    logs_dir.mkdir(exist_ok=True)

    original_cwd = os.getcwd()
    os.chdir(tmp_path)

    try:
        with patch("app.main.LinkedInScraper") as mock_scraper_class:
            mock_scraper = MagicMock()
            mock_scraper.start = AsyncMock()
            mock_scraper.stop = AsyncMock()
            mock_scraper.browser = MagicMock()
            mock_scraper_class.return_value = mock_scraper

            with patch("app.main.ScrapeWorker") as mock_worker_class:
                mock_worker = MagicMock()
                mock_worker.process_job = AsyncMock()
                mock_worker_class.return_value = mock_worker

                with patch("app.main.SearchWorker") as mock_search_worker_class:
                    mock_sw = MagicMock()
                    mock_sw.process_search = AsyncMock()
                    mock_search_worker_class.return_value = mock_sw

                    from app.main import app

                    with TestClient(app) as test_client:
                        yield test_client
    finally:
        os.chdir(original_cwd)


def test_start_search(client):
    response = client.post("/search/start", json={
        "keywords": ["Product Manager", "Program Manager"],
        "location": "Munich",
        "webhook_url": "http://localhost:5678/webhook/job-scraped?profile=anna",
    })
    assert response.status_code == 200
    data = response.json()
    assert "search_id" in data
    assert data["total_keywords"] == 2
    assert data["status"] == "started"


def test_start_search_respects_max_keywords(client):
    response = client.post("/search/start", json={
        "keywords": ["kw1", "kw2", "kw3", "kw4", "kw5", "kw6", "kw7"],
        "location": "Munich",
        "webhook_url": "http://localhost:5678/webhook",
        "max_keywords": 3,
    })
    assert response.status_code == 200
    data = response.json()
    assert data["total_keywords"] == 3


def test_get_search_status(client):
    create = client.post("/search/start", json={
        "keywords": ["PM"],
        "location": "Munich",
        "webhook_url": "http://localhost:5678/webhook",
    })
    search_id = create.json()["search_id"]

    response = client.get(f"/search/status/{search_id}")
    assert response.status_code == 200
    data = response.json()
    assert data["search_id"] == search_id
    assert data["total_keywords"] == 1
    assert data["completed_keywords"] == 0


def test_get_search_status_not_found(client):
    response = client.get("/search/status/nonexistent")
    assert response.status_code == 404


def test_stop_search_not_found(client):
    response = client.post("/search/stop/nonexistent")
    assert response.status_code == 404


def test_stop_search_not_running(client):
    create = client.post("/search/start", json={
        "keywords": ["PM"],
        "location": "Munich",
        "webhook_url": "http://localhost:5678/webhook",
    })
    search_id = create.json()["search_id"]

    response = client.post(f"/search/stop/{search_id}")
    assert response.status_code == 200
    # Worker is mocked so not in active_search_workers
    assert "not currently running" in response.json()["message"]


def test_search_default_filters(client):
    response = client.post("/search/start", json={
        "keywords": ["PM"],
        "location": "Munich",
        "webhook_url": "http://localhost:5678/webhook",
    })
    assert response.status_code == 200
    # Defaults should work without specifying filters
