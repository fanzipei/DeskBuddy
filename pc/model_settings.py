"""Shared editor for named OpenAI-compatible API profiles."""
from copy import deepcopy
from urllib.parse import urlsplit
from uuid import uuid4

from deskbuddy.api_profiles import DEFAULT_API, NEEDS_KEY, PURPOSES, api_profile, route_model
from .ai import AiClient
from .summarizer import api_endpoint

FOLLOW_DEFAULT = "使用默认接口"


def confirm_server(view, message):
    if hasattr(view, "control"):
        return view.control.confirm("确认接口地址", message)
    from tkinter import messagebox
    return messagebox.askyesno("确认接口地址", message, parent=view.window, default="no")


class ModelSettings:
    def init_profiles(self, view):
        self.view, self.app = view, view.app
        self.fields = self.app.settings
        self.profiles = deepcopy(view.config["model_apis"])
        self.routes = dict(view.config.get("model_routes", {}))
        self.pending_keys = {}
        self.approved = set()
        self.picked = None
        self.verification = None
        self.selected = DEFAULT_API
        self.loading = False
        self.request = None
        self.model_ids = ()

    def __init__(self, view):
        import tkinter as tk
        from . import ui
        self.init_profiles(view)
        self.px = view.px
        px = self.px
        body = view.pages["api"].inner
        heading = tk.Frame(body, bg=ui.BG)
        heading.pack(fill="x", pady=(0, px(16)))
        ui.label(heading, "模型设置", size=18, bold=True).pack(side="left")
        tabs = tk.Frame(heading, bg=ui.BORDER, padx=1, pady=1)
        tabs.pack(side="right")
        self.tabs = {}
        self.panels = {}
        for key, title in (("profiles", "接口配置"), ("routes", "用途分配")):
            tab = ui.button(tabs, title, lambda name=key: self.show_tab(name), width=8)
            tab.pack(side="left")
            self.tabs[key] = tab
            self.panels[key] = tk.Frame(body, bg=ui.INPUT, highlightbackground=ui.BORDER,
                                        highlightthickness=1)
        self.build_editor(self.panels["profiles"])
        self.build_routes(self.panels["routes"])
        view.watch("model_name", self.rename)
        self.show_tab("profiles")
        self.load_editor(DEFAULT_API, refresh=False)

    def show_tab(self, key):
        for name, panel in self.panels.items():
            active = name == key
            self.tabs[name].configure(style="Primary.DC.TButton" if active else "DC.TButton")
            if active:
                panel.pack(fill="x")
            else:
                panel.pack_forget()
        if key == "routes":
            self.update_routes()
        self.view.pages["api"].canvas.yview_moveto(0)

    def control(self, parent, key, *, choices=False, secret=False):
        import tkinter as tk
        from tkinter import ttk
        variable = self.fields[key] = tk.StringVar(master=parent)
        if choices:
            widget = ttk.Combobox(parent, textvariable=variable, state="readonly",
                                  style="DC.TCombobox", width=1, exportselection=False)
            widget.bind("<<ComboboxSelected>>", lambda _: widget.selection_clear(), add="+")
        else:
            widget = ttk.Entry(parent, textvariable=variable, style="DC.TEntry",
                               show="●" if secret else "", width=1)
        self.view.fields[key] = widget
        return widget

    def build_editor(self, panel):
        import tkinter as tk
        from . import ui
        px = self.px
        bar = tk.Frame(panel, bg=ui.SURFACE, padx=px(18), pady=px(13))
        bar.pack(fill="x")
        bar.columnconfigure(1, weight=1)
        ui.label(bar, "当前接口", bold=True, bg=ui.SURFACE).grid(row=0, column=0, sticky="w")
        self.selector = self.control(bar, "model_profile", choices=True)
        self.selector.grid(row=0, column=1, sticky="ew", padx=(px(20), px(10)))
        self.selector.bind("<<ComboboxSelected>>", self.switch, add="+")
        self.badge = ui.label(bar, "默认", size=9, bg=ui.SELECTED, color=ui.SUCCESS,
                              padx=px(8), pady=px(3))
        self.badge.grid(row=0, column=2, padx=(0, px(12)))
        ui.button(bar, "＋ 新增", self.add, width=6).grid(row=0, column=3)
        self.delete_button = ui.button(bar, "移除", self.delete, width=4)
        self.delete_button.grid(row=0, column=4, padx=(px(4), 0))
        tk.Frame(panel, bg=ui.BORDER, height=1).pack(fill="x")

        form = tk.Frame(panel, bg=ui.INPUT, padx=px(18), pady=px(12))
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)
        for row, (title, key) in enumerate((("接口名称", "model_name"), ("API 地址", "model_base"),
                                            ("API 密钥", "model_key"), ("模型", "model_id"))):
            ui.label(form, title, bg=ui.INPUT).grid(row=row*2, column=0, sticky="w",
                                                    padx=(0, px(20)), pady=px(5))
            entry = self.control(form, key, choices=key == "model_id", secret=key == "model_key")
            entry.grid(row=row*2, column=1, columnspan=1 if key == "model_id" else 2,
                       sticky="ew", pady=px(5))
            if key in ("model_base", "model_key"):
                self.view.watch(key, self.invalidate)
                entry.bind("<Return>", lambda _: self.refresh())
        self.model = self.view.fields["model_id"]
        self.key_entry = self.view.fields["model_key"]
        self.key_status = ui.label(form, color=ui.MUTED, size=9, bg=ui.INPUT)
        self.key_status.grid(row=5, column=1, columnspan=2, sticky="w", pady=(0, px(5)))
        self.refresh_button = ui.button(form, "刷新列表", self.refresh, width=7)
        self.refresh_button.grid(row=6, column=2, padx=(px(10), 0))
        self.view.watch("model_id", self.model_changed)
        tk.Frame(panel, bg=ui.BORDER, height=1).pack(fill="x")
        footer = tk.Frame(panel, bg=ui.INPUT, padx=px(18), pady=px(13))
        footer.pack(fill="x")
        self.app.verify_button = ui.button(footer, "验证图片", lambda: self.verify(True), width=10)
        self.app.verify_button.pack(side="right")
        self.text_button = ui.button(footer, "验证文字", lambda: self.verify(False), width=7)
        self.text_button.pack(side="right", padx=px(8))
        self.indicator = ui.label(footer, "●", size=8, color=ui.MUTED, bg=ui.INPUT)
        self.indicator.pack(side="left", padx=(0, px(5)))
        self.status = ui.label(footer, color=ui.MUTED, bg=ui.INPUT, size=9, wraplength=px(230))
        self.status.pack(side="left", fill="x", expand=True)
        self.status.bind("<Configure>", lambda e: self.status.configure(wraplength=max(1, e.width-4)))

    def message(self, text, state=None):
        from . import ui
        color = {"ok": ui.SUCCESS, "warning": ui.WARNING}.get(state, ui.MUTED)
        self.indicator.configure(fg=color)
        self.status.configure(text=text, fg=color)

    def build_routes(self, panel):
        import tkinter as tk
        from . import ui
        px = self.px
        table = tk.Frame(panel, bg=ui.INPUT)
        table.pack(fill="x")
        table.columnconfigure(1, weight=1, uniform="api")
        table.columnconfigure(2, weight=1, uniform="api")
        for col, label in enumerate(("用途", "使用接口", "对应模型")):
            ui.label(table, label, size=9, bold=True, bg=ui.SURFACE, color=ui.MUTED,
                     padx=px(18), pady=px(12)).grid(row=0, column=col, sticky="ew")
        self.route_selectors = {}
        self.route_models = {}
        for i, (purpose, title) in enumerate(PURPOSES.items(), 1):
            tk.Frame(table, bg=ui.BORDER, height=1).grid(row=2*i-1, column=0, columnspan=3, sticky="ew")
            ui.label(table, title, bg=ui.INPUT, padx=px(18)).grid(row=2*i, column=0, sticky="w")
            widget = self.control(table, "model_route_" + purpose, choices=True)
            widget.grid(row=2*i, column=1, sticky="ew", padx=(px(12), px(4)), pady=px(9))
            widget.bind("<<ComboboxSelected>>", lambda _, use=purpose: self.set_route(use), add="+")
            self.route_selectors[purpose] = widget
            output = ui.label(table, bg=ui.INPUT, size=9, color=ui.MUTED, width=1)
            output.grid(row=2*i, column=2, sticky="ew", padx=px(18))
            output.bind("<Configure>", lambda e: e.widget.configure(wraplength=max(1, e.width-4)))
            self.route_models[purpose] = output

    def update_routes(self):
        for purpose, label in self.route_models.items():
            key = self.routes.get(purpose) or DEFAULT_API
            model = (self.fields["model_id"].get() if key == self.selected
                     else self.profiles[key]["model"])
            label.configure(text=model or "未选择模型")

    def names(self):
        return {profile["name"]: identifier for identifier, profile in self.profiles.items()}

    def sync_selectors(self):
        names = tuple(self.names())
        self.selector.configure(values=names)
        self.fields["model_profile"].set(self.profiles[self.selected]["name"])
        for purpose, widget in self.route_selectors.items():
            widget.configure(values=(FOLLOW_DEFAULT, *names))
            profile = self.profiles.get(self.routes.get(purpose))
            self.fields["model_route_" + purpose].set(profile["name"] if profile else FOLLOW_DEFAULT)

    def set_route(self, purpose):
        self.routes[purpose] = self.names().get(self.fields["model_route_" + purpose].get(), "")
        self.update_routes()
        if purpose == "screenshot":
            self.reset_verification()
            self.message("截图接口已调整，可重新验证图片。")

    def verification_target(self):
        if self.selected == DEFAULT_API:
            return self.routes.get("screenshot") or DEFAULT_API
        return self.selected

    def load_editor(self, identifier, *, refresh=True):
        self.selected = identifier
        self.picked = None
        self.loading = True
        profile = self.profiles[identifier]
        for field, value in (("name", profile["name"]), ("base", profile["base"]),
                             ("id", profile["model"]), ("key", "")):
            self.fields["model_" + field].set(value)
        self.loading = False
        self.sync_selectors()
        self.show_profile_actions(identifier == DEFAULT_API)
        self.invalidate()
        if refresh:
            self.refresh()

    def show_profile_actions(self, default):
        if default:
            self.badge.grid()
            self.delete_button.grid_remove()
        else:
            self.badge.grid_remove()
            self.delete_button.grid()

    def invalidate(self, *_):
        if self.loading:
            return
        self.request = None
        self.model_ids = ()
        self.model.configure(values=(), state="disabled")
        self.refresh_button.configure(state="normal")
        self.reset_verification()
        self.describe_key()
        self.message("可沿用当前模型，或刷新列表重新选择。")

    def describe_key(self):
        profile = self.draft_profile()
        ref = profile["key_ref"]
        if self.fields["model_key"].get().strip() or ref in self.pending_keys:
            hint = "已输入新密钥，保存后生效"
        elif ref == NEEDS_KEY:
            hint = "此接口尚未保存密钥，请输入一次后保存。"
        elif ref:
            hint = "密钥已在本机保存，留空不更改"
        else:
            hint = "未设置密钥，免密接口可留空"
        self.key_status.configure(text=hint)

    def authorize(self, profile):
        # Never send an existing credential to a new server on a keystroke.
        base = api_endpoint(profile["base"]).removesuffix("/chat/completions")
        old = self.profiles[self.selected]
        if profile["key_ref"] in ("", NEEDS_KEY) or self.fields["model_key"].get().strip() or not old["base"]:
            return
        previous = urlsplit(old["base"])
        target = urlsplit(base)
        if previous[:2] == target[:2]:
            return
        approval = (self.selected, profile["key_ref"], base)
        if approval in self.approved:
            return
        if not confirm_server(self.view,
                f"「{profile['name']}」将改用新的服务器。\n\n原地址：{previous.netloc}\n新地址：{base}\n\n确认将此接口的原密钥用于新地址？"):
            raise ValueError("已取消使用原密钥，未向新服务器发送请求。")
        self.approved.add(approval)

    def draft_profile(self):
        old = self.profiles[self.selected]
        name = self.fields["model_name"].get().strip()
        base = self.fields["model_base"].get().strip()
        model = self.fields["model_id"].get().strip()
        return api_profile(name, base, model, old["key_ref"])

    def name_available(self, name):
        return bool(name) and name.casefold() != FOLLOW_DEFAULT.casefold() and not any(
            profile["name"].casefold() == name.casefold() for identifier, profile in self.profiles.items()
            if identifier != self.selected
        )

    def rename(self, *_):
        name = self.fields["model_name"].get().strip()
        if not self.loading and self.name_available(name):
            self.profiles[self.selected]["name"] = name
            self.sync_selectors()

    def store_editor(self):
        old = self.profiles[self.selected]
        current = self.draft_profile()
        name = current["name"]
        if not self.name_available(name):
            raise ValueError("请为模型接口填写唯一名称。")
        if not current["base"] and (current["model"] or old["base"] or self.fields["model_key"].get().strip()):
            raise ValueError("请填写 API 基础地址。")
        if current["base"]:
            current["base"] = api_endpoint(current["base"]).removesuffix("/chat/completions")
            previous_base = old["base"].rstrip("/").removesuffix("/chat/completions")
            if (current["model"] != old["model"] and current["model"] not in self.model_ids
                    and self.picked != (current["base"], current["model"])):
                raise ValueError("请刷新列表并从下拉菜单选择模型。")
            if not current["model"] and current["base"] != previous_base:
                raise ValueError("请刷新列表并从下拉菜单选择模型。")
            if current["base"] != previous_base and self.model_ids and current["model"] not in self.model_ids:
                raise ValueError("新接口没有原模型，请从下拉菜单选择可用模型。")
            self.authorize(current)
        key = self.fields["model_key"].get().strip()
        if key and current["base"]:
            old_ref = current["key_ref"]
            if not old_ref or self.pending_keys.get(old_ref) != key:
                current["key_ref"] = uuid4().hex
                self.pending_keys[current["key_ref"]] = key
        self.profiles[self.selected] = current
        self.sync_selectors()

    def switch(self, _event=None):
        target = self.names()[self.fields["model_profile"].get()]
        if target == self.selected:
            return
        try:
            self.store_editor()
        except ValueError as error:
            self.sync_selectors()
            self.message(str(error), "warning")
            return
        self.load_editor(target)

    def add(self):
        try:
            self.store_editor()
        except ValueError as error:
            self.message(str(error), "warning")
            return
        names = self.names()
        number = 1
        while f"接口 {number}" in names:
            number += 1
        identifier = uuid4().hex
        self.profiles[identifier] = api_profile(f"接口 {number}")
        self.load_editor(identifier)
        self.view.fields["model_name"].focus_set()

    def delete(self):
        if self.selected == DEFAULT_API:
            return
        uses = [PURPOSES[purpose] for purpose, identifier in self.routes.items() if identifier == self.selected]
        if uses:
            self.message("请先在「用途分配」更改以下用途的接口：" + "、".join(uses), "warning")
            return
        del self.profiles[self.selected]
        self.load_editor(DEFAULT_API)

    def client_config(self, profile, key=""):
        config = {"llm_base_url": profile["base"], "llm_model": profile["model"]}
        secret = key or self.pending_keys.get(profile["key_ref"])
        if secret:
            return AiClient(self.app.api_keys, self.app.repository.directory, api_key=secret), config
        return self.app.ai, {**config, "llm_key_ref": profile["key_ref"]}

    def selected_client_config(self):
        profile = self.draft_profile()
        if profile["base"]:
            self.authorize(profile)
        return self.client_config(profile, self.fields["model_key"].get().strip())

    def refresh(self):
        if self.request is not None:
            return "break"
        self.model_ids = ()
        self.model.configure(values=(), state="disabled")
        try:
            client, config = self.selected_client_config()
        except ValueError as error:
            self.message(str(error), "warning")
            return "break"
        if not config["llm_base_url"]:
            self.message("填写 API 基础地址后，刷新模型列表。")
            return "break"
        self.request = object()
        self.refresh_button.configure(state="disabled")
        self.message("正在读取模型列表…")
        self.app.background_ai("shared_models", lambda: client.models(config), request_id=self.request)
        return "break"

    def model_changed(self, *_):
        if self.loading:
            return
        self.reset_verification()
        model = self.fields["model_id"].get()
        if model in self.model_ids:
            base = api_endpoint(self.fields["model_base"].get()).removesuffix("/chat/completions")
            self.picked = (base, model)
            self.message("已选择模型，点击「保存更改」生效。")

    def reset_verification(self, *_):
        self.verification = None
        routed = self.verification_target() != self.selected
        self.app.verify_button.configure(text="验证截图接口" if routed else "验证图片")
        self.text_button.configure(state="normal")
        self.app.verify_button.configure(state="normal")

    def verify(self, vision):
        try:
            target = self.verification_target() if vision else self.selected
            if target == self.selected:
                client, config = self.selected_client_config()
            else:
                client, config = self.client_config(self.profiles[target])
            if not config["llm_base_url"] or not config["llm_model"]:
                raise ValueError("请先选择模型。")
            if target == self.selected and self.model_ids and config["llm_model"] not in self.model_ids:
                raise ValueError("当前模型不在列表中，请重新选择。")
        except ValueError as error:
            self.message(str(error), "warning")
            return
        self.verification = object()
        self.text_button.configure(state="disabled")
        self.app.verify_button.configure(state="disabled")
        model = config["llm_model"]
        self.message(f"正在用 {model} 验证文字和合成测试图…" if vision else "正在验证文字接口…")
        work = client.verify if vision else client.verify_text
        self.app.background_ai("api_verified", lambda: {**work(config), "model": model}, request_id=self.verification)

    def verification_result(self, kind, value):
        request, result = value
        if request is not self.verification:
            return
        self.reset_verification()
        if kind.endswith("_error"):
            self.message(result, "warning")
        else:
            self.message(f"{result['model']} 文字和图片验证通过。" if result.get("vision") else "文字验证通过。", "ok")

    def result(self, kind, value):
        request, result = value
        if request is not self.request:
            return
        self.request = None
        self.refresh_button.configure(state="normal")
        if kind.endswith("_error") or not result:
            self.message(result or "接口暂未返回可用模型。", "warning")
            return
        self.model_ids = result
        self.model.configure(values=result, state="readonly")
        current = self.fields["model_id"].get()
        status = "" if current in result else (
            " 原模型不在列表中，请重新选择。" if current else " 请从下拉菜单选择模型。")
        self.message(f"已读取 {len(result)} 个模型。{status}", "warning" if status else "ok")

    def settings_values(self):
        self.store_editor()
        profiles = deepcopy(self.profiles)
        default = profiles[DEFAULT_API]
        refs = {profile["key_ref"] for profile in profiles.values()}
        return {"model_apis": profiles, "model_routes": dict(self.routes),
                "llm_base_url": default["base"], "llm_model": default["model"]}, {
                    ref: key for ref, key in self.pending_keys.items() if ref in refs}

    def purpose_client_config(self, settings, purpose):
        routed = route_model(settings, purpose)
        return self.client_config(settings["model_apis"][routed["model_api_id"]])

    def committed(self):
        self.pending_keys.clear()
        self.loading = True
        self.fields["model_key"].set("")
        self.loading = False
        self.describe_key()
