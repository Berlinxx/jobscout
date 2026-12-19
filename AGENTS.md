# JobScout — Agent Instructions

## Stack & Layout
- Python 3 (`python`, not `python3`) stdlib + `requests`, `pypdf`, `customtkinter` only.
- GUI: `jobscout/ui/` (`theme.py`, `ai_modal.py`, `settings_modal.py`, `main_window.py`).
- Core: `jobscout/` (`db.py`, `scraper.py`, `matcher.py`, `ai_filter.py`, `resume_parser.py`, `text_clean.py`, `paths.py`).
- Entry points: `app.py` (GUI) and `cli.py` (`init`, `scan`, `list`, `prompt`).
- Ignore during scans/searches: `build/`, `dist/`, `data/`, `installer/output/`, `__pycache__/`.

## Core Invariants
- Read every file you will touch before editing it; keep changes minimal and scoped.
- Never block the Tk main thread: run network, DB scans, and long file work in threads or `after`.
- Never store or display raw HTML: clean descriptions with `jobscout.text_clean.clean_job_description` at ingest and before rendering.
- Always parameterize SQL; never build queries with string concatenation.
- Never hardcode, log, print, or bundle API keys; read from environment variables or user config only.
- Run tests against an isolated temp DB/config and leave `data/jobscout.db` untouched.

## Narrow AI Usage
- AI processes resume/goals text and returns filter JSON only (no AI-written application prose, no autonomous AI calls).
- Provide a 1-click **"Copy for AI"** prompt pack per job for the user to paste into their own AI tool.

## Working Rules
- No web frameworks; no new pip dependencies; no unsolicited refactors.
- After Python edits, run `python -m py_compile` on changed files and report the result.
