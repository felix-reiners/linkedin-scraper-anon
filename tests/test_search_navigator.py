# tests/test_search_navigator.py
import pytest
from app.search_navigator import (
    LinkedInSearchNavigator,
    BlockedError,
    SearchResult,
    DATE_POSTED_MAP,
    JOB_TYPE_MAP,
    EXPERIENCE_LEVEL_MAP,
)


class TestCleanUrl:
    def test_standard_url(self):
        assert LinkedInSearchNavigator._clean_url(
            "https://www.linkedin.com/jobs/view/1234567890/"
        ) == "https://www.linkedin.com/jobs/view/1234567890/"

    def test_url_with_tracking_params(self):
        assert LinkedInSearchNavigator._clean_url(
            "https://www.linkedin.com/jobs/view/1234567890/?trackingId=abc&refId=xyz"
        ) == "https://www.linkedin.com/jobs/view/1234567890/"

    def test_url_with_slug(self):
        assert LinkedInSearchNavigator._clean_url(
            "https://www.linkedin.com/jobs/view/1234567890/senior-product-manager-at-company"
        ) == "https://www.linkedin.com/jobs/view/1234567890/"

    def test_relative_url(self):
        assert LinkedInSearchNavigator._clean_url(
            "/jobs/view/1234567890/"
        ) == "https://www.linkedin.com/jobs/view/1234567890/"

    def test_invalid_url(self):
        assert LinkedInSearchNavigator._clean_url("https://linkedin.com/feed") == ""

    def test_empty_url(self):
        assert LinkedInSearchNavigator._clean_url("") == ""


class TestBuildSearchUrl:
    @pytest.fixture
    def nav(self):
        # Navigator needs a browser but we only test URL building
        return LinkedInSearchNavigator.__new__(LinkedInSearchNavigator)

    def test_basic_url(self, nav):
        url = nav.build_search_url("Product Manager", "Munich")
        assert "keywords=Product+Manager" in url
        assert "location=Munich" in url
        assert "start=0" in url
        assert url.startswith("https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?")

    def test_date_posted_filter(self, nav):
        url = nav.build_search_url("PM", "Munich", date_posted="r86400")
        assert "f_TPR=r86400" in url

    def test_job_type_filter(self, nav):
        url = nav.build_search_url("PM", "Munich", job_type="full-time")
        assert "f_JT=F" in url

    def test_multiple_job_types(self, nav):
        url = nav.build_search_url("PM", "Munich", job_type="full-time,contract")
        assert "f_JT=F,C" in url

    def test_experience_level_filter(self, nav):
        url = nav.build_search_url("PM", "Munich", experience_level="mid-senior,associate")
        assert "f_E=4,3" in url

    def test_distance_filter(self, nav):
        url = nav.build_search_url("PM", "Munich", distance="25")
        assert "distance=25" in url

    def test_all_filters(self, nav):
        url = nav.build_search_url(
            "Product Manager", "Munich",
            date_posted="r604800", job_type="full-time",
            experience_level="mid-senior,director", distance="15"
        )
        assert "keywords=Product+Manager" in url
        assert "location=Munich" in url
        assert "f_TPR=r604800" in url
        assert "f_JT=F" in url
        assert "f_E=4,5" in url
        assert "distance=15" in url

    def test_invalid_filter_ignored(self, nav):
        url = nav.build_search_url("PM", "Munich", job_type="invalid-type")
        assert "f_JT" not in url

    def test_empty_filter_ignored(self, nav):
        url = nav.build_search_url("PM", "Munich", date_posted="")
        assert "f_TPR" not in url


class TestFilterMaps:
    def test_date_posted_values(self):
        assert "r3600" in DATE_POSTED_MAP
        assert "r86400" in DATE_POSTED_MAP
        assert "r604800" in DATE_POSTED_MAP
        assert "r2592000" in DATE_POSTED_MAP

    def test_job_type_values(self):
        assert JOB_TYPE_MAP["full-time"] == "F"
        assert JOB_TYPE_MAP["contract"] == "C"
        assert JOB_TYPE_MAP["part-time"] == "P"

    def test_experience_level_values(self):
        assert EXPERIENCE_LEVEL_MAP["mid-senior"] == "4"
        assert EXPERIENCE_LEVEL_MAP["associate"] == "3"
        assert EXPERIENCE_LEVEL_MAP["director"] == "5"


class TestSearchDelay:
    def test_delay_range(self):
        for _ in range(20):
            delay = LinkedInSearchNavigator.get_search_delay()
            assert 60 <= delay <= 120
