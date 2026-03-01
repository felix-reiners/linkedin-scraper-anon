# tests/test_scraper.py
import pytest
from app.scraper import LinkedInScraper, parse_relative_date, extract_remote_status


def test_parse_relative_date_today():
    result = parse_relative_date("Just now")
    assert result is not None  # Returns today's date


def test_parse_relative_date_days_ago():
    result = parse_relative_date("3 days ago")
    assert result is not None


def test_parse_relative_date_weeks_ago():
    result = parse_relative_date("2 weeks ago")
    assert result is not None


def test_extract_remote_status_remote():
    assert extract_remote_status("Remote", "Software Engineer - Remote") == "Remote"


def test_extract_remote_status_hybrid():
    assert extract_remote_status("Hybrid", "Software Engineer") == "Hybrid"


def test_extract_remote_status_onsite():
    assert extract_remote_status("On-site", "Software Engineer") == "On-site"


def test_extract_remote_status_from_title():
    assert extract_remote_status("", "Software Engineer (Remote)") == "Remote"


def test_extract_remote_status_unknown():
    assert extract_remote_status("", "Software Engineer") == "Unknown"
