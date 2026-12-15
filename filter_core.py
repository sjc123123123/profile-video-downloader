"""Read Douyin metadata and evaluate playback variants without downloading media."""

from __future__ import annotations

import json
import re
import sys
import time
import requests
from pathlib import Path
from typing import Callable

PARSER_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PARSER_DIR))
from douyin_video_parser import DouyinVideoParser  # noqa: E402

TARGET = 100
MIN_DURATION = 10.0
MIN_BITRATE = 8_000_000
MIN_FPS = 24.0
ASPECT = 16 / 9
FILTER_NAMES = ("时长≥10秒", "16:9或9:16", "分辨率≥1080p", "码率≥8Mbps", "帧率≥24fps")
DEFAULT_FILTERS = {name: name != "码率≥8Mbps" for name in FILTER_NAMES}


def number(value: object) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def checks(duration: float, width: int, height: int, bitrate: int, fps: float) -> dict[str, bool]:
    dimensions = width > 0 and height > 0
    ratio = dimensions and abs(max(width, height) / min(width, height) - ASPECT) <= ASPECT * .01
    return {
        "时长≥10秒": duration >= MIN_DURATION,
        "16:9或9:16": bool(ratio),
        "分辨率≥1080p": dimensions and min(width, height) >= 1080 and max(width, height) >= 1920,
        "码率≥8Mbps": bitrate >= MIN_BITRATE,
        "帧率≥24fps": fps >= MIN_FPS,
    }


def evaluate(aweme: dict, enabled: dict[str, bool] | None = None) -> dict:
    enabled = DEFAULT_FILTERS if enabled is None else enabled
    video_id = str(aweme.get("aweme_id") or "")
    video = aweme.get("video") or {}
    duration = number(video.get("duration") or aweme.get("duration")) / 1000
    variants = []
    if not aweme.get("images"):
        for item in video.get("bit_rate") or []:
            addr = item.get("play_addr") or {}
            urls = addr.get("url_list") or []
            width = int(number(addr.get("width") or video.get("width")))
            height = int(number(addr.get("height") or video.get("height")))
            bitrate = int(number(item.get("bit_rate")))
            fps = number(item.get("FPS") or item.get("fps"))
            if not urls:
                continue
            result = checks(duration, width, height, bitrate, fps)
            variants.append({"url": urls[0], "duration": duration, "width": width, "height": height,
                             "bitrate": bitrate, "fps": fps, "checks": result,
                             "data_size": int(number(addr.get("data_size"))),
                             "qualified": all(passed for name, passed in result.items() if enabled.get(name, False))})
    qualified = [v for v in variants if v["qualified"]]
    ranked = qualified or sorted(variants, key=lambda v: (sum(passed for name, passed in v["checks"].items()
                                                          if enabled.get(name, False)),
                                                         v["width"] * v["height"], v["bitrate"]), reverse=True)
    best = max(qualified, key=lambda v: (v["width"] * v["height"], v["bitrate"])) if qualified else (ranked[0] if ranked else None)
    play_urls = (video.get("play_addr") or {}).get("url_list") or []
    sec_uid = (aweme.get("author") or {}).get("sec_uid") or ""
    return {"aweme_id": video_id, "url": f"https://www.douyin.com/video/{video_id}",
            "profile_url": f"https://www.douyin.com/user/{sec_uid}" if sec_uid else "",
            "description": aweme.get("desc") or "", "qualified": bool(qualified),
            "best": best, "variants": sorted(qualified, key=lambda v: (v["width"] * v["height"], v["bitrate"]), reverse=True),
            "tiktok_play_url": play_urls[-1] if play_urls else None,
            "source_uri": (video.get("play_addr") or {}).get("uri") or
                          next(((item.get("play_addr") or {}).get("uri") for item in video.get("bit_rate") or []
                                if (item.get("play_addr") or {}).get("uri")), ""),
            "variant_count": len(variants),
            "reason": "符合全部条件" if qualified else (
                "图文作品或没有可用视频档位" if not variants else
                "、".join(name for name, passed in best["checks"].items()
                         if enabled.get(name, False) and not passed) + "未达标")}


def create_parser(cookie: str) -> DouyinVideoParser:
    if not cookie.strip():
        raise ValueError("请输入 Cookie")
    cookie = normalize_cookie(cookie)
    parser = DouyinVideoParser()
    parser.set_cookie(cookie)
    if parser.abogus is None:
        raise RuntimeError("缺少 A-Bogus 依赖，请安装 douyin_parse 项目的依赖")
    return parser


def normalize_cookie(raw: str) -> str:
    """Accept a Cookie header or a browser export with a cookies array."""
    raw = raw.strip().lstrip("\ufeff")
    if not raw.startswith(("{", "[")):
        return raw
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("Cookie JSON 格式无效") from exc
    records = parsed.get("cookies", []) if isinstance(parsed, dict) else parsed
    if not isinstance(records, list):
        raise ValueError("Cookie JSON 缺少 cookies 列表")
    selected = {}
    for item in sorted(records, key=lambda c: c.get("domain") == "www.douyin.com" if isinstance(c, dict) else False):
        if not isinstance(item, dict) or item.get("domain") not in (".douyin.com", "www.douyin.com"):
            continue
        if item.get("expires") and number(item["expires"]) <= time.time():
            continue
        name, value = item.get("name"), item.get("value")
        if name and value:
            selected[name] = value
    if not selected:
        raise ValueError("Cookie JSON 中没有可用的抖音 Cookie")
    return "; ".join(f"{name}={value}" for name, value in selected.items())


def scan_profile(profile: str, cookie: str, progress: Callable[[str], None] | None = None,
                 target: int = TARGET, max_pages: int = 100,
                 enabled: dict[str, bool] | None = None) -> tuple[list[dict], dict]:
    parser = create_parser(cookie)
    uid = parser.get_sec_uid(profile)
    if not uid:
        raise ValueError("请输入 https://www.douyin.com/user/... 格式的主页链接")
    headers = parser._build_headers("https://www.douyin.com/")
    api = "https://www.douyin.com/aweme/v1/web/aweme/post/"
    cursor = 0
    seen = set()
    matches = []
    status = {"pages": 0, "seen": 0, "reason": ""}
    for page in range(1, max_pages + 1):
        params = parser.BASE_PARAMS.copy()
        params.update({"sec_user_id": uid, "max_cursor": str(cursor), "count": "20",
                       "locate_query": "false", "show_live_replay_strategy": "1",
                       "need_time_list": "1", "time_list_query": "0", "whale_cut_token": "",
                       "cut_version": "1", "publish_video_strategy_type": "2"})
        parser._apply_argus_context(params, headers)
        data = parser._request_json(api, params, headers)
        if not data:
            status["reason"] = "主页接口失败，Cookie 可能过期或接口签名失效"
            break
        status["pages"] = page
        awemes = data.get("aweme_list") or []
        for aweme in awemes:
            video_id = str(aweme.get("aweme_id") or "")
            if not video_id or video_id in seen:
                continue
            seen.add(video_id)
            record = evaluate(aweme, enabled)
            if record["qualified"]:
                matches.append(record)
                if len(matches) >= target:
                    break
        status["seen"] = len(seen)
        if progress:
            progress(f"第 {page} 页：已检查 {len(seen)} 条作品，符合 {len(matches)} 条")
        if len(matches) >= target:
            status["reason"] = f"已找到 {target} 条"
            break
        next_cursor = data.get("max_cursor")
        if not data.get("has_more") or not awemes or next_cursor is None or str(next_cursor) == str(cursor):
            status["reason"] = "主页已扫描完"
            break
        cursor = next_cursor
    else:
        status["reason"] = "已达到最大扫描页数"
    return matches, status


def check_video(url: str, cookie: str, enabled: dict[str, bool] | None = None) -> dict:
    parser = create_parser(cookie)
    video_id = parser.get_video_id(url)
    if not video_id or not re.fullmatch(r"\d{15,}", video_id):
        raise ValueError("无法从链接识别作品 ID")
    data = parser.get_aweme_detail(video_id, original_url=url)
    if data and data.get("aweme_detail"):
        return evaluate(data["aweme_detail"], enabled)
    # Fallback inspired by ucmao/media-parser: mobile feed can return an aweme
    # when the desktop detail endpoint responds with an empty body.
    try:
        response = requests.get(
            "https://api5-normal-c-hl.amemv.com/aweme/v1/feed/",
            params={"aweme_id": video_id, "aid": "6383"},
            headers={"User-Agent": "Aweme 18.9.0 rv:189034 (iPhone; iOS 13.3.1; zh_CN) Cronet"},
            timeout=15,
        )
        response.raise_for_status()
        aweme = next((item for item in (response.json().get("aweme_list") or [])
                      if str(item.get("aweme_id")) == video_id), None)
        if aweme:
            return evaluate(aweme, enabled)
        fallback_error = "移动 Feed 未返回目标作品"
    except Exception as exc:
        fallback_error = f"移动 Feed {type(exc).__name__}: {exc}"
    raise RuntimeError(f"获取作品详情失败：{fallback_error}")
