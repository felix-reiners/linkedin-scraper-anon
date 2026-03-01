# LinkedIn Job Scraper

Local Playwright-based scraper for LinkedIn job postings. Accepts direct job URLs, scrapes public data, sends results to n8n via webhook.

## Setup

```bash
# Create virtual environment
python3 -m venv venv
source venv/bin/activate

# Install dependencies
pip install -r requirements.txt
playwright install chromium
```

## Running

```bash
./run.sh
# Or: uvicorn app.main:app --port 8000
```

Server runs at http://localhost:8000

## API Endpoints

### Start Scraping

```bash
curl -X POST http://localhost:8000/scrape/start \
  -H "Content-Type: application/json" \
  -d '{
    "urls": ["https://www.linkedin.com/jobs/view/123456789"],
    "webhook_url": "http://host.docker.internal:5678/webhook/job-scraped"
  }'
```

### Check Status

```bash
curl http://localhost:8000/scrape/status/{job_id}
```

### Stop Job

```bash
curl -X POST http://localhost:8000/scrape/stop/{job_id}
```

### Resume Job

```bash
curl -X POST http://localhost:8000/scrape/resume/{job_id}
```

### Get Failed URLs

```bash
curl http://localhost:8000/scrape/failed/{job_id}
```

### Retry Failed URLs

```bash
curl -X POST http://localhost:8000/scrape/retry-failed/{job_id}
```

## n8n Integration

Set up a webhook trigger in n8n at `/webhook/job-scraped` to receive scraped jobs.
The webhook URL from Docker should use `http://host.docker.internal:5678/webhook/job-scraped`.

## Design Doc

See `docs/plans/2026-01-27-linkedin-scraper-design.md` in the n8n repo.
