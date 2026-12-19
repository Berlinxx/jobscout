import json
import os
import re

import requests

from jobscout import paths


class AiFilterError(Exception):
    pass


MODEL = "qwen/qwen4-35b-a3b"
URL = "https://integrate.api.nvidia.com/v1/chat/completions"

_PROMPT = (
    "Extract job-search filters from the user's resume or goals. Return strict JSON "
    "only, with no prose or markdown. Use exactly these keys: profile_name (short "
    "label for this profile), include_keywords and exclude_keywords (arrays of short "
    "lowercase keywords), remote_only (boolean), shift_filter (one of \"\", \"day\", "
    "\"night\", or \"flexible\"), and summary_for_ai_pack (1-3 concise sentences "
    "describing the candidate's target roles, skills, and preferences for reuse in a "
    "job-fit prompt; do not include contact details). Do not invent requirements."
)


def _redact(value, key):
    text = str(value)
    if key:
        text = text.replace(key, "[redacted]")
    return text


def _get_api_key():
    try:
        config = paths.load_config()
    except Exception:
        config = {}
    config_key = config.get("nvidia_api_key") if isinstance(config, dict) else None
    key = str(config_key).strip() if isinstance(config_key, str) else ""
    if not key:
        key = str(os.environ.get("NVIDIA_API_KEY") or "").strip()
    return key


def _response_text(response_data):
    try:
        choices = response_data["choices"]
        message = choices[0]["message"]
        content = message.get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "\n".join(parts)
    return ""


def _normalize_keywords(value):
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError("Invalid keyword list")
    normalized = []
    seen = set()
    for item in value:
        keyword = item.strip().lower()[:60]
        if keyword and keyword not in seen:
            normalized.append(keyword)
            seen.add(keyword)
        if len(normalized) == 80:
            break
    return normalized


def build_profile_filters(text: str) -> dict:
    key = _get_api_key()
    if not key:
        raise AiFilterError(
            "NVIDIA API key is not set. Add your key in Settings or use manual "
            "filters."
        )
    if not str(text or "").strip():
        raise AiFilterError("Paste your resume or job goals first.")

    payload = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": _PROMPT},
            {"role": "user", "content": str(text)[:12000]},
        ],
        "temperature": 0.1,
        "top_p": 0.9,
        "max_tokens": 1024,
        "response_format": {"type": "json_object"},
        "stream": False,
    }
    try:
        response = requests.post(
            URL,
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=(10, 45),
        )
    except requests.RequestException as exc:
        raise AiFilterError(
            _redact(
                f"Could not reach NVIDIA AI service. Check your connection and try "
                f"again. ({exc.__class__.__name__})",
                key,
            )
        ) from None

    if response.status_code != 200:
        try:
            error_data = response.json().get("error")
            if isinstance(error_data, dict):
                message = error_data.get("message")
            elif isinstance(error_data, str):
                message = error_data
            else:
                message = None
        except (ValueError, AttributeError):
            message = None
        if not message:
            message = response.text[:200]
        message = _redact(message, key)
        raise AiFilterError(
            f"NVIDIA AI service returned HTTP {response.status_code}: {message}"
        )

    try:
        response_data = response.json()
        raw = _response_text(response_data)
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.IGNORECASE)
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end < start:
            raise ValueError("No JSON object found")
        filters = json.loads(raw[start:end + 1])
        if not isinstance(filters, dict):
            raise ValueError("Invalid filter object")

        profile_name = filters.get("profile_name", "")
        if profile_name is None:
            profile_name = ""
        if not isinstance(profile_name, str):
            raise ValueError("Invalid profile_name value")
        profile_name = re.sub(r"\s+", " ", profile_name).strip()[:80]

        include_keywords = _normalize_keywords(filters.get("include_keywords"))
        exclude_keywords = _normalize_keywords(filters.get("exclude_keywords"))

        remote_only = filters.get("remote_only")
        if isinstance(remote_only, str):
            remote_value = remote_only.strip().lower()
            if remote_value not in ("true", "false"):
                raise ValueError("Invalid remote_only value")
            remote_only = remote_value == "true"
        elif not isinstance(remote_only, bool):
            raise ValueError("Invalid remote_only value")

        shift_filter = filters.get("shift_filter")
        if not isinstance(shift_filter, str):
            raise ValueError("Invalid shift_filter value")
        shift_filter = shift_filter.strip().lower()
        if shift_filter not in ("", "day", "night", "flexible"):
            shift_filter = ""

        summary_for_ai_pack = filters.get("summary_for_ai_pack", "")
        if summary_for_ai_pack is None:
            summary_for_ai_pack = ""
        if not isinstance(summary_for_ai_pack, str):
            raise ValueError("Invalid summary_for_ai_pack value")
        summary_for_ai_pack = re.sub(r"\s+", " ", summary_for_ai_pack).strip()[:2000]
    except (ValueError, TypeError, AttributeError):
        raise AiFilterError(
            "NVIDIA AI service did not return valid filter JSON. Try again."
        ) from None

    return {
        "profile_name": profile_name,
        "include_keywords": include_keywords,
        "exclude_keywords": exclude_keywords,
        "remote_only": remote_only,
        "shift_filter": shift_filter,
        "summary_for_ai_pack": summary_for_ai_pack,
    }
