"""Calendar and WeChat pages for the shared DeskBuddy settings window."""
from dataclasses import replace
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import ImageTk
import qrcode

from calendar_pet.llm import Ollama, local_url
from calendar_pet.providers import LABELS, MODEL_FIELDS, PROVIDERS, URL_FIELDS
from pc import ui
from pc.summarizer import api_endpoint

ROTATIONS = ("竖屏 0°", "横屏 90°", "竖屏 180°", "横屏 270°")
THEMES = {"浅色": "light", "深色": "dark"}
MODEL_SOURCES = {"沿用共享模型": "myllm", **{LABELS[name]: name for name in PROVIDERS}}


class CalendarPreferences:
    def __init__(self, view, calendar):
        self.view, self.calendar = view, calendar
        self.variables = view.app.settings
        settings = calendar.settings
        self.sources = {provider: (getattr(settings, URL_FIELDS[provider]), getattr(settings, MODEL_FIELDS[provider]))
                        for provider in PROVIDERS}
        self.active_provider = settings.provider if settings.provider in MODEL_SOURCES.values() else "myllm"
        self._calendar_page(settings)
        self._model_section()
        self._wechat_page()

    def _calendar_page(self, settings):
        section = self.view.section("general", "桌面")
        self.view.check(section, "calendar_autostart", "登录 Windows 后启动 DeskBuddy")
        self.view.field(section, "calendar_theme", "DeskBuddy 主题", values=tuple(THEMES))
        self.view.field(section, "calendar_user_name", "我的称呼", "用于区分聊天中的主客。")
        shortcut = self.calendar.calendar_shortcut or "未注册，可点击桌面小人"
        ui.label(section, "记日程快捷键 · " + shortcut, color=ui.MUTED, size=9).pack(anchor="w")
        section = self.view.section(self.view.device_sections["日历屏"], "日历屏设置")
        self.view.check(section, "calendar_ble_enabled", "自动连接并同步日历屏")
        self.view.field(section, "calendar_rotation", "日历屏方向", values=ROTATIONS)
        for key, value in {
            "ble_enabled": settings.ble_enabled, "autostart": settings.autostart,
            "rotation": ROTATIONS[settings.rotation], "theme": next(k for k, v in THEMES.items() if v == settings.theme),
            "user_name": settings.user_name,
        }.items():
            self.variables["calendar_" + key].set(value)
        self.connection = ui.label(section, color=ui.MUTED, size=9)
        self.connection.pack(anchor="w", pady=self.view.px(8))
        actions = tk.Frame(section, bg=ui.BG)
        actions.pack(anchor="w")
        ui.button(actions, "重新搜索日历屏", self.forget).pack(side="left")
        ui.button(actions, "导出日历 .ics", self.export).pack(side="left", padx=self.view.px(8))

    def _model_section(self):
        section = self.view.section(self.view.model_overrides, "日程理解")
        self.view.field(section, "calendar_model_source", "日历模型来源", values=tuple(MODEL_SOURCES))
        self.variables["calendar_model_source"].set(next(label for label, name in MODEL_SOURCES.items() if name == self.active_provider))
        self.local_model = tk.Frame(section, bg=ui.BG)
        self.view.field(self.local_model, "calendar_model_url", "本机 API 地址")
        self.view.field(self.local_model, "calendar_model_name", "本机模型名称")
        self.local_key = self.view.field(self.local_model, "calendar_model_key", "本机 API 密钥",
                                         "留空保留已加密保存的密钥。", secret=True)
        self.detect_button = ui.button(section, "检测日历模型", self.detect)
        self.detect_button.pack(anchor="w", pady=self.view.px(8))
        self.model_status = ui.label(section, color=ui.MUTED, size=9, wraplength=self.view.px(555))
        self.model_status.pack(anchor="w")
        self.keys = {}
        self.update_provider(capture=False)
        self.variables["calendar_model_source"].trace_add("write", self.update_provider)

    def update_provider(self, *_, capture=True):
        if capture:
            self.capture_source()
        self.active_provider = MODEL_SOURCES[self.variables["calendar_model_source"].get()]
        if self.active_provider == "myllm":
            self.local_model.pack_forget()
        else:
            self.local_model.pack(fill="x", before=self.detect_button)
            base, model = self.sources[self.active_provider]
            self.variables["calendar_model_url"].set(base)
            self.variables["calendar_model_name"].set(model)
            self.variables["calendar_model_key"].set(self.keys.get(self.active_provider, ""))
            self.local_key.configure(state="disabled" if self.active_provider == "ollama" else "normal")
        self.model_status.configure(text="")

    def capture_source(self):
        if self.active_provider in PROVIDERS:
            self.sources[self.active_provider] = tuple(self.variables[key].get().strip() for key in
                                                       ("calendar_model_url", "calendar_model_name"))
            if self.active_provider != "ollama":
                self.keys[self.active_provider] = self.variables["calendar_model_key"].get().strip()

    def model_preferences(self, touch_config):
        self.capture_source()
        source = self.active_provider
        result = {"provider": source}
        if source == "myllm":
            model = touch_config["llm_model"]
            if not (touch_config["llm_base_url"] or model):
                return result | {"shared_api_url": "", "myllm_model": ""}
            result["shared_api_url"] = api_endpoint(touch_config["llm_base_url"]).removesuffix("/chat/completions")
        else:
            base, model = self.sources[source]
            result[URL_FIELDS[source]] = local_url(base)
        if not model:
            raise ValueError("请填写日历模型名称。")
        result[MODEL_FIELDS[source]] = model
        return result

    def detect(self):
        try:
            config = {key: self.variables[key].get().strip() for key in ("llm_base_url", "llm_model")}
            candidate = replace(self.calendar.settings, **self.model_preferences(config))
            api_key = (self.variables["llm_api_key"].get().strip() or None
                       if candidate.provider == "myllm" else self.keys.get(candidate.provider) or None)
            client = Ollama(candidate, api_key=api_key)
        except ValueError as error:
            self.model_status.configure(text=str(error))
            return
        self.detect_button.configure(state="disabled")
        self.model_status.configure(text="正在读取模型列表…")
        name = getattr(candidate, MODEL_FIELDS[candidate.provider])
        self.view.app.background_ai("calendar_models", lambda: (name, client.models()))

    def model_result(self, kind, value):
        self.detect_button.configure(state="normal")
        if kind == "calendar_models_error":
            self.model_status.configure(text=value)
        else:
            name, models = value
            marker = " · 已找到 " + name if any(model["name"] == name for model in models) else " · 请核对当前模型名称"
            self.model_status.configure(text=f"检测到 {len(models)} 个模型{marker}")

    def values(self, touch_config):
        return (self.model_preferences(touch_config) | {
            "user_name": self.variables["calendar_user_name"].get().strip(),
            "rotation": ROTATIONS.index(self.variables["calendar_rotation"].get()),
            "theme": THEMES[self.variables["calendar_theme"].get()],
            "ble_enabled": self.variables["calendar_ble_enabled"].get(),
            "autostart": self.variables["calendar_autostart"].get(),
        }, dict(self.keys))

    def save(self, candidate):
        self.calendar.request("save", candidate)

    def forget(self):
        self.calendar.request("forget")

    def export(self):
        name = filedialog.asksaveasfilename(parent=self.view.window, initialfile="DeskBuddy.ics",
                                           defaultextension=".ics", filetypes=[("日历", "*.ics")])
        if name:
            self.calendar.request("export", name)

    def _wechat_page(self):
        section = self.view.section("wechat", "ClawBot", "发“帮我记下…”存便签、“查看日程”查日历，或“未读新闻发给我”取新闻。")
        self.wechat_status = ui.label(section, color=ui.MUTED, wraplength=self.view.px(555))
        self.wechat_status.pack(anchor="w")
        actions = tk.Frame(section, bg=ui.BG)
        actions.pack(anchor="w", pady=self.view.px(12))
        self.login = ui.button(actions, "微信扫码连接", self.start_login)
        self.login.pack(side="left")
        self.pause = ui.button(actions, "暂停接收", self.toggle_wechat)
        self.pause.pack(side="left", padx=self.view.px(8))
        ui.button(actions, "解除绑定", self.disconnect).pack(side="left")
        ui.button(section, "查看未导入便签", self.view.app.show_wechat_rejected).pack(anchor="w")
        self.qr = ui.label(section)
        self.verification = tk.Frame(section, bg=ui.BG)
        self.code = ttk.Entry(self.verification, style="DC.TEntry", width=18)
        self.code.pack(side="left", padx=(0, self.view.px(8)))
        ui.button(self.verification, "提交验证码", self.submit_code).pack(side="left")
        self.qr_content = ""

    def start_login(self):
        self.calendar.request("login")

    def submit_code(self):
        self.calendar.request("verify", self.code.get())
        self.code.delete(0, "end")

    def toggle_wechat(self):
        self.calendar.request("wechat_toggle")

    def disconnect(self):
        if messagebox.askyesno("解除微信绑定", "清除这台电脑上的微信登录？之后可以重新扫码连接。", parent=self.view.window):
            self.calendar.request("wechat_disconnect")

    def refresh(self):
        calendar = self.calendar
        address = calendar.settings.ble_address or "自动发现"
        self.connection.configure(text=f"{calendar.ble_status} · {address}")
        self.wechat_status.configure(text=calendar.wechat_status)
        self.login.configure(state="disabled" if calendar.logging_in else "normal")
        self.pause.configure(text="暂停接收" if calendar.settings.wechat_enabled else "恢复接收",
                             state="normal" if calendar.wechat_connected else "disabled")
        if self.qr_content != calendar.wechat_qr_content:
            self.qr_content = calendar.wechat_qr_content
            if self.qr_content:
                image = qrcode.make(self.qr_content).convert("RGB")
                self.qr.image = ImageTk.PhotoImage(image.resize((225, 225), Image.Resampling.NEAREST))
                self.qr.configure(image=self.qr.image)
                self.qr.pack(anchor="w", pady=self.view.px(12))
            else:
                self.qr.pack_forget()
                self.qr.configure(image="")
                self.qr.image = None
        if calendar.wechat_verify_needed:
            self.verification.pack(anchor="w")
        else:
            self.verification.pack_forget()
