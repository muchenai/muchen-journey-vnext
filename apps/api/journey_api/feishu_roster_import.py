"""Read a 2D roster table from Feishu Cloud Documents (Sheets, Base/Bitable, Docx, or Wiki)."""
from __future__ import annotations

import csv
from io import StringIO
import re
from typing import Any
from urllib.parse import parse_qs, urlsplit

from journey_api.config import get_settings
from journey_api.errors import ApiError
from journey_api.feishu_directory import FeishuTenantClient

TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{8,120}$")
SUB_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
MAX_IMPORT_CELLS_ROWS = 1200


def parse_feishu_cloud_url(raw_url: str) -> tuple[str, str, dict[str, str]]:
    """Validate and parse a Feishu/Lark cloud document URL without connecting to arbitrary hosts."""
    text = raw_url.strip()
    # Allow pasting text like "【飞书文档】名单 https://xxx.feishu.cn/sheets/..."
    url_match = re.search(r"https://[^\s<>\"']+", text)
    if url_match:
        text = url_match.group(0).rstrip("，。；！）)】]")
    try:
        parsed = urlsplit(text)
    except ValueError as exc:
        raise ApiError(422, "CLOUD_DOC_URL_INVALID", "请输入有效的飞书云文档 HTTPS 链接。") from exc

    host = (parsed.hostname or "").lower()
    if (
        parsed.scheme != "https"
        or not host
        or not (host.endswith(".feishu.cn") or host.endswith(".larksuite.com"))
        or parsed.username
        or parsed.password
        or parsed.port not in {None, 443}
    ):
        raise ApiError(422, "CLOUD_DOC_URL_INVALID", "请输入有效的飞书云文档链接（支持 *.feishu.cn 或 *.larksuite.com）。")

    segments = [seg for seg in parsed.path.strip("/").split("/") if seg]
    if len(segments) >= 2 and segments[0] in {"sheets", "sheet", "base", "bitable", "docx", "wiki"}:
        raw_kind, token = segments[0], segments[1]
    else:
        raise ApiError(
            422,
            "CLOUD_DOC_TYPE_UNSUPPORTED",
            "暂不支持该链接格式，请粘贴飞书电子表格（sheets）、多维表格（base）、新版文档（docx）或知识库（wiki）链接。",
        )

    if not TOKEN_RE.fullmatch(token):
        raise ApiError(422, "CLOUD_DOC_URL_INVALID", "飞书云文档链接标识格式有误，请复制完整链接。")

    kind = {"sheet": "sheets", "bitable": "base"}.get(raw_kind, raw_kind)
    query = parse_qs(parsed.query)
    hints: dict[str, str] = {}
    for key in ("sheet", "table"):
        values = query.get(key)
        if values and SUB_ID_RE.fullmatch(values[0]):
            hints[key] = values[0]
    if parsed.fragment and SUB_ID_RE.fullmatch(parsed.fragment):
        hints.setdefault("sheet", parsed.fragment)
    return kind, token, hints


def _cell_to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else str(value)
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, list):
        parts = [_cell_to_text(item) for item in value]
        return "".join(parts).strip() if all(isinstance(x, dict) and "text" in x for x in value) else " ".join(p for p in parts if p).strip()
    if isinstance(value, dict):
        for key in ("text", "name", "en_name", "value", "link"):
            if key in value and value[key] is not None:
                return _cell_to_text(value[key])
        if "values" in value:
            return _cell_to_text(value["values"])
    return str(value).strip()


def _translate_cloud_error(exc: ApiError) -> ApiError:
    details = exc.details or {}
    provider_code = details.get("provider_code")
    http_status = details.get("http_status")
    if (
        exc.code == "DIRECTORY_PERMISSION_REQUIRED"
        or http_status == 403
        or provider_code in {99991672, 99991663, 99991668, 91403, 1254302, 1310214, 1770032, 1061004}
    ):
        return ApiError(
            403,
            "CLOUD_DOC_PERMISSION_DENIED",
            "飞书应用无权读取该云文档：请将云文档链接权限设为「组织内获得链接的人可阅读」（或添加应用为协作者），并确认飞书应用已开通云文档/电子表格只读权限。",
            details=details,
        )
    if http_status == 404 or provider_code in {1310213, 1770002, 1254004, 1061002}:
        return ApiError(404, "CLOUD_DOC_NOT_FOUND", "未找到该飞书云文档，请核对链接是否正确。", details=details)
    if exc.status_code < 500:
        return exc
    return ApiError(
        502,
        "CLOUD_DOC_UNAVAILABLE",
        "读取飞书云文档失败，请确认文档链接可访问且应用具备云文档读取权限后重试。",
        details=details,
        retryable=True,
    )


def _read_sheets(client: FeishuTenantClient, token: str, hints: dict[str, str]) -> tuple[str, list[list[str]]]:
    title = "飞书电子表格"
    try:
        info = client.app_data(f"/sheets/v3/spreadsheets/{token}")
        title = (info.get("spreadsheet") or {}).get("title") or title
    except ApiError:
        pass
    sheets_data = client.app_data(f"/sheets/v3/spreadsheets/{token}/sheets/query")
    sheets = sheets_data.get("sheets") or []
    if not sheets:
        raise ApiError(422, "CLOUD_DOC_EMPTY", "该飞书电子表格没有可读取的工作表。")
    target_sheet = None
    wanted = hints.get("sheet")
    if wanted:
        target_sheet = next((s for s in sheets if s.get("sheet_id") == wanted), None)
    if target_sheet is None:
        visible = [s for s in sheets if not s.get("hidden")]
        ordered = sorted(visible or sheets, key=lambda s: s.get("index", 0))
        target_sheet = ordered[0]
    sheet_id = target_sheet.get("sheet_id")
    sheet_title = target_sheet.get("title") or ""
    if not sheet_id or not SUB_ID_RE.fullmatch(str(sheet_id)):
        raise ApiError(422, "CLOUD_DOC_EMPTY", "无法定位飞书电子表格的工作表。")

    values_data = client.app_data(
        f"/sheets/v2/spreadsheets/{token}/values/{sheet_id}",
        {"valueRenderOption": "ToString", "dateTimeRenderOption": "FormattedString"},
    )
    raw_rows = (values_data.get("valueRange") or {}).get("values") or []
    rows: list[list[str]] = []
    for raw_row in raw_rows[:MAX_IMPORT_CELLS_ROWS]:
        if isinstance(raw_row, list):
            cleaned = [_cell_to_text(cell) for cell in raw_row]
            if any(cleaned):
                rows.append(cleaned)
    label = f"{title} · {sheet_title}" if sheet_title and sheet_title != title else title
    return label, rows


def _read_bitable(client: FeishuTenantClient, token: str, hints: dict[str, str]) -> tuple[str, list[list[str]]]:
    tables = (client.app_data(f"/bitable/v1/apps/{token}/tables", {"page_size": 50}).get("items") or [])
    if not tables:
        raise ApiError(422, "CLOUD_DOC_EMPTY", "该飞书多维表格没有可读取的数据表。")
    wanted = hints.get("table") or hints.get("sheet")
    table = next((t for t in tables if t.get("table_id") == wanted), None) if wanted else None
    if table is None:
        table = tables[0]
    table_id = table.get("table_id")
    table_name = table.get("name") or "飞书多维表格"
    if not table_id or not SUB_ID_RE.fullmatch(str(table_id)):
        raise ApiError(422, "CLOUD_DOC_EMPTY", "无法定位多维表格的数据表。")

    fields = client.app_data(f"/bitable/v1/apps/{token}/tables/{table_id}/fields", {"page_size": 100}).get("items") or []
    headers = [str(f.get("field_name") or "").strip() for f in fields if f.get("field_name")]
    if not headers:
        raise ApiError(422, "CLOUD_DOC_EMPTY", "多维表格缺少表头字段。")

    rows: list[list[str]] = [headers]
    page_token = ""
    for _ in range(10):
        params: dict[str, Any] = {"page_size": 500}
        if page_token:
            params["page_token"] = page_token
        page = client.app_data(f"/bitable/v1/apps/{token}/tables/{table_id}/records", params)
        for item in page.get("items") or []:
            record_fields = item.get("fields") or {}
            row = [_cell_to_text(record_fields.get(h)) for h in headers]
            if any(row):
                rows.append(row)
            if len(rows) >= MAX_IMPORT_CELLS_ROWS:
                break
        if not page.get("has_more") or len(rows) >= MAX_IMPORT_CELLS_ROWS:
            break
        page_token = page.get("page_token") or ""
        if not page_token:
            break
    return table_name, rows


def _block_plain_text(block: dict[str, Any], by_id: dict[str, dict[str, Any]], seen: set[str] | None = None) -> str:
    if seen is None:
        seen = set()
    bid = block.get("block_id", "")
    if bid in seen:
        return ""
    seen.add(bid)
    chunks: list[str] = []
    for val in block.values():
        if not isinstance(val, dict):
            continue
        for el in val.get("elements") or []:
            if "text_run" in el:
                chunks.append((el["text_run"] or {}).get("content", ""))
            elif "mention_user" in el:
                chunks.append("")
    own = "".join(chunks).strip()
    child_texts = [
        _block_plain_text(by_id[cid], by_id, seen)
        for cid in (block.get("children") or [])
        if cid in by_id
    ]
    child_texts = [t for t in child_texts if t]
    if own and child_texts:
        return own + "\n" + "\n".join(child_texts)
    return own or "\n".join(child_texts)


def _parse_text_lines_to_table(lines: list[str]) -> list[list[str]]:
    non_empty = [line.strip() for line in lines if line.strip()]
    if not non_empty:
        return []
    # Markdown / pipe table support
    if "|" in non_empty[0]:
        pipe_rows = []
        for line in non_empty:
            cells = [c.strip() for c in line.strip("|").split("|")]
            if all(not c or set(c) <= {"-", ":", " "} for c in cells):
                continue
            if any(cells):
                pipe_rows.append(cells)
        if pipe_rows:
            return pipe_rows
    delimiter = "\t" if "\t" in non_empty[0] else ("," if "," in non_empty[0] else None)
    if delimiter:
        reader = csv.reader(StringIO("\n".join(non_empty)), delimiter=delimiter)
        return [[c.strip() for c in row] for row in reader if any(c.strip() for c in row)]
    # Whitespace-separated columns fallback
    return [re.split(r"\s+", line) for line in non_empty]


def _read_docx(client: FeishuTenantClient, token: str) -> tuple[str, list[list[str]]]:
    doc_meta = client.app_data(f"/docx/v1/documents/{token}").get("document") or {}
    title = (doc_meta.get("title") or "").strip() or "飞书云文档"
    blocks: list[dict[str, Any]] = []
    page_token = ""
    for _ in range(20):
        params: dict[str, Any] = {"page_size": 500, "document_revision_id": -1}
        if page_token:
            params["page_token"] = page_token
        data = client.app_data(f"/docx/v1/documents/{token}/blocks", params)
        blocks.extend(data.get("items") or [])
        if not data.get("has_more"):
            break
        page_token = data.get("page_token") or ""
        if not page_token:
            break
    by_id = {b["block_id"]: b for b in blocks if isinstance(b, dict) and b.get("block_id")}

    # 1. Prefer embedded Docx Table block if present.
    for block in blocks:
        table_info = block.get("table")
        if isinstance(table_info, dict):
            prop = table_info.get("property") or {}
            col_size = int(prop.get("column_size") or 0)
            cell_ids = table_info.get("cells") or block.get("children") or []
            if col_size > 0 and cell_ids:
                flat_cells = [
                    _block_plain_text(by_id[cid], by_id).replace("\n", " ").strip() if cid in by_id else ""
                    for cid in cell_ids
                ]
                rows = [
                    flat_cells[i:i + col_size]
                    for i in range(0, len(flat_cells), col_size)
                ]
                rows = [r for r in rows if any(r)]
                if rows:
                    return title, rows[:MAX_IMPORT_CELLS_ROWS]

    # 2. Fallback: parse tabular lines from document paragraphs.
    root = next((b for b in blocks if b.get("block_type") == 1), None)
    lines: list[str] = []
    if root:
        for cid in root.get("children") or []:
            child = by_id.get(cid)
            if child:
                txt = _block_plain_text(child, by_id)
                if txt:
                    lines.extend(txt.splitlines())
    return title, _parse_text_lines_to_table(lines)[:MAX_IMPORT_CELLS_ROWS]


def _default_feishu_client() -> FeishuTenantClient:
    settings = get_settings()
    app_id = settings.feishu_app_id or settings.ai_feishu_app_id
    app_secret = settings.feishu_app_secret if settings.feishu_app_id else settings.ai_feishu_app_secret
    if not app_id or not app_secret:
        raise ApiError(503, "CLOUD_DOC_NOT_CONFIGURED", "当前环境尚未配置飞书应用凭证，无法读取飞书云文档。")
    return FeishuTenantClient(app_id, app_secret)


def read_feishu_cloud_roster(raw_url: str, *, client: FeishuTenantClient | None = None) -> dict[str, Any]:
    """Resolve a Feishu Sheets/Base/Docx/Wiki URL and return its 2D string matrix and document title."""
    kind, token, hints = parse_feishu_cloud_url(raw_url)
    tenant = client or _default_feishu_client()
    try:
        if kind == "wiki":
            node = tenant.app_data("/wiki/v2/spaces/get_node", {"token": token}).get("node") or {}
            obj_type = str(node.get("obj_type") or "").lower()
            obj_token = str(node.get("obj_token") or "")
            if not TOKEN_RE.fullmatch(obj_token):
                raise ApiError(422, "CLOUD_DOC_TYPE_UNSUPPORTED", "无法解析该飞书知识库节点。")
            mapped = {"sheet": "sheets", "sheets": "sheets", "bitable": "base", "docx": "docx"}.get(obj_type)
            if not mapped:
                raise ApiError(
                    422,
                    "CLOUD_DOC_TYPE_UNSUPPORTED",
                    "知识库链接需指向飞书电子表格、多维表格或新版飞书文档。",
                )
            kind, token = mapped, obj_token

        if kind == "sheets":
            title, rows = _read_sheets(tenant, token, hints)
        elif kind == "base":
            title, rows = _read_bitable(tenant, token, hints)
        else:
            title, rows = _read_docx(tenant, token)
    except ApiError as exc:
        raise _translate_cloud_error(exc) from exc

    if not rows:
        raise ApiError(422, "CLOUD_DOC_EMPTY", "该飞书云文档内容为空，请按模板填写「工号」「姓名」「线下积分」后重试。")
    return {"title": title, "kind": kind, "rows": rows}
