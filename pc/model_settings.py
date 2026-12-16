"""Shared editor for named OpenAI-compatible API profiles."""
from copy import deepcopy
import tkinter as tk
from uuid import uuid4

from deskbuddy.api_profiles import DEFAULT_API, PURPOSES, api_profile, route_model
from deskbuddy.models import is_myllm, myllm_key
from . import ui
from .ai import AiClient
from .summarizer import api_endpoint

FOLLOW_DEFAULT = "使用默认接口"


class ModelSettings:
    def __init__(self, view):
        self.view, self.app = view, view.app
        self.fields = self.app.settings
        self.profiles = deepcopy(view.config["model_apis"])
        self.routes = dict(view.config.get("model_routes", {}))
        self.pending_keys = {}
        self.selected = DEFAULT_API
        self.loading = False
        self.request = None
        self.model_ids = ()

        section = view.section("api", "模型 API")
        row = tk.Frame(section, bg=ui.BG)
        row.pack(fill="x")
        self.selector = view.field(row, "model_profile", "编辑接口", values=())
        self.selector.bind("<<ComboboxSelected>>", self.switch)
        actions = tk.Frame(section, bg=ui.BG)
        actions.pack(anchor="w", pady=(0, view.px(10)))
        ui.button(actions, "新增接口", self.add).pack(side="left")
        self.delete_button = ui.button(actions, "移除接口", self.delete)
        self.delete_button.pack(side="left", padx=view.px(8))
        view.field(section, "model_name", "接口名称")
        base_entry = view.field(section, "model_base", "API 基础地址")
        self.model = view.field(section, "model_id", "模型", values=())
        key_entry = view.field(section, "model_key", "API 密钥", "留空保留该接口已保存的密钥。", secret=True)
        self.key_entry = key_entry
        self.status = ui.label(section, color=ui.MUTED, size=9, wraplength=view.px(565))
        self.status.pack(anchor="w")
        buttons = tk.Frame(section, bg=ui.BG)
        buttons.pack(anchor="w", pady=(view.px(10), 0))
        self.refresh_button = ui.button(buttons, "刷新模型列表", self.refresh)
        self.refresh_button.pack(side="left")
        self.app.verify_button = ui.button(buttons, "验证文字与图片", self.app.verify_api)
        self.app.verify_button.pack(side="left", padx=view.px(8))
        for field, widget in (("model_base", base_entry), ("model_key", key_entry)):
            view.watch(field, self.invalidate)
            widget.bind("<Return>", lambda event: self.refresh())
        routing = view.section("api", "按用途指定模型", "每个用途都可以选用命名的 API 接口。")
        self.route_selectors = {}
        for purpose, title in PURPOSES.items():
            widget = view.field(routing, "model_route_" + purpose, title, values=())
            widget.bind("<<ComboboxSelected>>", lambda event, use=purpose: self.set_route(use))
            self.route_selectors[purpose] = widget
        view.watch("model_name", self.rename)
        self.load_editor(DEFAULT_API, refresh=False)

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

    def load_editor(self, identifier, *, refresh=True):
        self.selected = identifier
        self.loading = True
        profile = self.profiles[identifier]
        for field, value in (("name", profile["name"]), ("base", profile["base"]),
                             ("id", profile["model"]), ("key", "")):
            self.fields["model_" + field].set(value)
        self.loading = False
        self.sync_selectors()
        self.delete_button.configure(state="disabled" if identifier == DEFAULT_API else "normal")
        self.invalidate()
        if refresh:
            self.refresh()

    def invalidate(self, *_):
        if self.loading:
            return
        self.request = None
        self.model_ids = ()
        self.model.configure(values=(), state="disabled")
        self.refresh_button.configure(state="normal")
        self.status.configure(text="接口参数有改动，请刷新模型列表。")

    def draft_profile(self):
        old = self.profiles[self.selected]
        name = self.fields["model_name"].get().strip()
        base = self.fields["model_base"].get().strip()
        model = self.fields["model_id"].get().strip()
        same_endpoint = base.rstrip("/").removesuffix("/chat/completions") == old["base"].rstrip("/").removesuffix("/chat/completions")
        return api_profile(name, base, model, old["key_ref"] if same_endpoint else "")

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
        if not current["base"] and current["model"]:
            raise ValueError("请填写 API 基础地址。")
        if current["base"]:
            current["base"] = api_endpoint(current["base"]).removesuffix("/chat/completions")
            previous_base = old["base"].rstrip("/").removesuffix("/chat/completions")
            if ((current["base"], current["model"]) != (previous_base, old["model"])
                    and current["model"] not in self.model_ids):
                raise ValueError("请刷新列表并从下拉菜单选择模型。")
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
            self.status.configure(text=str(error))
            return
        self.load_editor(target)

    def add(self):
        try:
            self.store_editor()
        except ValueError as error:
            self.status.configure(text=str(error))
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
            self.status.configure(text="请先为这些用途另选接口：" + "、".join(uses))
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
        return self.client_config(self.draft_profile(), self.fields["model_key"].get().strip())

    def refresh(self):
        if self.request is not None:
            return "break"
        self.model_ids = ()
        self.model.configure(values=(), state="disabled")
        client, config = self.selected_client_config()
        if not config["llm_base_url"]:
            self.status.configure(text="填写 API 基础地址后，刷新模型列表。")
            return "break"
        self.request = object()
        self.refresh_button.configure(state="disabled")
        self.status.configure(text="正在读取模型列表…")
        self.app.background_ai("shared_models", lambda: client.models(config), request_id=self.request)
        return "break"

    def result(self, kind, value):
        request, result = value
        if request is not self.request:
            return
        self.request = None
        self.refresh_button.configure(state="normal")
        if kind.endswith("_error") or not result:
            self.status.configure(text=result or "接口暂未返回可用模型。")
            return
        self.model_ids = result
        self.model.configure(values=result, state="readonly")
        current = self.fields["model_id"].get()
        status = "" if current in result else " 请从下拉菜单选择模型。"
        if (is_myllm(self.fields["model_base"].get()) and not myllm_key()
                and not self.draft_profile()["key_ref"] and not self.fields["model_key"].get().strip()):
            status += " MYLLM_API_KEY 尚未配置。"
        self.status.configure(text=f"已读取 {len(result)} 个模型。{status}")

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
