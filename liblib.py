"""南光AIGC模型管理器 —— liblib AI（哩布哩布）手动同步：解析模型页拿元数据。

  · /nanko/api/liblib_sync   手动同步：传 {id, url}，抓取 liblib.art 的模型详情页，
                             解析 __NEXT_DATA__ 里的模型名 / 作者 / 触发词 / 基础算法，
                             写进本地 metadata，不碰封面（liblib 静态页拿不到封面图）。

与 CivitAI 的区别：
  CivitAI 有公开 API（按文件哈希反查模型、结构化触发词/版本列表/封面），能全自动同步；
  liblib 官方只有生图 API，没有模型元数据接口，模型详情页是服务端渲染的 HTML，
  所以这里只能「手动指定链接 + 解析网页」，能拿到多少写多少。

由 server.py 在末尾 import 本文件，接口自动注册。
"""
import html as _html
import os
import re
import time
from urllib.parse import urlparse

from aiohttp import web, ClientSession, ClientTimeout, TCPConnector

try:
    from .server import (  # noqa: E402
        broadcast, jerr, item_of, read_meta, resolve, routes, write_meta,
    )
except (ImportError, ValueError):
    import importlib.util as _ilu
    import sys as _sys
    _server_mod = _sys.modules.get("nanko_aigc_server")
    if _server_mod is None:
        _sp = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server.py")
        _sspec = _ilu.spec_from_file_location("nanko_aigc_server", _sp)
        _server_mod = _ilu.module_from_spec(_sspec)
        _sys.modules["nanko_aigc_server"] = _server_mod
        _sspec.loader.exec_module(_server_mod)
    broadcast = _server_mod.broadcast
    jerr = _server_mod.jerr
    item_of = _server_mod.item_of
    read_meta = _server_mod.read_meta
    resolve = _server_mod.resolve
    routes = _server_mod.routes
    write_meta = _server_mod.write_meta


_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")


async def _fetch(url):
    """抓取页面 HTML。带浏览器 UA，跟随重定向。"""
    ssl_ctx = None
    try:
        import ssl as _ssl
        import certifi
        ssl_ctx = _ssl.create_default_context(cafile=certifi.where())
    except Exception:
        pass
    async with ClientSession(
        connector=TCPConnector(ssl=ssl_ctx, ttl_dns_cache=300), trust_env=True,
        timeout=ClientTimeout(total=30, connect=30),
        headers={"User-Agent": _UA, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"},
    ) as sess:
        async with sess.get(url) as r:
            if r.status != 200:
                raise ValueError(f"liblib 返回 HTTP {r.status}（页面可能已失效或需登录）")
            return await r.text()


def _extract_next_data(html):
    """提取 <script id="__NEXT_DATA__"> 里的 JSON。"""
    m = re.search(r'<script id="__NEXT_DATA__" type="application/json"[^>]*>(.*?)</script>', html, re.DOTALL)
    if not m:
        return None
    import json
    try:
        return json.loads(m.group(1))
    except Exception:
        return None


def _find(o, key):
    """递归找第一个 key 匹配的值。"""
    if isinstance(o, dict):
        if key in o:
            return o[key]
        for v in o.values():
            r = _find(v, key)
            if r is not None:
                return r
    elif isinstance(o, list):
        for v in o:
            r = _find(v, key)
            if r is not None:
                return r
    return None


def _strip_html(s):
    """去 HTML 标签 / 实体，压成单行纯文本。"""
    s = re.sub(r'<[^>]+>', ' ', s or '')
    s = _html.unescape(s)
    s = re.sub(r'\s+', ' ', s)
    return s.strip()


def _extract_triggers(text):
    """从描述纯文本里抠触发词。liblib 没有结构化触发词字段，作者一般写成
    「触发词：a, b, c」或「触发词: xxx」或「Trigger: xxx」。
    返回列表；提取失败返回空列表。"""
    patterns = [
        r'触发词\s*[:：]\s*([^。\n]+)',
        r'[Tt]rigger\s*[Ww]ords?\s*[:：]\s*([^。\n]+)',
    ]
    for p in patterns:
        m = re.search(p, text)
        if m:
            seg = m.group(1).strip()
            # 触发词后面常跟着「采样步数/采样方法/CFG」等，截断到这些关键词前
            cut = re.split(r'采样|步数|CFG|cfg|推荐|权重|负向|负面|格式|提示词格式', seg)[0]
            words = [w.strip() for w in re.split(r'[,，、\s/|]+', cut) if w.strip()]
            # 过滤掉明显不是触发词的长句
            words = [w for w in words if len(w) <= 40]
            return words
    return []


def _extract_base_model(text, version_desc_html):
    """尽力提取基础算法。liblib 无结构化字段，从描述文本找「基础算法/底模/模型:xxx」。
    返回字符串，拿不到返回空。"""
    raw = text
    for p in [r'基础算法\s*[:：]?\s*([^\s,，。；;]+)', r'底模\s*[（(]?大模型[）)]?\s*[:：]\s*([^\s,，。；;]+)',
              r'模型\s*[:：]\s*([A-Za-z0-9_\-.]+)']:
        m = re.search(p, raw)
        if m:
            return m.group(1).strip().strip('*')
    return ""


def _norm_url(url):
    """接受 modelinfo/xxx 完整链接、短 id、或带 versionUuid 的链接，规范化成详情页 URL。"""
    u = str(url).strip()
    if not u:
        raise ValueError("请粘贴 liblib 模型页链接")
    # 纯 32 位十六进制 id 视为 modelId
    if re.fullmatch(r'[0-9a-fA-F]{32}', u):
        u = "https://www.liblib.art/modelinfo/" + u
    if not u.lower().startswith(("http://", "https://")):
        raise ValueError("链接格式不对，应为 https://www.liblib.art/modelinfo/... 或 32 位模型 id")
    host = urlparse(u).netloc.lower()
    if "liblib" not in host:
        raise ValueError("这不是 liblib.art 的链接")
    if "/modelinfo/" not in u:
        raise ValueError("链接里缺少 /modelinfo/，请复制模型详情页地址")
    return u


@routes.post("/nanko/api/liblib_sync")
async def api_liblib_sync(req):
    """手动同步 liblib 模型元数据。{id, url}。
    只写能解析到的字段（模型名/作者/触发词/基础算法），不覆盖已有封面、不破坏其它数据。"""
    d = await req.json()
    try:
        key, rel, full = resolve(d["id"])
    except Exception as e:
        return jerr(str(e), 404)
    try:
        url = _norm_url(d.get("url") or "")
    except ValueError as e:
        return jerr(str(e), 400)

    try:
        html_text = await _fetch(url)
    except Exception as e:
        return jerr(f"抓取失败：{e}", 502)

    data = _extract_next_data(html_text)
    if not data:
        return jerr("没解析到页面数据（liblib 页面结构可能变了，或需登录）", 502)

    model_info = _find(data, "modelInfo") or {}
    user_detail = _find(data, "userDetail") or {}

    name = (model_info.get("name") or "").strip()
    author = (user_detail.get("nickname") or "").strip()
    version_desc_html = model_info.get("versionDesc") or ""
    desc_text = _strip_html(version_desc_html)

    triggers = _extract_triggers(desc_text)
    base_model = _extract_base_model(desc_text, version_desc_html)

    # 从 URL 解析 modelId / versionUuid（存进 meta 方便以后跳转/复用）
    model_id = None
    mu = re.search(r'/modelinfo/([0-9a-fA-F]{32})', url)
    if mu:
        model_id = mu.group(1)
    version_uuid = None
    vu = re.search(r'versionUuid=([0-9a-fA-F]{32})', url)
    if vu:
        version_uuid = vu.group(1)

    if not name:
        return jerr("没解析到模型名，无法同步（页面结构可能变了）", 502)

    meta = read_meta(full)
    old = dict(meta)

    # 写入解析到的字段（不覆盖封面；触发词/基础算法只在拿到时更新，拿不到保留原值）
    meta["model_name"] = name
    meta["metadata_source"] = "liblib"
    meta["from_liblib"] = True
    civ = meta.setdefault("civitai", {})
    civ["name"] = name  # version 字段沿用「名称」兜底，卡片版本列显示这个
    if triggers:
        civ["trainedWords"] = triggers
    if base_model and not meta.get("base_model"):
        meta["base_model"] = base_model
    alili = meta.setdefault("alili", {})
    if author:
        alili["creator"] = author
    alili["liblib_url"] = url
    alili["liblib_model_id"] = model_id
    alili["liblib_version_uuid"] = version_uuid
    alili["liblib_synced_at"] = int(time.time())

    write_meta(full, meta)

    item = item_of(key, rel, full)
    broadcast("nanko.item", {"old_id": item["id"], "item": item})

    got = {
        "name": name,
        "author": author,
        "triggers": triggers,
        "base_model": base_model,
        "model_id": model_id,
        "version_uuid": version_uuid,
    }
    return web.json_response({"ok": True, "item": item, "got": got, "had_old": bool(old.get("model_name"))})
