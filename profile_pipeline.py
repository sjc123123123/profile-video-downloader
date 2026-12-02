"""Select qualified Douyin profile videos, then optionally download with fallbacks."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from douyin_video_parser import DouyinVideoParser  # noqa: E402

MIN_DURATION = 10.0
MIN_BITRATE = 8_000_000
MIN_FPS = 24.0
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36"
FFPROBE = Path(getattr(sys, "_MEIPASS", "")) / "ffprobe.exe" if getattr(sys, "frozen", False) else None
FFMPEG = Path(getattr(sys, "_MEIPASS", "")) / "ffmpeg.exe" if getattr(sys, "frozen", False) else None


class PlaybackError(ValueError):
    """视频文件可读取元数据，但不能完整解码或使用不兼容的编码。"""


def qualifies(duration: float, width: int, height: int, bitrate: int, fps: float,
              enabled: dict[str, bool] | None = None) -> bool:
    if enabled is None:
        enabled = {name: True for name in ("时长≥10秒", "16:9或9:16", "分辨率≥1080p",
                                           "码率≥8Mbps", "帧率≥24fps")}
    ratio = width > 0 and height > 0 and abs(max(width, height) / min(width, height) - 16 / 9) <= (16 / 9) * .01
    conditions = {"时长≥10秒": duration >= MIN_DURATION, "16:9或9:16": ratio,
                  "分辨率≥1080p": width >= 1080 and height >= 1080 and max(width, height) >= 1920,
                  "码率≥8Mbps": bitrate >= MIN_BITRATE, "帧率≥24fps": fps >= MIN_FPS}
    return all(passed for name, passed in conditions.items() if enabled.get(name, False))


def as_int(value: object) -> int:
    try:
        return int(value or 0)
    except (ValueError, TypeError):
        return 0


def candidates(aweme: dict) -> list[dict]:
    video = aweme.get("video") or {}
    duration = as_int(video.get("duration") or aweme.get("duration")) / 1000
    result = []
    for variant in video.get("bit_rate") or []:
        addr = variant.get("play_addr") or {}
        urls = addr.get("url_list") or []
        width = as_int(addr.get("width") or video.get("width"))
        height = as_int(addr.get("height") or video.get("height"))
        bitrate = as_int(variant.get("bit_rate"))
        fps = float(variant.get("FPS") or variant.get("fps") or 0)
        if urls and qualifies(duration, width, height, bitrate, fps):
            result.append({"url": urls[0], "width": width, "height": height,
                           "bitrate": bitrate, "fps": fps, "duration": duration})
    return sorted(result, key=lambda item: (item["width"] * item["height"], item["bitrate"]), reverse=True)


def collect(parser: DouyinVideoParser, profile: str, target: int, max_pages: int, page_size: int) -> tuple[list[dict], dict]:
    uid = parser.get_sec_uid(profile)
    if not uid:
        raise ValueError("无效的抖音用户主页链接")
    headers = parser._build_headers("https://www.douyin.com/")
    cursor = 0
    seen = set()
    selected = []
    stats = {"pages": 0, "seen": 0, "qualified": 0, "has_more": None, "stopped": ""}
    api = "https://www.douyin.com/aweme/v1/web/aweme/post/"
    for page in range(1, max_pages + 1):
        params = parser.BASE_PARAMS.copy()
        params.update({"sec_user_id": uid, "max_cursor": str(cursor), "count": str(page_size),
                       "locate_query": "false", "show_live_replay_strategy": "1",
                       "need_time_list": "1", "time_list_query": "0", "whale_cut_token": "",
                       "cut_version": "1", "publish_video_strategy_type": "2"})
        parser._apply_argus_context(params, headers)
        data = parser._request_json(api, params, headers)
        if not data:
            stats["stopped"] = "接口请求失败或需要更新 Cookie/签名"
            break
        stats["pages"] = page
        awemes = data.get("aweme_list") or []
        for aweme in awemes:
            video_id = str(aweme.get("aweme_id") or "")
            if not video_id or video_id in seen:
                continue
            seen.add(video_id)
            variants = candidates(aweme)
            if not variants:
                continue
            video = aweme.get("video") or {}
            play_urls = (video.get("play_addr") or {}).get("url_list") or []
            selected.append({"aweme_id": video_id, "page_url": f"https://www.douyin.com/video/{video_id}",
                             "description": aweme.get("desc") or "", "variants": variants,
                             "tiktok_play_url": play_urls[-1] if play_urls else None})
            if len(selected) >= target:
                break
        stats.update(seen=len(seen), qualified=len(selected), has_more=bool(data.get("has_more")))
        print(f"第 {page} 页：已检查 {len(seen)} 条，合格 {len(selected)} 条", flush=True)
        if len(selected) >= target:
            stats["stopped"] = "达到目标数量"
            break
        new_cursor = data.get("max_cursor")
        if not data.get("has_more") or not awemes or new_cursor is None or str(new_cursor) == str(cursor):
            stats["stopped"] = "主页作品已遍历或翻页停止"
            break
        cursor = new_cursor
    else:
        stats["stopped"] = "达到最大扫描页数"
    return selected, stats


def stream_to(url: str, target: Path, referer: str = "https://www.douyin.com/") -> None:
    # 读取超时从 90 秒收紧到 30 秒：卡住的连接更快失败，避免整体“看起来卡死”。
    with requests.get(url, headers={"User-Agent": UA, "Referer": referer}, stream=True,
                      timeout=(15, 30), allow_redirects=True) as response:
        response.raise_for_status()
        written = 0
        with target.open("wb") as output:
            for chunk in response.iter_content(1024 * 1024):
                if chunk:
                    output.write(chunk)
                    written += len(chunk)
        expected = response.headers.get("Content-Length")
        if expected and written != int(expected):
            raise ValueError(f"下载不完整：收到 {written} 字节，应为 {expected} 字节")
    if target.stat().st_size == 0:
        raise ValueError("返回空文件")


def probe_original(parser: DouyinVideoParser, uri: str, need_cookie: bool = False) -> tuple[str, int] | None:
    """探测平台原画播放端点；只读取响应头和 Range 首字节。"""
    if not uri or parser.abogus is None:
        return None
    params = parser.BASE_PARAMS.copy()
    params.update({"video_id": uri, "ratio": "default", "line": "0", "is_play_url": "1",
                   "watermark": "0", "source": "PackSourceEnum_PUBLISH"})
    if need_cookie:
        params["ss_is_p_v_ss"] = "1"
    headers = parser._build_headers()
    parser._apply_argus_context(params, headers)
    headers["Range"] = "bytes=0-0"
    signed = parser._sign_abogus_url("https://www.douyin.com/aweme/v1/play/", params)
    if not signed:
        return None
    with requests.get(signed, headers=headers, stream=True, timeout=(10, 20), allow_redirects=True) as response:
        if response.status_code not in (200, 206) or not response.headers.get("Content-Type", "").lower().startswith("video/"):
            return None
        content_range = response.headers.get("Content-Range", "")
        raw_size = content_range.rsplit("/", 1)[-1] if "/" in content_range else response.headers.get("Content-Length", "0")
        try:
            size = int(raw_size)
        except ValueError:
            return None
        return (response.url, size) if size > 0 else None


def probe(path: Path) -> tuple[float, int, int, int, float]:
    completed = subprocess.run([str(FFPROBE) if FFPROBE and FFPROBE.is_file() else "ffprobe",
                                "-v", "error", "-show_streams", "-show_format",
                                "-of", "json", str(path)], capture_output=True, text=True, check=True,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    data = json.loads(completed.stdout)
    video = next(stream for stream in data["streams"] if stream["codec_type"] == "video")
    rate = video.get("avg_frame_rate") or video.get("r_frame_rate") or "0/1"
    numerator, denominator = (rate.split("/") + ["1"])[:2]
    fps = float(numerator) / float(denominator) if float(denominator) else 0
    fmt = data.get("format") or {}
    return (float(fmt.get("duration") or video.get("duration") or 0),
            as_int(video.get("width")), as_int(video.get("height")),
            as_int(fmt.get("bit_rate") or video.get("bit_rate")), fps)


def verify_playable(path: Path, timeout: float = 120) -> None:
    """完整解码视频与音频，捕获仅靠 ffprobe 元数据无法发现的损坏。

    timeout 防止个别文件让 ffmpeg 无限挂起，导致整个下载线程卡死。
    """
    ffmpeg = str(FFMPEG) if FFMPEG and FFMPEG.is_file() else shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("缺少 ffmpeg，无法校验视频是否可完整播放")
    try:
        metadata = subprocess.run([str(FFPROBE) if FFPROBE and FFPROBE.is_file() else "ffprobe",
                                   "-v", "error", "-show_entries", "stream=codec_name,codec_type",
                                   "-of", "json", str(path)], capture_output=True, text=True, check=True,
                                  timeout=timeout,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        streams = json.loads(metadata.stdout).get("streams") or []
    except subprocess.TimeoutExpired as exc:
        raise PlaybackError(f"读取编码信息超时（>{timeout:g} 秒）") from exc
    except (subprocess.CalledProcessError, ValueError) as exc:
        raise PlaybackError(f"无法读取视频编码信息：{exc}") from exc
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        raise PlaybackError("文件没有视频流")
    command = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-xerror",
               "-err_detect", "explode", "-i", str(path), "-map", "0:v:0",
               "-map", "0:a:0?", "-f", "null", "-"]
    try:
        completed = subprocess.run(command, capture_output=True, text=True, timeout=timeout,
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired as exc:
        raise PlaybackError(f"完整解码超时（>{timeout:g} 秒）") from exc
    if completed.returncode:
        raise PlaybackError("完整解码失败：" + (completed.stderr.strip()[-400:] or str(completed.returncode)))


def crawl_browser_url(profile: str, cookie: str, video_id: str, max_items: int) -> str:
    sys.path.insert(0, str(ROOT))
    from browser import crawl_user
    uid = DouyinVideoParser.get_sec_uid(profile)
    _, items, _ = crawl_user(uid, max_items=max_items, headless=True, cookie=cookie)
    match = next((item for item in items if item.aweme_id == video_id), None)
    if not match or not match.video_url:
        raise ValueError("浏览器主页未找到该视频地址")
    return match.video_url


def download(items: list[dict], output: Path, profile: str, cookie: str, max_items: int,
             progress=None, direct_folder: bool = False,
             enabled: dict[str, bool] | None = None,
             validate_playback: bool = False,
             prefer_original: bool = False) -> dict:
    if not (FFPROBE and FFPROBE.is_file()) and not shutil.which("ffprobe"):
        raise RuntimeError("下载模式需要 ffprobe，以验证实际文件符合筛选条件")
    if validate_playback and not (FFMPEG and FFMPEG.is_file()) and not shutil.which("ffmpeg"):
        raise RuntimeError("下载模式需要 ffmpeg，以校验视频能完整播放")
    folder = output if direct_folder else output / "videos"
    folder.mkdir(parents=True, exist_ok=True)
    stats = {"downloaded": 0, "skipped": 0, "failed": 0, "methods": {}, "results": []}
    try:
        _download_into(stats, items, folder, profile, cookie, max_items, progress,
                       enabled, validate_playback, prefer_original)
    except Exception as exc:
        # 把已完成的部分结果挂到异常上，调用方据此区分“真失败”和“程序异常中断”。
        exc.partial = stats
        raise
    return stats


def _download_into(stats: dict, items: list[dict], folder: Path, profile: str, cookie: str,
                   max_items: int, progress, enabled: dict[str, bool] | None,
                   validate_playback: bool, prefer_original: bool) -> None:
    def record(item: dict, status: str, method: str, target: Path, message: str = "") -> None:
        # 只保留内存中的结果，不写“下载记录.csv”。
        # 日志文件在 Downloads 等只读/被占用目录会抛 Errno 13，进而把整批都标成下载失败。
        stats["results"].append({"aweme_id": item["aweme_id"], "status": status, "method": method,
                                 "path": str(target), "message": message})
    def report(message: str) -> None:
        print(message, flush=True)
        if progress:
            progress(message)
    original_parser = None
    if prefer_original and cookie:
        try:
            original_parser = DouyinVideoParser()
            original_parser.set_cookie(cookie)
        except Exception as exc:
            report(f"原画接口初始化失败，继续原下载流程：{exc}")
    for index, item in enumerate(items, 1):
        target = folder / f'{item["aweme_id"]}.mp4'
        original_source = None
        if original_parser and item.get("source_uri"):
            try:
                original_source = probe_original(original_parser, item["source_uri"])
                best_variant = item["variants"][0] if item["variants"] else None
                if (original_source and best_variant and best_variant.get("data_size") and
                        original_source[1] <= best_variant["data_size"]):
                    original_source = None
            except Exception as exc:
                report(f"[{index}/{len(items)}] 原画探测失败，继续原下载流程：{exc}")
        if target.exists():
            try:
                measured_existing = probe(target)
                if not qualifies(*measured_existing, enabled=enabled):
                    raise ValueError("已有文件不符合条件")
                if validate_playback:
                    verify_playable(target)
                best = item["variants"][0] if item["variants"] else None
                if (original_source and target.stat().st_size < original_source[1] * 0.95) or (best and (measured_existing[1] * measured_existing[2] < best["width"] * best["height"] or
                             (measured_existing[1] * measured_existing[2] == best["width"] * best["height"] and
                              measured_existing[3] < best["bitrate"] * 0.95))):
                    report(f"[{index}/{len(items)}] 已有文件可升级，准备重下：{target.name}")
                else:
                    stats["skipped"] += 1
                    report(f"[{index}/{len(items)}] 已存在且核验通过：{target.name}")
                    record(item, "已存在", "历史文件（未知）", target)
                    continue
            except PlaybackError as exc:
                invalid = folder / f'{item["aweme_id"]}.损坏文件.mp4'
                if invalid.exists():
                    invalid = folder / f'{item["aweme_id"]}.{datetime.now():%Y%m%d%H%M%S}.损坏文件.mp4'
                target.replace(invalid)
                report(f"[{index}/{len(items)}] 原文件无法完整播放，已移至 {invalid.name}，准备重下：{exc}")
            except Exception as exc:
                stats["failed"] += 1
                report(f"[{index}/{len(items)}] 已有文件未通过核验，未覆盖：{exc}")
                record(item, "失败", "历史文件（未知）", target, str(exc))
                continue
        temp = folder / f'{item["aweme_id"]}.mp4.part'
        attempts = [("douyin_parse" if rank == 1 else f"douyin_parse档位{rank}",
                     lambda variant=variant: variant["url"], "https://www.douyin.com/")
                    for rank, variant in enumerate(item["variants"], 1)]
        if original_source:
            attempts.insert(0, ("平台原画", lambda: original_source[0], "https://www.douyin.com/"))
        attempts += [("TikTokDownloader", lambda: item["tiktok_play_url"], "https://www.douyin.com/"),
                     ("douyin_crawl-browser", lambda: crawl_browser_url(profile, cookie, item["aweme_id"], max_items), "https://www.iesdouyin.com/")]
        errors = []
        for method, get_url, referer in attempts:
            try:
                report(f"[{index}/{len(items)}] 正在尝试 {method}：{item['aweme_id']}")
                url = get_url()
                if not url:
                    raise ValueError("无可用播放地址")
                stream_to(url, temp, referer)
                measured = probe(temp)
                if not qualifies(*measured, enabled=enabled):
                    raise ValueError(f"实际文件不达标：时长/宽/高/码率/fps={measured}")
                if validate_playback:
                    verify_playable(temp)
                temp.replace(target)
                stats["downloaded"] += 1
                stats["methods"][method] = stats["methods"].get(method, 0) + 1
                report(f"[{index}/{len(items)}] {method} 成功：{target.name}")
                record(item, "下载成功", method, target)
                break
            except Exception as exc:
                report(f"[{index}/{len(items)}] {method} 失败：{exc}")
                errors.append(f"{method}: {exc}")
                temp.unlink(missing_ok=True)
        else:
            stats["failed"] += 1
            # 汇总每个档位的真实错误，便于界面直接显示失败原因。
            detail = "；".join(errors) if errors else "所有档位与备用方式均失败"
            record(item, "失败", "所有档位与备用方式均失败", target, detail[:800])


def main() -> int:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("profile", help="https://www.douyin.com/user/... 主页链接")
    cli.add_argument("--cookie-file", type=Path, default=Path("cookie.txt"))
    cli.add_argument("--target", type=int, default=100)
    cli.add_argument("--max-pages", type=int, default=50)
    cli.add_argument("--page-size", type=int, default=20)
    cli.add_argument("--output", type=Path, default=Path(__file__).parent / "output")
    cli.add_argument("--download", action="store_true", help="筛选后按三级顺序下载，并核验实际文件")
    args = cli.parse_args()
    if min(args.target, args.max_pages, args.page_size) < 1:
        cli.error("target、max-pages 和 page-size 必须大于 0")
    if not args.cookie_file.is_file():
        cli.error(f"Cookie 文件不存在：{args.cookie_file}")
    cookie = args.cookie_file.read_text(encoding="utf-8-sig").strip()
    if not cookie:
        cli.error("Cookie 文件为空")
    parser = DouyinVideoParser()
    parser.set_cookie(cookie)
    items, stats = collect(parser, args.profile, args.target, args.max_pages, args.page_size)
    args.output.mkdir(parents=True, exist_ok=True)
    manifest = args.output / "合格视频.json"
    manifest.write_text(json.dumps({"profile": args.profile, "criteria": {"min_duration_s": MIN_DURATION,
                         "ratio": "16:9 or 9:16 ±1%", "min_resolution": "1920x1080",
                         "min_bitrate_bps": MIN_BITRATE, "min_fps": MIN_FPS}, "stats": stats,
                         "videos": items}, ensure_ascii=False, indent=2), encoding="utf-8")
    (args.output / "合格视频链接.txt").write_text("\n".join(item["page_url"] for item in items) + ("\n" if items else ""), encoding="utf-8")
    print(f"结果：{len(items)} 条；原因：{stats['stopped']}；清单：{manifest}")
    if args.download and items:
        result = download(items, args.output, args.profile, cookie, stats["seen"])
        print(f"下载结果：{result}")
        return 1 if result["failed"] else 0
    return 0 if stats["pages"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
