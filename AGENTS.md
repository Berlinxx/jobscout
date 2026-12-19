# JobScout — Agent Instructions

## Project
JobScout is a local desktop job-application tracker in `C:\Users\micha\Desktop\JobScout`.

## Stack
- Python 3 stdlib + `requests` only.
- Dark-themed Tkinter GUI under `jobscout/ui/` (`theme.py`, `ai_modal.py`, `main_window.py`).
- Core modules under `jobscout/` (`db.py`, `scraper.py`, `matcher.py`, `ai_filter.py`).
- SQLite database at `data/jobscout.db`; error log at `data/jobscout_errors.log`.
- Entry points: `app.py` (GUI) and `cli.py` (`init`, `scan`, `list`, `prompt`).

## Narrow AI usage
- AI processes resume/goals text and returns **filter JSON only** (matching/scoring fields).
- No AI-written application prose and no autonomous AI calls.
- Provide a 1-click **"Copy for AI"** prompt pack per application for the user to paste into their own AI tool.

## Working rules
- Keep changes minimal and scoped to the request.
- No web frameworks (no Flask/Django/FastAPI/Electron/etc.).
- No new pip dependencies; no unsolicited refactors or file rewrites.
- Do not hardcode secrets or API keys; read them from environment variables.
- After Python edits, run `python -m py_compile` on changed files and report the result.
