"""
weekly_gap_digest.py

Standalone script (NOT part of the interactive chat app) that emails the
coordinator a ranked summary of the most common recruiting gaps from the
last 7 days. Meant to be run on a schedule -- this app has no server
sitting around waiting to send things automatically, so something outside
Python has to trigger this periodically. On Windows, that's Task Scheduler
(see README.md for setup). Once this moves to Supabase, its built-in cron
feature would replace Task Scheduler as the trigger -- same underlying
query and email logic either way.

Run manually to test:
    python weekly_gap_digest.py
    python weekly_gap_digest.py --days 30    (a longer window)
"""

import argparse
import os
from pathlib import Path

import db_utils
import emailer
import job_tracking

DB_PATH = Path(os.environ.get("SMARTEE_DB_PATH") or (Path(__file__).parent / "smartee.db"))


def top_gaps(days: int, limit: int = 5) -> list:
    conn = db_utils.connect(DB_PATH)
    try:
        rows = conn.execute(
            """
            SELECT subject_needed, service_area, grade_level, format, COUNT(*) as request_count
            FROM recruitment_gaps
            WHERE created_at >= datetime('now', ?)
            GROUP BY subject_needed, service_area, grade_level, format
            ORDER BY request_count DESC
            LIMIT ?
            """,
            (f"-{days} days", limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Email the coordinator a ranked summary of recent recruiting gaps.")
    parser.add_argument("--days", type=int, default=7, help="How many days back to look (default 7)")
    parser.add_argument("--limit", type=int, default=5, help="How many top gaps to include (default 5)")
    args = parser.parse_args()

    gaps = top_gaps(args.days, args.limit)
    result = emailer.send_weekly_digest(gaps, args.days)
    print(result)

    # Record that this job actually ran, so "last weekly digest: X" can be
    # shown in the dashboard instead of nobody noticing if Task Scheduler
    # stops firing this. A send failure (e.g. email not configured) is
    # still a real run of the job -- recorded as such, with the error as
    # detail, rather than looking identical to the job never having fired.
    if "error" in result:
        job_tracking.record_job_run("weekly_gap_digest", status="error", detail=result["error"])
    else:
        job_tracking.record_job_run("weekly_gap_digest", status="success", detail=f"{len(gaps)} gap(s) found")
