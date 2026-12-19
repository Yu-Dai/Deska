"""看圖品質評測：把 figures/ 裡的圖送給看圖模型，和 truth.json 的標準答案比對。

用法：
  TOMD_API_KEY=金鑰 python run_eval.py figures -o results --model 模型名稱 [--base-url 網址] [--only 圖名,…]

比較兩種提示：baseline（目前的通用描述）與 typed（依類型分流）。
評分方式是機械的：標準答案裡的每個事實（正規表示式）有沒有出現在輸出、流程圖的每條邊有沒有被寫出來、
類型有沒有判對、裝飾圖有沒有被略過。分數只代表「資訊有沒有保留」，寫錯的內容要看 results/ 裡的原文。
"""
import argparse
import base64
import concurrent.futures
import json
import os
import re
import time
import urllib.error
import urllib.request

import prompts

_THINK_RE = re.compile(r"<think>.*?</think>", re.S)
_NODE_RE = re.compile(r"\b([A-Za-z_][\w]*)\s*(?:\[\[?|\(\[?|\{\{?|\(\()\s*\"?([^\]\)\}\"]+)")
_EDGE_RE = re.compile(
    r"([A-Za-z_][\w]*)(?:\s*(?:\[\[?|\(\[?|\{\{?)[^\]\)\}]*[\]\)\}]+)?\s*"
    r"(<?[-=.]+(?:\s*[^-=.>|\n]+?\s*[-=.]+)?>?|-+>>|--x)\s*(?:\|[^|]*\|\s*)?([A-Za-z_][\w]*)")
_SEQ_RE = re.compile(r"^\s*([\w ]+?)\s*-[-]?>>?[+-]?\s*([\w ]+?)\s*:", re.M)


def ask(args, prompt, image_path):
    with open(image_path, "rb") as handle:
        data = base64.b64encode(handle.read()).decode("ascii")
    body = {"model": args.model, "temperature": 0, "max_tokens": args.max_tokens,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64," + data}}]}]}
    if args.no_reasoning:
        body["reasoning"] = {"enabled": False}
    request = urllib.request.Request(
        args.base_url.rstrip("/") + "/chat/completions", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + os.environ["TOMD_API_KEY"]}, method="POST")
    started = time.time()
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if "choices" in payload:
                break
            error = json.dumps(payload, ensure_ascii=False)[:300]
        except urllib.error.HTTPError as exc:
            error = "HTTP %d %s" % (exc.code, exc.read().decode("utf-8", "replace")[:300])
        except (urllib.error.URLError, OSError, ValueError) as exc:
            error = str(exc)
        time.sleep(3 * (attempt + 1))
    else:
        return {"text": "", "error": error, "seconds": time.time() - started, "usage": {}}
    content = payload["choices"][0]["message"].get("content") or ""
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return {"text": _THINK_RE.sub("", content).strip(), "seconds": time.time() - started,
            "usage": payload.get("usage") or {}, "finish": payload["choices"][0].get("finish_reason")}


def mermaid_edges(text):
    """從 Mermaid 抽出 (起點文字, 終點文字)。節點用代號時換回它的文字。"""
    labels = {}
    for match in _NODE_RE.finditer(text):
        labels.setdefault(match.group(1), match.group(2).strip())
    edges = []
    for line in text.splitlines():
        # 一行可能串好幾段：A --> B --> C
        position = 0
        while True:
            match = _EDGE_RE.search(line, position)
            if not match:
                break
            first, link, second = match.group(1), match.group(2), match.group(3)
            pair = (labels.get(first, first), labels.get(second, second))
            edges.append(pair)
            if link.startswith("<") or "-" in link and ">" not in link:
                edges.append(pair[::-1])
            position = match.start(3)
    edges += [(a.strip(), b.strip()) for a, b in _SEQ_RE.findall(text)]
    return edges


def score(text, truth, typed):
    out = {"chars": len(text)}
    facts = truth.get("facts", [])
    missing = [fact for fact in facts if not re.search(fact, text, re.I)]
    out["facts"] = "%d/%d" % (len(facts) - len(missing), len(facts)) if facts else "-"
    out["missing"] = missing
    out["wrong"] = [bad for bad in truth.get("wrong", []) if re.search(bad, text, re.I)]
    if truth.get("edges"):
        found = mermaid_edges(text)
        hit, lost = 0, []
        for first, second in truth["edges"]:
            in_mermaid = any(first.lower() in a.lower() and second.lower() in b.lower() for a, b in found)
            in_prose = re.search(re.escape(first) + r"[^\n]{0,40}(→|->|到|進入|回到|傳|送)[^\n]{0,40}" + re.escape(second), text, re.I)
            if in_mermaid or in_prose:
                hit += 1
            else:
                lost.append("%s→%s" % (first, second))
        out["edges"] = "%d/%d" % (hit, len(truth["edges"]))
        out["missing"] = out["missing"] + lost
    else:
        out["edges"] = "-"
    block = re.search(r"```mermaid\s*\n(.*?)```", text, re.S)
    if block and not re.match(r"\s*sequenceDiagram", block.group(1)):
        # 粗略檢查語法：連線兩端必須是代號，不能是含空白的文字
        bad = [line for line in block.group(1).splitlines()[1:]
               if re.search(r"-->|---|<-->", line)
               and not re.match(r"\s*\w+(\s*[\[\(\{].*?[\]\)\}])?\s*(<?-[-.]+>?|--\s*[^-]+\s*-->)\s*(\|[^|]*\|)?\s*\w+(\s*[\[\(\{].*[\]\)\}])?\s*$", line)]
        out["mermaid_ok"] = not bad
        if bad:
            out["missing"] = out["missing"] + ["Mermaid 語法"]
    if typed:
        kind = re.search(r"類型[：:]\s*(\S+)", text)
        out["type"] = kind.group(1) if kind else "?"
        out["type_ok"] = bool(kind) and kind.group(1).strip("*") == truth.get("expect")
    if truth.get("expect") == "裝飾":
        out["skipped"] = typed and len(text) < 20 and "裝飾" in text
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("figures")
    parser.add_argument("-o", "--out", default="results")
    parser.add_argument("--model", required=True)
    parser.add_argument("--base-url", default="https://openrouter.ai/api/v1")
    parser.add_argument("--only", default="")
    parser.add_argument("--prompts", default="baseline,typed")
    parser.add_argument("--max-tokens", type=int, default=6000)
    parser.add_argument("--no-reasoning", action="store_true")
    parser.add_argument("--workers", type=int, default=4)
    args = parser.parse_args()

    with open(os.path.join(args.figures, "truth.json"), encoding="utf-8") as handle:
        truth = json.load(handle)
    with open(os.path.join(args.figures, "cases.json"), encoding="utf-8") as handle:
        cases = json.load(handle) if os.path.getsize(handle.name) else []
    only = set(filter(None, args.only.split(",")))
    jobs = []
    for name, info in truth.items():
        if only and name not in only:
            continue
        for kind in args.prompts.split(","):
            prompt = prompts.BASELINE if kind == "baseline" else prompts.TYPED
            jobs.append((name, kind, prompt, os.path.join(args.figures, name + ".png"), info, kind == "typed"))
    for case in cases:
        if only and case["name"] not in only:
            continue
        prompt = {"baseline": prompts.BASELINE, "typed": prompts.TYPED, "slide": prompts.SLIDE}[case["prompt"]]
        if case.get("context"):
            prompt += "\n\n程式已抽出的內容：\n" + case["context"]
        jobs.append((case["name"], case["prompt"], prompt, os.path.join(args.figures, case["image"]),
                     case, False))

    os.makedirs(args.out, exist_ok=True)
    rows = []

    def run(job):
        name, kind, prompt, image, info, typed = job
        answer = ask(args, prompt, image)
        with open(os.path.join(args.out, "%s.%s.md" % (name, kind)), "w", encoding="utf-8") as handle:
            handle.write(answer["text"] or "（失敗：%s）" % answer.get("error"))
        row = {"name": name, "prompt": kind, "seconds": round(answer["seconds"], 1),
               "out_tokens": answer["usage"].get("completion_tokens"),
               "in_tokens": answer["usage"].get("prompt_tokens"),
               "cost": answer["usage"].get("cost"), "finish": answer.get("finish"),
               "error": answer.get("error")}
        row.update(score(answer["text"], info, typed))
        return row

    with concurrent.futures.ThreadPoolExecutor(args.workers) as pool:
        for row in pool.map(run, jobs):
            rows.append(row)
            print("%-14s %-8s 事實 %-6s 邊 %-4s %5.1fs %s" % (
                row["name"], row["prompt"], row["facts"], row["edges"], row["seconds"],
                row.get("error") or ""), flush=True)

    with open(os.path.join(args.out, "scores.json"), "w", encoding="utf-8") as handle:
        json.dump(rows, handle, ensure_ascii=False, indent=1)
    lines = ["| 圖 | 提示 | 事實 | 邊 | 類型 | 字數 | 輸出 token | 秒 | 缺漏 | 寫錯 |", "|---|---|---|---|---|---|---|---|---|---|"]
    for row in rows:
        kind = row.get("type", "")
        if kind and not row.get("type_ok"):
            kind += " ✗"
        if "skipped" in row:
            kind += "（已略過）" if row["skipped"] else "（沒略過）"
        lines.append("| %s | %s | %s | %s | %s | %d | %s | %s | %s | %s |" % (
            row["name"], row["prompt"], row["facts"], row["edges"], kind, row["chars"],
            row["out_tokens"], row["seconds"], "、".join("`%s`" % m for m in row["missing"]), "、".join("`%s`" % m for m in row["wrong"])))
    total = sum(row["cost"] or 0 for row in rows)
    lines.append("")
    lines.append("模型：%s　呼叫 %d 次　費用合計約 %.4f 美元" % (args.model, len(rows), total))
    with open(os.path.join(args.out, "report.md"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
