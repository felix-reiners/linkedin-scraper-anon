# tests/test_db.py
import os
import pytest
from app.db import Database, ScrapeJob, UrlRecord


@pytest.fixture
def db(tmp_path):
    db_path = tmp_path / "test.db"
    database = Database(str(db_path))
    yield database
    database.close()


def test_create_job(db):
    job_id = db.create_job(
        urls=["https://linkedin.com/jobs/view/1", "https://linkedin.com/jobs/view/2"],
        webhook_url="http://localhost:5678/webhook"
    )
    assert job_id is not None
    assert len(job_id) == 8  # Short UUID


def test_get_job(db):
    job_id = db.create_job(
        urls=["https://linkedin.com/jobs/view/1"],
        webhook_url="http://localhost:5678/webhook"
    )
    job = db.get_job(job_id)
    assert job is not None
    assert job.status == "pending"
    assert job.total_urls == 1


def test_get_pending_urls(db):
    job_id = db.create_job(
        urls=["https://linkedin.com/jobs/view/1", "https://linkedin.com/jobs/view/2"],
        webhook_url="http://localhost:5678/webhook"
    )
    pending = db.get_pending_urls(job_id)
    assert len(pending) == 2


def test_mark_url_completed(db):
    job_id = db.create_job(
        urls=["https://linkedin.com/jobs/view/1"],
        webhook_url="http://localhost:5678/webhook"
    )
    db.update_job_status(job_id, "running")
    db.mark_url_completed(job_id, "https://linkedin.com/jobs/view/1", '{"title": "Test"}')
    job = db.get_job(job_id)
    assert job.completed_urls == 1


def test_mark_url_failed(db):
    job_id = db.create_job(
        urls=["https://linkedin.com/jobs/view/1"],
        webhook_url="http://localhost:5678/webhook"
    )
    db.update_job_status(job_id, "running")
    db.mark_url_failed(job_id, "https://linkedin.com/jobs/view/1", "blocked", "Captcha detected")
    failed = db.get_failed_urls(job_id)
    assert len(failed) == 1
    assert failed[0].error_type == "blocked"
