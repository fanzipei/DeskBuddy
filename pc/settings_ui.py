# Copyright 2026 fanzipei. SPDX-License-Identifier: Apache-2.0
"""An on-demand native control window over the existing tray application's state."""
import os
from pathlib import Path
import tkinter as tk
from tkinter import ttk
from PIL import Image, ImageTk

from .core import MAX_NOTES, MAX_NEWS
from .display import FONT_SIZES
from .news_network import PROXY_MODES
from .news_recommender import news_status_text
from .news_feeds import FEEDS
from . import ui
from .model_settings import ModelSettings

PAGES = (
    ("overview", "概览", "设备、内容和后台状态，一眼可见。"),
    ("general", "常规", "设置日常快捷键、便签容量和连接方式。"),
    ("screen", "小屏显示", "调整阅读外观，保存后同步到小屏。"),
    ("news", "新闻推荐", "先筛选标题，再抓取正文生成中文简讯。"),
    ("tools", "快捷工具", "截图识别与文字输入，随手调用。"),
    ("api", "模型服务", "使用你配置的模型处理新闻、截图。"),
)
DESKBUDDY_PAGES = (
    ("overview", "概览", "记日程、写便签，查看两块屏的状态。"),
    ("general", "桌面与快捷键", "设置开机启动、桌面外观和全局快捷键。"),
    ("screen", "设备与显示", "在同一页管理日历屏和触屏。"),
    ("api", "模型", "在这里配置日程、截图和新闻使用的模型。"),
    ("news", "新闻", "管理采集、推荐和新闻队列。"),
    ("wechat", "微信", "连接 ClawBot，接收日程和便签，取阅新闻。"),
)


class SettingsWindow:
    def __init__(self, app):
        self.app, self.px = app, app.px
        self.config = app.repository.snapshot()["config"]
        self.navigation = DESKBUDDY_PAGES if app.calendar else PAGES
        self.theme = app.calendar.settings.theme if app.calendar else "dark"
        if app.calendar:
            ui.use_deskbuddy_palette(app.calendar.settings.theme)
            ui.install_theme(app.root, self.px)
        self.pages, self.nav, self.fields = {}, {}, {}
        self.traces = []
        self.selected = "overview"
        self.window = tk.Toplevel(app.root)
        self.window.withdraw()
        self.window.title("DeskBuddy 设置" if app.calendar else "桌面小伴侣")
        self.window.configure(bg=ui.BG)
        app.settings_window = self.window
        app.settings = {}
        app.settings_status = tk.StringVar(value="")
        app.news_refresh_status = tk.StringVar(value=news_status_text(app.repository.directory))
        app.news_status_checked_at = 0
        self._build_shell()
        self._overview()
        self._general()
        self._screen()
        self._news()
        self._tools("general" if app.calendar else "tools")
        self._api()
        if app.calendar:
            from deskbuddy.settings import CalendarPreferences
            self.calendar_preferences = CalendarPreferences(self, app.calendar)
        self.show_page("overview")
        self.refresh()
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.window.bind("<Escape>", lambda event: self.close())
        self.window.bind("<Control-s>", lambda event: app.save_settings())
        self.window.bind("<MouseWheel>", self._scroll, add="+")
        self.window.update_idletasks()
        width = min(self.px(980), self.window.winfo_screenwidth()-self.px(40))
        height = min(self.px(680), self.window.winfo_screenheight()-self.px(90))
        self.window.minsize(min(self.px(820),width), min(self.px(550),height))
        self.window.geometry(f"{width}x{height}+{(self.window.winfo_screenwidth()-width)//2}+{max(0,(self.window.winfo_screenheight()-height)//2-self.px(20))}")
        ui.dark_titlebar(self.window, not app.calendar or app.calendar.settings.theme == "dark")
        self.window.deiconify()
        self.window.lift()
        self.window.focus_force()

    def watch(self, key, callback):
        variable = self.app.settings[key]
        self.traces.append((variable, variable.trace_add("write", callback)))

    def close(self):
        # Tcl variables keep their trace callbacks alive beyond widget destruction.
        for variable, trace in self.traces:
            variable.trace_remove("write", trace)
        self.traces.clear()
        self.window.destroy()
        self.models = None
        self.calendar_preferences = None
        self.app.settings_ui = self.app.settings_window = None
        self.app.settings.clear()

    def _build_shell(self):
        px = self.px
        status = tk.Frame(self.window, bg=ui.SIDEBAR, height=px(29), highlightbackground=ui.BORDER, highlightthickness=1)
        status.pack(side="bottom", fill="x")
        self.status_connection = ui.label(status, bg=ui.SIDEBAR, color=ui.MUTED, size=8)
        self.status_connection.pack(side="left", padx=px(14), pady=px(5))
        ui.label(status,"关闭窗口后，后台继续运行",bg=ui.SIDEBAR,color=ui.SUBTLE,size=8).pack(side="right",padx=px(14))
        sidebar = tk.Frame(self.window, bg=ui.SIDEBAR, width=px(184))
        sidebar.pack(side="left", fill="y");sidebar.pack_propagate(False)
        brand = tk.Frame(sidebar,bg=ui.SIDEBAR)
        brand.pack(fill="x",padx=px(20),pady=(px(25),px(27)))
        if self.app.calendar:
            icon_path = Path(__file__).resolve().parents[1] / "assets/deskbuddy.png"
            with Image.open(icon_path) as mascot:
                self.brand_icon = ImageTk.PhotoImage(mascot.resize((px(35), px(35)), Image.Resampling.LANCZOS))
            ui.label(brand, bg=ui.SIDEBAR, image=self.brand_icon).pack(side="left", padx=(0, px(6)))
        ui.label(brand,"DeskBuddy" if self.app.calendar else "桌面小伴侣",
                 size=12,bold=True,bg=ui.SIDEBAR).pack(anchor="w")
        for key,title,_ in self.navigation:
            row = tk.Frame(sidebar,bg=ui.SIDEBAR,height=px(40),cursor="hand2")
            row.pack(fill="x",padx=px(8),pady=px(2));row.pack_propagate(False)
            indicator = tk.Frame(row,bg=ui.SIDEBAR,width=px(2));indicator.pack(side="left",fill="y")
            glyph = tk.Canvas(row,width=22,height=22,highlightthickness=0,bg=ui.SIDEBAR)
            glyph.pack(side="left",padx=(px(12),px(9)))
            ui.icon(glyph,key)
            text=ui.label(row,title,bg=ui.SIDEBAR,color=ui.MUTED)
            text.pack(side="left",fill="y")
            target=lambda event=None,value=key:self.show_page(value)
            for widget in (row,indicator,glyph,text):widget.bind("<Button-1>",target)
            row.configure(takefocus=True)
            row.bind("<Return>",target);row.bind("<space>",target)
            row.bind("<FocusIn>",lambda event,w=row:w.configure(highlightbackground=ui.ACCENT,highlightthickness=1))
            row.bind("<FocusOut>",lambda event,w=row:w.configure(highlightthickness=0))
            self.nav[key]=(row,indicator,glyph,text)
        foot=tk.Frame(sidebar,bg=ui.SIDEBAR)
        foot.pack(side="bottom",fill="x",padx=px(17),pady=px(18))
        self.compose_shortcut=ui.label(foot,"写便签 · " + self.config["compose_hotkey"],bg=ui.SIDEBAR,color=ui.SUBTLE,size=8)
        self.compose_shortcut.pack(pady=(px(8),0))
        tk.Frame(self.window,bg=ui.BORDER,width=1).pack(side="left",fill="y")
        workspace=tk.Frame(self.window,bg=ui.BG)
        workspace.pack(side="left",fill="both",expand=True)
        top=tk.Frame(workspace,bg=ui.BG,height=px(44))
        top.pack(fill="x");top.pack_propagate(False)
        self.breadcrumb=ui.label(top,"设置",color=ui.MUTED,size=9)
        self.breadcrumb.pack(side="left",padx=px(30))
        self.connection=ui.label(top,color=ui.SUCCESS,size=9)
        self.connection.pack(side="right",padx=px(26))
        tk.Frame(workspace,bg=ui.BORDER,height=1).pack(fill="x")
        actions=tk.Frame(workspace,bg=ui.BG)
        actions.pack(side="bottom",fill="x")
        tk.Frame(actions,bg=ui.BORDER,height=1).pack(fill="x")
        row=tk.Frame(actions,bg=ui.BG,padx=px(26),pady=px(15));row.pack(fill="x")
        ui.label(row,textvariable=self.app.settings_status,color=ui.WARNING,size=9,wraplength=px(340)).pack(side="left",fill="x",expand=True)
        ui.button(row,"关闭",self.close).pack(side="right",padx=(px(8),0))
        self.app.settings_save=ui.button(row,"保存更改",self.app.save_settings,primary=True)
        self.app.settings_save.pack(side="right")
        self.host=tk.Frame(workspace,bg=ui.BG);self.host.pack(fill="both",expand=True)
        for key,title,description in self.navigation:
            page=ui.ScrollPage(self.host,px)
            if key != "api":
                ui.label(page.inner,title,size=21).pack(anchor="w")
                ui.label(page.inner,description,color=ui.MUTED,wraplength=px(560)).pack(anchor="w",pady=(px(7),px(25)))
            self.pages[key]=page

    def show_page(self, key):
        if self.app.calendar and key in ("calendar", "tools"):
            key = "general" if key == "tools" else "screen"
        if key not in self.pages:return
        for page in self.pages.values():page.frame.pack_forget()
        self.pages[key].frame.pack(fill="both",expand=True)
        self.selected=key
        title=next(title for value,title,_ in self.navigation if value==key)
        self.breadcrumb.configure(text="设置" if key == "overview" else f"设置  /  {title}")
        for value,(row,indicator,glyph,text) in self.nav.items():
            active=value==key;bg=ui.SELECTED if active else ui.SIDEBAR
            row.configure(bg=bg);indicator.configure(bg=ui.ACCENT if active else bg)
            glyph.configure(bg=bg);ui.icon(glyph,value,ui.TEXT if active else ui.MUTED)
            text.configure(bg=bg,fg=ui.TEXT if active else ui.MUTED)
        if key == "api":
            self.models.refresh()

    def _scroll(self,event):
        if isinstance(event.widget,(tk.Text,ttk.Combobox,ttk.Spinbox)):return
        self.pages[self.selected].scroll(event.delta)

    def section(self,key,title,description=None):
        parent=self.pages[key].inner if isinstance(key, str) else key
        ui.label(parent,title,size=11,bold=True).pack(anchor="w",pady=(self.px(5),self.px(10)))
        if description:
            ui.label(parent,description,color=ui.MUTED,size=9,wraplength=self.px(565)).pack(anchor="w",pady=(0,self.px(15)))
        result=tk.Frame(parent,bg=ui.BG)
        result.pack(fill="x",pady=(0,self.px(22)))
        return result

    def field(self,parent,key,title,hint="",values=None,maximum=None,secret=False):
        row=tk.Frame(parent,bg=ui.BG);row.pack(fill="x",pady=self.px(8))
        row.columnconfigure(0,weight=1)
        copy=tk.Frame(row,bg=ui.BG);copy.grid(row=0,column=0,sticky="nw",padx=(0,self.px(16)))
        ui.label(copy,title).pack(anchor="w")
        if hint:ui.label(copy,hint,color=ui.MUTED,size=8,wraplength=self.px(235)).pack(anchor="w",pady=(self.px(4),0))
        value=self.config.get(key,"")
        if key=="screen_theme":value="黑底白字" if value=="dark" else "白底黑字"
        if key=="news_proxy_mode":value=PROXY_MODES.get(value,PROXY_MODES["auto"])
        variable=tk.StringVar(value=str(value));self.app.settings[key]=variable
        if values is not None:
            entry=ttk.Combobox(row,textvariable=variable,values=values,state="readonly",width=27,style="DC.TCombobox")
        elif maximum is not None:
            entry=ttk.Spinbox(row,textvariable=variable,from_=0 if key=="screen_line_spacing" else 1,to=maximum,width=27,style="DC.TSpinbox")
        else:
            entry=ttk.Entry(row,textvariable=variable,width=29,show="●" if secret else "",style="DC.TEntry")
        entry.grid(row=0,column=1,sticky="ne")
        self.fields[key]=entry
        return entry

    def check(self,parent,key,title,hint=""):
        variable=tk.BooleanVar(value=self.config.get(key,False));self.app.settings[key]=variable
        ttk.Checkbutton(parent,text=title,variable=variable,style="DC.TCheckbutton").pack(anchor="w",pady=(0,self.px(6)))
        if hint:ui.label(parent,hint,color=ui.MUTED,size=9,wraplength=self.px(560)).pack(anchor="w",padx=(self.px(25),0),pady=(0,self.px(13)))

    def _overview(self):
        px=self.px;parent=self.pages["overview"].inner
        if self.app.calendar:
            actions = tk.Frame(parent, bg=ui.BG)
            actions.pack(fill="x", pady=(0, px(22)))
            ui.button(actions, "＋ 记日程", lambda: self.app.calendar.request("calendar_input"), primary=True).pack(side="left")
            ui.button(actions, "＋ 写便签", lambda: self.app.calendar.request("touch_input")).pack(side="left", padx=px(8))
        cards=tk.Frame(parent,bg=ui.BG);cards.pack(fill="x",pady=(0,px(25)))
        self.metrics=[]
        card_titles = ("日历屏", "触屏", "待同步便签") if self.app.calendar else ("设备连接","便签容量","新闻队列")
        for i,title in enumerate(card_titles):
            cards.columnconfigure(i,weight=1,uniform="metric")
            card=tk.Frame(cards,bg=ui.SURFACE,highlightbackground=ui.BORDER,highlightthickness=1,padx=px(17),pady=px(16))
            card.grid(row=0,column=i,sticky="nsew",padx=(0,px(10) if i<2 else 0))
            ui.label(card,title,bg=ui.SURFACE,color=ui.MUTED,size=9).pack(anchor="w")
            value=ui.label(card,"—",size=19,bg=ui.SURFACE);value.pack(anchor="w",pady=(px(10),0))
            self.metrics.append(value)
        section=self.section("overview","新闻动态")
        self.overview_news=ui.label(section,textvariable=self.app.news_refresh_status,color=ui.MUTED,wraplength=px(570))
        self.overview_news.pack(anchor="w",pady=(0,px(13)))
        actions=tk.Frame(section,bg=ui.BG);actions.pack(anchor="w")
        ui.button(actions,"立即更新",self.app.bridge.refresh_news).pack(side="left")
        ui.button(actions,"推荐设置",lambda:self.show_page("news")).pack(side="left",padx=px(8))
        section=self.section("overview","最近的便签")
        self.recent_notes=tk.Frame(section,bg=ui.BG);self.recent_notes.pack(fill="x")
        self.notes_signature=None
        if not self.app.calendar:
            section=self.section("overview","快捷操作")
            for text,action in (("输入便签","show_input"),("截图识别","start_screenshot")):
                ui.button(section,text,app_command(self.app,action)).pack(side="left",padx=(0,px(8)))

    def _general(self):
        section=self.section("general","快捷键")
        self.field(section,"capture_hotkey","划选发送","选中文字后，静默发送到小屏。")
        self.field(section,"compose_hotkey","输入便签","随时打开托盘附近的输入框。")
        if not self.app.calendar:
            section=self.section("general","内容与连接")
            self.field(section,"note_limit","便签上限","满额时替换最早未置顶的便签。",maximum=MAX_NOTES)
            self.field(section,"device_address","蓝牙地址","留空自动查找；指定地址可固定设备。")
        ui.label(section,"Enter 发送便签，Shift+Enter 换行，Esc 收起输入框。",color=ui.MUTED,size=9,
                 wraplength=self.px(560)).pack(anchor="w",pady=(self.px(13),0))

    def _screen(self):
        if self.app.calendar:
            parent = self.pages["screen"].inner
            controls = tk.Frame(parent, bg=ui.BG)
            controls.pack(fill="x", pady=(0, self.px(18)))
            self.device_sections = {name: tk.Frame(parent, bg=ui.BG) for name in ("日历屏", "触屏")}
            self.device_buttons = {}
            for name in self.device_sections:
                button = ui.button(controls, name, lambda choice=name: self.select_device(choice))
                button.pack(side="left", padx=(0, self.px(8)))
                self.device_buttons[name] = button
            self.select_device("日历屏")
            target = self.device_sections["触屏"]
        else:
            target = "screen"
        section=self.section(target,"触屏设置" if self.app.calendar else "阅读外观")
        if self.app.calendar:
            self.field(section,"device_address","蓝牙地址","留空自动查找。")
            self.field(section,"note_limit","便签上限","满额时替换最早未置顶的便签。",maximum=MAX_NOTES)
        self.field(section,"screen_theme","显示主题",values=("白底黑字","黑底白字"))
        self.field(section,"screen_font_size","字体大小","单位为像素。",values=FONT_SIZES)
        self.field(section,"screen_line_spacing","额外行距","便签与新闻使用同一套显示设置。",maximum=16)
        self.check(section,"screen_show_hints","显示屏幕底部的操作提示")
        section=self.section(target,"阅读预览")
        self.preview=tk.Canvas(section,height=self.px(140),bg=ui.SURFACE,highlightthickness=1,highlightbackground=ui.BORDER)
        self.preview.pack(fill="x")
        self.preview.bind("<Configure>",lambda event:self._preview())
        for key in ("screen_theme","screen_font_size","screen_line_spacing"):
            self.watch(key, lambda *args:self._preview())

    def select_device(self, selected):
        for name, frame in self.device_sections.items():
            frame.pack_forget()
            self.device_buttons[name].configure(style="Primary.DC.TButton" if name == selected else "DC.TButton")
        self.device_sections[selected].pack(fill="x")
        self.pages["screen"].canvas.yview_moveto(0)

    def _preview(self):
        try:
            dark=self.app.settings["screen_theme"].get()=="黑底白字"
            size=max(10,int(self.app.settings["screen_font_size"].get())//2)
            spacing=int(self.app.settings["screen_line_spacing"].get())
        except (ValueError,KeyError):return
        bg="#161b22" if dark else "#f3f5f7";fg="#e4e9f0" if dark else "#222831"
        self.preview.configure(bg=bg);self.preview.delete("all")
        self.preview.create_text(self.px(20),self.px(20),anchor="nw",text="便签  /  阅读预览",fill="#8b95a4" if dark else "#687382",font=(ui.FONT,9))
        for index,line in enumerate(("把重要的事留在眼前。","让桌面保持专注与从容。")):
            self.preview.create_text(self.px(20),self.px(52+index*(size*1.7+spacing/2)),anchor="nw",text=line,fill=fg,
                font=(ui.FONT,size),width=max(10,self.preview.winfo_width()-self.px(40)))
        self.preview.create_text(self.preview.winfo_width()-self.px(18),self.px(20),anchor="ne",
            text=f"{self.app.settings['screen_font_size'].get()} px · 行距 {spacing}",fill="#8b95a4" if dark else "#687382",font=(ui.FONT,8))

    def _news(self):
        px=self.px
        section=self.section("news","采集状态")
        ui.label(section,textvariable=self.app.news_refresh_status,color=ui.MUTED,wraplength=px(570)).pack(anchor="w",pady=(0,px(13)))
        actions=tk.Frame(section,bg=ui.BG);actions.pack(anchor="w")
        ui.button(actions,"立即收集筛选",self.app.bridge.refresh_news).pack(side="left")
        ui.button(actions,"查看 / 编辑偏好",lambda:os.startfile(str(self.app.bridge.recommender.preferences.path))).pack(side="left",padx=px(8))
        section=self.section("news","个性化推荐")
        self.check(section,"news_personalized","启用个性化 RSS 推荐",f"{len(FEEDS)} 个订阅源，每 15 分钟收集一次。入选后才读取正文并生成中文简讯。")
        self.field(section,"news_limit","新闻队列容量","默认 30 条。满额先淘汰已读且未置顶的旧新闻，再淘汰未读；置顶固定保留。",maximum=MAX_NEWS)
        ui.label(section,"少量成功或整轮失败都不会清空旧队列。\n小屏累计新消息数是历史到达数，不是当前队列长度。",color=ui.MUTED,size=9,wraplength=px(560)).pack(anchor="w",pady=(0,px(10)))
        self.field(section,"news_exploration_percent","探索比例（%）","预留给较少展示的话题，默认 30%，范围 10–60%。",maximum=60)
        self.field(section,"news_learning_threshold","偏好学习门槛","累计到指定数量的主动反馈后，学习一轮。",maximum=200)
        ui.label(section,"置顶 > PC 打开 > 滑过；确认删除为负反馈。\n普通滑动只作辅助，不计入主动反馈门槛。",color=ui.MUTED,size=9,wraplength=px(560)).pack(anchor="w",pady=(px(10),0))
        ui.label(section,"探索新闻标记“探索”，穿插在已有兴趣新闻之间。\n主题与来源会轮换，一两条删除不会封闭整个领域。",color=ui.MUTED,size=9,wraplength=px(560)).pack(anchor="w",pady=(px(10),0))
        section=self.section("news","网络连接","代理只用于新闻抓取；模型 API 连接使用系统网络设置。")
        self.field(section,"news_proxy_mode","新闻代理",values=tuple(PROXY_MODES.values()))
        self.app.news_proxy_entry=self.field(section,"news_proxy_url","代理地址","例如 http://127.0.0.1:7897")
        def proxy_changed(*args):
            self.app.news_proxy_entry.configure(state="normal" if self.app.settings["news_proxy_mode"].get()==PROXY_MODES["custom"] else "disabled")
        self.watch("news_proxy_mode", proxy_changed)
        proxy_changed()
        section=self.section("news","兼容模式","关闭个性化推荐后，使用原有的 Hacker News / GDELT。")
        self.field(section,"gdelt_query","GDELT 查询","仅在兼容模式下使用。")

    def _tools(self, page):
        if not self.app.calendar:
            self._legacy_wechat()
        section=self.section(page,"截图识别","框选文字或聊天内容，识别结果可发到触屏。")
        self.field(section,"screenshot_hotkey","截图快捷键")
        self.check(section,"screenshot_enabled","启用截图识别","先验证共享模型的图片能力。")
        ui.button(section,"查看模型设置",lambda:self.show_page("api")).pack(anchor="w")

    def _legacy_wechat(self):
        section=self.section('tools','手机微信便签','与桌面日历共享 ClawBot：说“帮我记下…”存便签，提醒或日期时间交给日历；不明确时在微信追问。两个后台需运行。')
        self.wechat_status=tk.StringVar(value='未连接微信。')
        ui.label(section,textvariable=self.wechat_status,color=ui.MUTED,size=9,wraplength=self.px(560)).pack(anchor='w')
        actions=tk.Frame(section,bg=ui.BG);actions.pack(anchor='w',pady=self.px(12))
        ui.button(actions,'共享日历连接',self.app.use_calendar_wechat).pack(side='left')
        ui.button(actions,'暂停 / 继续',lambda:self.app.wechat.pause()).pack(side='left',padx=self.px(7))
        ui.button(actions,'停止此接入',lambda:self.app.wechat.disconnect()).pack(side='left')
        self.wechat_direct_button=ui.button(section,'独立扫码接入',self.app.show_wechat_login)
        self.wechat_direct_button.pack(anchor='w',pady=(0,self.px(8)))
        ui.button(section,'查看未导入文本',self.app.show_wechat_rejected).pack(anchor='w')
        ui.label(section,'仍可用“便签：…”或“日历：…”指定去向，无需重新扫码。\n便签判定不调用大模型；微信追问前不会写入任何应用。',color=ui.MUTED,size=9,wraplength=self.px(560)).pack(anchor='w',pady=(self.px(10),0))

    def _api(self):
        self.models = ModelSettings(self)
        section = self.section("news", "中文新闻简讯")
        self.check(section, "llm_enabled", "为 Hacker News / GDELT 生成中文简讯")

    def refresh(self):
        snapshot=self.app.repository.snapshot();config=snapshot["config"]
        connected=bool(self.app.connected)
        self.compose_shortcut.configure(text="写便签 · " + config["compose_hotkey"])
        self.connection.configure(text="●  设备已连接" if connected else "○  等待设备连接",fg=ui.SUCCESS if connected else ui.MUTED)
        self.status_connection.configure(text=("蓝牙已连接" if connected else "蓝牙等待连接")+f"   ·   待发送 {len(snapshot['outbox'])} 条")
        if self.app.calendar:
            values = ("已连接" if self.app.calendar.calendar_linked else "未连接",
                      "已连接" if connected else "未连接", str(len(snapshot["outbox"])))
        else:
            values = ("已连接" if connected else "等待连接", f"{len(snapshot['notes'])} / {config['note_limit']}",
                      f"{len(snapshot['news'])} / {config['news_limit']}")
        for label,value in zip(self.metrics,values):
            label.configure(text=value)
        self.app.news_refresh_status.set(news_status_text(self.app.repository.directory,snapshot))
        if self.app.calendar:
            self.calendar_preferences.refresh()
        elif getattr(self.app,'wechat',None) is not None:
            self.wechat_status.set(self.app.wechat.status())
            self.wechat_direct_button.configure(state='disabled' if self.app.wechat.state.get('source')=='calendar' else 'normal')
        notes=snapshot["notes"]
        signature=tuple((n["id"],n["text"],n.get("pinned")) for n in notes)
        if signature!=self.notes_signature:
            self.notes_signature=signature
            for child in self.recent_notes.winfo_children():child.destroy()
            for note in notes[-3:][::-1]:
                row=tk.Frame(self.recent_notes,bg=ui.BG);row.pack(fill="x",pady=self.px(6))
                ui.button(row,"查看",lambda n=dict(note):self.app.show_note(n)).pack(side="right",padx=(self.px(12),0))
                text=("●  " if note.get("pinned") else "")+" ".join(note["text"].split())
                ui.label(row,text[:54]+("…" if len(text)>54 else ""),color=ui.MUTED,wraplength=self.px(460)).pack(side="left",anchor="w")
            if not notes:ui.label(self.recent_notes,"还没有便签。输入一条，把它送到桌边。",color=ui.MUTED).pack(anchor="w")


def app_command(app,name):
    return lambda:getattr(app,name)()
