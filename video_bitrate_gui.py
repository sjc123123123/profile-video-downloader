"""批量把低于最低码率的视频流转为目标码率。需要 ffmpeg/ffprobe。"""

import csv
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk


EXTENSIONS = {".mp4", ".mov", ".mkv", ".avi", ".flv", ".webm", ".m4v", ".wmv", ".ts", ".mts", ".m2ts"}
DEFAULT_MIN_MBPS = 2.0
DEFAULT_TARGET_MBPS = 6.0
RANGE_MBPS = 0.3


def no_window():
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def tool(name):
    bundled = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / (name + ".exe")
    return str(bundled) if bundled.is_file() else shutil.which(name)


def probe(path):
    result = subprocess.run(
        [tool("ffprobe"), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        creationflags=no_window(), check=True,
    )
    data = json.loads(result.stdout)
    video = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), None)
    if video is None:
        raise ValueError("没有视频流")
    for value, kind in ((video.get("bit_rate"), "视频流"),
                        (video.get("tags", {}).get("BPS"), "视频流标签"),
                        (data.get("format", {}).get("bit_rate"), "容器估算")):
        try:
            bitrate = int(value)
            if bitrate > 0:
                return bitrate, kind
        except (ValueError, TypeError):
            pass
    raise ValueError("ffprobe 未提供可用码率")


def videos(source, output, recursive):
    source = source.resolve()
    output = output.resolve()
    iterator = source.rglob("*") if recursive else source.iterdir()
    result = []
    for path in iterator:
        if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
            continue
        if path == output or output in path.parents:
            continue
        result.append(path)
    return sorted(result, key=lambda p: str(p).lower())


def destination(source, output, path, target_mbps=DEFAULT_TARGET_MBPS):
    relative = path.relative_to(source)
    # 保留原扩展名，避免 a.mp4 和 a.mov 输出到同一个文件名。
    rate_label = f"{target_mbps:g}".replace(".", "p")
    return output / relative.parent / f"{path.stem}_{path.suffix[1:].lower()}_{rate_label}m.mp4"


def output_folder(source):
    source = Path(source).resolve()
    return source.with_name(source.name + "_输出")


def transcode(source, target, cancel, process_slot, encoder="NVIDIA GPU", target_mbps=DEFAULT_TARGET_MBPS):
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.stem + ".part.mp4")
    base_cmd = [
        tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-y", "-i", str(source),
        "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
    ]
    low = round(target_mbps * 1_000_000)
    high = round((target_mbps + RANGE_MBPS) * 1_000_000)
    desired = round((target_mbps + RANGE_MBPS / 3) * 1_000_000)
    rate = desired
    try:
        for attempt in range(3):
            if cancel.is_set():
                raise InterruptedError("已取消")
            if temp.exists():
                temp.unlink()
            rate_k = round(rate / 1000)
            if encoder == "NVIDIA GPU":
                video_args = ["-c:v", "h264_nvenc", "-preset", "p4", "-rc", "cbr",
                              "-cbr_padding", "1", "-pix_fmt", "yuv420p"]
            else:
                video_args = ["-c:v", "libx264", "-preset", "medium", "-pix_fmt", "yuv420p"]
            cmd = base_cmd + video_args + [
                "-b:v", f"{rate_k}k", "-minrate", f"{rate_k}k", "-maxrate", f"{rate_k}k",
                "-bufsize", f"{rate_k * 2}k",
            ]
            if encoder != "NVIDIA GPU":
                cmd += ["-x264-params", "nal-hrd=cbr:filler=1"]
            cmd += ["-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(temp)]
            process = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                       creationflags=no_window())
            process_slot[0] = process
            _, stderr = process.communicate()
            process_slot[0] = None
            if cancel.is_set():
                raise InterruptedError("已取消")
            if process.returncode:
                raise RuntimeError(stderr.decode("utf-8", "replace").strip()[-600:] or f"FFmpeg 退出码 {process.returncode}")
            actual, kind = probe(temp)
            if low <= actual <= high:
                os.replace(temp, target)
                return actual, kind
            if actual <= 0:
                break
            rate = round(rate * desired / actual)
        raise ValueError(f"转换后视频流码率 {actual / 1_000_000:.3f} Mbps，不在 {target_mbps:g}–{target_mbps + RANGE_MBPS:g} Mbps 内")
    finally:
        process_slot[0] = None
        if temp.exists():
            temp.unlink()


class BitratePanel(ttk.Frame):
    def __init__(self, master):
        super().__init__(master)
        self.source = tk.StringVar()
        self.output = tk.StringVar()
        self.recursive = tk.BooleanVar(value=True)
        self.encoder = tk.StringVar(value="NVIDIA GPU")
        self.minimum_mbps = tk.StringVar(value=f"{DEFAULT_MIN_MBPS:g}")
        self.target_mbps = tk.StringVar(value=f"{DEFAULT_TARGET_MBPS:g}")
        self.status = tk.StringVar(value="选择文件夹后点击“开始处理”。")
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.process_slot = [None]
        self.running = False
        self._build()
        self.source.trace_add("write", self._source_changed)
        self.after(100, self._drain)

    def _build(self):
        box = ttk.Frame(self, padding=12)
        box.pack(fill="both", expand=True)
        box.columnconfigure(1, weight=1)
        ttk.Label(box, text="视频文件夹").grid(row=0, column=0, sticky="w")
        ttk.Entry(box, textvariable=self.source).grid(row=0, column=1, sticky="ew", padx=8, pady=4)
        ttk.Button(box, text="选择", command=self._pick_source).grid(row=0, column=2)
        ttk.Label(box, text="输出文件夹").grid(row=1, column=0, sticky="w")
        ttk.Entry(box, textvariable=self.output, state="readonly").grid(row=1, column=1, sticky="ew", padx=8, pady=4)
        controls = ttk.Frame(box)
        controls.grid(row=2, column=0, columnspan=3, sticky="ew", pady=(8, 6))
        ttk.Checkbutton(controls, text="包含子文件夹", variable=self.recursive).pack(side="left")
        ttk.Label(controls, text="编码方式：").pack(side="left", padx=(18, 3))
        ttk.Combobox(controls, textvariable=self.encoder, values=("NVIDIA GPU", "CPU"),
                     state="readonly", width=13).pack(side="left")
        ttk.Label(controls, text="最低码率 Mbps：").pack(side="left", padx=(18, 3))
        ttk.Entry(controls, textvariable=self.minimum_mbps, width=7).pack(side="left")
        ttk.Label(controls, text="目标码率 Mbps：").pack(side="left", padx=(12, 3))
        ttk.Entry(controls, textvariable=self.target_mbps, width=7).pack(side="left")
        self.start_button = ttk.Button(controls, text="开始处理", command=self._start)
        self.start_button.pack(side="right")
        self.cancel_button = ttk.Button(controls, text="取消", command=self._cancel, state="disabled")
        self.cancel_button.pack(side="right", padx=8)
        self.progress = ttk.Progressbar(box, mode="determinate")
        self.progress.grid(row=3, column=0, columnspan=3, sticky="ew", pady=6)
        ttk.Label(box, textvariable=self.status).grid(row=4, column=0, columnspan=3, sticky="w", pady=(0, 8))
        columns = ("file", "before", "result", "after", "output")
        self.table = ttk.Treeview(box, columns=columns, show="headings")
        for name, title, width in (("file", "源文件", 300), ("before", "原码率 Mbps", 110),
                                   ("result", "处理结果", 180), ("after", "结果码率 Mbps", 125),
                                   ("output", "输出文件", 300)):
            self.table.heading(name, text=title)
            self.table.column(name, width=width, minwidth=90)
        self.table.grid(row=5, column=0, columnspan=3, sticky="nsew")
        box.rowconfigure(5, weight=1)
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.table.yview)
        scroll.grid(row=5, column=3, sticky="ns")
        self.table.configure(yscrollcommand=scroll.set)
        ttk.Label(box, text="达到最低码率的文件直接移入输出目录；低于最低码率的文件转为目标码率至目标+0.3 Mbps，成功后删除原件。",
                  foreground="#555555").grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 0))

    def _source_changed(self, *_):
        value = self.source.get().strip()
        try:
            self.output.set(str(output_folder(value)) if value else "")
        except (ValueError, OSError):
            self.output.set("")

    def _pick_source(self):
        value = filedialog.askdirectory(title="选择视频文件夹")
        if value:
            self.source.set(value)

    def _start(self):
        source = Path(self.source.get().strip())
        if not source.is_dir():
            messagebox.showerror("路径无效", "请选择有效的视频文件夹。")
            return
        if tool("ffmpeg") is None or tool("ffprobe") is None:
            messagebox.showerror("缺少 FFmpeg", "请安装 FFmpeg，并把 ffmpeg 和 ffprobe 加入系统 PATH。")
            return
        try:
            minimum_mbps = float(self.minimum_mbps.get().strip())
            if not 0.1 <= minimum_mbps <= 100:
                raise ValueError
        except ValueError:
            messagebox.showerror("码率无效", "最低码率请输入 0.1–100 之间的数字，单位 Mbps。")
            return
        try:
            target_mbps = float(self.target_mbps.get().strip())
            if not 0.1 <= target_mbps <= 100:
                raise ValueError
        except ValueError:
            messagebox.showerror("码率无效", "目标码率请输入 0.1–100 之间的数字，单位 Mbps。")
            return
        source = source.resolve()
        output = output_folder(source)
        self.table.delete(*self.table.get_children())
        self.cancel.clear()
        self.running = True
        self.start_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.status.set("正在扫描……")
        threading.Thread(target=self._worker, args=(source, output, self.recursive.get(), self.encoder.get(), minimum_mbps, target_mbps), daemon=True).start()

    def _worker(self, source, output, recursive, encoder="NVIDIA GPU", minimum_mbps=DEFAULT_MIN_MBPS,
                target_mbps=DEFAULT_TARGET_MBPS):
        rows = []
        try:
            paths = videos(source, output, recursive)
            self.events.put(("total", len(paths)))
            output.mkdir(parents=True, exist_ok=True)
            for index, path in enumerate(paths, 1):
                if self.cancel.is_set():
                    break
                before = after = ""
                out = ""
                try:
                    bitrate, kind = probe(path)
                    before = f"{bitrate / 1_000_000:.3f}" + (" *" if kind == "容器估算" else "")
                    if bitrate >= round(minimum_mbps * 1_000_000):
                        target = output / path.relative_to(source)
                        out = str(target)
                        if target.exists():
                            raise FileExistsError(f"目标文件已存在：{target}")
                        target.parent.mkdir(parents=True, exist_ok=True)
                        path.rename(target)
                        after = before
                        result = "已达标，直接移动"
                    else:
                        target = destination(source, output, path, target_mbps)
                        out = str(target)
                        if target.exists():
                            raise FileExistsError(f"目标文件已存在：{target}")
                        self.events.put(("status", f"正在转换 {index}/{len(paths)}：{path.name}"))
                        actual, _ = transcode(path, target, self.cancel, self.process_slot, encoder, target_mbps)
                        after = f"{actual / 1_000_000:.3f}"
                        path.unlink()
                        result = "转换成功，原文件已删除"
                except InterruptedError:
                    result = "已取消"
                except Exception as exc:
                    result = f"失败：{exc}"
                row = [str(path), before, result, after, out]
                rows.append(row)
                self.events.put(("row", row, index, len(paths)))
            report = output / "处理结果.csv"
            with report.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["源文件", "原码率 Mbps", "处理结果", "结果码率 Mbps", "输出文件"])
                writer.writerows(rows)
            converted = sum(r[2] == "转换成功，原文件已删除" for r in rows)
            moved = sum(r[2] == "已达标，直接移动" for r in rows)
            failed = sum(r[2].startswith("失败：") for r in rows)
            self.events.put(("done", f"完成：扫描 {len(paths)} 个，转码 {converted}，直接移动 {moved}，失败 {failed}；报告：{report}"))
        except Exception as exc:
            self.events.put(("done", f"处理失败：{exc}"))

    def _drain(self):
        try:
            while True:
                event = self.events.get_nowait()
                if event[0] == "total":
                    self.progress.configure(maximum=max(event[1], 1), value=0)
                    self.status.set(f"找到 {event[1]} 个视频文件。")
                elif event[0] == "status":
                    self.status.set(event[1])
                elif event[0] == "row":
                    self.table.insert("", "end", values=event[1])
                    self.progress.configure(value=event[2])
                elif event[0] == "done":
                    self.status.set(event[1])
                    self.running = False
                    self.start_button.configure(state="normal")
                    self.cancel_button.configure(state="disabled")
        except queue.Empty:
            pass
        self.after(100, self._drain)

    def _cancel(self):
        self.cancel.set()
        process = self.process_slot[0]
        if process and process.poll() is None:
            process.terminate()
        self.status.set("正在取消……")

    def stop(self):
        if self.running:
            self._cancel()


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("视频码率批量转换")
        self.geometry("1050x620")
        self.minsize(790, 460)
        self.panel = BitratePanel(self)
        self.panel.pack(fill="both", expand=True)
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _close(self):
        self.panel.stop()
        self.destroy()


if __name__ == "__main__":
    App().mainloop()
