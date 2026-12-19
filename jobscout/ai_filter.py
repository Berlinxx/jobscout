import json
import os
import re

import requests

from jobscout import paths


class AiFilterError(Exception):
    pass


MODEL = "qwen/qwen4-35b-a3b"
URL = "https://integrate.api.nvidia.com/v1/chat/completions"
MODELS_URL = "https://integrate.api.nvidia.com/v1/models"

_FALLBACK_MODELS = [
    "meta/llama-3.3-70b-instruct",
    "nvidia/llama-3.1-nemotron-70b-instruct",
    "mistralai/mistral-large-2-instruct",
    "deepseek-ai/deepseek-r1",
    "qwen/qwen2.5-72b-instruct",
]

_NON_CHAT_RE = re.compile(
    r"(?:embed|rerank|parse|flux|diffusion|video|image|dino|guard|safety|"
    r"reward|whisper|tts|ocr|bevformer|sparsedrive|streampetr|vila|kumo|"
    r"trellis|ising|cosmos)",
    re.IGNORECASE,
)

_FAMILY_SCORES = (
    ("mistral-large", 95),
    ("nemotron-3-ultra", 94),
    ("nemotron-3-super", 90),
    ("deepseek", 88),
    ("qwen", 84),
    ("kimi", 82),
    ("llama-3.3", 80),
    ("llama-3.1", 74),
    ("gemma-4", 72),
    ("gemma-3", 68),
    ("phi-4", 66),
)

_PARAM_SIZE_RE = re.compile(r"(\d+(?:\.\d+)?)\s*b\b", re.IGNORECASE)
_SMALL_PENALTY_RE = re.compile(r"(?:flash|nano|mini|\b[1-8]b\b)", re.IGNORECASE)

_cached_models = None
last_model_used = ""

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
        raise AiFilterError(
            "No NVIDIA API key saved in Settings (Bring Your Own Key). Upload your "
            "resume and use 'No API Key? Use Any Free AI (3 Steps)' below to copy "
            "the prompt for Gemini, ChatGPT, or Claude."
        )
    return key


def _rank_best_models(model_ids: list[str]) -> list[str]:
    """Filter out non-chat models and rank chat models by capability/quality."""
    scored = []
    seen = set()
    for mid in model_ids or []:
        if not isinstance(mid, str):
            continue
        mid = mid.strip()
        if not mid or mid in seen:
            continue
        seen.add(mid)
        if _NON_CHAT_RE.search(mid):
            continue
        low = mid.lower()
        score = 0
        for family, weight in _FAMILY_SCORES:
            if family in low:
                score += weight
                break
        if "instruct" in low or "chat" in low:
            score += 10
        sizes = [float(m) for m in _PARAM_SIZE_RE.findall(low)]
        if sizes:
            max_b = max(sizes)
            if max_b >= 400:
                score += 60
            elif max_b >= 200:
                score += 50
            elif max_b >= 100:
                score += 42
            elif max_b >= 60:
                score += 34
            elif max_b >= 25:
                score += 22
            elif max_b >= 12:
                score += 10
        if _SMALL_PENALTY_RE.search(low):
            score -= 25
        scored.append((score, mid))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [mid for _, mid in scored]


def list_nvidia_models(api_key: str) -> list[str]:
    """Fetch and cache live NVIDIA NIM model IDs, falling back on error."""
    global _cached_models
    if _cached_models is not None:
        return list(_cached_models)
    try:
        response = requests.get(
            MODELS_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15,
        )
        if response.status_code == 200:
            data = response.json().get("data", [])
            ids = [
                str(item.get("id") or "").strip()
                for item in (data if isinstance(data, list) else [])
                if isinstance(item, dict) and item.get("id")
            ]
            if ids:
                _cached_models = ids
                return list(_cached_models)
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        pass
    return list(_FALLBACK_MODELS)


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


def _validate_and_normalize_filters(raw: str, source_label: str = "NVIDIA AI service") -> dict:
    try:
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", str(raw or "").strip(), flags=re.IGNORECASE)
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start < 0 or end < start:
            raise ValueError("No JSON object found")
        filters = json.loads(cleaned[start:end + 1])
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

        experience_level = filters.get("experience_level", "entry")
        if experience_level is None:
            experience_level = "entry"
        if not isinstance(experience_level, str):
            raise ValueError("Invalid experience_level value")
        experience_level = experience_level.strip().lower()
        if experience_level not in ("entry", "mid", "senior", "any"):
            experience_level = "entry"

        summary_for_ai_pack = filters.get("summary_for_ai_pack", "")
        if summary_for_ai_pack is None:
            summary_for_ai_pack = ""
        if not isinstance(summary_for_ai_pack, str):
            raise ValueError("Invalid summary_for_ai_pack value")
        summary_for_ai_pack = re.sub(r"\s+", " ", summary_for_ai_pack).strip()[:2000]
    except (ValueError, TypeError, AttributeError):
        raise AiFilterError(
            f"{source_label} did not return valid filter JSON. Try again."
        ) from None

    return {
        "profile_name": profile_name,
        "include_keywords": include_keywords,
        "exclude_keywords": exclude_keywords,
        "remote_only": remote_only,
        "shift_filter": shift_filter,
        "experience_level": experience_level,
        "summary_for_ai_pack": summary_for_ai_pack,
    }


def build_external_ai_prompt(resume_text: str) -> str:
    """Build a compact prompt any external AI can answer with filter JSON."""
    body = str(resume_text or "").strip()[:12000]
    return (
        "Analyze the resume/job goals below and reply with a SINGLE JSON object only "
        "(no extra commentary). Use exactly these keys:\n"
        "{\n"
        '  "profile_name": "short label",\n'
        '  "include_keywords": ["lowercase", "keywords"],\n'
        '  "exclude_keywords": ["lowercase", "keywords"],\n'
        '  "remote_only": true,\n'
        '  "shift_filter": "" | "day" | "night" | "flexible",\n'
        '  "experience_level": "entry" | "mid" | "senior" | "any",\n'
        '  "summary_for_ai_pack": "1-3 concise sentences of target roles/skills (no contact info)"\n'
        "}\n\n"
        "Resume / goals:\n"
        f"{body}"
    )


def parse_external_ai_json(raw_text: str) -> dict:
    """Parse and validate filter JSON pasted from an external AI."""
    if not str(raw_text or "").strip():
        raise AiFilterError("Paste the JSON returned by your AI tool first.")
    return _validate_and_normalize_filters(raw_text, source_label="Pasted AI result")


def build_profile_filters(text: str) -> dict:
    global last_model_used
    key = _get_api_key()
    if not str(text or "").strip():
        raise AiFilterError("Paste your resume or job goals first.")

    ranked = _rank_best_models(list_nvidia_models(key))
    if not ranked:
        ranked = list(_FALLBACK_MODELS)
    candidates = []
    if last_model_used and last_model_used in ranked:
        candidates.append(last_model_used)
    for mid in ranked:
        if mid not in candidates:
            candidates.append(mid)
        if len(candidates) >= 4:
            break

    last_error = None
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    base_messages = [
        {"role": "system", "content": _PROMPT},
        {"role": "user", "content": str(text)[:12000]},
    ]

    for model_id in candidates:
        for use_json_format in (True, False):
            payload = {
                "model": model_id,
                "messages": base_messages,
                "temperature": 0.1,
                "top_p": 0.9,
                "max_tokens": 1024,
                "stream": False,
            }
            if use_json_format:
                payload["response_format"] = {"type": "json_object"}
            try:
                response = requests.post(
                    URL, headers=headers, json=payload, timeout=(10, 45),
                )
            except requests.Timeout:
                last_error = f"Timed out waiting for {model_id}."
                break
            except requests.RequestException as exc:
                last_error = _redact(
                    f"Could not reach NVIDIA AI service. Check your connection and try "
                    f"again. ({exc.__class__.__name__})",
                    key,
                )
                break

            if response.status_code == 200:
                try:
                    response_data = response.json()
                    raw = _response_text(response_data)
                except (ValueError, TypeError, AttributeError):
                    last_error = "NVIDIA AI service did not return valid filter JSON. Try again."
                    break
                result = _validate_and_normalize_filters(raw, source_label="NVIDIA AI service")
                last_model_used = model_id
                result["model_used"] = model_id
                return result

            if response.status_code == 400 and use_json_format:
                continue

            if response.status_code in (404, 410, 429) or response.status_code >= 500:
                last_error = f"Model {model_id} returned HTTP {response.status_code}."
                break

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

    raise AiFilterError(
        last_error or "Could not reach any available NVIDIA NIM chat model. Try again."
    )
