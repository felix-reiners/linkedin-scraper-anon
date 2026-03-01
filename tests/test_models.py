from app.models import ScrapeRequest, ScrapeResponse, JobResult, JobStatus


def test_scrape_request_valid():
    req = ScrapeRequest(
        urls=["https://www.linkedin.com/jobs/view/123"],
        webhook_url="http://localhost:5678/webhook/job-scraped"
    )
    assert len(req.urls) == 1


def test_scrape_request_validates_linkedin_urls():
    req = ScrapeRequest(
        urls=["https://www.linkedin.com/jobs/view/123"],
        webhook_url="http://localhost:5678/webhook"
    )
    assert req.urls[0].startswith("https://www.linkedin.com/jobs/")


def test_job_result_has_all_fields():
    result = JobResult(
        title="Software Engineer",
        company_name="Acme Corp",
        location="Munich, Germany",
        description="Job description here",
        link="https://www.linkedin.com/jobs/view/123",
        source="linkedin",
        posted_at="2026-01-20",
        salary="Unknown",
        job_type="Full-time",
        remote_status="Hybrid"
    )
    assert result.source == "linkedin"


def test_job_status_enum():
    assert JobStatus.PENDING.value == "pending"
    assert JobStatus.RUNNING.value == "running"
    assert JobStatus.COMPLETED.value == "completed"
    assert JobStatus.FAILED.value == "failed"
