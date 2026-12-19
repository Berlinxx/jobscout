import re


def score_job(job: dict, profile: dict) -> int:
    title = str(job.get("title", "") or "").lower()
    location = str(job.get("location", "") or "").lower()
    description = str(job.get("description", "") or "").lower()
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
    for keyword in include_keywords:
        weight = 2 if keyword in title else 1
        weighted_total += weight
        if keyword in text:
            weighted_hits += weight
            include_hits += 1

    score = round((weighted_hits / weighted_total) * 70) if weighted_total else 0
    if any(keyword in title for keyword in include_keywords):
        score += 15
    if profile.get("remote_only") and "remote" in f"{title} {location} {description}":
        score += 15

    shift_filter = str(profile.get("shift_filter", "") or "").strip().lower()
    shift_hint = str(job.get("shift_hint", "") or "").strip().lower()
    if shift_filter:
        if shift_hint == shift_filter:
            score += 10
        elif shift_hint:
            score -= 10

    if any(keyword in f"{title} {location} {description}" for keyword in exclude_keywords):
        if include_hits < 3:
            return 0
        score = min(score, 20)
    return max(0, min(100, score))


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
