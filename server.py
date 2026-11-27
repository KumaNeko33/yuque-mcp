"""
语雀 MCP Server（本地 stdio 版，双认证模式）

两种认证方式（按优先级自动选择）：
    1. YUQUE_TOKEN     —— 官方 OpenAPI 令牌（需超级会员），走 /api/v2 系列
    2. YUQUE_COOKIE    —— 浏览器登录 cookie（无需任何会员），走网页端 /api 系列

Cookie 模式原理（本文件核心学习点）：
    - 语雀网页版内部接口（/api/mine、/api/docs 等）只认登录态 cookie，
      不校验 OpenAPI 令牌，因此普通用户也可以读写自己的知识库。
    - 需要两个 cookie：_yuque_session（会话凭证）+ yuque_ctoken（CSRF 令牌）。
    - 获取方法：浏览器 F12 → Network → 刷新语雀页面 → 点任意请求 →
      Request Headers 里整段复制 "Cookie: ..." 的值。
    - 注意：网页端接口是未公开的内部接口，语雀改版后可能需要适配；
      cookie 有效期约 2 周，过期后需重新复制。

运行前提：
    1. pip install "mcp>=1.2.0,<2"   （mcp 2.x 移除了 FastMCP，必须锁 1.x）
    2. 设置 YUQUE_TOKEN 或 YUQUE_COOKIE 环境变量
    3. python server.py              （stdio 传输，供 MCP 客户端调用）
"""

import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from mcp.server.fastmcp import FastMCP

V2_BASE = "https://www.yuque.com/api/v2"   # 官方 OpenAPI（token 模式）
WEB_BASE = "https://www.yuque.com/api"     # 网页端内部接口（cookie 模式）

mcp = FastMCP("yuque")


# ---------- 内部工具函数（不对外暴露） ----------

class _Mode:
    """认证模式：token（OpenAPI）或 cookie（网页端接口）"""

    def __init__(self, name: str, base: str, cookie: str = "", ctoken: str = "",
                 referer: str = ""):
        self.name = name
        self.base = base
        self.cookie = cookie
        self.ctoken = ctoken
        self.referer = referer


def _resolve_mode() -> _Mode:
    """按优先级选择认证模式：token 优先，其次 cookie"""
    token = os.environ.get("YUQUE_TOKEN") or os.environ.get("YUQUE_PERSONAL_TOKEN")
    if token:
        return _Mode("token", V2_BASE)

    cookie = os.environ.get("YUQUE_COOKIE", "").strip()
    if cookie:
        # 从整段 cookie 里提取 CSRF 令牌（写操作需要）
        m = re.search(r"yuque_ctoken=([^;]+)", cookie)
        return _Mode("cookie", WEB_BASE, cookie, m.group(1) if m else "",
                     referer=f"https://www.yuque.com/{os.environ.get('YUQUE_LOGIN', '')}")

    raise RuntimeError(
        "未检测到语雀凭证。两种方式任选其一：\n"
        "  1) YUQUE_TOKEN（官方令牌，需超级会员）\n"
        "  2) YUQUE_COOKIE（浏览器 cookie，免费）——F12 → Network → 复制请求头里 "
        "整段 'Cookie: ...'，需包含 _yuque_session 和 yuque_ctoken"
    )


def _request(mode: _Mode, method: str, path: str, params: dict | None = None,
             payload: dict | None = None) -> dict:
    """统一请求封装。params 走 query string，payload 走 JSON 请求体（两种模式都是 JSON）"""
    url = f"{mode.base}{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    data = None
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36",
        "Referer": "https://www.yuque.com/",
    }
    if mode.name == "token":
        headers["X-Auth-Token"] = os.environ["YUQUE_TOKEN"]
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
    else:
        headers["Cookie"] = mode.cookie
        if payload is not None:
            # 网页端写接口要求：JSON 体 + CSRF 头 + XHR 标识 + Referer
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
            headers["Accept"] = "application/json"
            headers["X-Requested-With"] = "XMLHttpRequest"
            if mode.ctoken:
                headers["X-CSRF-Token"] = mode.ctoken
            headers["Referer"] = mode.referer or headers["Referer"]

    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"语雀接口返回错误 {e.code} ({mode.name} 模式): {detail[:300]}") from e
    except urllib.error.URLError as e:
        raise RuntimeError(f"无法连接语雀: {e.reason}") from e


def _current_user(mode: _Mode) -> dict:
    """获取当前登录用户信息（两种模式各自的取法）"""
    if mode.name == "token":
        return _request(mode, "GET", "/user")
    data = _request(mode, "GET", "/mine")
    return data.get("data", data) if isinstance(data, dict) else data


def _books(mode: _Mode) -> list[dict]:
    """获取当前用户的所有知识库（统一结构：id/name/slug/namespace）"""
    if mode.name == "token":
        user = _current_user(mode)
        login = user.get("login", "")
        repos = _request(mode, "GET", f"/users/{login}/repos")
        return [
            {"id": r.get("id"), "name": r.get("name"), "slug": r.get("slug"),
             "namespace": r.get("namespace", ""), "type": r.get("type", "book")}
            for r in repos
        ]
    data = _request(mode, "GET", "/mine/books")
    books = data.get("data", data) if isinstance(data, dict) else data
    return [
        {"id": b.get("id"), "name": b.get("name"), "slug": b.get("slug"),
         "namespace": f"{b.get('user_id', '')}/{b.get('slug', '')}", "type": b.get("type", "book")}
        for b in books
    ]


def _resolve_book(mode: _Mode, book: str) -> dict:
    """把用户传入的知识库（namespace / slug / id / 名称）解析成 {id, name, slug, namespace}"""
    for b in _books(mode):
        if book in (b["namespace"], b["slug"], str(b["id"]), b["name"]):
            return b
    raise RuntimeError(f"找不到知识库: {book}（可先调用 list_repos 查看可用的 namespace）")


def _create_doc(mode: _Mode, b: dict, title: str, body_md: str, slug: str = "") -> dict:
    """创建文档并返回接口返回的 data（两种模式的请求体不同）"""
    if mode.name == "token":
        payload = {"title": title, "body": body_md, "format": "markdown"}
        if slug:
            payload["slug"] = slug
        data = _request(mode, "POST", f"/repos/{b['namespace']}/docs", payload=payload)
        return data.get("data", data)

    login = _current_user(mode).get("login", "")
    mode.referer = f"https://www.yuque.com/{login}/{b['slug']}"
    payload = {"book_id": b["id"], "title": title, "format": "markdown",
               "body": body_md, "body_draft": body_md, "public": 0}
    if slug:
        payload["slug"] = slug
    resp = _request(mode, "POST", "/docs", payload=payload)
    data = resp.get("data", resp)
    data.setdefault("url", f"https://www.yuque.com/{login}/{b['slug']}/{data.get('slug', '')}")
    return data


def _find_doc(mode: _Mode, book_id: int, doc: str) -> dict:
    """定位文档：先按传入的 slug/id 精确查，找不到就在书里按标题匹配"""
    params = {"book_id": book_id}
    if mode.name == "cookie":
        params["mode"] = "markdown"          # 网页端接口：要求返回 markdown 正文
        params["merge_dynamic_data"] = "false"
    try:
        data = _request(mode, "GET", f"/docs/{doc}", params=params)
        return data.get("data", data)
    except RuntimeError:
        docs = _request(mode, "GET", "/docs", params={"book_id": book_id})
        for d in docs.get("data", docs):
            if doc in (str(d.get("id")), d.get("slug"), d.get("title")):
                return d
        raise RuntimeError(f"在知识库 {book_id} 中找不到文档: {doc}")


# ---------- 目录（TOC）与图片转存：仅 cookie 模式 ----------
# 官方 OpenAPI 没有目录挂载和图片转存能力，这两个功能只有网页端内部接口提供。

_MD_IMG_RE = re.compile(r"!\[([^\]]*)\]\((https?://[^)\s]+)\)")


def _require_cookie(mode: _Mode, feature: str) -> None:
    if mode.name != "cookie":
        raise RuntimeError(
            f"{feature} 依赖语雀网页端内部接口（/api/catalog_nodes、/api/upload/url），"
            "官方 OpenAPI 没有等价能力，请改用 YUQUE_COOKIE 认证"
        )


def _toc_nodes(mode: _Mode, book_id: int) -> list[dict]:
    """读取知识库目录树，返回平铺节点列表（含 uuid/level/parent_uuid/child_uuid）"""
    data = _request(mode, "GET", f"/books/{book_id}/toc")
    payload = data.get("data") or {}
    return payload.get("toc") or []


def _toc_paths(nodes: list[dict]) -> dict[str, str]:
    """uuid -> 层级路径，例如 'AI智能体/Jev/参考文章'"""
    by_uuid = {n["uuid"]: n for n in nodes}
    paths = {}
    for n in nodes:
        names, cur, guard = [], n, 0
        while cur and guard < 50:
            names.append(cur.get("title") or "")
            cur = by_uuid.get(cur.get("parent_uuid") or "")
            guard += 1
        paths[n["uuid"]] = "/".join(reversed(names))
    return paths


def _resolve_toc_node(nodes: list[dict], paths: dict[str, str], target: str) -> dict:
    """把 uuid / 层级路径 / 标题解析成唯一的目录节点

    路径支持写完整路径（'AI智能体/Jev/参考文章'）或任意后缀（'Jev/参考文章'）。
    """
    target = (target or "").strip()
    if not target:
        raise RuntimeError("target 不能为空：可传目录节点 uuid，或路径如 'Jev/参考文章'")

    for n in nodes:
        if n.get("uuid") == target:
            return n

    def norm(s: str) -> str:
        return s.replace(" ", "")

    t = norm(target)

    def brief(hit: list[dict]) -> str:
        return "; ".join(f"{paths[n['uuid']]}({n['uuid']})" for n in hit[:10])

    tiers = [
        [n for n in nodes if norm(paths[n["uuid"]]) == t],
        [n for n in nodes if norm(paths[n["uuid"]]).endswith("/" + t)],
        [n for n in nodes if (n.get("title") or "") == target],
        [n for n in nodes if target in (n.get("title") or "")],
    ]
    for hit in tiers:
        if len(hit) == 1:
            return hit[0]
        if len(hit) > 1:
            raise RuntimeError(
                f"target 命中 {len(hit)} 个节点，请改用 uuid 或完整路径: {brief(hit)}")
    raise RuntimeError(f"找不到目录节点: {target}（可先调用 list_toc 查看路径与 uuid）")


def _transfer_images(mode: _Mode, b: dict, doc_id: int, body: str) -> dict[str, str]:
    """把正文里的外链图片逐张转存到语雀 CDN 并回写，返回 {原地址: 新地址}

    任一张失败就抛错且不回写，避免留下半成品正文；已转存的图片自动跳过。
    """
    urls = []
    for m in _MD_IMG_RE.finditer(body):
        u = m.group(2)
        if "cdn.nlark.com" not in u and u not in urls:
            urls.append(u)
    if not urls:
        return {}

    mapping = {}
    for u in urls:
        resp = _request(mode, "POST", "/upload/url", payload={"url": u})
        new = (resp.get("data") or {}).get("url")
        if not new:
            raise RuntimeError(f"图片转存失败（已成功 {len(mapping)} 张，正文未改动）: {u[:120]}")
        mapping[u] = new

    for old, new in mapping.items():
        body = body.replace(old, new)
    login = _current_user(mode).get("login", "")
    mode.referer = f"https://www.yuque.com/{login}/{b['slug']}"
    _request(mode, "PUT", f"/docs/{doc_id}",
             payload={"format": "markdown", "body": body, "body_draft": body})
    return mapping


# ---------- MCP 工具（下面每个函数都会成为 AI 可调用的工具） ----------

@mcp.tool()
def get_user() -> str:
    """获取当前语雀账号信息，用于确认凭证（token/cookie）是否有效"""
    mode = _resolve_mode()
    user = _current_user(mode)
    return json.dumps(user, ensure_ascii=False, indent=2)


@mcp.tool()
def list_repos() -> str:
    """列出当前账号名下的所有知识库（含 id/name/slug/namespace）"""
    mode = _resolve_mode()
    return json.dumps(_books(mode), ensure_ascii=False, indent=2)


@mcp.tool()
def list_docs(book: str) -> str:
    """列出知识库下的所有文档

    Args:
        book: 知识库标识（list_repos 返回的 namespace、slug、id 或名称均可）
    """
    mode = _resolve_mode()
    b = _resolve_book(mode, book)
    data = _request(mode, "GET", "/docs", params={"book_id": b["id"]})
    docs = data.get("data", data)
    summary = [
        {"id": d.get("id"), "title": d.get("title"), "slug": d.get("slug"),
         "status": d.get("status")}
        for d in docs
    ]
    return json.dumps(summary, ensure_ascii=False, indent=2)


@mcp.tool()
def create_doc(book: str, title: str, body_md: str, slug: str = "") -> str:
    """在指定知识库中创建一篇新文档（正文为 Markdown）

    Args:
        book: 知识库标识（list_repos 返回的 namespace、slug、id 或名称均可）
        title: 文档标题
        body_md: 文档正文（Markdown 格式）
        slug: 文档 URL 别名，留空则自动生成
    """
    mode = _resolve_mode()
    b = _resolve_book(mode, book)
    data = _create_doc(mode, b, title, body_md, slug)
    return json.dumps(
        {"id": data.get("id"), "title": data.get("title"), "slug": data.get("slug"),
         "url": data.get("url"), "message": "创建成功"},
        ensure_ascii=False, indent=2,
    )


@mcp.tool()
def get_doc(book: str, doc: str) -> str:
    """获取知识库中某篇文档的详细内容

    Args:
        book: 知识库标识（namespace、slug、id 或名称均可）
        doc: 文档的 slug、id 或标题
    """
    mode = _resolve_mode()
    b = _resolve_book(mode, book)
    d = _find_doc(mode, b["id"], doc)
    # 网页端接口把正文放在 sourcecode（markdown 模式），OpenAPI 放 body
    body = d.get("body") or d.get("sourcecode") or ""
    url = d.get("url")
    if not url and mode.name == "cookie":
        login = _current_user(mode).get("login", "")
        url = f"https://www.yuque.com/{login}/{b['slug']}/{d.get('slug', '')}"
    return json.dumps(
        {"id": d.get("id"), "title": d.get("title"), "slug": d.get("slug"),
         "url": url, "body": body},
        ensure_ascii=False, indent=2,
    )


@mcp.tool()
def update_doc(book: str, doc: str, title: str = "", body_md: str = "") -> str:
    """更新知识库中已有文档的标题或正文

    Args:
        book: 知识库标识（namespace、slug、id 或名称均可）
        doc: 要更新的文档的 slug、id 或标题
        title: 新标题（留空表示不修改）
        body_md: 新正文（Markdown 格式，留空表示不修改）
    """
    mode = _resolve_mode()
    b = _resolve_book(mode, book)
    d = _find_doc(mode, b["id"], doc)
    if mode.name == "token":
        payload = {"title": d.get("title", ""), "body": d.get("body", ""), "format": "markdown"}
        if title:
            payload["title"] = title
        if body_md:
            payload["body"] = body_md
        data = _request(mode, "PUT", f"/repos/{b['namespace']}/docs/{d.get('slug')}",
                        payload=payload)
    else:
        # 网页端更新：PUT /api/docs/{id}，直接提交 markdown 正文。
        # 实测：/docs/{id}/content 接口只接受 lake 系列格式（还需 body_asl/save_type/
        # draft_version），markdown 文档无法用它保存；而 PUT /api/docs/{id} 对
        # markdown 文档一步完成保存+发布，无需 /publish。
        login = _current_user(mode).get("login", "")
        mode.referer = f"https://www.yuque.com/{login}/{b['slug']}"
        old_body = d.get("body") or d.get("sourcecode") or ""
        payload = {"format": "markdown",
                   "body": body_md if body_md else old_body,
                   "body_draft": body_md if body_md else old_body}
        if title:
            payload["title"] = title
        resp = _request(mode, "PUT", f"/docs/{d.get('id')}", payload=payload)
        data = resp.get("data", resp)
        data.setdefault("url", f"https://www.yuque.com/{login}/{b['slug']}/{d.get('slug', '')}")
    return json.dumps(
        {"id": data.get("id"), "title": data.get("title"), "slug": data.get("slug"),
         "url": data.get("url"), "message": "更新成功"},
        ensure_ascii=False, indent=2,
    )


@mcp.tool()
def list_toc(book: str, keyword: str = "") -> str:
    """列出知识库的目录（TOC）结构，含每个节点的 uuid、层级与完整路径

    路径形如 "AI智能体/Jev/参考文章"，可直接作为 move_doc_to_toc 的 target。

    Args:
        book: 知识库标识（list_repos 返回的 namespace、slug、id 或名称均可）
        keyword: 只返回标题或路径包含该关键字的节点，留空返回全部
    """
    mode = _resolve_mode()
    _require_cookie(mode, "目录读取")
    b = _resolve_book(mode, book)
    nodes = _toc_nodes(mode, b["id"])
    paths = _toc_paths(nodes)
    kw = (keyword or "").strip()
    rows = [
        {"uuid": n["uuid"], "title": n.get("title"), "type": n.get("type"),
         "doc_id": n.get("doc_id"), "level": n.get("level"), "path": paths[n["uuid"]]}
        for n in nodes
        if not kw or kw in (n.get("title") or "") or kw in paths[n["uuid"]]
    ]
    return json.dumps(rows, ensure_ascii=False, indent=2)


def _mount_doc(mode: _Mode, b: dict, doc_id: int, tgt: dict) -> str | None:
    """把文档挂到目标目录节点下，返回最终路径（失败返回 None）

    实测 publish_doc 对已发布文档可能只把节点塞到根目录，因此落点必须回读校验，
    不在目标下时补一次 catalog_nodes/move。
    """
    def payload_move(node_uuid: str) -> dict:
        return {"book_id": b["id"], "node_uuid": node_uuid,
                "target_book_id": b["id"], "target_uuid": tgt["uuid"]}

    nodes = _toc_nodes(mode, b["id"])
    existing = next((n for n in nodes if n.get("doc_id") == doc_id), None)
    if existing:
        _request(mode, "PUT", "/catalog_nodes/move", payload=payload_move(existing["uuid"]))
    else:
        _request(mode, "PUT", "/catalog_nodes/publish_doc", payload={
            "book_id": b["id"], "doc_id": doc_id, "insert_to_catalog": True,
            "action": "appendChild", "target_uuid": tgt["uuid"],
        })

    nodes = _toc_nodes(mode, b["id"])
    node = next((n for n in nodes if n.get("doc_id") == doc_id), None)
    if node is not None and node.get("parent_uuid") != tgt["uuid"]:
        _request(mode, "PUT", "/catalog_nodes/move", payload=payload_move(node["uuid"]))
        nodes = _toc_nodes(mode, b["id"])
        node = next((n for n in nodes if n.get("doc_id") == doc_id), None)
    if node is None or node.get("parent_uuid") != tgt["uuid"]:
        return None
    return _toc_paths(nodes)[node["uuid"]]


@mcp.tool()
def move_doc_to_toc(book: str, doc: str, target: str) -> str:
    """把文档挂到知识库目录的指定节点下：不在目录中则插入，已在目录中则移动

    Args:
        book: 知识库标识（list_repos 返回的 namespace、slug、id 或名称均可）
        doc: 文档的 slug、id 或标题
        target: 目标目录节点，可传 uuid，或层级路径如 "AI智能体/Jev/参考文章"
    """
    mode = _resolve_mode()
    _require_cookie(mode, "目录挂载")
    b = _resolve_book(mode, book)
    d = _find_doc(mode, b["id"], doc)
    nodes = _toc_nodes(mode, b["id"])
    tgt = _resolve_toc_node(nodes, _toc_paths(nodes), target)
    before = {n["uuid"]: n for n in nodes}

    path = _mount_doc(mode, b, d.get("id"), tgt)
    if path is None:
        raise RuntimeError(f"文档 {d.get('id')} 未能挂到 {target}，请检查该节点是否为目录分组")

    # 回读目录核对有无节点消失（语雀会把空白草稿移入回收站）
    nodes = _toc_nodes(mode, b["id"])
    lost = [before[u]["title"] for u in before if u not in {n["uuid"] for n in nodes}]
    result = {"doc_id": d.get("id"), "title": d.get("title"),
              "path": path, "message": f"已挂载到 {path}"}
    if lost:
        result["warnings"] = [f"本次目录更新后以下节点消失（语雀会把空白草稿移入回收站，可在回收站恢复）: "
                              + "; ".join(lost[:10])]
    return json.dumps(result, ensure_ascii=False, indent=2)


@mcp.tool()
def transfer_doc_images(book: str, doc: str) -> str:
    """把文档 Markdown 正文里的外链图片转存到语雀 CDN，并回写正文

    适用于从公众号等外站搬来的文章：外链图片常被防盗链或随时间失效。
    已是语雀 CDN（cdn.nlark.com）的图片会跳过，重复调用无副作用。
    任一张转存失败则整体中止，不会写入半成品正文。

    Args:
        book: 知识库标识（list_repos 返回的 namespace、slug、id 或名称均可）
        doc: 文档的 slug、id 或标题
    """
    mode = _resolve_mode()
    _require_cookie(mode, "图片转存")
    b = _resolve_book(mode, book)
    d = _find_doc(mode, b["id"], doc)
    body = d.get("body") or d.get("sourcecode") or ""
    if not body.strip():
        raise RuntimeError(f"文档 {d.get('id')} 正文为空，无法处理（不会写空正文）")

    mapping = _transfer_images(mode, b, d.get("id"), body)
    if not mapping:
        return json.dumps({"moved": 0, "message": "正文中没有需要转存的外链图片"},
                          ensure_ascii=False, indent=2)
    return json.dumps({"moved": len(mapping), "images": mapping,
                       "message": "图片已转存到语雀 CDN 并回写正文"},
                      ensure_ascii=False, indent=2)


@mcp.tool()
def publish_markdown_file(book: str, path: str, title: str = "", target: str = "",
                          transfer_images: bool = True) -> str:
    """从本地 Markdown 文件创建语雀文档，可选挂到目录节点、转存外链图片

    长文（如抓取下来的公众号文章）用这个工具发布：正文直接从文件读，
    不经过对话传输，既省 token 也不会在转录中丢字。

    Args:
        book: 知识库标识（list_repos 返回的 namespace、slug、id 或名称均可）
        path: 本地 Markdown 文件的绝对路径
        title: 文档标题；留空则取正文第一个 H1，再退化为文件名
        target: 目标目录节点（uuid 或路径如 "Jev/参考文章"）；留空则只创建不挂目录
        transfer_images: 是否把正文里的外链图片转存到语雀 CDN
    """
    mode = _resolve_mode()
    if transfer_images or target:
        _require_cookie(mode, "图片转存/目录挂载")

    p = Path(path).expanduser()
    if not p.is_file():
        raise RuntimeError(f"找不到 Markdown 文件: {p}")
    body = p.read_text(encoding="utf-8")
    if not body.strip():
        raise RuntimeError(f"文件内容为空: {p}")
    if not title:
        m = re.search(r"^#\s+(.+)$", body, re.M)
        title = m.group(1).strip() if m else p.stem

    b = _resolve_book(mode, book)
    data = _create_doc(mode, b, title, body)
    doc_id = data.get("id")
    result = {"id": doc_id, "title": title, "slug": data.get("slug"),
              "url": data.get("url"), "toc_path": None, "images_transferred": 0}

    # 先挂目录再转图：转图会 PUT 正文，顺序反了容易和目录状态打架
    if target:
        nodes = _toc_nodes(mode, b["id"])
        tgt = _resolve_toc_node(nodes, _toc_paths(nodes), target)
        path = _mount_doc(mode, b, doc_id, tgt)
        if path is None:
            raise RuntimeError(
                f"文档 {doc_id} 已创建，但未能挂到 {target}，可用 move_doc_to_toc 重试")
        result["toc_path"] = path

    if transfer_images:
        result["images_transferred"] = len(_transfer_images(mode, b, doc_id, body))

    result["message"] = "发布成功"
    return json.dumps(result, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    # stdio 传输：MCP 客户端（如 ZCode）通过标准输入输出与这个进程通信
    mcp.run(transport="stdio")
