import os
from pathlib import Path
import traceback

from blitz_asset_studio.settings import settings_path


if __name__ == "__main__":
    local = Path(__file__).resolve().parent / ".local"
    profile = local / "launch-settings.json"
    if not os.environ.get("BLITZ_SETTINGS") and not settings_path().exists() and profile.is_file():
        os.environ["BLITZ_SETTINGS"] = str(profile)
    try:
        from blitz_asset_studio.desktop import main

        main()
    except Exception:
        local.mkdir(exist_ok=True)
        (local / "launch-error.log").write_text(traceback.format_exc(), encoding="utf-8")
        raise
