"""TikTok video/profile extraction via yt-dlp, with local file validation."""
from __future__ import annotations

import re
from pathlib import Path

import yt_dlp

from filter_core import DEFAULT_FILTERS, checks
from profile_pipeline import probe, qualifies, verify_playable


def _options(cookie: str = "") -> dict:
    options = {"quiet": True, "no_warnings": True, "noplaylist": True,
               "socket_timeout": 20, "retries": 2}
    if cookie.strip():
        options["http_headers"] = {"Cookie": cookie.strip()}
    return options


def check_video(url: str, cookie: str = "", enabled: dict[str, bool] | None = None) -> dict:
    if "tiktok.com/" not in url and "vt.tiktok.com/" not in url:
        raise ValueError("请输入 TikTok 视频链接")
    with yt_dlp.YoutubeDL(_options(cookie)) as ydl:
        info = ydl.extract_info(url, download=False)
    if not info or info.get("_type") == "playlist":
        raise ValueError("链接没有返回单个视频")
    duration = float(info.get("duration") or 0)
    variants = []
    for fmt in info.get("formats") or []:
        if fmt.get("ext") != "mp4" or not fmt.get("url"):
            continue
        width, height = int(fmt.get("width") or 0), int(fmt.get("height") or 0)
        bitrate = int(float(fmt.get("tbr") or 0) * 1000)
        fps = float(fmt.get("fps") or info.get("fps") or 0)
        passed = checks(duration, width, height, bitrate, fps)
        # TikTok formats often omit fps; verify it from the downloaded file.
        if not fps:
            passed["帧率≥24fps"] = True
        variants.append({"format_id": fmt["format_id"], "url": fmt["url"],
                         "duration": duration, "width": width, "height": height,
                         "bitrate": bitrate, "fps": fps, "checks": passed,
                         "qualified": all(ok for name, ok in passed.items()
                                          if (enabled or DEFAULT_FILTERS).get(name, False))})
    variants.sort(key=lambda x: (x["width"] * x["height"], x["bitrate"]), reverse=True)
    qualified = [v for v in variants if v["qualified"]]
    identifier = str(info.get("id") or "")
    return {"aweme_id": identifier, "url": info.get("webpage_url") or url,
            "profile_url": info.get("uploader_url") or "", "description": info.get("description") or info.get("title") or "",
            "qualified": bool(qualified), "best": qualified[0] if qualified else (variants[0] if variants else None),
            "variants": qualified, "reason": "符合全部条件" if qualified else "没有符合筛选条件的 MP4 档位",
            "platform": "TikTok"}


def scan_profile(url: str, cookie: str = "", progress=None, target: int = 100,
                 enabled: dict[str, bool] | None = None) -> tuple[list[dict], dict]:
    if not re.search(r"tiktok\.com/@[^/?#]+", url):
        raise ValueError("请输入 TikTok @用户名主页链接")
    options = _options(cookie)
    options.update({"extract_flat": "in_playlist", "playlistend": min(max(target * 5, 30), 2000)})
    with yt_dlp.YoutubeDL(options) as ydl:
        listing = ydl.extract_info(url, download=False)
    entries = (listing or {}).get("entries") or []
    matches, seen = [], 0
    for entry in entries:
        if len(matches) >= target:
            break
        video_url = (entry or {}).get("url")
        if not video_url:
            continue
        seen += 1
        try:
            record = check_video(video_url, cookie, enabled)
            if record["qualified"]:
                matches.append(record)
        except Exception as exc:
            if progress:
                progress(f"TikTok 第 {seen} 条检测失败：{type(exc).__name__}")
        if progress:
            progress(f"TikTok 已检查 {seen} 条，符合 {len(matches)} 条")
    return matches, {"pages": 1 if seen else 0, "seen": seen,
                     "reason": f"已找到 {target} 条" if len(matches) >= target else "已扫描可获取的作品"}


def download_records(records: list[dict], folder: Path, cookie: str = "", progress=None,
                     enabled: dict[str, bool] | None = None) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    stats = {"downloaded": 0, "skipped": 0, "failed": 0, "results": []}
    for index, record in enumerate(records, 1):
        identifier = record["aweme_id"]
        title = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (record.get("description") or "").splitlines()[0].strip())[:80].rstrip(" .")
        target = folder / f"{title + '_' if title else ''}{identifier}.mp4"
        method, status, message = "yt-dlp", "失败", ""
        if target.exists():
            try:
                if qualifies(*probe(target), enabled=enabled):
                    verify_playable(target)
                    status = "已存在"
                    stats["skipped"] += 1
            except Exception:
                pass
        if status == "失败":
            for variant in record["variants"]:
                temp = folder / f"{identifier}.download.mp4"
                try:
                    options = _options(cookie)
                    options.update({"format": variant["format_id"], "outtmpl": str(temp),
                                    "overwrites": True})
                    with yt_dlp.YoutubeDL(options) as ydl:
                        ydl.download([record["url"]])
                    if not qualifies(*probe(temp), enabled=enabled):
                        raise ValueError("下载后的文件不符合筛选条件")
                    verify_playable(temp)
                    temp.replace(target)
                    status = "下载成功"
                    stats["downloaded"] += 1
                    break
                except Exception as exc:
                    message = f"{type(exc).__name__}: {exc}"
                    temp.unlink(missing_ok=True)
        if status == "失败":
            stats["failed"] += 1
        stats["results"].append({"aweme_id": identifier, "status": status,
                                  "method": method if status != "失败" else "", "path": str(target),
                                  "message": message})
        if progress:
            progress(f"[{index}/{len(records)}] TikTok {identifier}：{status}{'；' + message if message else ''}")
    return stats
