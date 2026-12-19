import os
import sys
import traceback
from datetime import datetime, timezone

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
if PROJECT_DIR not in sys.path:
    sys.path.insert(0, PROJECT_DIR)

from jobscout import paths
from jobscout.db import init_db, seed_profiles
from jobscout.ui.main_window import launch


def main():
    try:
        init_db()
        seed_profiles()
        launch()
    except Exception:
        log_path = paths.get_error_log_path()
        with open(log_path, "a", encoding="utf-8") as log_file:
            timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            log_file.write(f"[{timestamp}]\n")
            log_file.write(traceback.format_exc())
            log_file.write("\n")
        raise


if __name__ == "__main__":
    main()
