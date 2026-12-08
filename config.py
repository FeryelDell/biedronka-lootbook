import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

DEFAULT_AVATARS = ["🐞", "🍓", "🌿", "🍊"]
DEFAULT_ACCENTS = ["#FEF08A", "#FBCFE8", "#BBF7D0", "#BAE6FD"]

DEMO_PROFILES: dict[str, dict] = {
    "alex": {
        "id": "alex",
        "label": "Alex (Demo)",
        "avatar": "🐞",
        "accent": "#FEF08A",
        "csv_path": BASE_DIR / "demo_data" / "demo_alex.csv",
    },
    "sam": {
        "id": "sam",
        "label": "Sam (Demo)",
        "avatar": "🍓",
        "accent": "#FBCFE8",
        "csv_path": BASE_DIR / "demo_data" / "demo_sam.csv",
    },
}


def load_real_profiles() -> dict[str, dict]:
    """Reads user profiles dynamically from local .env (never hardcoded in git)."""
    raw_ids = os.getenv("BIEDRONKA_PROFILES", "").strip()
    profile_ids = [p.strip().lower() for p in raw_ids.split(",") if p.strip()]
    profiles: dict[str, dict] = {}

    for idx, pid in enumerate(profile_ids):
        prefix = f"PROFILE_{pid.upper()}"
        default_dir = "biedronka_export" if idx == 0 else f"biedronka_export_{pid}"
        default_session = "session.json" if idx == 0 else f"session_{pid}.json"

        work_dir = BASE_DIR / os.getenv(f"{prefix}_DIR", default_dir).strip()
        session_file = BASE_DIR / os.getenv(f"{prefix}_SESSION", default_session).strip()

        profiles[pid] = {
            "id": pid,
            "label": os.getenv(f"{prefix}_LABEL", pid.title()).strip(),
            "avatar": os.getenv(f"{prefix}_AVATAR", DEFAULT_AVATARS[idx % len(DEFAULT_AVATARS)]).strip(),
            "accent": os.getenv(f"{prefix}_ACCENT", DEFAULT_ACCENTS[idx % len(DEFAULT_ACCENTS)]).strip(),
            "email_env": f"{prefix}_EMAIL",
            "password_env": f"{prefix}_PASSWORD",
            "work_dir": work_dir,
            "session_file": session_file,
            "csv_path": work_dir / "biedronka_items_ocr.csv",
        }

    return profiles