import argparse
import os
import sys

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

from jobscout import db
from jobscout.matcher import format_ai_prompt_pack, score_job
from jobscout.scraper import scrape_all


def _get_job(job_id):
    conn = db.get_conn()
    try:
        row = conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        return dict(row) if row is not None else None
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="JobScout job-board scanner")
    commands = parser.add_subparsers(dest="command")

    commands.add_parser("init", help="initialize the database and seed profiles")

    scan_parser = commands.add_parser("scan", help="scan job boards")
    scan_parser.add_argument("--profile", required=True)

    list_parser = commands.add_parser("list", help="list saved jobs")
    list_parser.add_argument("--profile", required=True)
    list_parser.add_argument("--limit", type=int, default=20)

    prompt_parser = commands.add_parser("prompt", help="print a copy-for-AI prompt pack")
    prompt_parser.add_argument("--profile", required=True)
    prompt_parser.add_argument("--id", type=int, required=True)

    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return

    if args.command == "init":
        db.init_db()
        db.seed_profiles()
        conn = db.get_conn()
        try:
            names = [row[0] for row in conn.execute(
                "SELECT name FROM profiles ORDER BY name"
            ).fetchall()]
        finally:
            conn.close()
        print("Profiles:")
        for name in names:
            print(f"- {name}")
        return

    profile = db.get_profile(args.profile)
    if args.command == "scan":
        inserted = 0
        duplicates = 0
        scored = 0
        for job in scrape_all():
            score = score_job(job, profile)
            if db.insert_job(job, profile_id=profile["id"]):
                inserted += 1
            else:
                duplicates += 1
            db.upsert_job_score(job["dedupe_key"], score, profile_id=profile["id"])
            scored += 1
        print(
            f"Inserted: {inserted}; duplicates: {duplicates}; scored: {scored}"
        )
        return

    if args.command == "list":
        jobs = db.list_jobs(profile_name=args.profile, limit=max(0, args.limit))
        print("score | status | title | company | location | source | url")
        for job in jobs:
            print(
                f"{job['match_score']} | {job['status']} | {job['title']} | "
                f"{job['company']} | {job['location']} | {job['source']} | {job['url']}"
            )
        return

    if args.command == "prompt":
        job = _get_job(args.id)
        if job is None:
            raise SystemExit(f"Job not found: {args.id}")
        print(format_ai_prompt_pack(job, profile))


if __name__ == "__main__":
    main()
