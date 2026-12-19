import re

from jobscout.text_clean import (
    append_php_conversion,
    clean_job_description,
    extract_salary_text,
)

SENIORITY_TITLE_TERMS = (
    "staff", "principal", "director", "vp", "vice president",
    "head of", "engineering manager",
)
ENTRY_SENIORITY_TITLE_TERMS = (
    "senior", "sr", "staff", "principal", "director", "vp",
    "vice president", "head of", "lead", "engineering manager",
)
SENIORITY_TARGET_TERMS = (
    "senior", "lead", "manager", "director", "staff",
    "principal", "head", "vp", "chief",
)
EXPERIENCE_LEVELS = ("any", "entry", "mid", "senior")
EXPERIENCE_LABELS = {
    "entry": "Entry / Junior",
    "mid": "Mid",
    "senior": "Senior",
    "any": "Any",
}
_GEO_RESTRICTION_RE = re.compile(
    r"\b(?:us|u\.s\.|united states|eu|europe|uk|united kingdom|canada|australia|india)"
    r"[\s-]*(?:only|residents?)\b"
    r"|\bmust (?:reside|be located|be based) in\b"
    r"|\bonly (?:open to )?(?:candidates|applicants|residents) (?:in|from)\b"
    r"|\beligible to work in\b"
    r"|\bnot available in\b",
    re.IGNORECASE,
)


_PH_ALLOW_RE = re.compile(
    r"\b(?:philippines|philippine|ph|apac|asia[\s-]*pacific|southeast asia|sea|"
    r"worldwide|global|anywhere|everywhere|any location|all countries)\b",
    re.IGNORECASE,
)
_PH_RESTRICT_RE = re.compile(
    r"\b(?:usa|u\.s\.a\.|u\.s\.|us|united states|canada|uk|united kingdom|"
    r"oceania|new zealand|nzd|australia|poland|germany|france|spain|"
    r"europe|europe only|eu only|emea|latin america|latam|south america|"
    r"north america|argentina|brazil|colombia|mexico|chile|peru|"
    r"costa rica|puerto rico|india only|estonia|portugal|ireland|netherlands)\b",
    re.IGNORECASE,
)


def is_ph_eligible(location: str, description: str = "") -> tuple[bool, str]:
    """Return (True, '') for PH/Worldwide/unspecified, or (False, reason) if restricted."""
    loc = str(location or "").strip()
    desc = str(description or "").strip()
    if loc and _PH_ALLOW_RE.search(loc):
        return True, ""
    if loc:
        loc_match = _PH_RESTRICT_RE.search(loc)
        if loc_match:
            return False, f"Restricted region: {loc_match.group(0)}"
    if desc and _PH_ALLOW_RE.search(desc):
        return True, ""
    desc_match = _GEO_RESTRICTION_RE.search(desc)
    if desc_match:
        return False, f"Restricted region: {desc_match.group(0)}"
    return True, ""


def title_has_seniority(title, terms=None):
    """True when a job title contains any of the given seniority terms."""
    title = str(title or "").lower()
    terms = SENIORITY_TITLE_TERMS if terms is None else tuple(terms)
    return any(
        re.search(rf"\b{re.escape(term)}\b", title)
        for term in terms
    )


def _title_has_seniority(title):
    return title_has_seniority(title)


def _experience_level(profile):
    level = str((profile or {}).get("experience_level") or "entry").strip().lower()
    return level if level in EXPERIENCE_LEVELS else "entry"


def _profile_targets_seniority(include_keywords):
    return any(
        target in keyword
        for keyword in include_keywords
        for target in SENIORITY_TARGET_TERMS
    )


def explain_job_score(job: dict, profile: dict) -> dict:
    """Score a job and explain the evidence behind the score."""
    title = str(job.get("title", "") or "").lower()
    location = str(job.get("location", "") or "").lower()
    description = str(job.get("description", "") or "").lower()
    combined = f"{title} {location} {description}"
    text = f"{title} {title} {title} {location} {description}"

    include_keywords = [
        str(keyword).strip().lower()
        for keyword in profile.get("include_keywords", [])
        if str(keyword).strip()
    ]
    exclude_keywords = [
        str(keyword).strip().lower()
        for keyword in profile.get("exclude_keywords", [])
        if str(keyword).strip()
    ]

    weighted_hits = 0
    weighted_total = 0
    include_hits = 0
    title_hits = 0
    matched_keywords = []
    missing_keywords = []
    for keyword in include_keywords:
        in_title = keyword in title
        weight = 3 if in_title else 1
        weighted_total += weight
        if keyword in text:
            weighted_hits += weight
            include_hits += 1
            matched_keywords.append(keyword)
            if in_title:
                title_hits += 1
        else:
            missing_keywords.append(keyword)

    score = round((weighted_hits / weighted_total) * 70) if weighted_total else 0
    if title_hits:
        score += 15
    if profile.get("remote_only") and "remote" in combined:
        score += 15

    shift_filter = str(profile.get("shift_filter", "") or "").strip().lower()
    shift_hint = str(job.get("shift_hint", "") or "").strip().lower()
    if shift_filter:
        if shift_hint == shift_filter:
            score += 10
        elif shift_hint:
            score -= 10

    warnings = []

    # A lone description-only keyword hit is weak evidence, not a real match.
    if include_hits == 1 and title_hits == 0:
        score = min(score, 20)
        warnings.append("Weak single-keyword match")

    experience_level = _experience_level(profile)
    if experience_level == "entry":
        seniority_terms = ENTRY_SENIORITY_TITLE_TERMS
    elif experience_level == "mid":
        seniority_terms = SENIORITY_TITLE_TERMS
    else:
        seniority_terms = ()
    if seniority_terms and title_has_seniority(title, seniority_terms):
        score = min(score - 25, 20)
        warnings.append("Seniority mismatch")

    if profile.get("remote_only"):
        raw_combined = " ".join(
            str(job.get(field, "") or "")
            for field in ("title", "location", "description")
        )
        geo_match = _GEO_RESTRICTION_RE.search(raw_combined)
        if geo_match:
            warnings.append(
                f"Location restriction: {geo_match.group(0).strip()}"
            )

    if any(keyword in combined for keyword in exclude_keywords):
        warnings.append("Excluded keyword")
        if include_hits < 3:
            score = 0
        else:
            score = min(score, 20)

    return {
        "score": max(0, min(100, score)),
        "matched_keywords": matched_keywords,
        "missing_keywords": missing_keywords,
        "warnings": warnings,
    }


def score_job(job: dict, profile: dict) -> int:
    return explain_job_score(job, profile)["score"]


def score_and_filter(jobs, profile):
    scored = [(job, score_job(job, profile)) for job in jobs]
    return sorted(
        [(job, score) for job, score in scored if score > 0],
        key=lambda item: item[1],
        reverse=True,
    )


def format_ai_prompt_pack(job: dict, profile: dict) -> str:
    description = re.sub(r"\s+", " ", str(job.get("description", "") or "")).strip()
    if len(description) > 1200:
        description = description[:1197].rstrip() + "..."
    summary = re.sub(
        r"\s+", " ", str(profile.get("summary_for_ai_pack", "") or "")
    ).strip()
    lines = [
        "Job Fit Review - Copy into your AI tool",
        f"Profile: {profile.get('name', '')}",
    ]
    if summary:
        lines.append(f"Profile summary: {summary}")
    lines.extend(
        [
            f"Job title: {job.get('title', '')}",
            f"Company: {job.get('company', '')}",
            f"Location: {job.get('location', '')}",
            f"Salary: {append_php_conversion(str(job.get('salary', '') or '').strip() or extract_salary_text(job.get('description', '') or '')) or 'Not listed'}",
            f"Source: {job.get('source', '')}",
            f"URL: {job.get('url', '')}",
            f"Description excerpt: {description}",
            "",
            "Using only the profile and job details above, answer these questions:",
            "1. Rate this job's fit from 1 to 10 and briefly explain why.",
            "2. List the skills or qualifications I may be missing.",
            "3. Suggest three points I could use to write my own 3-line pitch; do not draft application prose.",
            "4. Flag any red flags, unclear terms, or details I should verify.",
        ]
    )
    return "\n".join(lines)


def _pack_excerpt(job, max_chars=300):
    cleaned = clean_job_description(
        job.get("description", "") or "", max_chars=max_chars
    )
    return re.sub(r"\s+", " ", cleaned).strip()


def format_top_jobs_ai_pack(jobs, profile, limit=12, preserve_order=False, sort_label="") -> str:
    """One paste-ready prompt with the top-scored jobs for batch AI review."""
    profile = profile or {}
    try:
        limit = max(1, int(limit))
    except (TypeError, ValueError):
        limit = 12

    entries = []
    for item in jobs or []:
        if isinstance(item, (tuple, list)) and item:
            job = item[0]
        else:
            job = item
        if not isinstance(job, dict):
            continue
        explanation = explain_job_score(job, profile)
        entries.append((explanation["score"], explanation, job))
    if not preserve_order:
        entries.sort(
            key=lambda entry: (-entry[0], str(entry[2].get("title", "")).lower())
        )
    clean_entries = [
        entry for entry in entries
        if entry[0] >= 10 and "Excluded keyword" not in entry[1].get("warnings", [])
    ]
    if clean_entries:
        entries = clean_entries
    deduped = {}
    order = []
    for entry in entries:
        job = entry[2]
        key = (
            str(job.get("company", "") or "").strip().lower(),
            str(job.get("title", "") or "").strip().lower(),
        )
        is_google = "google.com/search" in str(job.get("url", "") or "").lower()
        if key not in deduped:
            deduped[key] = (entry, is_google)
            order.append(key)
        else:
            prev_entry, prev_is_google = deduped[key]
            if prev_is_google and not is_google:
                deduped[key] = (entry, is_google)
    entries = [deduped[k][0] for k in order][:limit]
    strong_count = sum(1 for entry in entries if entry[0] >= 25)

    summary = re.sub(
        r"\s+", " ", str(profile.get("summary_for_ai_pack", "") or "")
    ).strip()
    level = _experience_level(profile)
    lines = [
        "Job Fit Review - Top Jobs Batch",
        f"Profile: {profile.get('name', '') or 'Unnamed profile'}",
        f"Experience level: {EXPERIENCE_LABELS.get(level, level.title())}",
    ]
    if summary:
        lines.append(f"Target summary: {summary}")
    else:
        keywords = ", ".join(
            str(keyword) for keyword in profile.get("include_keywords", []) or []
        )
        lines.append(f"Target summary: {keywords or 'Not provided'}")
    lines.append(f"Jobs included: {len(entries)}")
    if sort_label:
        lines.append(f"Sort order: {sort_label}")
    lines.extend(
        [
            "",
            "Below are the top matching jobs, already scored by keyword, "
            "remote, shift, seniority, and location signals. Review them as a batch.",
            "",
        ]
    )

    for rank, (score, explanation, job) in enumerate(entries, 1):
        warnings = "; ".join(explanation.get("warnings", [])) or "None"
        lines.extend(
            [
                f"--- Rank {rank} ---",
                f"Title: {job.get('title', '') or 'Untitled'}",
                f"Company: {job.get('company', '') or 'Unknown'}",
                f"Score: {score}/100",
                f"Location: {job.get('location', '') or 'Not listed'}",
                f"Salary: {append_php_conversion(str(job.get('salary', '') or '').strip() or extract_salary_text(job.get('description', '') or '')) or 'Not listed'}",
                f"Shift: {job.get('shift_hint', '') or 'Not specified'}",
                f"Source: {job.get('source', '') or 'Unknown'}",
                f"URL: {job.get('url', '') or 'Not listed'}",
                f"Warnings: {warnings}",
                f"Excerpt: {_pack_excerpt(job) or 'No description.'}",
                "",
            ]
        )

    if strong_count < 3:
        lines.append(
            "Note: Few strong matches found - consider tightening include keywords or adding custom boards."
        )
        lines.append("")
    lines.extend(
        [
            "Using only the profile and job details above, do the following:",
            "1. Rank the jobs that are true fits for this profile, explaining each in one line.",
            "2. Flag hidden traps or red flags (seniority mismatch, location limits, vague pay, "
            "unpaid/commission-only hints, unrealistic requirements).",
            "3. Pick the best 3 jobs to apply to first and say why in one line each.",
            "Do not write application prose for me; I will write it myself.",
        ]
    )
    return "\n".join(lines)
