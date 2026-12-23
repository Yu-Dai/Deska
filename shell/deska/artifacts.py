"""成品（Artifact）：模型在一場對話裡寫出來的 HTML 頁面，放在那場對話自己的資料夾（sessions/<id>/workspace）。

使用者打開時，這裡把頁面引用的樣式與程式（同一個資料夾裡的檔案）併進來，成為單一個檔案，並加上限制：
不能連網、不能載入外部資源。檢視視窗再把它放進隔離的框架裡，頁面裡的程式碰不到 Deska 自己的功能。
另存的也是這個單一檔案，寄給別人就能直接打開。
"""
from __future__ import annotations

import html
import re
from pathlib import Path

from . import paths

_WORKSPACE = "workspace"
_SESSION_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
SUFFIXES = (".html", ".htm")
# 一頁最多併這麼大。超過多半是寫壞了，直接講清楚比讓視窗卡住好。
MAX_BYTES = 4_000_000
# 只允許頁面自己帶的內容：沒有任何對外連線（圖片只能是內嵌的 data:）。
CSP = "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:; font-src data:; form-action 'none'; base-uri 'none'"
_LINK = re.compile(r"<link\b[^>]*>", re.IGNORECASE)
_SCRIPT = re.compile(r"<script\b([^>]*)>\s*</script>", re.IGNORECASE)
_ATTR = r"""\b{name}\s*=\s*(?:"([^"]*)"|'([^']*)')"""
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


class ArtifactError(Exception):
    """訊息已經寫成可以直接給使用者看的文字。"""


def _attr(tag: str, name: str) -> str | None:
    found = re.search(_ATTR.format(name=name), tag, re.IGNORECASE)
    return (found.group(1) if found.group(1) is not None else found.group(2)) if found else None


def workspace(session_id: str) -> Path:
    if not _SESSION_ID.match(session_id or ""):
        raise ArtifactError("對話的代號不正確")
    return paths.sessions_dir() / session_id / _WORKSPACE


def locate(session_id: str, name: str) -> Path:
    """找出這場對話的一個成品。只認那場對話資料夾裡面的 HTML 檔，連到外面的路徑一律拒絕。"""
    root = workspace(session_id).resolve()
    target = (root / str(name or "")).resolve()
    if root not in target.parents or target.suffix.lower() not in SUFFIXES:
        raise ArtifactError("這不是這場對話的成品")
    if not target.is_file():
        raise ArtifactError("這個成品的檔案已經不在了（對話被刪除，或檔案被搬走）")
    return target


def _local(root: Path, page: Path, ref: str | None) -> str | None:
    """頁面引用的檔案內容。只併這場對話資料夾裡的檔案；網址或資料夾外面的路徑不併（之後也會被擋下不載入）。"""
    if not ref or re.match(r"^[a-z][a-z0-9+.-]*:|^//", ref, re.IGNORECASE):
        return None
    target = (page.parent / ref.split("?")[0].split("#")[0]).resolve()
    if root not in target.parents or not target.is_file() or target.stat().st_size > MAX_BYTES:
        return None
    return target.read_text(encoding="utf-8", errors="replace")


def title_of(page: Path) -> str:
    found = _TITLE.search(page.read_text(encoding="utf-8", errors="replace")[:4000])
    text = html.unescape(re.sub(r"\s+", " ", found.group(1)).strip()) if found else ""
    return text or page.stem


def bundle(session_id: str, name: str) -> tuple[str, Path]:
    """回傳（併好的單一 HTML，原始檔的位置）。"""
    page = locate(session_id, name)
    root = workspace(session_id).resolve()
    if page.stat().st_size > MAX_BYTES:
        raise ArtifactError("這個成品太大，無法顯示")
    text = page.read_text(encoding="utf-8", errors="replace")

    def inline_link(match: re.Match[str]) -> str:
        tag = match.group(0)
        if (_attr(tag, "rel") or "").lower() != "stylesheet":
            return tag
        css = _local(root, page, _attr(tag, "href"))
        return "<style>\n" + css.replace("</style", "<\\/style") + "\n</style>" if css is not None else tag

    def inline_script(match: re.Match[str]) -> str:
        code = _local(root, page, _attr(match.group(1), "src"))
        return "<script>\n" + code.replace("</script", "<\\/script") + "\n</script>" if code is not None else match.group(0)

    text = _SCRIPT.sub(inline_script, _LINK.sub(inline_link, text))
    # 限制放在最前面，頁面自己寫的 <meta> 蓋不過它。連結一律開新視窗，而隔離的框架不准開新視窗，所以點了不會離開這一頁。
    guard = f'<meta http-equiv="Content-Security-Policy" content="{CSP}"><base target="_blank">'
    doctype = re.match(r"\s*<!doctype[^>]*>", text, re.IGNORECASE)
    cut = doctype.end() if doctype else 0
    return text[:cut] + guard + text[cut:], page
