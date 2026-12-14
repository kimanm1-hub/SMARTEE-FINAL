"""
daily_backup.py

Standalone script (NOT part of the interactive apps) that takes a backup
of smartee.db. Until now, the only automatic backup trigger was the
coordinator dashboard being opened -- if it goes unopened for a while,
backups silently stop. Same pattern as weekly_gap_digest.py: meant to be
run on a real schedule via Windows Task Scheduler (see README.md), so
backups happen daily whether or not anyone opens the dashboard that day.

Run manually to test:
    python daily_backup.py
"""

import backup

if __name__ == "__main__":
    result = backup.backup_now(reason="scheduled")
    print(result)
