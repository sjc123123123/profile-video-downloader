"""Cookie-only Douyin/Kuaishou profile downloader."""
import re
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import kuaishou_core
import tiktok_core
from download_batch import download_records as download_douyin
from filter_core import DEFAULT_FILTERS, FILTER_NAMES, normalize_cookie, scan_profile, check_video
from video_bitrate_gui import BitratePanel


def profile_urls(text, platform):
    domain = ("kuaishou.com/profile/" if platform == "快手" else
              "tiktok.com/@" if platform == "TikTok" else "douyin.com/user/")
    urls = []
    for line in text.splitlines():
        match = re.search(r"https?://[^\s]+", line)
        if match:
            url = match.group(0).rstrip("，。,.;；)]）")
            if domain not in url:
                raise ValueError(f"链接与所选平台不符：{url}")
            if url not in urls:
                urls.append(url)
    if not urls:
        raise ValueError("请每行输入一个主页链接")
    return urls


def folder_name(url, platform):
    marker = "/profile/" if platform == "快手" else "/@" if platform == "TikTok" else "/user/"
    identifier = url.split(marker, 1)[1].split("?", 1)[0].split("/", 1)[0]
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", identifier)


class DownloadPanel(ttk.Frame):
    def __init__(self, master):
        super().__init__(master, padding=12)
        self.platform = tk.StringVar(value="抖音")
        self.count = tk.StringVar(value="100")
        self.output = tk.StringVar(value=str(Path.home() / "Downloads" / "profile-videos"))
        self.prefer_original = tk.BooleanVar(value=False)
        self.status = tk.StringVar(value="输入主页链接和 Cookie 后开始下载。")
        self.running = False
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=5)
        ttk.Label(bar, text="平台").pack(side="left")
        ttk.Combobox(bar, textvariable=self.platform, values=("抖音", "快手", "TikTok"), state="readonly", width=8).pack(side="left", padx=6)
        ttk.Label(bar, text="每个主页视频数").pack(side="left", padx=(15, 4))
        ttk.Spinbox(bar, from_=1, to=2000, textvariable=self.count, width=7).pack(side="left")
        ttk.Checkbutton(bar, text="优先下载原画（仅抖音）", variable=self.prefer_original).pack(side="left", padx=20)
        filters = ttk.LabelFrame(self, text="筛选条件", padding=8)
        filters.pack(fill="x", pady=5)
        self.filter_vars = {name: tk.BooleanVar(value=DEFAULT_FILTERS[name]) for name in FILTER_NAMES}
        for name, var in self.filter_vars.items():
            ttk.Checkbutton(filters, text=name, variable=var).pack(side="left", padx=8)
        ttk.Label(self, text="主页链接（每行一个）").pack(anchor="w", pady=(8, 3))
        self.urls = tk.Text(self, height=7, wrap="word")
        self.urls.pack(fill="x")
        ttk.Label(self, text="单视频链接（每行一个，下载到所选目录）").pack(anchor="w", pady=(8, 3))
        self.video_urls = tk.Text(self, height=3, wrap="word")
        self.video_urls.pack(fill="x")
        ttk.Label(self, text="Cookie（只从此处或本地文件读取，不保存到报告）").pack(anchor="w", pady=(8, 3))
        cookie_bar = ttk.Frame(self)
        cookie_bar.pack(fill="x")
        self.cookie = tk.Text(cookie_bar, height=3, wrap="word")
        self.cookie.pack(side="left", fill="x", expand=True)
        ttk.Button(cookie_bar, text="读取 Cookie 文件", command=self.load_cookie).pack(side="left", padx=8)
        path_bar = ttk.Frame(self)
        path_bar.pack(fill="x", pady=12)
        ttk.Label(path_bar, text="下载目录").pack(side="left")
        ttk.Entry(path_bar, textvariable=self.output).pack(side="left", fill="x", expand=True, padx=8)
        ttk.Button(path_bar, text="选择", command=self.choose_output).pack(side="left")
        self.start_button = ttk.Button(self, text="开始下载", command=self.start)
        self.start_button.pack(anchor="e")
        self.video_button = ttk.Button(self, text="下载单视频链接", command=self.start_videos)
        self.video_button.pack(anchor="e", pady=(4, 0))
        ttk.Label(self, textvariable=self.status, wraplength=1000).pack(fill="x", pady=8)
        self.log = tk.Text(self, height=11, state="disabled")
        self.log.pack(fill="both", expand=True)

    def load_cookie(self):
        path = filedialog.askopenfilename(filetypes=[("Cookie 文件", "*.txt *.json"), ("所有文件", "*.*")])
        if path:
            self.cookie.delete("1.0", "end")
            self.cookie.insert("1.0", Path(path).read_text(encoding="utf-8-sig"))

    def choose_output(self):
        path = filedialog.askdirectory()
        if path:
            self.output.set(path)

    def report(self, message):
        self.after(0, lambda m=message: self._report(m))

    def _report(self, message):
        self.status.set(message)
        self.log.configure(state="normal")
        self.log.insert("end", message + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def start(self):
        if self.running:
            return
        try:
            platform = self.platform.get()
            urls = profile_urls(self.urls.get("1.0", "end"), platform)
            raw_cookie = self.cookie.get("1.0", "end").strip()
            cookie = (kuaishou_core.normalize_cookie(raw_cookie) if platform == "快手"
                      else normalize_cookie(raw_cookie))
            if not cookie and platform != "TikTok":
                raise ValueError("请填写 Cookie")
            count = int(self.count.get())
            if not 1 <= count <= 2000:
                raise ValueError("每个主页视频数须在 1–2000 之间")
            output = Path(self.output.get().strip()).expanduser()
            if not str(self.output.get()).strip():
                raise ValueError("请选择下载目录")
            filters = {name: var.get() for name, var in self.filter_vars.items()}
            prefer_original = self.prefer_original.get()
        except Exception as exc:
            messagebox.showerror("输入错误", str(exc))
            return
        self.running = True
        self.start_button.configure(state="disabled")
        self.video_button.configure(state="disabled")
        def work():
            totals = {"downloaded": 0, "skipped": 0, "failed": 0}
            for index, url in enumerate(urls, 1):
                name = folder_name(url, platform)
                self.report(f"[{index}/{len(urls)}] 扫描 {name}")
                try:
                    if platform == "TikTok":
                        records, stats = tiktok_core.scan_profile(url, cookie, self.report, target=count, enabled=filters)
                        result = tiktok_core.download_records(records, output / name, cookie, self.report, filters)
                    elif platform == "快手":
                        records, stats = kuaishou_core.scan_profile(url, cookie, self.report, target=count, enabled=filters)
                        result = kuaishou_core.download_records(records, output / name, cookie, self.report, filters)
                    else:
                        records, stats = scan_profile(url, cookie, self.report, target=count, enabled=filters)
                        if not stats["pages"] or stats["reason"].startswith("主页接口失败"):
                            raise RuntimeError(stats["reason"])
                        result = download_douyin(records, output / name, url, cookie, stats["seen"], self.report,
                                                 filters, prefer_original=prefer_original)
                    for key in totals:
                        totals[key] += result[key]
                    self.report(f"{name}：合格 {len(records)}，新增 {result['downloaded']}，已存在 {result['skipped']}，失败 {result['failed']}")
                except Exception as exc:
                    totals["failed"] += 1
                    self.report(f"{name} 处理失败：{exc}")
            self.report(f"完成：新增 {totals['downloaded']}，已存在 {totals['skipped']}，失败 {totals['failed']}")
            self.after(0, lambda: (setattr(self, "running", False), self.start_button.configure(state="normal"),
                                   self.video_button.configure(state="normal")))
        threading.Thread(target=work, daemon=True).start()

    def start_videos(self):
        if self.running:
            return
        try:
            platform = self.platform.get()
            urls = list(dict.fromkeys(re.findall(r"https?://[^\s，。,;；]+", self.video_urls.get("1.0", "end"))))
            if not urls:
                raise ValueError("请每行输入一个视频链接")
            raw_cookie = self.cookie.get("1.0", "end").strip()
            cookie = (kuaishou_core.normalize_cookie(raw_cookie) if platform == "快手"
                      else normalize_cookie(raw_cookie))
            if not cookie and platform != "TikTok":
                raise ValueError("请填写 Cookie")
            output = Path(self.output.get().strip()).expanduser()
            if not self.output.get().strip():
                raise ValueError("请选择下载目录")
            filters = {name: var.get() for name, var in self.filter_vars.items()}
            prefer_original = self.prefer_original.get()
        except Exception as exc:
            messagebox.showerror("输入错误", str(exc))
            return
        self.running = True
        self.start_button.configure(state="disabled")
        self.video_button.configure(state="disabled")
        def work():
            for index, url in enumerate(urls, 1):
                self.report(f"[{index}/{len(urls)}] 检测 {url}")
                try:
                    if platform == "TikTok":
                        record = tiktok_core.check_video(url, cookie, filters)
                    elif platform == "快手":
                        record = kuaishou_core.check_video(url, cookie, filters)
                    else:
                        record = check_video(url, cookie, filters)
                    if not record["qualified"]:
                        self.report(f"{record['aweme_id']} 未通过筛选：{record['reason']}")
                        continue
                    result = (tiktok_core.download_records([record], output, cookie, self.report, filters)
                              if platform == "TikTok" else
                              kuaishou_core.download_records([record], output, cookie, self.report, filters)
                              if platform == "快手" else
                              download_douyin([record], output, record["profile_url"], cookie, 1000, self.report,
                                               filters, prefer_original=prefer_original))
                    self.report(f"{record['aweme_id']}：新增 {result['downloaded']}，已存在 {result['skipped']}，失败 {result['failed']}")
                except Exception as exc:
                    self.report(f"下载失败：{type(exc).__name__}: {exc}")
            self.after(0, lambda: (setattr(self, "running", False), self.start_button.configure(state="normal"),
                                   self.video_button.configure(state="normal")))
        threading.Thread(target=work, daemon=True).start()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("主页视频下载")
        self.geometry("1080x730")
        tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True)
        tabs.add(DownloadPanel(tabs), text="主页下载")
        tabs.add(BitratePanel(tabs), text="视频码率转换")


if __name__ == "__main__":
    App().mainloop()
