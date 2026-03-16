# app/search_navigator.py
import asyncio
import re
import random
import logging
from dataclasses import dataclass
from urllib.parse import quote_plus
from playwright.async_api import Browser, Page

from app.scraper import USER_AGENTS

logger = logging.getLogger(__name__)


class BlockedError(Exception):
    """Raised when LinkedIn blocks the request (CAPTCHA, login wall, etc.)."""
    pass


@dataclass
class SearchResult:
    url: str
    title: str
    company: str
    location: str


# LinkedIn URL filter parameter mappings
DATE_POSTED_MAP = {
    "r3600": "r3600",       # past hour
    "r86400": "r86400",     # past 24 hours
    "r604800": "r604800",   # past week
    "r2592000": "r2592000", # past month
}

JOB_TYPE_MAP = {
    "full-time": "F",
    "part-time": "P",
    "contract": "C",
    "temporary": "T",
    "internship": "I",
    "volunteer": "V",
    "other": "O",
}

EXPERIENCE_LEVEL_MAP = {
    "internship": "1",
    "entry": "2",
    "associate": "3",
    "mid-senior": "4",
    "director": "5",
    "executive": "6",
}

BLOCK_INDICATORS = [
    "security verification",
    "captcha",
    "sign in",
    "sign up",
    "log in",
    "authwall",
    "checkpoint",
    "verify you're a real person",
    "join linkedin",
]


class LinkedInSearchNavigator:
    """Navigates LinkedIn's guest jobs API to find job URLs without authentication."""

    CONSENT_BUTTON_SELECTORS = [
        "button[action-type='ACCEPT']",
        "button.artdeco-global-alert-action",
        "button[data-tracking-control-name*='cookie']",
        "button:has-text('Accept')",
        "button:has-text('Akzeptieren')",
        "button:has-text('Accept cookies')",
        "button:has-text('Accept & Close')",
    ]

    def __init__(self, browser: Browser):
        self.browser = browser
        self._consent_context = None

    async def _get_context(self) -> "BrowserContext":
        """Get or create a browser context with cookie consent already accepted."""
        if self._consent_context:
            return self._consent_context

        user_agent = random.choice(USER_AGENTS)
        context = await self.browser.new_context(
            user_agent=user_agent,
            viewport={"width": random.randint(1280, 1920),
                      "height": random.randint(800, 1080)},
            locale="en-US",
            timezone_id="Europe/Berlin",
        )

        # Visit LinkedIn homepage to trigger and accept cookie consent
        page = await context.new_page()
        try:
            logger.info("Accepting cookie consent on LinkedIn...")
            await page.goto("https://www.linkedin.com", wait_until="domcontentloaded", timeout=30000)

            for selector in self.CONSENT_BUTTON_SELECTORS:
                try:
                    button = await page.wait_for_selector(selector, timeout=3000)
                    if button:
                        await button.click()
                        logger.info(f"Cookie consent accepted via: {selector}")
                        await page.wait_for_timeout(1000)
                        break
                except Exception:
                    continue
            else:
                logger.warning("No cookie consent button found — continuing anyway")
        finally:
            await page.close()

        self._consent_context = context
        return context

    async def close_context(self):
        """Close the shared browser context. Call after a search completes."""
        if self._consent_context:
            await self._consent_context.close()
            self._consent_context = None

    def build_search_url(self, keyword: str, location: str,
                         date_posted: str = "", job_type: str = "",
                         experience_level: str = "", distance: str = "",
                         start: int = 0) -> str:
        """Build LinkedIn guest jobs API URL with filters."""
        base = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search"
        params = [
            f"keywords={quote_plus(keyword)}",
            f"location={quote_plus(location)}",
            f"start={start}",
        ]

        if date_posted and date_posted in DATE_POSTED_MAP:
            params.append(f"f_TPR={DATE_POSTED_MAP[date_posted]}")

        if job_type:
            codes = []
            for jt in job_type.split(","):
                jt = jt.strip()
                if jt in JOB_TYPE_MAP:
                    codes.append(JOB_TYPE_MAP[jt])
            if codes:
                params.append(f"f_JT={','.join(codes)}")

        if experience_level:
            codes = []
            for el in experience_level.split(","):
                el = el.strip()
                if el in EXPERIENCE_LEVEL_MAP:
                    codes.append(EXPERIENCE_LEVEL_MAP[el])
            if codes:
                params.append(f"f_E={','.join(codes)}")

        if distance:
            params.append(f"distance={distance}")

        return f"{base}?{'&'.join(params)}"

    async def search(self, keyword: str, location: str,
                     date_posted: str = "", job_type: str = "",
                     experience_level: str = "", distance: str = "",
                     max_pages: int = 1) -> list[SearchResult]:
        """Search LinkedIn guest API for jobs with pagination. Returns list of results."""
        all_results: list[SearchResult] = []
        seen_urls: set[str] = set()

        context = await self._get_context()

        for page_num in range(max_pages):
            start = page_num * 10
            url = self.build_search_url(keyword, location, date_posted, job_type,
                                        experience_level, distance, start=start)

            page = await context.new_page()
            try:
                logger.info(f"Searching: {keyword} in {location} (page {page_num + 1}/{max_pages})")
                await page.goto(url, wait_until="domcontentloaded", timeout=30000)
                await self._check_blocked(page)
                results = await self._extract_results(page)

                # Deduplicate within this search
                new_results = [r for r in results if r.url not in seen_urls]
                for r in new_results:
                    seen_urls.add(r.url)
                all_results.extend(new_results)

                logger.info(f"Page {page_num + 1}: {len(results)} results for '{keyword}'")

                if not results:
                    logger.info(f"No results on page {page_num + 1}, stopping pagination")
                    break

            finally:
                await page.close()

            # Delay between pages (shorter than keyword delay)
            if page_num < max_pages - 1 and results:
                await asyncio.sleep(random.uniform(3, 7))

        logger.info(f"Found {len(all_results)} total results for '{keyword}'")
        return all_results

    async def _check_blocked(self, page: Page):
        """Raise BlockedError if LinkedIn is blocking us."""
        page_title = (await page.title()).lower()
        page_url = page.url.lower()

        for indicator in BLOCK_INDICATORS:
            if indicator in page_title or indicator in page_url:
                raise BlockedError(f"Blocked by LinkedIn: {page_title}")

        # Also check if we got redirected away from the guest API
        if "jobs-guest" not in page.url and "jobs/search" not in page.url:
            raise BlockedError(f"Redirected away from search: {page.url}")

    async def _extract_results(self, page: Page) -> list[SearchResult]:
        """Extract job URLs and metadata from guest API HTML response."""
        results = []
        seen = set()

        # The guest API returns <li> elements with job cards
        links = await page.query_selector_all("a[href*='/jobs/view/']")

        for link in links:
            try:
                href = await link.get_attribute("href")
                if not href:
                    continue

                clean = self._clean_url(href)
                if not clean or clean in seen:
                    continue
                seen.add(clean)

                title = ""
                company = ""
                location = ""

                # The guest API wraps each job in a <li> with nested headings
                card = await link.evaluate_handle(
                    "el => el.closest('li') || el.parentElement"
                )
                if card:
                    el = card.as_element()
                    if el:
                        title_el = await el.query_selector("h3")
                        if title_el:
                            title = (await title_el.inner_text()).strip()

                        company_el = await el.query_selector("h4")
                        if company_el:
                            company = (await company_el.inner_text()).strip()

                        # Location is in a plain text node or span after the h4
                        loc_el = await el.query_selector(
                            ".job-search-card__location, .base-search-card__metadata"
                        )
                        if loc_el:
                            location = (await loc_el.inner_text()).strip()

                results.append(SearchResult(
                    url=clean,
                    title=title,
                    company=company,
                    location=location,
                ))

            except Exception as e:
                logger.debug(f"Error extracting result: {e}")
                continue

        return results

    @staticmethod
    def _clean_url(url: str) -> str:
        """Normalize LinkedIn job URL to canonical form: linkedin.com/jobs/view/{id}"""
        match = re.search(r"/jobs/view/[^/]*?(\d+)", url)
        if match:
            return f"https://www.linkedin.com/jobs/view/{match.group(1)}/"
        return ""

    @staticmethod
    def get_search_delay() -> float:
        """Random delay between keyword searches (60-120s)."""
        return random.uniform(60, 120)
