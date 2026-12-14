"""
launch_all.py

Starts all three Streamlit apps (app.py, coordinator_dashboard.py,
tutor_portal.py) at once, each on its own fixed port, so a demo doesn't
need three separate terminals hand-started one at a time while someone's
watching. Prints each app's URL up front so you know exactly where to
click, and `--open` additionally opens all three in your default browser
automatically.

Each app keeps running in this same terminal window (Streamlit's normal
behavior) -- press Ctrl+C once to stop all three together.

Run with:
    python launch_all.py
    python launch_all.py --open
"""

import argparse
import subprocess
import sys
import time
import webbrowser
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent

APPS = [
    ("app.py", 8501, "Smartee (parent chat)"),
    ("coordinator_dashboard.py", 8502, "Coordinator Dashboard"),
    ("tutor_portal.py", 8503, "Tutor Portal"),
]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open", action="store_true", help="Also open each app in your default browser.")
    args = parser.parse_args()

    processes = []
    print("Starting all three Smartee Spots apps...\n")
    for filename, port, label in APPS:
        script_path = PROJECT_ROOT / filename
        if not script_path.exists():
            print(f"Skipping {label} -- {filename} not found at {script_path}.")
            continue
        proc = subprocess.Popen(
            [
                sys.executable, "-m", "streamlit", "run", str(script_path),
                "--server.port", str(port),
                "--server.headless", "true",
            ],
            cwd=str(PROJECT_ROOT),
        )
        processes.append((proc, label, port))
        print(f"  {label:<24} -> http://localhost:{port}")

    if not processes:
        print("Nothing started -- no app files were found.")
        return 1

    print("\nGive each app a few seconds to finish starting before clicking in.")
    print("Press Ctrl+C here to stop all three.\n")

    if args.open:
        time.sleep(3)  # give Streamlit a moment to bind its ports first
        for _, _, port in processes:
            webbrowser.open(f"http://localhost:{port}")

    try:
        for proc, _, _ in processes:
            proc.wait()
        return 0
    except KeyboardInterrupt:
        print("\nStopping all three apps...")
        for proc, label, _ in processes:
            proc.terminate()
        for proc, label, _ in processes:
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        print("Stopped.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
