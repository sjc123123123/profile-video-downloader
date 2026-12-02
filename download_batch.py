"""Bridge GUI scan records to the three-stage downloader."""

from __future__ import annotations

import sys
from pathlib import Path

from filter_core import normalize_cookie

sys.path.insert(0, str(Path(__file__).resolve().parent))
from profile_pipeline import download  # noqa: E402


def download_records(records: list[dict], folder: Path, profile: str, cookie: str,
                     scanned_count: int, progress=None,
                     enabled: dict[str, bool] | None = None,
                     prefer_original: bool = False) -> dict:
    items = []
    for record in records:
        items.append({"aweme_id": record["aweme_id"], "page_url": record["url"],
                      "variants": record["variants"],
                      "source_uri": record.get("source_uri"),
                      "tiktok_play_url": record["tiktok_play_url"]})
    return download(items, folder, profile, normalize_cookie(cookie), scanned_count,
                    progress=progress, direct_folder=True, enabled=enabled,
                    validate_playback=True, prefer_original=prefer_original)
