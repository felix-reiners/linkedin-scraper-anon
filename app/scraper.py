# app/scraper.py
import re
import random
import logging
from datetime import datetime, timedelta
from typing import Optional
from playwright.async_api import async_playwright, Page, Browser

from app.models import JobResult

logger = logging.getLogger(__name__)

# User agents for rotation
USER_AGENTS = [
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Safari/605.1.15",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
]


def parse_relative_date(text: str) -> str:
    """Parse LinkedIn relative dates like '3 days ago' to ISO date string."""
    today = datetime.now()
    text_lower = text.lower().strip()

    if not text or text_lower in ("", "unknown"):
        return today.strftime("%Y-%m-%d")

    if "just" in text_lower or "now" in text_lower or "today" in text_lower:
        return today.strftime("%Y-%m-%d")

    if "yesterday" in text_lower:
        return (today - timedelta(days=1)).strftime("%Y-%m-%d")

    # Match patterns like "3 days ago", "2 weeks ago", "1 month ago"
    match = re.search(r"(\d+)\s*(day|week|month|hour|minute)", text_lower)
    if match:
        num = int(match.group(1))
        unit = match.group(2)

        if unit == "minute" or unit == "hour":
            return today.strftime("%Y-%m-%d")
        elif unit == "day":
            return (today - timedelta(days=num)).strftime("%Y-%m-%d")
        elif unit == "week":
            return (today - timedelta(weeks=num)).strftime("%Y-%m-%d")
        elif unit == "month":
            return (today - timedelta(days=num * 30)).strftime("%Y-%m-%d")

    return today.strftime("%Y-%m-%d")


def extract_remote_status(location_text: str, title_text: str) -> str:
    """Extract remote status from location or title text."""
    combined = f"{location_text} {title_text}".lower()

    if "remote" in combined:
        return "Remote"
    elif "hybrid" in combined:
        return "Hybrid"
    elif "on-site" in combined or "onsite" in combined:
        return "On-site"

    return "Unknown"


class LinkedInScraper:
    def __init__(self):
        self.browser: Optional[Browser] = None
        self.playwright = None

    async def start(self):
        """Start the browser instance."""
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.chromium.launch(
            headless=True,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
            ]
        )
        logger.info("Browser started")

    async def stop(self):
        """Stop the browser instance."""
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()
        logger.info("Browser stopped")

    async def scrape_job(self, url: str) -> JobResult:
        """Scrape a single LinkedIn job page."""
        user_agent = random.choice(USER_AGENTS)

        context = await self.browser.new_context(
            user_agent=user_agent,
            viewport={"width": 1920, "height": 1080},
            locale="en-US",
            timezone_id="Europe/Berlin",
        )

        page = await context.new_page()

        try:
            logger.info(f"Scraping: {url}")
            await page.goto(url, wait_until="domcontentloaded", timeout=30000)

            # Check for error pages and redirects
            current_url = page.url
            page_title = await page.title()

            # Detect error pages by common patterns
            error_indicators = [
                "لم يتم العثور",  # Arabic "not found"
                "page not found",
                "404",
                "not available",
                "expired",
                "no longer available",
                "1.000+",  # Search results page (German)
                "1,000+",  # Search results page (English)
                "jobs in",  # Search results page
            ]

            is_error_page = any(ind.lower() in page_title.lower() for ind in error_indicators)
            is_search_redirect = "/jobs/search" in current_url or "/jobs/collections" in current_url

            if is_error_page or is_search_redirect:
                logger.warning(f"Error page detected for {url}: title='{page_title}', redirected={current_url != url}")
                raise ValueError(f"Invalid page: {page_title[:50]}")

            # Scroll to trigger lazy loading
            await page.evaluate("window.scrollTo(0, document.body.scrollHeight / 2)")
            await page.wait_for_timeout(1000)

            # Extract data
            title = await self._safe_text(page, "h1.top-card-layout__title, h1.topcard__title, h1")
            company = await self._safe_text(page, "a.topcard__org-name-link, .top-card-layout__second-subline a, .topcard__flavor a")

            # Location extraction - try specific selectors first, then fallback
            # LinkedIn structure: company link is followed by location span with bullet
            location = await self._safe_text(page, ".topcard__flavor--bullet")
            if not location or location == company:
                # Try alternative: span after company link that's not a link itself
                location = await self._extract_location_fallback(page, company)

            description = await self._safe_text(page, ".description__text, .show-more-less-html__markup, .description")
            posted = await self._safe_text(page, ".posted-time-ago__text, .topcard__flavor--metadata")
            salary = await self._safe_text(page, ".salary-main-rail__salary-range, .compensation__salary")
            job_type = await self._safe_text(page, ".description__job-criteria-text:first-of-type")

            remote_status = extract_remote_status(location, title)
            posted_date = parse_relative_date(posted)

            # Validate extracted data - must have title, company, and description
            if not title or title == "Unknown":
                raise ValueError("Could not extract job title")
            if not company or company == "Unknown":
                raise ValueError("Could not extract company name")
            if not description:
                raise ValueError("Could not extract job description")

            return JobResult(
                title=title,
                company_name=company,
                location=location or "Unknown",
                description=description,
                link=url,
                source="linkedin",
                posted_at=posted_date,
                salary=salary or "Unknown",
                job_type=job_type or "Unknown",
                remote_status=remote_status
            )

        finally:
            await context.close()

    async def _safe_text(self, page: Page, selector: str) -> str:
        """Safely extract text from a selector, returning empty string if not found."""
        try:
            element = await page.query_selector(selector)
            if element:
                text = await element.inner_text()
                return text.strip()
        except Exception as e:
            logger.debug(f"Could not extract {selector}: {e}")
        return ""

    async def _extract_location_fallback(self, page: Page, company: str) -> str:
        """Extract location using fallback approach when primary selector fails."""
        try:
            # Try to find all .topcard__flavor spans and pick the one that's not company
            elements = await page.query_selector_all(".topcard__flavor, .top-card-layout__second-subline span")
            for element in elements:
                text = (await element.inner_text()).strip()
                # Skip if it matches company name or is empty
                if text and text != company and not text.startswith(company):
                    # Check if it looks like a location (contains comma, city-like patterns)
                    if "," in text or any(loc in text.lower() for loc in ["germany", "remote", "hybrid", "munich", "berlin", "frankfurt", "hamburg"]):
                        return text
            # Last resort: get second .topcard__flavor if exists
            flavors = await page.query_selector_all(".topcard__flavor")
            if len(flavors) >= 2:
                text = (await flavors[1].inner_text()).strip()
                if text and text != company:
                    return text
        except Exception as e:
            logger.debug(f"Location fallback failed: {e}")
        return "Unknown"

    def get_random_delay(self) -> float:
        """Get random delay between 10-40 seconds."""
        return random.uniform(10, 40)
