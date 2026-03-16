# app/search_worker.py
import asyncio
import logging
from typing import Optional

import httpx

from app.db import Database
from app.models import JobResult
from app.scraper import LinkedInScraper
from app.search_navigator import LinkedInSearchNavigator, BlockedError

logger = logging.getLogger(__name__)


class SearchWorker:
    def __init__(self, db: Database, scraper: LinkedInScraper, navigator: LinkedInSearchNavigator):
        self.db = db
        self.scraper = scraper
        self.navigator = navigator
        self._stop_requested = False
        self._current_search_id: Optional[str] = None

    def request_stop(self):
        """Request the worker to stop after current operation."""
        self._stop_requested = True
        logger.info(f"Stop requested for search {self._current_search_id}")

    async def process_search(self, search_id: str):
        """Run search for all keywords, scrape new URLs, send to webhook."""
        self._current_search_id = search_id
        self._stop_requested = False

        search = self.db.get_search(search_id)
        if not search:
            logger.error(f"Search {search_id} not found")
            return

        self.db.update_search_status(search_id, "running")

        urls_found = 0
        urls_scraped = 0
        urls_failed = 0
        completed_keywords = 0

        try:
            for keyword in search.keywords:
                if self._stop_requested:
                    logger.info(f"Search {search_id} stopped by request")
                    self.db.update_search_status(search_id, "stopped")
                    return

                try:
                    results = await self.navigator.search(
                        keyword=keyword,
                        location=search.location,
                        date_posted=search.date_posted,
                        job_type=search.job_type,
                        experience_level=search.experience_level,
                        distance=search.distance,
                        max_pages=search.max_pages,
                    )
                except BlockedError as e:
                    logger.error(f"Blocked during search for '{keyword}': {e}")
                    self.db.update_search_status(search_id, "blocked")
                    self.db.update_search_stats(
                        search_id, completed_keywords=completed_keywords,
                        urls_found=urls_found, urls_scraped=urls_scraped, urls_failed=urls_failed,
                    )
                    return
                except Exception as e:
                    logger.error(f"Error searching '{keyword}': {e}")
                    completed_keywords += 1
                    self.db.update_search_stats(search_id, completed_keywords=completed_keywords)
                    continue

                # Filter out already-seen URLs
                new_urls = []
                for r in results:
                    if not self.db.is_url_seen(r.url, search.profile_id):
                        new_urls.append(r.url)
                    urls_found += 1

                logger.info(f"Keyword '{keyword}': {len(results)} found, {len(new_urls)} new")

                # Scrape each new URL
                for url in new_urls:
                    if self._stop_requested:
                        logger.info(f"Search {search_id} stopped by request")
                        self.db.update_search_status(search_id, "stopped")
                        return

                    try:
                        result = await self.scraper.scrape_job(url)
                        webhook_success = await self._send_webhook(search.webhook_url, result)

                        if webhook_success:
                            urls_scraped += 1
                            logger.info(f"Scraped and sent: {url}")
                        else:
                            urls_failed += 1
                            logger.warning(f"Webhook failed for: {url}")

                    except Exception as e:
                        urls_failed += 1
                        logger.error(f"Failed to scrape {url}: {e}")

                    # Mark as seen regardless of success (avoid re-scraping failures)
                    self.db.mark_url_seen(url, search_id, search.profile_id)

                    # Update stats after each URL
                    self.db.update_search_stats(
                        search_id, urls_found=urls_found,
                        urls_scraped=urls_scraped, urls_failed=urls_failed,
                    )

                    # Delay between URLs
                    delay = self.scraper.get_random_delay()
                    logger.debug(f"Waiting {delay:.1f}s before next URL")
                    await asyncio.sleep(delay)

                completed_keywords += 1
                self.db.update_search_stats(search_id, completed_keywords=completed_keywords)

                # Delay between keywords
                if keyword != search.keywords[-1]:
                    kw_delay = self.navigator.get_search_delay()
                    logger.info(f"Waiting {kw_delay:.0f}s before next keyword")
                    await asyncio.sleep(kw_delay)

            self.db.update_search_status(search_id, "completed")
            self.db.update_search_stats(
                search_id, completed_keywords=completed_keywords,
                urls_found=urls_found, urls_scraped=urls_scraped, urls_failed=urls_failed,
            )
            logger.info(
                f"Search {search_id} completed: {urls_found} found, "
                f"{urls_scraped} scraped, {urls_failed} failed"
            )

        except Exception as e:
            logger.error(f"Search {search_id} failed: {e}")
            self.db.update_search_status(search_id, "failed")
            raise
        finally:
            # Close the shared context so the next search gets a fresh consent session
            await self.navigator.close_context()

    async def _send_webhook(self, webhook_url: str, result: JobResult) -> bool:
        """Send result to webhook. No retries on timeout since POST is not idempotent."""
        async with httpx.AsyncClient(timeout=180) as client:
            try:
                response = await client.post(
                    webhook_url,
                    json=result.model_dump(),
                    headers={"Content-Type": "application/json"},
                )
                if response.status_code < 400:
                    return True
                logger.warning(f"Webhook returned {response.status_code}")
            except httpx.TimeoutException:
                # POST may have been received — do NOT retry (causes duplicates)
                logger.warning(f"Webhook timeout (data likely delivered): {webhook_url}")
                return True
            except httpx.ConnectError as e:
                # Connection refused — server unreachable, safe to report failure
                logger.warning(f"Webhook connection error: {e}")
            except Exception as e:
                logger.warning(f"Webhook error: {e}")

        return False
