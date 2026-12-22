"""Named OpenAI-compatible API configurations and purpose routing."""
import re
from urllib.parse import urlsplit
from uuid import uuid4

# Old environment-backed profiles have no saved secret. Block requests until
# the user explicitly supplies a key instead of borrowing another profile's.
NEEDS_KEY = "needs-key"
RETIRED_REF = "myllm-env"

DEFAULT_API = "default"
PURPOSES = {
    "calendar": "日程理解", "screenshot": "截图识别", "recommendation": "新闻推荐",
    "translation": "标题翻译", "brief": "正文简讯", "learning": "偏好学习",
}


def api_profile(name, base="", model="", key_ref=""):
    return {"name": name, "base": base, "model": model, "key_ref": key_ref}


def route_model(config, purpose):
    if "model_apis" not in config:
        return config
    identifier = config.get("model_routes", {}).get(purpose) or DEFAULT_API
    profile = config["model_apis"][identifier]
    return {**config, "llm_base_url": profile["base"], "llm_model": profile["model"],
            "llm_key_ref": profile["key_ref"], "model_api_id": identifier}


def api_key_store(directory, reference):
    from pc.secrets import ApiKeyStore

    names = {"legacy-shared": "news-api-key.dpapi", "legacy-news": "news-local-api-key.dpapi"}
    if reference in names:
        return ApiKeyStore(directory, names[reference])
    if re.fullmatch(r"[0-9a-f]{32}", reference):
        return ApiKeyStore(directory, f"model-api-{reference}.dpapi")
    raise ValueError("模型接口的密钥配置无效。")


def profile_api_key(config, directory, legacy_keys):
    ref = config.get("llm_key_ref")
    if ref in (NEEDS_KEY, RETIRED_REF):
        raise ValueError("请在「设置 → 模型」为此接口输入并保存 API 密钥。")
    if ref:
        value = api_key_store(directory, ref).load()
        if not value and ref not in ("legacy-shared", "legacy-news"):
            raise ValueError("本机找不到该接口的密钥，请重新填写。")
        return value
    if ref is None:
        return legacy_keys.load()
    return ""


def validate_profiles(config):
    from pc.summarizer import api_endpoint

    profiles = config["model_apis"]
    if DEFAULT_API not in profiles:
        raise ValueError("请保留默认模型接口。")
    seen = set()
    for profile in profiles.values():
        name, base, model, ref = (profile[k] for k in ("name", "base", "model", "key_ref"))
        if not name.strip() or name.casefold() in seen:
            raise ValueError("每个模型接口须有唯一名称。")
        seen.add(name.casefold())
        if base:
            api_endpoint(base)
        elif model:
            raise ValueError(f"请给「{name}」填写 API 地址。")
        if ref and ref not in (NEEDS_KEY, "legacy-shared", "legacy-news") and not re.fullmatch(r"[0-9a-f]{32}", ref):
            raise ValueError("模型接口的密钥配置无效。")
    for purpose, identifier in config.get("model_routes", {}).items():
        if purpose not in PURPOSES or (identifier and identifier not in profiles):
            raise ValueError("请选择有效的模型接口。")
        if identifier and not profiles[identifier]["model"]:
            raise ValueError(f"请先为「{profiles[identifier]['name']}」选择模型。")


def legacy_openai_url(url):
    base = url.strip().rstrip("/")
    for suffix in ("/api/tags", "/api/chat", "/chat/completions", "/models", "/api"):
        if base.endswith(suffix):
            base = base.removesuffix(suffix)
            break
    return base if urlsplit(base).path else base + "/v1"


def migrate_api_profiles(repository, calendar_settings=None):
    from pc.news_model_config import STAGES, stage_config, model_name, local_base

    config = repository.snapshot()["config"]
    if "model_apis" in config:
        changed = False
        for profile in config["model_apis"].values():
            if profile["key_ref"] == RETIRED_REF:
                profile["key_ref"] = NEEDS_KEY
                changed = True
        if changed:
            repository.configure(model_apis=config["model_apis"])
        return
    base, model = config["llm_base_url"], config["llm_model"]
    legacy_ref = "legacy-shared" if base and api_key_store(repository.directory, "legacy-shared").exists() else ""
    profiles = {DEFAULT_API: api_profile("默认接口", base, model if base else "", legacy_ref)}
    routes = {}
    for stage in STAGES:
        legacy = stage_config(config, stage)
        provider = legacy["news_model_provider"]
        model = model_name(legacy)
        if provider == "configured" or not model:
            continue
        identifier = "legacy-news-" + provider
        if identifier not in profiles:
            address = legacy_openai_url(local_base(legacy))
            profiles[identifier] = api_profile(f"原新闻接口 {len(profiles)}", address, model,
                                               "legacy-news" if provider == "local_openai" else "")
        routes[stage] = identifier
    if calendar_settings and calendar_settings.provider in ("ollama", "unsloth", "strata"):
        from calendar_pet import credentials
        from calendar_pet.providers import MODEL_FIELDS, URL_FIELDS

        provider = calendar_settings.provider
        address = legacy_openai_url(getattr(calendar_settings, URL_FIELDS[provider]))
        model = getattr(calendar_settings, MODEL_FIELDS[provider])
        if model:
            key = credentials.load(provider).get("api_key", "") if provider != "ollama" else ""
            ref = uuid4().hex if key else ""
            if ref:
                api_key_store(repository.directory, ref).save(key)
            profiles["legacy-calendar"] = api_profile("原日历接口", address, model, ref)
            routes["calendar"] = "legacy-calendar"
    repository.configure(model_apis=profiles, model_routes=routes)
