# app/worker.py
import asyncio
import json
import logging
from typing import Optional

import httpx

from app.db import Database
from app.scraper import LinkedInScraper
from app.models import JobResult

logger = logging.getLogger(__name__)


class ScrapeWorker:
    def __init__(self, db: Database, scraper: LinkedInScraper):
        self.db = db
        self.scraper = scraper
        self._stop_requested = False
        self._current_job_id: Optional[str] = None

    def request_stop(self):
        """Request the worker to stop after current URL."""
        self._stop_requested = True
        logger.info(f"Stop requested for job {self._current_job_id}")

    async def process_job(self, job_id: str):
        """Process all pending URLs for a job."""
        self._current_job_id = job_id
        self._stop_requested = False

        job = self.db.get_job(job_id)
        if not job:
            logger.error(f"Job {job_id} not found")
            return

        self.db.update_job_status(job_id, "running")
        webhook_url = job.webhook_url

        try:
            pending_urls = self.db.get_pending_urls(job_id)

            for url_record in pending_urls:
                if self._stop_requested:
                    logger.info(f"Job {job_id} stopped by request")
                    self.db.update_job_status(job_id, "stopped")
                    return

                url = url_record.url

                try:
                    result = await self.scraper.scrape_job(url)
                    result_json = result.model_dump_json()

                    # Send to webhook
                    webhook_success = await self._send_webhook(webhook_url, result)

                    if webhook_success:
                        self.db.mark_url_completed(job_id, url, result_json)
                        logger.info(f"Completed: {url}")
                    else:
                        self.db.mark_url_failed(job_id, url, "webhook_failed", "Could not send to webhook after retries")
                        logger.warning(f"Webhook failed for: {url}")

                except Exception as e:
                    error_type = self._classify_error(e)
                    self.db.mark_url_failed(job_id, url, error_type, str(e))
                    logger.error(f"Failed {url}: {error_type} - {e}")

                # Random delay before next URL
                delay = self.scraper.get_random_delay()
                logger.debug(f"Waiting {delay:.1f}s before next URL")
                await asyncio.sleep(delay)

            # All URLs processed
            self.db.update_job_status(job_id, "completed")
            logger.info(f"Job {job_id} completed")

        except Exception as e:
            logger.error(f"Job {job_id} failed: {e}")
            self.db.update_job_status(job_id, "failed")
            raise

    async def _send_webhook(self, webhook_url: str, result: JobResult) -> bool:
        """Send result to webhook with retries."""
        max_retries = 3
        backoff = 2

        async with httpx.AsyncClient(timeout=30) as client:
            for attempt in range(max_retries):
                try:
                    response = await client.post(
                        webhook_url,
                        json=result.model_dump(),
                        headers={"Content-Type": "application/json"}
                    )
                    if response.status_code < 400:
                        return True
                    logger.warning(f"Webhook returned {response.status_code}, attempt {attempt + 1}")
                except Exception as e:
                    logger.warning(f"Webhook error: {e}, attempt {attempt + 1}")

                if attempt < max_retries - 1:
                    await asyncio.sleep(backoff ** attempt)

        return False

    def _classify_error(self, error: Exception) -> str:
        """Classify error type for logging."""
        error_str = str(error).lower()

        if "timeout" in error_str:
            return "timeout"
        elif "404" in error_str or "not found" in error_str:
            return "not_found"
        elif "captcha" in error_str or "blocked" in error_str or "403" in error_str:
            return "blocked"
        elif "network" in error_str or "connection" in error_str:
            return "network"
        else:
            return "parse_error"
