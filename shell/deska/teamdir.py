"""團隊知識庫目錄與查重。

問題：Deska 原本只認得自己掛載的知識庫，共享資料夾上還有哪些、裡面收了什麼文件都不知道，
結果是同一份文件被加進好幾個知識庫，或是團隊已經有的知識庫又被建了一個。

這裡做兩件事：
1. 目錄：掃描設定頁填的「團隊共享位置」，不用掛載就列出底下每個知識庫（名稱、描述、擁有者、來源數）。
2. 查重：一份檔案和所有看得到的知識庫（目錄裡的，加上自己掛載的）比對，三層：
   - 原始檔指紋：轉檔時把原始檔的 sha256 記在轉出來的檔案第一行，完全同一個檔案一定對得上。
   - 段落重疊：把文字切成段落算代碼，看這份檔案有多少比例的段落出現在某份來源裡。改過檔名、換過格式、改了幾段都抓得到。
   - 檔名相近：拿掉版本號與日期之後一樣。抽不出文字的檔案只能靠這個，所以只當提示。
不問模型：結果可以預期，也夠快。

知識庫是 git 儲存庫（共享的是沒有工作目錄的 .git，本機的在資料夾裡的 .git），一律直接問 git，不需要掛載。
每個儲存庫的結果依它最新的 commit 存在資料夾裡，沒變就不重讀；段落代碼依檔案內容的代號存，內容一樣就不重算。
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path, PurePosixPath
from typing import Any

from . import paths, versions

log = logging.getLogger("deska")

GIT_TIMEOUT_SECONDS = 30
SCAN_DEPTH = 2                 # 共享位置底下找幾層資料夾
MAX_BLOB_BYTES = 5_000_000     # 比這個大的來源不比段落
MIN_UNIT_CHARS = 12            # 太短的段落（標題、頁碼）不算
SAME_RATIO = 0.9
PARTIAL_RATIO = 0.3
SMALL_DOC_UNITS = 8            # 段落比這個少的文件，百分比不可靠，改看幾段相同
SMALL_PARTIAL_UNITS = 3
# 到處都有的段落（公司範本的頁首、免責聲明）不算：出現在這麼多份、而且超過這個比例的來源裡。
COMMON_MIN_SOURCES = 5
COMMON_SHARE = 0.2
LEVEL_SAME = "same"        # 完全同一個檔案，或內容幾乎相同
LEVEL_PARTIAL = "partial"  # 部分內容重疊，可能是改版
LEVEL_NAME = "name"        # 只有檔名相近
_CREATE_NO_WINDOW = 0x08000000
_TEXT_SUFFIXES = (".md", ".markdown", ".txt")
_MAP_PREFIX = "raw/package-map-"
_UNTRUSTED = ("dubious ownership", "safe.directory")
_ORIGIN_MARK = re.compile(r"<!-- deska-origin (sha256:[0-9a-f]{64}) -->")
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_SPLIT = re.compile(r"\n\s*\n|[。！？!?；;]")
_NOISE = re.compile(r"[\s#*_`>|\-=~:：，,、.()（）\[\]「」『』\"'·•]+")
_lock = threading.Lock()


# ---- 指紋與段落代碼 ----

def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return f"sha256:{digest.hexdigest()}"


def mark_origin(text: str, mark: str) -> str:
    """在轉檔出來的文字最前面記下原始檔的指紋。之後別人拿同一個檔案來，不用看內容就知道加過了。"""
    return f"<!-- deska-origin {mark} -->\n{text}" if not _ORIGIN_MARK.search(text[:200]) else text


def origin_of(text: str) -> str:
    found = _ORIGIN_MARK.search(text[:200])
    return found.group(1) if found else ""


def units(text: str) -> list[str]:
    """文字 → 段落代碼。先拿掉圖片、連結的網址與排版符號，段落裡的空白與換行也拿掉：
    同一段話不管是 Word 轉的還是 PDF 轉的、怎麼折行，得到的代碼都一樣。"""
    plain = _LINK.sub(r"\1", _IMAGE.sub(" ", _ORIGIN_MARK.sub("", text)))
    codes: list[str] = []
    for piece in _SPLIT.split(plain):
        bare = _NOISE.sub("", piece).lower()
        if len(bare) >= MIN_UNIT_CHARS:
            codes.append(hashlib.sha1(bare.encode("utf-8")).hexdigest()[:10])  # noqa: S324 - 只是用來比對的代碼
    return list(dict.fromkeys(codes))


# ---- 讀儲存庫 ----

def _git(git_dir: str, *args: str, data: bytes | None = None) -> tuple[int, bytes, str]:
    try:
        done = subprocess.run(  # noqa: S603, S607 - 固定的 git 指令，參數以清單傳遞
            ["git", "--git-dir", git_dir, *args], capture_output=True, timeout=GIT_TIMEOUT_SECONDS, input=data,
            stdin=subprocess.DEVNULL if data is None else None,
            creationflags=_CREATE_NO_WINDOW if os.name == "nt" else 0)
    except subprocess.TimeoutExpired:
        return 1, b"", "共享資料夾沒有在時限內回應"
    except OSError as err:
        return 1, b"", str(err)
    return done.returncode, done.stdout, done.stderr.decode("utf-8", errors="replace").strip()


def _show(git_dir: str, path: str) -> str | None:
    code, out, _ = _git(git_dir, "show", f"HEAD:{path}")
    return out.decode("utf-8", errors="replace") if code == 0 else None


def _read_blobs(git_dir: str, blobs: list[str]) -> dict[str, str]:
    """一次讀出好幾個檔案的內容（依內容代號）。太大的不讀。"""
    if not blobs:
        return {}
    code, out, _ = _git(git_dir, "cat-file", "--batch", data=("\n".join(blobs) + "\n").encode("ascii"))
    found: dict[str, str] = {}
    position = 0
    while code == 0 and position < len(out):
        end = out.find(b"\n", position)
        if end < 0:
            break
        header = out[position:end].decode("ascii", errors="replace").split()
        position = end + 1
        if len(header) != 3:
            continue  # 「<代號> missing」
        size = int(header[2])
        if size <= MAX_BLOB_BYTES:
            found[header[0]] = out[position:position + size].decode("utf-8", errors="replace")
        position += size + 1
    return found


def find_repos(root: str) -> list[str]:
    """共享位置底下的知識庫儲存庫（.git 結尾、裡面有 HEAD 的資料夾）。"""
    found: list[str] = []

    def walk(folder: Path, depth: int) -> None:
        try:
            children = sorted(child for child in folder.iterdir() if child.is_dir())
        except OSError:
            return
        for child in children:
            if child.name.lower().endswith(".git") and len(child.name) > len(".git") and (child / "HEAD").is_file():
                found.append(str(child))
            elif depth < SCAN_DEPTH and not child.name.startswith("."):
                walk(child, depth + 1)

    walk(Path(root), 1)
    return found


def _cache_file() -> Path:
    return paths.data_dir() / "team-directory.json"


def _load_cache() -> dict[str, Any]:
    try:
        data = json.loads(_cache_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) and isinstance(data.get("repos"), dict) and isinstance(data.get("sketches"), dict) else {}


def _save_cache(cache: dict[str, Any]) -> None:
    target = _cache_file()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_suffix(".tmp")
        temp.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        temp.replace(target)
    except OSError:
        log.exception("無法存下團隊知識庫目錄")


def read_repo(git_dir: str, cache: dict[str, Any]) -> dict[str, Any]:
    """一個儲存庫的資料：基本資訊、來源清單、每份來源的段落代碼。最新的 commit 沒變就用存下來的。"""
    repos, sketches = cache.setdefault("repos", {}), cache.setdefault("sketches", {})
    code, out, error = _git(git_dir, "rev-parse", "HEAD")
    if code != 0:
        untrusted = any(mark in error for mark in _UNTRUSTED)
        problem = "git 以無法確認擁有者為由拒絕讀取這個位置。確認是自己人維護的位置後，按「信任這個位置」。" if untrusted else (error or "讀不到這個儲存庫")
        return {"path": git_dir, "ok": False, "problem": problem, "untrusted": untrusted}
    head = out.decode("ascii", errors="replace").strip()
    known = repos.get(git_dir)
    if isinstance(known, dict) and known.get("head") == head and "topics" in known and all(source.get("blob") in sketches for source in known.get("sources", []) if source.get("text")):
        return known

    try:
        info = json.loads(_show(git_dir, "kb.json") or "")
    except ValueError:
        info = None
    if not isinstance(info, dict):
        return {"path": git_dir, "ok": False, "problem": "這個儲存庫裡沒有 kb.json，不是知識庫", "untrusted": False}
    try:
        provenance = json.loads(_show(git_dir, ".kb/provenance.json") or "{}").get("sources", {})
    except (ValueError, AttributeError):
        provenance = {}
    code, out, _ = _git(git_dir, "ls-tree", "-r", "-z", "HEAD", "raw/")
    blobs = {}
    for line in out.decode("utf-8", errors="replace").split("\0") if code == 0 else []:
        meta, _, name = line.partition("\t")
        if name and len(meta.split()) == 3:
            blobs[name] = meta.split()[2]

    sources, pages = [], set()
    for key, entry in provenance.items() if isinstance(provenance, dict) else []:
        if not key.startswith("raw/") or key.startswith(_MAP_PREFIX) or not isinstance(entry, dict):
            continue
        ingests = entry.get("ingests") or []
        pages.update(entry.get("pages") or [])
        sources.append({"path": key[len("raw/"):], "date": ingests[-1].get("date", "") if ingests else "",
                        "blob": blobs.get(key, ""), "text": key.lower().endswith(_TEXT_SUFFIXES)})
    wanted = [source["blob"] for source in sources if source["text"] and source["blob"] and source["blob"] not in sketches]
    for blob, text in _read_blobs(git_dir, list(dict.fromkeys(wanted))).items():
        sketches[blob] = {"origin": origin_of(text), "units": units(text)}
    for blob in wanted:
        sketches.setdefault(blob, {"origin": "", "units": []})  # 太大或讀不到：記成空的，不再重試

    # 頁面索引是知識庫自己從頁面算出來的（標題、摘要、整理時寫的關鍵字與別名），比人寫的一句說明更能代表裡面有什麼。
    topics = []
    try:
        indexed = json.loads(_show(git_dir, ".kb/search-index.json") or "{}").get("pages", [])
    except (ValueError, AttributeError):
        indexed = []
    for page in indexed if isinstance(indexed, list) else []:
        if isinstance(page, dict) and page.get("id"):
            words = [str(word) for key in ("keywords", "aliases") for word in (page.get(key) or []) if isinstance(page.get(key), list)]
            topics.append({"id": str(page["id"]), "title": str(page.get("title") or ""), "summary": str(page.get("summary") or ""), "words": words})

    sources.sort(key=lambda item: item["path"].lower())
    result = {
        "path": git_dir, "ok": True, "head": head,
        "name": str(info.get("name") or ""), "title": str(info.get("title") or info.get("name") or ""),
        "description": str(info.get("description") or ""), "owner": str(info.get("owner") or ""),
        "category": str(info.get("category") or ""), "confidentiality": str(info.get("confidentiality") or ""),
        "sources": sources, "topics": topics, "pages": len(topics) or len(pages), "last": max((source["date"] for source in sources), default=""),
    }
    repos[git_dir] = result
    return result


# ---- 目錄 ----

def same_place(left: str, right: str) -> bool:
    def tidy(value: str) -> str:
        return value.replace("\\", "/").rstrip("/").lower()
    return bool(left) and tidy(left) == tidy(right)


class Directory:
    """團隊知識庫目錄。掃描在背景做（共享資料夾可能很慢），畫面隨時拿得到上一次的結果。"""

    def __init__(self) -> None:
        self._cache = _load_cache()
        self._entries: list[dict[str, Any]] = []
        self._problems: list[str] = []
        self._scanning = False
        self._scanned_at = 0.0
        self._roots: list[str] = []
        self._state_lock = threading.Lock()
        self.on_change = lambda: None

    def state(self) -> dict[str, Any]:
        with self._state_lock:
            return {"roots": list(self._roots), "scanning": self._scanning, "scannedAt": self._scanned_at,
                    "entries": [dict(entry) for entry in self._entries], "problems": list(self._problems)}

    def entries(self) -> list[dict[str, Any]]:
        with self._state_lock:
            return [entry for entry in self._entries if entry.get("ok")]

    def refresh(self, roots: list[str], wait: bool = False) -> None:
        """重新掃描。wait 是 True 時等掃完才返回（測試與第一次查重用）。"""
        with self._state_lock:
            self._roots = list(roots)
            if self._scanning:
                return
            self._scanning = True
        self.on_change()
        if wait:
            self._scan(roots)
        else:
            threading.Thread(target=self._scan, args=(roots,), name="deska-team-scan", daemon=True).start()

    def _scan(self, roots: list[str]) -> None:
        entries: list[dict[str, Any]] = []
        problems: list[str] = []
        try:
            with _lock:
                for root in roots:
                    if not Path(root).is_dir():
                        problems.append(f"連不到 {root}，請確認路徑與網路。")
                        continue
                    repos = find_repos(root)
                    if not repos:
                        problems.append(f"{root} 底下沒有找到知識庫（.git 結尾的資料夾）。")
                    for git_dir in repos:
                        entries.append({**read_repo(git_dir, self._cache), "root": root})
                _save_cache(self._cache)
        except Exception:  # noqa: BLE001 - 背景工作：記下來並讓畫面知道，不能讓「掃描中」永遠停在那裡
            log.exception("掃描團隊共享位置時發生錯誤")
            problems.append("掃描時發生錯誤，詳細內容在記錄檔。")
        entries.sort(key=lambda entry: (not entry.get("ok"), str(entry.get("title") or entry["path"]).lower()))
        with self._state_lock:
            self._entries, self._problems = entries, problems
            self._scanning = False
            self._scanned_at = time.time()
        self.on_change()

    def read_extra(self, git_dirs: list[str]) -> list[dict[str, Any]]:
        """自己掛載、但不在共享位置底下的知識庫（例如只在本機的）：查重時也要比。"""
        with _lock:
            found = [read_repo(git_dir, self._cache) for git_dir in git_dirs]
            _save_cache(self._cache)
        return [entry for entry in found if entry.get("ok")]

    def sketch(self, blob: str) -> dict[str, Any]:
        return self._cache.get("sketches", {}).get(blob) or {"origin": "", "units": []}


# ---- 查重 ----

def compare(candidates: list[dict[str, Any]], repos: list[dict[str, Any]], sketch_of: Any) -> list[dict[str, Any]]:
    """candidates：[{"path", "name"（放進 raw/ 的名稱）, "origin"（原始檔指紋）, "units"}]。
    回傳有對到的：[{"path", "name", "matches": [{"kb", "title", "repo", "source", "date", "level", "ratio", "shared", "exact"}]}]，最像的排前面。"""
    listed = [(repo, source, sketch_of(source["blob"]) if source.get("text") and source.get("blob") else {"origin": "", "units": []})
              for repo in repos for source in repo.get("sources", [])]
    counts: dict[str, int] = {}
    for _, _, sketch in listed:
        for code in sketch["units"]:
            counts[code] = counts.get(code, 0) + 1
    limit = max(COMMON_MIN_SOURCES, int(len(listed) * COMMON_SHARE))
    common = {code for code, count in counts.items() if count >= limit}

    results = []
    for candidate in candidates:
        mine = [code for code in candidate.get("units", []) if code not in common]
        mine_set = set(mine)
        family = versions.family(PurePosixPath(candidate["name"]).stem)
        matches = []
        for repo, source, sketch in listed:
            exact = bool(candidate.get("origin")) and candidate["origin"] == sketch["origin"]
            shared = len(mine_set.intersection(sketch["units"])) if mine_set else 0
            ratio = shared / len(mine) if mine else 0.0
            if exact:
                level = LEVEL_SAME
            elif len(mine) < SMALL_DOC_UNITS:
                level = LEVEL_SAME if mine and shared == len(mine) else LEVEL_PARTIAL if shared >= SMALL_PARTIAL_UNITS else ""
            else:
                level = LEVEL_SAME if ratio >= SAME_RATIO else LEVEL_PARTIAL if ratio >= PARTIAL_RATIO else ""
            if not level:
                theirs = PurePosixPath(source["path"])
                alike = len(family) >= versions.MIN_KEY_CHARS and versions.family(theirs.stem) == family
                if not alike:
                    continue
                level = LEVEL_NAME
            matches.append({"kb": repo["name"], "title": repo["title"], "repo": repo["path"], "source": source["path"], "date": source.get("date", ""),
                            "level": level, "ratio": round(ratio, 2), "shared": shared, "total": len(mine), "exact": exact})
        if matches:
            order = {LEVEL_SAME: 0, LEVEL_PARTIAL: 1, LEVEL_NAME: 2}
            matches.sort(key=lambda item: (order[item["level"]], not item["exact"], -item["ratio"]))
            results.append({"path": candidate["path"], "name": candidate["name"], "matches": matches})
    return results


def similar(entries: list[dict[str, Any]], name: str, title: str, description: str, category: str) -> list[dict[str, Any]]:
    """要建立的知識庫和目錄裡哪些看起來是同一類：代號相同、分類相同，或名稱與描述有共同的詞。只比字，不問模型。"""
    def words(*texts: str) -> set[str]:
        found: set[str] = set()
        for text in texts:
            for token in re.findall(r"[a-z0-9]{3,}|[\u4e00-\u9fff]{2,}", text.lower()):
                if re.match(r"[a-z0-9]", token):
                    found.add(token)
                else:  # 中文沒有空白分詞：拆成兩個字一組
                    found.update(token[index:index + 2] for index in range(len(token) - 1))
        return found

    mine = words(name.replace("-", " "), title, description)
    scored = []
    for entry in entries:
        theirs = words(entry.get("name", "").replace("-", " "), entry.get("title", ""), entry.get("description", ""))
        shared = mine & theirs
        # 英數的詞（uart、spi）比中文的兩字組更能代表主題，算兩分。
        score = sum(2 if re.match(r"[a-z0-9]", word) else 1 for word in shared) + (5 if name and entry.get("name") == name.strip() else 0)
        if score >= 2 or (score >= 1 and category and entry.get("category") == category.strip()):
            scored.append((score, entry))
    scored.sort(key=lambda item: -item[0])
    return [entry for _, entry in scored[:5]]


# ---- 提問時：還沒加入的知識庫裡，哪些可能有答案 ----

SUGGEST_MIN_SCORE = 3
# 檔名與問句裡常見、但不代表主題的字。
_COMMON_WORDS = frozenset("the and for with how what why when can not are was pdf doc docx ppt pptx xls xlsx txt md spec note notes draft final copy new old ver version rev".split())
_CJK_RUN = re.compile(r"[\u4e00-\u9fff]{2,}")


def _topic_tokens(text: str) -> set[str]:
    """英數的詞：uart、i2c、stm32。帶數字結尾的（uart0）也算它前面的字母部分。"""
    found: set[str] = set()
    for token in re.findall(r"[a-z0-9]+", text.lower()):
        if token.isdigit() or token in _COMMON_WORDS or re.fullmatch(r"(?:v|r|rev|ver)[0-9]+", token):  # 版本號不代表主題
            continue
        if len(token) >= 3 or (len(token) == 2 and not token.isalpha()):
            found.add(token)
        head = re.match(r"[a-z]{3,}(?=[0-9]+$)", token)
        if head and head.group(0) not in _COMMON_WORDS:
            found.add(head.group(0))
    return found


def _bigrams(text: str) -> set[str]:
    return {run[index:index + 2] for run in _CJK_RUN.findall(text) for index in range(len(run) - 1)}


def suggest(entries: list[dict[str, Any]], question: str, limit: int = 2) -> list[dict[str, Any]]:
    """問題和哪些知識庫的內容對得上。比的是知識庫的名稱與說明、入庫過的檔名、每一頁的標題／關鍵字／別名；只比字，不問模型。
    回傳 [{"entry", "score", "pages": [對得上的頁面標題], "files": [對得上的檔名]}]，最像的在前面。"""
    asked = _topic_tokens(question)
    asked_pairs = _bigrams(question)
    if not asked and not asked_pairs:
        return []
    found = []
    for entry in entries:
        pages = []
        for topic in entry.get("topics", []):
            words = topic.get("words", [])
            score = 3 * len(asked & _topic_tokens(" ".join([topic["id"], topic["title"], *words])))
            # 中文的關鍵字與別名整個出現在問題裡才算（「鮑率」在「鮑率怎麼設定」裡）；標題則看有幾組相鄰的兩個字相同。
            score += 3 * len({word for word in words if _CJK_RUN.fullmatch(word) and word in question})
            score += 1 if len(asked_pairs & _bigrams(topic["title"])) >= 2 else 0
            if score >= SUGGEST_MIN_SCORE:
                pages.append((score, topic["title"] or topic["id"]))
        files = []
        for source in entry.get("sources", []):
            score = 3 * len(asked & _topic_tokens(source["path"].rsplit(".", 1)[0]))
            if score:
                files.append((score, source["path"]))
        about = " ".join([entry.get("name", ""), entry.get("title", ""), entry.get("description", "")])
        own = 2 * len(asked & _topic_tokens(about)) + (1 if len(asked_pairs & _bigrams(about)) >= 2 else 0)
        pages.sort(key=lambda item: -item[0])
        files.sort(key=lambda item: -item[0])
        total = own + (pages[0][0] if pages else 0) + (files[0][0] if files else 0)
        if total >= SUGGEST_MIN_SCORE and (pages or files or own >= SUGGEST_MIN_SCORE):
            found.append({"entry": entry, "score": total, "pages": [title for _, title in pages[:3]], "files": [path for _, path in files[:2]]})
    found.sort(key=lambda item: -item["score"])
    return found[:limit]
