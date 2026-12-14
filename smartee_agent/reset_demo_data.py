"""
reset_demo_data.py

Resets smartee.db to a clean, realistic demo state -- for use BEFORE a
demo, not during development. Every time you actually use the three apps
(creating requests, confirming bookings, cancelling things to test
features), it mutates the real database, so whatever you last left it in
is what the next person sees. Before showing this to someone, run this
once to start from a known-good state instead of whatever's left over
from your own testing.

What it does:
    1. Deletes the current smartee.db (and its -wal/-shm files, backups/,
       and any leftover access-code export files) and rebuilds it fresh
       from the tutor workbook via migrate_to_sqlite.migrate() -- the
       same real migration function the app itself uses, not a
       hand-rolled shortcut.
    2. Seeds a HANDFUL of realistic actions on top of the fresh demo data
       (a couple of confirmed bookings with logged sessions, one
       cancelled request) through the real bookings.py functions -- the
       exact same code path a coordinator clicking through the dashboard
       would hit -- so the dashboard's stickiness report, the audit log,
       and the tutor portal aren't just empty/blank the first time
       someone opens them.
    3. Regenerates ONE tutor's access code and prints it in plain text,
       so there's a guaranteed-known code to log into the tutor portal
       with on the spot, without having to dig through a timestamped
       new_tutor_access_codes_*.txt file.

This is destructive to whatever's currently in smartee.db. It asks for
confirmation before doing anything, unless you pass --yes.

Run with:
    python reset_demo_data.py
    python reset_demo_data.py --yes      (skip the confirmation prompt)
"""

import argparse
import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent
DB_PATH = PROJECT_ROOT / "smartee.db"
BACKUP_DIR = PROJECT_ROOT / "backups"


def _clean_slate() -> None:
    for suffix in ("", "-wal", "-shm"):
        f = Path(str(DB_PATH) + suffix)
        if f.exists():
            f.unlink()
    if BACKUP_DIR.exists():
        shutil.rmtree(BACKUP_DIR)
    for f in list(PROJECT_ROOT.glob("new_tutor_access_codes_*.txt")) + [PROJECT_ROOT / "DEMO_TUTOR_ACCESS_CODES.txt"]:
        if f.exists():
            f.unlink()
    for cache_dir in (PROJECT_ROOT / "__pycache__", PROJECT_ROOT / "tests" / "__pycache__", PROJECT_ROOT / ".pytest_cache"):
        if cache_dir.exists():
            shutil.rmtree(cache_dir)


def _seed_realistic_demo_state() -> dict:
    """Runs AFTER the fresh migration. Imported here (not at module level)
    so these modules pick up the freshly-created DB_PATH rather than
    whatever was cached from before the reset."""
    import sqlite3

    import bookings
    import matching_engine

    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    needs = [dict(r) for r in conn.execute(
        "SELECT * FROM client_needs WHERE status = 'Unfilled' ORDER BY need_id LIMIT 4"
    ).fetchall()]
    tutors = [dict(r) for r in conn.execute("SELECT * FROM tutors WHERE status = 'Active' ORDER BY tutor_id").fetchall()]
    conn.close()

    if len(needs) < 3 or len(tutors) < 2:
        return {"warning": "Not enough demo rows to seed from -- skipping seeding, migration data is still fine as-is."}

    def best_tutor_for(need, avoid=()):
        """The engine's own top Strong Fit for this request (never a hand-picked
        pairing), skipping tutors already used so the demo shows variety."""
        results = matching_engine.find_matches_for_need(need, tutors)
        strong = [r for r in results if r.fit_category == matching_engine.STRONG]
        for r in strong:
            if r.tutor_id not in avoid:
                return r.tutor_id, r.tutor_name
        return (strong[0].tutor_id, strong[0].tutor_name) if strong else (None, None)

    summary = {"bookings": [], "sessions": 0, "cancelled": None, "demo_access_code": None}

    # Two confirmed bookings, one of them with a couple of logged sessions
    # (so the stickiness report and tutor portal have something real to
    # show) -- notify_parent=False so this doesn't send a real email
    # during a silent reset. The families/students here are fictional demo
    # data; the tutors are the real roster, chosen by the matching engine.
    t1_id, t1_name = best_tutor_for(needs[0])
    b1 = bookings.create_booking(need_id=needs[0]["need_id"], tutor_id=t1_id, start_date="2026-09-01", notes="Seeded for demo.", notify_parent=False) if t1_id else {}
    if "booking_id" in b1:
        summary["bookings"].append({"need_id": needs[0]["need_id"], "tutor_id": t1_id, "tutor_name": t1_name, "booking_id": b1["booking_id"]})
        bookings.log_session(b1["booking_id"], "2026-09-08", logged_by="coordinator", parent_paid=True, tutor_paid=True)
        bookings.log_session(b1["booking_id"], "2026-09-15", logged_by="tutor", parent_paid=True, tutor_paid=False, notes="Great progress this week.")
        summary["sessions"] += 2

    t2_id, t2_name = best_tutor_for(needs[1], avoid=(t1_id,))
    b2 = bookings.create_booking(need_id=needs[1]["need_id"], tutor_id=t2_id, start_date="2026-09-10", notes="Seeded for demo.", notify_parent=False) if t2_id else {}
    if "booking_id" in b2:
        summary["bookings"].append({"need_id": needs[1]["need_id"], "tutor_id": t2_id, "tutor_name": t2_name, "booking_id": b2["booking_id"]})

    # One cancelled request, so the audit log has a real
    # coordinator-initiated cancellation to show alongside the bookings.
    cancel_result = bookings.cancel_need(needs[2]["need_id"])
    if cancel_result.get("status") == "cancelled":
        summary["cancelled"] = needs[2]["need_id"]

    # A guaranteed-known tutor portal login for the demo: the tutor who
    # already has a booking with logged sessions, so the portal isn't empty.
    if summary["bookings"]:
        demo_tutor_id, demo_tutor_name = summary["bookings"][0]["tutor_id"], summary["bookings"][0]["tutor_name"]
        code_result = bookings.regenerate_tutor_access_code(demo_tutor_id)
        summary["demo_access_code"] = {"tutor_id": demo_tutor_id, "tutor_name": demo_tutor_name, "access_code": code_result["access_code"]}

    return summary


def _write_demo_codes_file(demo: dict | None) -> Path | None:
    """Turns the migration's timestamped new_tutor_access_codes_*.txt into
    DEMO_TUTOR_ACCESS_CODES.txt, with each tutor's NAME next to their code
    and the demo tutor's code corrected: the seeding step regenerates that
    one tutor's code AFTER the migration wrote its file, so the file's
    original entry for them would otherwise be stale and not log in."""
    import sqlite3

    exports = sorted(PROJECT_ROOT.glob("new_tutor_access_codes_*.txt"))
    if not exports:
        return None
    codes = {}
    for line in exports[-1].read_text().splitlines():
        if ":" in line and line.split(":", 1)[0].startswith("T"):
            tid, code = (x.strip() for x in line.split(":", 1))
            codes[tid] = code
    if demo:
        codes[demo["tutor_id"]] = demo["access_code"]

    conn = sqlite3.connect(DB_PATH)
    names = dict(conn.execute("SELECT tutor_id, name FROM tutors").fetchall())
    conn.close()

    out = PROJECT_ROOT / "DEMO_TUTOR_ACCESS_CODES.txt"
    with open(out, "w") as f:
        f.write("Tutor portal access codes for the LOCAL DEMO -- plaintext, so keep this file private\n")
        f.write("and delete it before sharing the project folder. Real codes would be handed to each\n")
        f.write("tutor individually (they are hashed in the database).\n\n")
        for tid in sorted(codes):
            f.write(f"{tid}  {names.get(tid, '?'):<22} {codes[tid]}\n")
    for e in exports:
        e.unlink()
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--yes", action="store_true", help="Skip the confirmation prompt.")
    args = parser.parse_args()

    print(f"This will DELETE the current database at {DB_PATH} and rebuild it fresh.")
    print("Any real requests/bookings/sessions currently in it will be lost.")
    if not args.yes:
        answer = input("Type 'reset' to continue, anything else to cancel: ").strip().lower()
        if answer != "reset":
            print("Cancelled -- nothing was changed.")
            return 1

    _clean_slate()
    print("Cleared old database and backups.")

    import migrate_to_sqlite
    migrate_to_sqlite.migrate(migrate_to_sqlite.DEFAULT_WORKBOOK, DB_PATH)

    summary = _seed_realistic_demo_state()
    codes_file = _write_demo_codes_file(summary.get("demo_access_code"))
    if "warning" in summary or not summary.get("demo_access_code"):
        print(summary.get("warning", "Seeding produced no bookings -- migration data is still fine as-is."))
    else:
        print(f"Seeded {len(summary['bookings'])} confirmed booking(s), {summary['sessions']} logged session(s), "
              f"and 1 cancelled request ({summary['cancelled']}).")
        demo = summary["demo_access_code"]
        print()
        print("=" * 60)
        print(f"Demo tutor portal login -- {demo['tutor_name']} ({demo['tutor_id']}):")
        print(f"    Access code: {demo['access_code']}")
        print("=" * 60)
        print("(This is the ONLY place this code is shown -- it's hashed in the")
        print(" database from here on, same as every other tutor's code.)")

    if codes_file:
        print(f"\nAll 16 tutors' portal codes (with names) are in {codes_file.name}.")
    print()
    print("Database reset complete. Ready for a clean demo.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
