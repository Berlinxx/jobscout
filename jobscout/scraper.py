"""Fetch public job postings from supported job-board APIs."""

import hashlib
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import requests

from jobscout import paths
from jobscout.text_clean import (
    clean_job_description,
    extract_salary_text,
    format_salary_range,
)

_REQUEST_HEADERS = {"User-Agent": "JobScout/1.0"}

DEFAULT_SOURCES = {
    "remotive": True,
    "jobicy": True,
    "himalayas": True,
    "remoteok": True,
    "themuse": True,
    "arbeitnow": True,
    "jsearch": False,
    "adzuna": False,
    "jooble": False,
    "greenhouse": True,
    "lever": True,
    "ashby": True,
}

_CUSTOM_BOARDS = ("greenhouse", "lever", "ashby")
_OPTIONAL_KEY_NAMES = (
    "jsearch_api_key",
    "adzuna_app_id",
    "adzuna_app_key",
    "jooble_api_key",
    "themuse_api_key",
)


def _redact_secrets(message, secrets):
    text = str(message or "")
    for secret in secrets or ():
        value = str(secret or "").strip()
        if value:
            text = text.replace(value, "[redacted]")
    return text


def _slugs(env_name, configured):
    env_value = os.environ.get(env_name)
    if env_value is not None:
        return [slug.strip() for slug in env_value.split(",") if slug.strip()]
    return [str(slug).strip() for slug in configured or [] if str(slug).strip()]


def _load_source_config():
    """Read enabled sources, custom board slugs, and optional keys from config.json."""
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
    keys = {
        name: str(config.get(name) or "").strip()
        for name in _OPTIONAL_KEY_NAMES
    }
    return enabled, boards, keys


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


def normalize(source, company, title, location, url, description, shift_hint=None, salary=""):
    title = re.sub(r"\s+", " ", str(title or "")).strip()
    company = re.sub(r"\s+", " ", str(company or "")).strip()
    location = re.sub(r"\s+", " ", str(location or "")).strip()
    description = _strip_html(description)
    salary_clean = re.sub(r"\s+", " ", str(salary or "")).strip()
    if not salary_clean:
        salary_clean = extract_salary_text(description)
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
        "salary": salary_clean,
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


def fetch_remotive(category: str = ""):
    params = {"category": category.strip()} if str(category or "").strip() else None
    response = requests.get(
        "https://remotive.com/api/remote-jobs",
        params=params,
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
            salary=item.get("salary") or "",
        )
        for item in jobs[:100]
    ]


def fetch_jobicy(tag: str = ""):
    params = {"count": 50}
    if str(tag or "").strip():
        params["tag"] = str(tag).strip()
    response = requests.get(
        "https://jobicy.com/api/v2/remote-jobs",
        params=params,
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
            salary=format_salary_range(
                item.get("annualSalaryMin"),
                item.get("annualSalaryMax"),
                item.get("salaryCurrency") or "USD",
                "YEAR",
            ),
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
                salary=format_salary_range(
                    item.get("minSalary"),
                    item.get("maxSalary"),
                    item.get("currency") or "USD",
                    "YEAR",
                ),
            )
        )
    return results


def fetch_remoteok(tag: str = ""):
    url = f"https://remoteok.com/api?tag={str(tag).strip()}" if str(tag or "").strip() else "https://remoteok.com/api"
    response = requests.get(
        url,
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
                salary=format_salary_range(
                    item.get("salary_min"),
                    item.get("salary_max"),
                    "USD",
                    "YEAR",
                ),
            )
        )
    return results


def fetch_themuse(api_key: str = ""):
    """Fetch remote jobs from The Muse public API (up to 2 pages)."""
    results = []
    for page in (1, 2):
        params = {"page": page}
        if str(api_key or "").strip():
            params["api_key"] = str(api_key).strip()
        response = requests.get(
            "https://www.themuse.com/api/public/jobs",
            params=params,
            timeout=20,
            headers=_REQUEST_HEADERS,
        )
        response.raise_for_status()
        payload = _decode_json_utf8(response)
        items = payload.get("results", []) if isinstance(payload, dict) else []
        if not items:
            break
        for item in items:
            if not isinstance(item, dict):
                continue
            company = (item.get("company") or {}).get("name") or ""
            locations = item.get("locations") or []
            loc = ", ".join(
                str(entry.get("name") or "") for entry in locations if isinstance(entry, dict) and entry.get("name")
            )
            refs = item.get("refs") or {}
            results.append(
                normalize(
                    "themuse",
                    company,
                    item.get("name"),
                    loc or "Remote",
                    refs.get("landing_page") or "",
                    item.get("contents") or "",
                )
            )
    return results


def fetch_arbeitnow():
    """Fetch jobs from the keyless Arbeitnow public job-board API."""
    response = requests.get(
        "https://www.arbeitnow.com/api/job-board-api",
        timeout=20,
        headers=_REQUEST_HEADERS,
    )
    response.raise_for_status()
    payload = _decode_json_utf8(response)
    items = payload.get("data", []) if isinstance(payload, dict) else []
    results = []
    for item in (items or [])[:100]:
        if not isinstance(item, dict):
            continue
        loc = item.get("location") or ("Remote" if item.get("remote") else "")
        if item.get("remote") and "remote" not in str(loc).lower():
            loc = f"{loc} (Remote)".strip()
        results.append(
            normalize(
                "arbeitnow",
                item.get("company_name"),
                item.get("title"),
                loc or "Remote",
                item.get("url") or "",
                item.get("description") or "",
            )
        )
    return results


_AGGREGATOR_DOMAINS = (
    "jobleads.com",
    "jobgether.com",
    "praxy.me",
    "theladders.com",
    "glassdoor.fr",
)

_PREFERRED_APPLY_DOMAINS = (
    "greenhouse.io",
    "lever.co",
    "ashbyhq.com",
    "myworkdayjobs.com",
    "smartrecruiters.com",
    "linkedin.com",
    "indeed.com",
    "jobstreet",
)


def _is_aggregator_url(url: str) -> bool:
    low = str(url or "").lower()
    return any(dom in low for dom in _AGGREGATOR_DOMAINS)


def _pick_best_apply_url(item: dict) -> str:
    """Choose the best direct/ATS apply URL, penalizing known aggregator domains."""
    candidates = []
    apply_options = item.get("apply_options")
    if isinstance(apply_options, list):
        for opt in apply_options:
            if isinstance(opt, dict) and opt.get("apply_link"):
                candidates.append(str(opt["apply_link"]).strip())
    for key in ("job_apply_link", "job_google_link"):
        val = item.get(key)
        if val and str(val).strip():
            candidates.append(str(val).strip())

    if not candidates:
        return ""

    def _score(url: str) -> tuple[int, int]:
        low = url.lower()
        if "google.com/search" in low:
            return (0, 0)
        if any(dom in low for dom in _AGGREGATOR_DOMAINS):
            return (1, 0)
        if any(dom in low for dom in _PREFERRED_APPLY_DOMAINS):
            return (3, 0)
        return (2, 0)

    best_idx = 0
    best_score = _score(candidates[0])
    for idx, cand in enumerate(candidates[1:], start=1):
        sc = _score(cand)
        if sc > best_score:
            best_score = sc
            best_idx = idx
    return candidates[best_idx]


def fetch_jsearch(api_key: str, query: str = "remote technical virtual assistant OR python automation Philippines"):
    """Fetch jobs from OpenWeb Ninja JSearch search-v2 (requires X-API-Key)."""
    key = str(api_key or "").strip()
    if not key:
        return []
    headers = {
        **_REQUEST_HEADERS,
        "X-API-Key": key,
    }
    response = requests.get(
        "https://api.openwebninja.com/jsearch/search-v2",
        params={"query": query},
        headers=headers,
        timeout=20,
    )
    response.raise_for_status()
    payload = _decode_json_utf8(response)
    data = payload.get("data", []) if isinstance(payload, dict) else []
    if isinstance(data, dict):
        items = data.get("jobs", [])
    elif isinstance(data, list):
        items = data
    else:
        items = []
    results = []
    for item in (items or [])[:50]:
        if not isinstance(item, dict):
            continue
        loc_parts = [item.get("job_city"), item.get("job_state"), item.get("job_country")]
        loc = ", ".join(str(p) for p in loc_parts if p)
        if item.get("job_is_remote") and "remote" not in loc.lower():
            loc = f"{loc} (Remote)".strip() if loc else "Remote"
        best_url = _pick_best_apply_url(item)
        js_currency = str(item.get("job_salary_currency") or "").strip().upper()
        if not js_currency:
            ph_blob = f"{loc} {best_url} {item.get('job_description') or ''}".lower()
            if "philippines" in ph_blob or "/ph/job/" in ph_blob:
                js_currency = "PHP"
        results.append(
            normalize(
                "jsearch",
                item.get("employer_name"),
                item.get("job_title"),
                loc or "Remote",
                best_url,
                item.get("job_description") or "",
                salary=format_salary_range(
                    item.get("job_min_salary"),
                    item.get("job_max_salary"),
                    js_currency,
                    item.get("job_salary_period") or "",
                ),
            )
        )
    return results


def fetch_adzuna(app_id: str, app_key: str, query: str = "remote python automation", country: str = "us"):
    """Fetch jobs from Adzuna API (requires free-tier app_id and app_key)."""
    aid = str(app_id or "").strip()
    akey = str(app_key or "").strip()
    if not aid or not akey:
        return []
    cc = str(country or "us").strip().lower() or "us"
    response = requests.get(
        f"https://api.adzuna.com/v1/api/jobs/{cc}/search/1",
        params={"app_id": aid, "app_key": akey, "what": query, "results_per_page": 30},
        headers=_REQUEST_HEADERS,
        timeout=20,
    )
    response.raise_for_status()
    payload = _decode_json_utf8(response)
    items = payload.get("results", []) if isinstance(payload, dict) else []
    results = []
    for item in (items or [])[:50]:
        if not isinstance(item, dict):
            continue
        company = (item.get("company") or {}).get("display_name") or ""
        loc = (item.get("location") or {}).get("display_name") or "Remote"
        results.append(
            normalize(
                "adzuna",
                company,
                item.get("title"),
                loc,
                item.get("redirect_url") or "",
                item.get("description") or "",
                salary=format_salary_range(
                    item.get("salary_min"),
                    item.get("salary_max"),
                    "USD",
                    "YEAR",
                ),
            )
        )
    return results


def fetch_jooble(api_key: str, keywords: str = "remote automation python"):
    """Fetch jobs from Jooble API (POST JSON with free-tier api_key)."""
    key = str(api_key or "").strip()
    if not key:
        return []
    response = requests.post(
        f"https://jooble.org/api/{key}",
        json={"keywords": keywords, "location": "remote"},
        headers={**_REQUEST_HEADERS, "Content-Type": "application/json"},
        timeout=20,
    )
    response.raise_for_status()
    payload = _decode_json_utf8(response)
    items = payload.get("jobs", []) if isinstance(payload, dict) else []
    results = []
    for item in (items or [])[:50]:
        if not isinstance(item, dict):
            continue
        results.append(
            normalize(
                "jooble",
                item.get("company"),
                item.get("title"),
                item.get("location") or "Remote",
                item.get("link") or "",
                item.get("snippet") or "",
                salary=item.get("salary") or "",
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
    enabled, boards, keys = _load_source_config()
    secret_values = [v for v in keys.values() if v]
    tasks = []
    for source, env_name, fetcher in (
        ("greenhouse", "JOBSCOUT_GREENHOUSE_SLUGS", fetch_greenhouse),
        ("lever", "JOBSCOUT_LEVER_SLUGS", fetch_lever),
        ("ashby", "JOBSCOUT_ASHBY_SLUGS", fetch_ashby),
    ):
        if not enabled.get(source, True):
            continue
        for slug in _slugs(env_name, boards.get(source, [])):
            tasks.append((source, slug, fetcher, (slug,)))
    for source, fetcher, args in (
        ("remotive", fetch_remotive, ()),
        ("jobicy", fetch_jobicy, ()),
        ("himalayas", fetch_himalayas, ()),
        ("remoteok", fetch_remoteok, ()),
        ("themuse", fetch_themuse, (keys.get("themuse_api_key", ""),)),
        ("arbeitnow", fetch_arbeitnow, ()),
    ):
        if enabled.get(source, True):
            tasks.append((source, "", fetcher, args))
    # Optional BYOK sources (skipped silently unless toggle ON and key(s) present)
    if enabled.get("jsearch", False) and keys.get("jsearch_api_key"):
        tasks.append(("jsearch", "", fetch_jsearch, (keys["jsearch_api_key"],)))
    if enabled.get("adzuna", False) and keys.get("adzuna_app_id") and keys.get("adzuna_app_key"):
        tasks.append(("adzuna", "", fetch_adzuna, (keys["adzuna_app_id"], keys["adzuna_app_key"])))
    if enabled.get("jooble", False) and keys.get("jooble_api_key"):
        tasks.append(("jooble", "", fetch_jooble, (keys["jooble_api_key"],)))

    results = {}
    with ThreadPoolExecutor(max_workers=8) as executor:
        futures = {
            index: (task, executor.submit(task[2], *task[3]))
            for index, task in enumerate(tasks)
        }
        for index, (task, future) in futures.items():
            source, slug, _fetcher, _args = task
            label = f"{source} ({slug})" if slug else source
            try:
                results[index] = future.result()
            except Exception as exc:
                results[index] = None
                log(_redact_secrets(f"{label}: fetch failed: {exc}", secret_values))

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
