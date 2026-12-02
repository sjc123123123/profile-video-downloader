"""Kuaishou profile screening and downloads, using the page's signed REST API.

Signature approach and detail GraphQL query adapted from MediaCrawler:
https://github.com/NanmiCoder/MediaCrawler (NON-COMMERCIAL LEARNING LICENSE 1.1).
"""
from __future__ import annotations

import atexit
import json
import os
import re
import shutil
import sys
import tempfile
import time
from functools import lru_cache
from pathlib import Path

import certifi
from curl_cffi import requests as curl_requests
from playwright.sync_api import sync_playwright

from filter_core import DEFAULT_FILTERS, checks

SIGN_SCRIPT = """(() => {
  if (window.__ks_realm) return;
  let captured = false;
  Object.defineProperty(Object.prototype, 'caver', {configurable:true, set:function(value) {
    if (!captured && this && this !== window && typeof this.$encode === 'function' &&
        typeof this.$getCatVersion === 'function') {
      captured = true; window.__ks_realm = this;
      try { delete Object.prototype.caver; } catch (_) {}
    }
    Object.defineProperty(this, 'caver', {value, writable:true, enumerable:true, configurable:true});
  }});
})();"""
SIGN_EVAL = """([url, query, body]) => new Promise((resolve, reject) =>
  window.__ks_realm.call('$encode', [
    {url, query, form:{}, requestBody:body},
    {suc:resolve, err:e=>reject(String(e))}
  ]))"""
ROOT = Path(__file__).resolve().parent


@lru_cache(maxsize=1)
def _ascii_cert_file() -> str:
    """libcurl on Windows cannot load a CA file below a non-ASCII install path."""
    source = certifi.where()
    if source.isascii():
        return source
    candidates = [Path(tempfile.gettempdir()), Path(os.environ.get("WINDIR", "C:/Windows")) / "Temp"]
    for directory in candidates:
        if not str(directory).isascii():
            continue
        try:
            fd, path = tempfile.mkstemp(prefix="ks_ca_", suffix=".pem", dir=directory)
            os.close(fd)
            shutil.copyfile(source, path)
            atexit.register(lambda p=path: Path(p).unlink(missing_ok=True))
            return path
        except OSError:
            continue
    raise RuntimeError("无法为快手 HTTPS 请求创建证书文件")


def profile_id(link: str) -> str:
    match = re.search(r"kuaishou\.com/profile/([a-zA-Z0-9_-]+)", link)
    return match.group(1) if match else ""


def video_id(link: str) -> str:
    match = re.search(r"kuaishou\.com/short-video/([a-zA-Z0-9_-]+)", link)
    return match.group(1) if match else ""


def normalize_cookie(raw: str) -> str:
    raw = raw.strip().lstrip("\ufeff")
    if not raw:
        raise ValueError("快手需要在窗口填写 Cookie，或从文件读取")
    if raw.startswith(("{", "[")):
        data = json.loads(raw)
        records = data.get("cookies", []) if isinstance(data, dict) else data
        result = "; ".join(f"{item['name']}={item['value']}" for item in records
                           if isinstance(item, dict) and "kuaishou.com" in item.get("domain", "")
                           and item.get("name") and item.get("value"))
        if not result:
            raise ValueError("Cookie 文件中没有快手 Cookie")
        return result
    return raw


def _cookie_objects(cookie: str) -> list[dict]:
    return [{"name": name.strip(), "value": value.strip(), "domain": ".kuaishou.com", "path": "/"}
            for piece in cookie.split(";") if "=" in piece
            for name, value in [piece.split("=", 1)]]


def evaluate_feed(feed: dict, enabled: dict[str, bool] | None = None, user_id: str = "") -> dict:
    enabled = DEFAULT_FILTERS if enabled is None else enabled
    photo = feed.get("photo") or {}
    identifier = str(photo.get("id") or "")
    duration = float(photo.get("duration") or 0) / 1000
    variants = []
    for group in (photo.get("manifest") or {}).get("adaptationSet", []):
        for rep in group.get("representation", []):
            if not rep.get("url"):
                continue
            width = int(rep.get("width") or photo.get("width") or 0)
            height = int(rep.get("height") or photo.get("height") or 0)
            bitrate = int(float(rep.get("avgBitrate") or 0) * 1000)
            fps = float(rep.get("frameRate") or 0)
            checked = checks(duration, width, height, bitrate, fps)
            variants.append({"url": rep["url"], "duration": duration, "width": width,
                             "height": height, "bitrate": bitrate, "fps": fps, "checks": checked,
                             "qualified": all(passed for name, passed in checked.items() if enabled.get(name, False))})
    variants.sort(key=lambda v: (v["width"] * v["height"], v["bitrate"]), reverse=True)
    qualified = [v for v in variants if v["qualified"]]
    best = qualified[0] if qualified else (variants[0] if variants else None)
    author = feed.get("author") or {}
    uid = user_id or str(author.get("id") or "")
    return {"aweme_id": identifier, "url": f"https://www.kuaishou.com/short-video/{identifier}",
            "profile_url": f"https://www.kuaishou.com/profile/{uid}" if uid else "",
            "description": photo.get("caption") or "", "qualified": bool(qualified),
            "best": best, "variants": qualified, "reason": "符合全部条件" if qualified else "未达标或无视频档位",
            "platform": "快手"}


class SignedProfile:
    def __init__(self, profile: str, cookie: str):
        self.user_id = profile_id(profile)
        if not self.user_id:
            raise ValueError("请输入 https://www.kuaishou.com/profile/... 格式的主页链接")
        self.cookie = normalize_cookie(cookie)
        self.playwright = self.browser = self.context = self.page = None

    def __enter__(self):
        self.playwright = sync_playwright().start()
        for options in ({"channel": "msedge"}, {"channel": "chrome"}, {}):
            try:
                self.browser = self.playwright.chromium.launch(headless=True, **options)
                break
            except Exception:
                continue
        if self.browser is None:
            self.playwright.stop()
            raise RuntimeError("找不到可用的 Edge、Chrome 或 Playwright Chromium 浏览器")
        try:
            self.context = self.browser.new_context()
            self.context.add_init_script(SIGN_SCRIPT)
            self.context.add_cookies(_cookie_objects(self.cookie))
            self.page = self.context.new_page()
            self.page.goto(f"https://www.kuaishou.com/profile/{self.user_id}", wait_until="domcontentloaded", timeout=30000)
            self.page.wait_for_function("() => !!window.__ks_realm", timeout=20000)
        except Exception:
            self.__exit__(None, None, None)
            raise
        return self

    def __exit__(self, *_):
        if self.browser:
            self.browser.close()
        if self.playwright:
            self.playwright.stop()

    def page_data(self, cursor: str) -> dict:
        body = {"user_id": self.user_id, "pcursor": cursor, "page": "profile"}
        sign = self.page.evaluate(SIGN_EVAL, ["/rest/v/profile/feed", {"caver": 2}, body])
        response = curl_requests.post("https://www.kuaishou.com/rest/v/profile/feed",
                                      params={"__NS_hxfalcon": sign, "caver": 2},
                                      data=json.dumps(body, separators=(",", ":")),
                                      headers={"Accept": "application/json", "Content-Type": "application/json",
                                               "Origin": "https://www.kuaishou.com", "Referer": self.page.url,
                                               "Cookie": self.cookie}, impersonate="chrome", verify=_ascii_cert_file(), timeout=20)
        response.raise_for_status()
        data = response.json()
        if data.get("result") != 1:
            raise RuntimeError(data.get("error_msg") or data.get("message") or f"快手接口返回 {data.get('result')}")
        return data


def scan_profile(profile: str, cookie: str, progress=None, target: int = 100,
                 enabled: dict[str, bool] | None = None, max_pages: int = 100) -> tuple[list[dict], dict]:
    selected, seen = [], set()
    stats = {"pages": 0, "seen": 0, "reason": ""}
    cursor = ""
    with SignedProfile(profile, cookie) as client:
        for number in range(1, max_pages + 1):
            data = client.page_data(cursor)
            feeds = data.get("feeds") or []
            stats["pages"] = number
            for feed in feeds:
                record = evaluate_feed(feed, enabled, client.user_id)
                identifier = record["aweme_id"]
                if not identifier or identifier in seen:
                    continue
                seen.add(identifier)
                if record["qualified"]:
                    selected.append(record)
                if len(selected) >= target:
                    break
            stats["seen"] = len(seen)
            if progress:
                progress(f"快手第 {number} 页：已检查 {len(seen)} 条，符合 {len(selected)} 条")
            if len(selected) >= target:
                stats["reason"] = f"已找到 {target} 条"
                break
            next_cursor = data.get("pcursor", "")
            if not feeds or next_cursor in ("", "no_more") or next_cursor == cursor:
                stats["reason"] = "主页已扫描完"
                break
            cursor = next_cursor
            time.sleep(1)
        else:
            stats["reason"] = "已达到最大扫描页数"
    return selected, stats


def check_video(url: str, cookie: str, enabled: dict[str, bool] | None = None) -> dict:
    identifier = video_id(url)
    if not identifier:
        raise ValueError("请输入快手 short-video 作品链接")
    cookie = normalize_cookie(cookie)
    query_file = Path(getattr(sys, "_MEIPASS", ROOT)) / "kuaishou_video_detail.graphql"
    query = query_file.read_text(encoding="utf-8")
    body = {"operationName": "visionVideoDetail", "variables": {"photoId": identifier, "page": "search"}, "query": query}
    response = curl_requests.post("https://www.kuaishou.com/graphql", json=body,
                                  headers={"Cookie": cookie, "Origin": "https://www.kuaishou.com",
                                           "Referer": url}, impersonate="chrome", verify=_ascii_cert_file(), timeout=20)
    response.raise_for_status()
    detail = (response.json().get("data") or {}).get("visionVideoDetail") or {}
    if not detail.get("photo"):
        raise RuntimeError("快手未返回作品详情；请检查链接或 Cookie")
    return evaluate_feed(detail, enabled)


def download_records(records: list[dict], folder: Path, cookie: str, progress=None,
                     enabled: dict[str, bool] | None = None) -> dict:
    sys.path.insert(0, str(ROOT))
    from profile_pipeline import probe, qualifies, stream_to, verify_playable
    folder.mkdir(parents=True, exist_ok=True)
    results = []
    stats = {"downloaded": 0, "skipped": 0, "failed": 0, "results": results}
    for index, record in enumerate(records, 1):
        identifier = record["aweme_id"]
        target = folder / f"{identifier}.mp4"
        method = "MediaCrawler-快手直链"
        message = ""
        status = "失败"
        if target.exists():
            try:
                if not qualifies(*probe(target), enabled=enabled):
                    raise ValueError("已有文件不符合筛选条件")
                verify_playable(target)
                status = "已存在"
                stats["skipped"] += 1
            except Exception as exc:
                message = f"已有文件未通过核验，未覆盖：{exc}"
        else:
            errors = []
            for variant in record["variants"]:
                temp = folder / f"{identifier}.mp4.part"
                try:
                    stream_to(variant["url"], temp, "https://www.kuaishou.com/")
                    if not qualifies(*probe(temp), enabled=enabled):
                        raise ValueError("下载后的文件不符合筛选条件")
                    verify_playable(temp)
                    temp.replace(target)
                    status = "下载成功"
                    stats["downloaded"] += 1
                    break
                except Exception as exc:
                    errors.append(str(exc))
                    temp.unlink(missing_ok=True)
            if status == "失败":
                message = "；".join(errors)[:800] if errors else "没有可用播放地址"
        if status == "失败":
            stats["failed"] += 1
        if progress:
            progress(f"[{index}/{len(records)}] {identifier}：{status}{'；' + message if message else ''}")
        results.append({"aweme_id": identifier, "status": status, "method": method if status != "失败" else "", "path": str(target), "message": message})
        # 不再写“下载记录.csv”：只读/被占用的目录会导致整批误判为下载失败。
    return stats
