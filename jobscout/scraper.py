"""Fetch public job postings from supported job-board APIs."""

import hashlib
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import unescape

import requests


def _slugs(env_name, defaults):
    configured = os.environ.get(env_name)
    if configured is None:
        return defaults
    return [slug.strip() for slug in configured.split(",") if slug.strip()]


GREENHOUSE_BOARDS = _slugs("JOBSCOUT_GREENHOUSE_SLUGS", ["stripe", "gitlab"])
LEVER_BOARDS = _slugs("JOBSCOUT_LEVER_SLUGS", ["netflix"])
ASHBY_BOARDS = _slugs("JOBSCOUT_ASHBY_SLUGS", ["openai"])


def _strip_html(s):
    text = re.sub(r"<[^>]*>", " ", str(s or ""))
    text = unescape(text)
    return re.sub(r"\s+", " ", text).strip()[:4000]


def detect_shift_hint(text):
    value = str(text or "").lower()
    if re.search(r"\b(night shift|graveyard|overnight|3rd shift)\b", value):
        return "night"
    if re.search(r"\b(day shift|morning|1st shift)\b", value):
        return "day"
    if re.search(r"\b(rotating|flexible)\b", value):
        return "flexible"
    return ""


def dedupe_key(source, company, title, url):
    value = "|".join(
        re.sub(r"\s+", " ", str(part or "").strip()).lower()
        for part in (source, company, title, url)
    )
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize(source, company, title, location, url, description, shift_hint=None):
    title = re.sub(r"\s+", " ", str(title or "")).strip()
    company = re.sub(r"\s+", " ", str(company or "")).strip()
    location = re.sub(r"\s+", " ", str(location or "")).strip()
    description = _strip_html(description)
    return {
        "dedupe_key": dedupe_key(source, company, title, url),
        "title": title or "Untitled job",
        "company": company,
        "location": location,
        "shift_hint": shift_hint or detect_shift_hint(
            f"{title} {location} {description}"
        ),
        "source": source,
        "url": str(url or "").strip(),
        "description": description,
        "match_score": 0,
        "status": "new",
        "found_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }


def fetch_greenhouse(slug):
    response = requests.get(
        f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
        timeout=20,
    )
    response.raise_for_status()
    jobs = response.json().get("jobs", [])
    return [
        normalize(
            "greenhouse", slug, item.get("title"),
            (item.get("location") or {}).get("name"), item.get("absolute_url"),
            item.get("content"),
        )
        for item in jobs
    ]


def fetch_lever(slug):
    response = requests.get(
        f"https://api.lever.co/v0/postings/{slug}?mode=json", timeout=20
    )
    response.raise_for_status()
    return [
        normalize(
            "lever", slug, item.get("text"),
            (item.get("categories") or {}).get("location"),
            item.get("hostedUrl"),
            item.get("descriptionPlain") or item.get("description"),
        )
        for item in response.json()
    ]


def fetch_ashby(slug):
    response = requests.get(
        f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=20
    )
    response.raise_for_status()
    jobs = response.json().get("jobs", [])
    return [
        normalize(
            "ashby", slug, item.get("title"), item.get("location"),
            item.get("jobUrl"), item.get("descriptionPlain"),
        )
        for item in jobs
    ]


def fetch_jobspy():
    """Use optional python-jobspy for a small remote search when installed."""
    try:
        from jobspy import scrape_jobs

        result = scrape_jobs(
            site_name=["indeed"],
            search_term="remote",
            location="United States",
            results_wanted=20,
            hours_old=72,
            country_indeed="USA",
        )
        records = result.to_dict("records") if hasattr(result, "to_dict") else result
        jobs = []
        for item in records:
            item = dict(item)
            jobs.append(
                normalize(
                    "jobspy", item.get("company"), item.get("title"),
                    item.get("location"), item.get("job_url") or item.get("url"),
                    item.get("description"),
                )
            )
        return jobs
    except ImportError:
        return []
    except Exception:
        return []


def scrape_all(log=print) -> list[dict]:
    all_jobs = []
    sources = (
        ("greenhouse", GREENHOUSE_BOARDS, fetch_greenhouse),
        ("lever", LEVER_BOARDS, fetch_lever),
        ("ashby", ASHBY_BOARDS, fetch_ashby),
    )
    tasks = [
        (source, slug, fetcher)
        for source, slugs, fetcher in sources
        for slug in slugs
    ]
    results = {}
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {
            index: (task, executor.submit(task[2], task[1]))
            for index, task in enumerate(tasks)
        }
        for index, (task, future) in futures.items():
            source, slug, _fetcher = task
            try:
                results[index] = future.result()
            except Exception as exc:
                results[index] = None
                log(f"{source} ({slug}): fetch failed: {exc}")
    for source, slugs, _fetcher in sources:
        source_jobs = []
        for index, (task_source, _slug, _fetcher) in enumerate(tasks):
            if task_source == source:
                source_jobs.extend(results.get(index) or [])
        log(f"{source}: {len(source_jobs)} jobs")
        all_jobs.extend(source_jobs)
    jobspy_jobs = fetch_jobspy()
    log(f"jobspy: {len(jobspy_jobs)} jobs")
    all_jobs.extend(jobspy_jobs)
    return all_jobs
