import json
import os
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
APP_DIR_NAME = "JobScout"


class ConfigError(Exception):
    pass


def get_data_dir() -> Path:
    if getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA")
        if base:
            data_dir = Path(base) / APP_DIR_NAME
        else:
            data_dir = Path.home() / "AppData" / "Local" / APP_DIR_NAME
    else:
        data_dir = PROJECT_DIR / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_db_path() -> Path:
    return get_data_dir() / "jobscout.db"


def get_config_path() -> Path:
    return get_data_dir() / "config.json"


def get_error_log_path() -> Path:
    return get_data_dir() / "jobscout_errors.log"


def load_config() -> dict:
    path = get_config_path()
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_config(data: dict) -> None:
    if not isinstance(data, dict):
        raise ConfigError("Config must be a JSON object.")
    path = get_config_path()
    temp_path = path.with_suffix(path.suffix + ".tmp")
    try:
        with open(temp_path, "w", encoding="utf-8") as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.write("\n")
        os.replace(temp_path, path)
    except OSError as exc:
        try:
            if temp_path.exists():
                temp_path.unlink()
        except OSError:
            pass
        raise ConfigError(f"Could not save config: {exc}") from None
