"""Fetch public job postings from supported job-board APIs."""

import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests

from jobscout import paths
from jobscout.text_clean import clean_job_description

_REQUEST_HEADERS = {"User-Agent": "JobScout/1.0"}

DEFAULT_SOURCES = {
    "remotive": True,
    "jobicy": True,
    "himalayas": True,
    "remoteok": True,
    "greenhouse": True,
    "lever": True,
    "ashby": True,
}

_CUSTOM_BOARDS = ("greenhouse", "lever", "ashby")


def _slugs(env_name, configured):
    env_value = os.environ.get(env_name)
    if env_value is not None:
        return [slug.strip() for slug in env_value.split(",") if slug.strip()]
    return [str(slug).strip() for slug in configured or [] if str(slug).strip()]


def _load_source_config():
    """Read enabled sources and custom board slugs from config.json."""
    try:
        config = paths.load_config()
    except Exception:
        config = {}
    if not isinstance(config, dict):
        config = {}

    enabled = dict(DEFAULT_SOURCES)
    raw_sources = config.get("job_sources")
    if isinstance(raw_sources, dict):
        for name, value in raw_sources.items():
            key = str(name).strip().lower()
            if key in enabled and isinstance(value, bool):
                enabled[key] = value

    boards = {name: [] for name in _CUSTOM_BOARDS}
    raw_boards = config.get("custom_boards")
    if isinstance(raw_boards, dict):
        for name in _CUSTOM_BOARDS:
            value = raw_boards.get(name)
            if isinstance(value, list):
                boards[name] = [
                    str(slug).strip() for slug in value if str(slug).strip()
                ]
    return enabled, boards


def _strip_html(s):
    return clean_job_description(s)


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


def _decode_json_utf8(response):
    """Decode HTTP JSON explicitly as UTF-8 to prevent mojibake."""
    return json.loads(response.content.decode("utf-8", errors="replace"))


def fetch_greenhouse(slug):
    response = requests.get(
        f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true",
        timeout=20,
    )
    response.raise_for_status()
    jobs = _decode_json_utf8(response).get("jobs", [])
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
        for item in _decode_json_utf8(response)
    ]


def fetch_ashby(slug):
    response = requests.get(
        f"https://api.ashbyhq.com/posting-api/job-board/{slug}", timeout=20
    )
    response.raise_for_status()
    jobs = _decode_json_utf8(response).get("jobs", [])
    return [
        normalize(
            "ashby", slug, item.get("title"), item.get("location"),
            item.get("jobUrl"), item.get("descriptionPlain"),
        )
        for item in jobs
    ]


def fetch_remotive():
    response = requests.get(
        "https://remotive.com/api/remote-jobs",
        timeout=20,
        headers=_REQUEST_HEADERS,
    )
    response.raise_for_status()
    jobs = _decode_json_utf8(response).get("jobs", [])
    return [
        normalize(
            "remotive", item.get("company_name"), item.get("title"),
            item.get("candidate_required_location"), item.get("url"),
            item.get("description"),
        )
        for item in jobs[:100]
    ]


def fetch_jobicy():
    response = requests.get(
        "https://jobicy.com/api/v2/remote-jobs?count=50",
        timeout=20,
        headers=_REQUEST_HEADERS,
    )
    response.raise_for_status()
    jobs = _decode_json_utf8(response).get("jobs", [])
    return [
        normalize(
            "jobicy", item.get("companyName"), item.get("jobTitle"),
            item.get("jobGeo"), item.get("url") or item.get("jobUrl"),
            item.get("jobDescription") or item.get("jobExcerpt"),
        )
        for item in jobs[:50]
    ]


def fetch_himalayas():
    response = requests.get(
        "https://himalayas.app/jobs/api?limit=50",
        timeout=20,
        headers=_REQUEST_HEADERS,
    )
    response.raise_for_status()
    payload = _decode_json_utf8(response)
    jobs = payload.get("jobs", []) if isinstance(payload, dict) else payload
    results = []
    for item in (jobs or [])[:50]:
        if not isinstance(item, dict):
            continue
        restrictions = item.get("locationRestrictions")
        if isinstance(restrictions, list):
            location = ", ".join(str(part) for part in restrictions if part)
        else:
            location = restrictions or item.get("location") or "Remote"
        results.append(
            normalize(
                "himalayas", item.get("companyName"), item.get("title"),
                location,
                item.get("applicationLink") or item.get("url") or item.get("guid"),
                item.get("description") or item.get("excerpt"),
            )
        )
    return results


def fetch_remoteok():
    response = requests.get(
        "https://remoteok.com/api",
        timeout=20,
        headers=_REQUEST_HEADERS,
    )
    response.raise_for_status()
    payload = _decode_json_utf8(response)
    jobs = payload if isinstance(payload, list) else payload.get("jobs", [])
    results = []
    for item in jobs[:100]:
        if not isinstance(item, dict) or not item.get("position"):
            continue  # first entry is RemoteOK's legal notice
        item_url = item.get("url") or (
            f"https://remoteok.com/remote-jobs/{item.get('id')}"
            if item.get("id") else ""
        )
        results.append(
            normalize(
                "remoteok", item.get("company"), item.get("position"),
                item.get("location") or "Remote", item_url,
                item.get("description"),
            )
        )
    return results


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
    enabled, boards = _load_source_config()
    tasks = []
    for source, env_name, fetcher in (
        ("greenhouse", "JOBSCOUT_GREENHOUSE_SLUGS", fetch_greenhouse),
        ("lever", "JOBSCOUT_LEVER_SLUGS", fetch_lever),
        ("ashby", "JOBSCOUT_ASHBY_SLUGS", fetch_ashby),
    ):
        if not enabled.get(source, True):
            continue
        for slug in _slugs(env_name, boards.get(source, [])):
            tasks.append((source, slug, fetcher))
    for source, fetcher in (
        ("remotive", fetch_remotive),
        ("jobicy", fetch_jobicy),
        ("himalayas", fetch_himalayas),
        ("remoteok", fetch_remoteok),
    ):
        if enabled.get(source, True):
            tasks.append((source, "", fetcher))

    results = {}
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {
            index: (
                task,
                executor.submit(task[2], task[1])
                if task[1]
                else executor.submit(task[2]),
            )
            for index, task in enumerate(tasks)
        }
        for index, (task, future) in futures.items():
            source, slug, _fetcher = task
            label = f"{source} ({slug})" if slug else source
            try:
                results[index] = future.result()
            except Exception as exc:
                results[index] = None
                log(f"{label}: fetch failed: {exc}")

    all_jobs = []
    for source in dict.fromkeys(task[0] for task in tasks):
        source_jobs = []
        for index, task in enumerate(tasks):
            if task[0] == source:
                source_jobs.extend(results.get(index) or [])
        log(f"{source}: {len(source_jobs)} jobs")
        all_jobs.extend(source_jobs)

    jobspy_jobs = fetch_jobspy()
    log(f"jobspy: {len(jobspy_jobs)} jobs")
    all_jobs.extend(jobspy_jobs)
    return all_jobs
