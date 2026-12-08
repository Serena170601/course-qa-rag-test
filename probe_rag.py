#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""方向一：RAG 分类探测。

对 questions.csv 中每条问题按 repeat_times 调用 POST /api/ask，
只断言 answer_type 分类与来源文档，不比较生成文本。

用法：
    python probe_rag.py --base-url http://localhost:8080 \
        --token <学生JWT> --questions questions.csv \
        --out results/probe_results.csv --summary results/summary.md \
        --log-dir results/raw_logs

没有现成 token 时可用 --username/--password 自动登录（默认 student01/123456）。
"""

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime

REQUIRED_FIELDS = [
    "question_id", "question", "category", "expected_answer_type",
    "expected_source_doc", "repeat_times", "notes",
]
VALID_CATEGORIES = {
    "answerable_std", "answerable_boundary", "no_answer_std",
    "no_answer_interfere", "degraded",
}
VALID_ANSWER_TYPES = {"ai", "keyword", "not_found"}
ANSWERABLE_CATEGORIES = {"answerable_std", "answerable_boundary", "degraded"}

# 本地 localhost 探测不经过系统代理，避免代理返回 404 干扰结果
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _safe_stdout():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def load_questions(path):
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        missing = [c for c in REQUIRED_FIELDS if c not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit("questions.csv 缺少字段: %s" % ", ".join(missing))
        rows = []
        for i, row in enumerate(reader, start=2):
            row = {k: (v or "").strip() for k, v in row.items()}
            if not row["question_id"] or not row["question"]:
                raise SystemExit("第 %d 行 question_id/question 为空" % i)
            if row["category"] not in VALID_CATEGORIES:
                raise SystemExit("第 %d 行非法 category: %s" % (i, row["category"]))
            if row["expected_answer_type"] not in VALID_ANSWER_TYPES:
                raise SystemExit("第 %d 行非法 expected_answer_type: %s" % (i, row["expected_answer_type"]))
            try:
                repeat = int(row["repeat_times"])
            except ValueError:
                raise SystemExit("第 %d 行 repeat_times 必须是整数" % i)
            if repeat < 1:
                raise SystemExit("第 %d 行 repeat_times 必须 >= 1" % i)
            if row["category"] in ANSWERABLE_CATEGORIES and not row["expected_source_doc"]:
                raise SystemExit("第 %d 行可答类问题缺少 expected_source_doc" % i)
            if not row["notes"]:
                raise SystemExit("第 %d 行 notes 为空（notes 是问题集质量证据）" % i)
            row["repeat_times"] = repeat
            rows.append(row)
        return rows


def http_post_json(url, payload, token=None, timeout=120):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            return resp.status, _parse_body(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, _parse_body(e.read())
    except Exception as e:  # 连接失败/超时等
        return None, {"_client_error": "%s: %s" % (type(e).__name__, e)}


def _parse_body(raw):
    text = raw.decode("utf-8", "replace")
    try:
        return json.loads(text)
    except Exception:
        return {"_raw": text[:1000], "_invalid_json": True}


def login(base_url, username, password, timeout=30):
    status, body = http_post_json(base_url.rstrip("/") + "/api/auth/login",
                                  {"username": username, "password": password},
                                  timeout=timeout)
    data = (body or {}).get("data") or {}
    token = data.get("access_token")
    if status != 200 or not token:
        raise SystemExit("登录失败 HTTP=%s body=%s" % (status, body))
    return token


def truncate(text, limit):
    if text is None:
        return ""
    text = str(text)
    return text if len(text) <= limit else text[:limit] + "…"


def source_titles(data):
    return [s.get("document_title") or "" for s in (data.get("sources") or [])]


def write_raw_log(log_dir, qid, run_index, record):
    path = os.path.join(log_dir, "%s_%d.json" % (qid, run_index))
    with open(path, "w", encoding="utf-8") as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
    return path


def pct(numerator, denominator):
    if denominator == 0:
        return "n/a"
    return "%.1f%%" % (numerator * 100.0 / denominator)


def build_summary(rows, results, base_url, questions_path):
    total_runs = len(results)
    passed_runs = sum(1 for r in results if r["consistent"])

    by_category = defaultdict(lambda: {"questions": set(), "runs": 0, "passed": 0})
    for r in results:
        group = by_category[r["category"]]
        group["questions"].add(r["question_id"])
        group["runs"] += 1
        group["passed"] += 1 if r["consistent"] else 0

    # 不一致清单：按问题聚合
    mismatches = {}
    for r in results:
        if r["consistent"]:
            continue
        item = mismatches.setdefault(r["question_id"], {
            "question": r["question"], "category": r["category"],
            "expected": r["expected_answer_type"], "actuals": Counter(),
            "runs": 0, "errors": Counter(),
        })
        item["runs"] += 1
        item["actuals"][r["answer_type"] or "ERR"] += 1
        if r["error"]:
            item["errors"][r["error"]] += 1

    # 不稳定清单：同一问题多次运行的 answer_type 不唯一
    observed = defaultdict(lambda: {"question": "", "category": "", "types": []})
    for r in results:
        o = observed[r["question_id"]]
        o["question"] = r["question"]
        o["category"] = r["category"]
        o["types"].append(r["answer_type"] or "ERR")
    unstable = {qid: v for qid, v in observed.items()
                if len({str(t) for t in v["types"]}) > 1}

    answerable_runs = [r for r in results if r["category"] in ANSWERABLE_CATEGORIES]
    answerable_hit = [r for r in answerable_runs if r["source_hit"] == "yes"]
    ai_answerable = [r for r in answerable_runs if r["answer_type"] == "ai"]
    ai_hit = [r for r in ai_answerable if r["source_hit"] == "yes"]

    lines = []
    lines.append("# RAG 分类探测结果汇总")
    lines.append("")
    lines.append("- 生成时间：%s" % datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    lines.append("- 被测地址：%s" % base_url)
    lines.append("- 问题集：`%s`（%d 条问题，%d 次运行）" % (questions_path, len(rows), total_runs))
    lines.append("- 断言口径：仅比较 `answer_type` 分类；可答类另查 `sources[].document_title`；不比较回答文本")
    lines.append("")
    lines.append("## 1. 总体一致率")
    lines.append("")
    lines.append("**%d / %d = %s**（分类正确的运行次数 / 总运行次数）"
                 % (passed_runs, total_runs, pct(passed_runs, total_runs)))
    lines.append("")
    lines.append("## 2. 分组通过率")
    lines.append("")
    lines.append("| 类别 | 问题数 | 运行数 | 一致运行 | 通过率 |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for cat in ["answerable_std", "answerable_boundary", "no_answer_std",
                "no_answer_interfere", "degraded"]:
        if cat not in by_category:
            continue
        g = by_category[cat]
        lines.append("| `%s` | %d | %d | %d | %s |"
                     % (cat, len(g["questions"]), g["runs"], g["passed"], pct(g["passed"], g["runs"])))
    lines.append("")
    lines.append("## 3. 不一致清单")
    lines.append("")
    if not mismatches:
        lines.append("无不一致项。")
    else:
        lines.append("| 问题 ID | 问题 | 预期 | 实际（次数） | 人工判断 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for qid in [r["question_id"] for r in rows if r["question_id"] in mismatches]:
            m = mismatches[qid]
            actual_text = "；".join("%s×%d" % (k, v) for k, v in sorted(m["actuals"].items()))
            lines.append("| %s | %s | %s | %s | 待人工判断 |"
                         % (qid, m["question"], m["expected"], actual_text))
    lines.append("")
    lines.append("## 4. 不稳定清单")
    lines.append("")
    if not unstable:
        lines.append("无。所有 `repeat_times > 1` 的问题在各次运行中 `answer_type` 一致。")
    else:
        lines.append("| 问题 ID | 问题 | 观测到的 answer_type |")
        lines.append("| --- | --- | --- |")
        for qid, v in unstable.items():
            lines.append("| %s | %s | %s |"
                         % (qid, v["question"], "；".join(str(t) for t in v["types"])))
    lines.append("")
    lines.append("> 不稳定不判失败，单独列出；不稳定本身就是发现。")
    lines.append("")
    lines.append("## 5. 来源命中率")
    lines.append("")
    lines.append("- 可答类（`answerable_*` + `degraded`）运行 %d 次，`sources` 命中预期文档 %d 次：**%s**"
                 % (len(answerable_runs), len(answerable_hit), pct(len(answerable_hit), len(answerable_runs))))
    lines.append("- 其中 `answer_type=ai` 的运行 %d 次，命中 %d 次：**%s**"
                 % (len(ai_answerable), len(ai_hit), pct(len(ai_hit), len(ai_answerable))))
    lines.append("")
    lines.append("> 逐条证据见 `results/probe_results.csv` 与 `results/raw_logs/<question_id>_<run>.json`；")
    lines.append("> 本文数字均由 CSV 复算，可自行核对。")
    lines.append("")
    return "\n".join(lines)


def main():
    _safe_stdout()
    parser = argparse.ArgumentParser(description="RAG 分类探测（只断言 answer_type 与来源）")
    parser.add_argument("--base-url", default="http://localhost:8080")
    parser.add_argument("--token", default="", help="学生 JWT；缺失时用 --username/--password 登录")
    parser.add_argument("--username", default="student01")
    parser.add_argument("--password", default="123456")
    parser.add_argument("--questions", default="questions.csv")
    parser.add_argument("--out", default=os.path.join("results", "probe_results.csv"))
    parser.add_argument("--summary", default=os.path.join("results", "summary.md"))
    parser.add_argument("--log-dir", default=os.path.join("results", "raw_logs"))
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--dry-run", action="store_true", help="只校验 CSV 字段，不发请求")
    args = parser.parse_args()

    rows = load_questions(args.questions)
    total_runs = sum(r["repeat_times"] for r in rows)
    print("问题集校验通过：%d 条问题，共 %d 次运行" % (len(rows), total_runs))
    if args.dry_run:
        for r in rows:
            print("  %-8s %-22s repeat=%d expected=%s"
                  % (r["question_id"], r["category"], r["repeat_times"], r["expected_answer_type"]))
        return

    token = args.token or login(args.base_url, args.username, args.password)
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    os.makedirs(os.path.dirname(args.summary) or ".", exist_ok=True)
    os.makedirs(args.log_dir, exist_ok=True)

    results = []
    for row in rows:
        qid = row["question_id"]
        for run_index in range(1, row["repeat_times"] + 1):
            started = time.time()
            status, body = http_post_json(
                args.base_url.rstrip("/") + "/api/ask",
                {"question": row["question"]}, token, timeout=args.timeout)
            elapsed_ms = int((time.time() - started) * 1000)
            data = (body or {}).get("data") or {}
            titles = source_titles(data)
            answer_type = data.get("answer_type")
            error = ""
            if status is None:
                error = (body or {}).get("_client_error", "请求失败")
            elif status != 200:
                error = "HTTP %s: %s" % (status, (body or {}).get("message") or truncate((body or {}).get("_raw", ""), 200))
            elif not answer_type:
                error = "响应缺少 answer_type"

            expected = row["expected_answer_type"]
            consistent = (answer_type == expected)
            source_hit = ""
            if row["category"] in ANSWERABLE_CATEGORIES:
                source_hit = "yes" if row["expected_source_doc"] in titles else "no"

            results.append({
                "question_id": qid, "question": row["question"], "category": row["category"],
                "expected_answer_type": expected, "answer_type": answer_type,
                "consistent": consistent, "source_hit": source_hit,
                "error": error, "run_index": run_index,
                "status": status, "generator": data.get("generator"), "titles": titles,
                "elapsed_ms": elapsed_ms,
            })

            raw_log = {
                "question_id": qid,
                "question": row["question"],
                "category": row["category"],
                "run_index": run_index,
                "expected_answer_type": expected,
                "expected_source_doc": row["expected_source_doc"],
                "http_status": status,
                "answer_type": answer_type,
                "generator": data.get("generator"),
                "sources": [
                    {
                        "document_id": s.get("document_id"),
                        "document_title": s.get("document_title"),
                        "chunk_id": s.get("chunk_id"),
                        "snippet": truncate(s.get("snippet"), 160),
                    }
                    for s in (data.get("sources") or [])
                ],
                "answer": truncate(data.get("answer"), 300),
                "elapsed_ms": elapsed_ms,
                "error": error,
            }
            write_raw_log(args.log_dir, qid, run_index, raw_log)

            print("[%s #%d] %s http=%s type=%s elapsed=%dms%s"
                  % (qid, run_index, row["category"], status, answer_type, elapsed_ms,
                     (" ERROR=" + error) if error else ""))

    fieldnames = [
        "question_id", "run_index", "http_status", "answer_type", "generator",
        "sources", "elapsed_ms", "error", "expected_answer_type", "source_hit",
    ]
    with open(args.out, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in results:
            writer.writerow({
                "question_id": r["question_id"],
                "run_index": r["run_index"],
                "http_status": r["status"],
                "answer_type": r["answer_type"] or "",
                "generator": r["generator"] or "",
                "sources": " | ".join(r["titles"]),
                "elapsed_ms": r["elapsed_ms"],
                "error": r["error"],
                "expected_answer_type": r["expected_answer_type"],
                "source_hit": r["source_hit"],
            })

    summary = build_summary(rows, results, args.base_url, args.questions)
    with open(args.summary, "w", encoding="utf-8") as f:
        f.write(summary)
    print("已写出 %s 与 %s" % (args.out, args.summary))


if __name__ == "__main__":
    main()
