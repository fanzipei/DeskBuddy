"""Calendar and WeChat pages for the shared DeskBuddy settings window."""
import logging

from .api_profiles import route_model

ROTATIONS = ("竖屏 0°", "横屏 90°", "竖屏 180°", "横屏 270°")
THEMES = {"浅色": "light", "深色": "dark"}


class CalendarPreferences:
    def __init__(self, view, calendar):
        self.view, self.calendar = view, calendar
        self.variables = view.app.settings
        settings = calendar.settings
        self._calendar_page(settings)
        self._wechat_page()

    def _calendar_page(self, settings):
        import tkinter as tk
        from pc import ui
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

    def values(self, config):
        routed = route_model(config, "calendar")
        return {
            "provider": "myllm", "shared_api_url": routed["llm_base_url"], "myllm_model": routed["llm_model"],
            "shared_api_key_ref": routed["llm_key_ref"],
            "user_name": self.variables["calendar_user_name"].get().strip(),
            "rotation": ROTATIONS.index(self.variables["calendar_rotation"].get()),
            "theme": THEMES[self.variables["calendar_theme"].get()],
            "ble_enabled": self.variables["calendar_ble_enabled"].get(),
            "autostart": self.variables["calendar_autostart"].get(),
        }

    def forget(self):
        self.calendar.request("forget")

    def export(self):
        from tkinter import filedialog
        name = filedialog.asksaveasfilename(parent=self.view.window, initialfile="DeskBuddy.ics",
                                           defaultextension=".ics", filetypes=[("日历", "*.ics")])
        if name:
            self.calendar.request("export", name)

    def _wechat_page(self):
        import tkinter as tk
        from tkinter import ttk
        from pc import ui
        section = self.view.section("wechat", "ClawBot", "发“帮我记下…”存便签、“查看日程”查日历，或“未读新闻发给我”取新闻。")
        self.wechat_status = ui.label(section, color=ui.MUTED, wraplength=self.view.px(555))
        self.wechat_status.pack(anchor="w")
        self.qr = ui.label(section)
        actions = self.wechat_actions = tk.Frame(section, bg=ui.BG)
        actions.pack(anchor="w", pady=self.view.px(12))
        self.login = ui.button(actions, "微信扫码连接", self.start_login)
        self.login.pack(side="left")
        self.pause = ui.button(actions, "暂停接收", self.toggle_wechat)
        self.pause.pack(side="left", padx=self.view.px(8))
        ui.button(actions, "解除绑定", self.disconnect).pack(side="left")
        ui.button(section, "查看未导入便签", self.view.app.show_wechat_rejected).pack(anchor="w")
        self.verification = tk.Frame(section, bg=ui.BG)
        self.code = ttk.Entry(self.verification, style="DC.TEntry", width=18)
        self.code.pack(side="left", padx=(0, self.view.px(8)))
        ui.button(self.verification, "提交验证码", self.submit_code).pack(side="left")
        self.qr_content = ""

    def start_login(self):
        self.login.configure(state="disabled")
        self.wechat_status.configure(text="正在获取微信登录二维码…")
        self.calendar.request("login")

    def submit_code(self):
        self.calendar.request("verify", self.code.get())
        self.code.delete(0, "end")

    def toggle_wechat(self):
        self.calendar.request("wechat_toggle")

    def disconnect(self):
        from tkinter import messagebox
        if messagebox.askyesno("解除微信绑定", "清除这台电脑上的微信登录？之后可以重新扫码连接。", parent=self.view.window):
            self.calendar.request("wechat_disconnect")

    def refresh(self):
        import tkinter as tk
        from PIL import ImageTk
        import qrcode
        calendar = self.calendar
        address = calendar.settings.ble_address or "自动发现"
        self.connection.configure(text=f"{calendar.ble_status} · {address}")
        self.wechat_status.configure(text=calendar.wechat_status)
        self.login.configure(state="disabled" if calendar.logging_in else "normal")
        self.pause.configure(text="暂停接收" if calendar.settings.wechat_enabled else "恢复接收",
                             state="normal" if calendar.wechat_connected else "disabled")
        content = calendar.wechat_qr_content
        if self.qr_content != content:
            self.qr.pack_forget()
            self.qr.configure(image="")
            self.qr.image = None
            self.qr_content = ""
            if content:
                try:
                    code = qrcode.QRCode(border=4)
                    code.add_data(content)
                    code.make(fit=True)
                    # Render whole pixels per module, including the white margin.
                    code.box_size = max(3, self.view.px(200) // (code.modules_count + 2 * code.border))
                    image = code.make_image().convert("RGB")
                    self.qr.image = ImageTk.PhotoImage(image, master=self.qr)
                    self.qr.configure(image=self.qr.image)
                    self.qr.pack(before=self.wechat_actions, anchor="w", pady=(self.view.px(10), 0))
                    self.qr_content = content
                    self.view.pages["wechat"].canvas.yview_moveto(0)
                    logging.info("WeChat QR rendered in settings")
                except (ValueError, qrcode.exceptions.DataOverflowError, tk.TclError, RuntimeError):
                    self.wechat_status.configure(text="二维码显示失败，正在重新加载…")
        if calendar.wechat_verify_needed:
            self.verification.pack(anchor="w")
        else:
            self.verification.pack_forget()
