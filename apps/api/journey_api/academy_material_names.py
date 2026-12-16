"""Identify Academy form materials without using a URL as a grade matching key."""

from urllib.parse import urlsplit


def is_form_link(url: str, kind: str | None = None) -> bool:
    # Older links were stored as documents or generic links, even for Feishu forms.
    if kind == "form":
        return True
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").rstrip(".")
    except ValueError:
        return False
    if parts.scheme not in ("http", "https") or not any(
        host == domain or host.endswith("." + domain) for domain in ("feishu.cn", "larksuite.com")
    ):
        return False
    path = parts.path.rstrip("/").split("/")
    return len(path) == 5 and path[:4] == ["", "share", "base", "form"] and bool(path[4])


def form_titles(task: dict):
    """Yield one title per attached form, including missing and duplicate names."""
    titles = task.get("linkTitles") or {}
    kinds = task.get("linkKinds") or {}
    for url in task.get("links") or []:
        if is_form_link(url, kinds.get(url)):
            name = titles.get(url)
            yield name.strip() if isinstance(name, str) else ""


def material_names(task: dict) -> list[str]:
    return [name for name in form_titles(task) if name]
