"""Run with: python -m touch349.pc.app"""
from collections import Counter
import ctypes
from datetime import datetime
import os
import queue
import tkinter as tk
from tkinter import ttk

from .protocol import BUTTONS
from .receiver import Receiver, ROOT


class App:
    def __init__(self, root):
        self.root = root
        self.events = queue.Queue()
        self.receiver = Receiver(self.events)
        self.connected = False
        self.counts = Counter()
        self.total = 0
        self.closing = False
        root.title("微雪 3.49 · 触屏蓝牙消息")
        root.geometry("900x650")
        root.minsize(780, 540)
        root.configure(bg="#101a2b")
        root.protocol("WM_DELETE_WINDOW", self.close)
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("TButton", font=("Microsoft YaHei UI", 10), padding=(14, 8))
        style.configure("Treeview", font=("Microsoft YaHei UI", 10), rowheight=32,
                        background="#1a2940", fieldbackground="#1a2940", foreground="#edf3fc", borderwidth=0)
        style.configure("Treeview.Heading", font=("Microsoft YaHei UI", 10), padding=(8, 8))
        outer = tk.Frame(root, bg="#101a2b", padx=26, pady=22)
        outer.pack(fill="both", expand=True)
        tk.Label(outer, text="触屏消息", font=("Microsoft YaHei UI", 24, "bold"),
                 bg="#101a2b", fg="#f0f5ff").pack(anchor="w")
        tk.Label(outer, text="WAVESHARE ESP32-S3-Touch-LCD-3.49 V2  /  Bluetooth LE",
                 font=("Segoe UI", 10), bg="#101a2b", fg="#9fafc8").pack(anchor="w", pady=(3, 16))
        bar = tk.Frame(outer, bg="#101a2b")
        bar.pack(fill="x")
        self.status = tk.StringVar(value="正在启动…")
        self.status_widget = tk.Label(bar, textvariable=self.status, anchor="w", wraplength=550,
                                     font=("Microsoft YaHei UI", 10), bg="#101a2b", fg="#aab6ca")
        self.status_widget.pack(side="left", fill="x", expand=True)
        self.connect_btn = ttk.Button(bar, text="断开", command=self.toggle)
        self.connect_btn.pack(side="right")
        self.test_btn = ttk.Button(bar, text="通信自检", command=self.selftest, state="disabled")
        self.test_btn.pack(side="right", padx=8)
        cards = tk.Frame(outer, bg="#101a2b")
        cards.pack(fill="x", pady=18)
        self.card_values = {}
        for i, color in enumerate(("#246bdd", "#087f73", "#7956ce"), 1):
            cards.grid_columnconfigure(i-1, weight=1)
            card = tk.Frame(cards, bg=color, padx=18, pady=14)
            card.grid(row=0, column=i-1, sticky="ew", padx=(0 if i == 1 else 6, 0 if i == 3 else 6))
            tk.Label(card, text=f"0{i}  {BUTTONS[i][0]}", font=("Microsoft YaHei UI", 16, "bold"),
                     bg=color, fg="white").pack(anchor="w")
            value = tk.StringVar(value="触摸 0 次")
            tk.Label(card, textvariable=value, font=("Microsoft YaHei UI", 10),
                     bg=color, fg="#e1edff").pack(anchor="w", pady=(8, 0))
            self.card_values[i] = value
        self.latest = tk.StringVar(value="请点击小屏上的任意按钮")
        tk.Label(outer, textvariable=self.latest, font=("Microsoft YaHei UI", 16, "bold"),
                 bg="#101a2b", fg="#eff5ff", anchor="w").pack(fill="x", pady=(0, 12))
        table_frame = tk.Frame(outer, bg="#101a2b")
        table_frame.pack(fill="both", expand=True)
        self.table = ttk.Treeview(table_frame, columns=("time", "button", "message", "source", "seq"), show="headings", height=5)
        for column, title, width in (("time", "收到时间", 130), ("button", "按钮", 80),
                                      ("message", "消息内容", 235), ("source", "来源", 90), ("seq", "序号", 65)):
            self.table.heading(column, text=title)
            self.table.column(column, width=width, minwidth=55, anchor="w")
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        self.table.tag_configure("test", foreground="#98a8c0")
        self.footer = tk.StringVar(value="触摸消息 0 条 · 自检消息 0 条 · 收到后自动回传确认")
        tk.Label(outer, textvariable=self.footer, font=("Microsoft YaHei UI", 9), bg="#101a2b", fg="#aab6ca").pack(anchor="w", pady=(12, 8))
        bottom = tk.Frame(outer, bg="#101a2b")
        bottom.pack(fill="x")
        ttk.Button(bottom, text="打开消息日志", command=self.open_logs).pack(side="left")
        ttk.Button(bottom, text="清空当前列表", command=self.clear).pack(side="left", padx=8)
        tk.Label(bottom, text="断开后自动重连  ·  无需 Windows 手动配对", font=("Microsoft YaHei UI", 9),
                 bg="#101a2b", fg="#8296b4").pack(side="right")
        self.test_count = 0
        self.receiver.start()
        self.receiver.connect()
        self.root.after(80, self.poll)

    def toggle(self):
        if self.receiver.enabled.is_set():
            self.receiver.disconnect()
            self.connect_btn.configure(text="连接")
            self.test_btn.configure(state="disabled")
            self.status.set("正在断开…")
        else:
            self.receiver.connect()
            self.connect_btn.configure(text="断开")

    def selftest(self):
        if self.connected:
            self.receiver.selftest()

    def poll(self):
        for _ in range(100):
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            if event["kind"] == "status":
                self.connected = event["connected"]
                self.status.set(event["text"])
                self.status_widget.configure(fg="#5ee4ae" if self.connected else "#aab6ca")
                self.test_btn.configure(state="normal" if self.connected else "disabled")
            elif event["kind"] == "message":
                record = event["record"]
                test = record["source"] == "selftest"
                if test:
                    self.test_count += 1
                else:
                    self.total += 1
                    self.counts[record["id"]] += 1
                    self.card_values[record["id"]].set(f"触摸 {self.counts[record['id']]} 次")
                self.latest.set(("[通信自检] " if test else "收到消息：") + record["message"])
                timestamp = datetime.fromisoformat(record["time"]).strftime("%H:%M:%S.%f")[:-3]
                self.table.insert("", 0, values=(timestamp, record["button"], record["message"],
                                               "通信自检" if test else "屏幕触摸", record["seq"]), tags=("test",) if test else ())
                children = self.table.get_children()
                if len(children) > 500:
                    self.table.delete(*children[500:])
                self.footer.set(f"触摸消息 {self.total} 条 · 自检消息 {self.test_count} 条 · 收到后自动回传确认")
        if not self.closing:
            self.root.after(80, self.poll)

    def clear(self):
        self.table.delete(*self.table.get_children())
        self.counts.clear()
        self.total = self.test_count = 0
        for value in self.card_values.values():
            value.set("触摸 0 次")
        self.latest.set("请点击小屏上的任意按钮")
        self.footer.set("触摸消息 0 条 · 自检消息 0 条 · 本地日志保留")

    def open_logs(self):
        directory = ROOT / "logs"
        directory.mkdir(exist_ok=True)
        os.startfile(str(directory))

    def close(self):
        self.closing = True
        self.receiver.stop()
        self.status.set("正在释放蓝牙连接…")
        self.test_btn.configure(state="disabled")
        self.connect_btn.configure(state="disabled")
        self.wait_closed()

    def wait_closed(self):
        if self.receiver.thread.is_alive():
            self.root.after(100, self.wait_closed)
        else:
            self.root.destroy()


def main():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
