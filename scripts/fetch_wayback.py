#!/usr/bin/env python3
"""Fetch one Wayback Machine snapshot and publish it under docs/ (GitHub Pages).

Environment variables (set by the GitHub Actions workflow):
  TARGET_URL  original page URL, e.g. https://example.com/
  TIMESTAMP   optional Wayback timestamp: 20240101 / 20240101120000
  SLUG        optional output folder name (default: generated)
  OWNER, REPO optional, used to print the public GitHub Pages URL

Usage:
  python3 scripts/fetch_wayback.py
  python3 scripts/fetch_wayback.py --rebuild-index
"""

from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
SNAP_DIR = DOCS / "snapshots"
META = DOCS / "snapshots.json"
TMP_ROOT = ROOT / ".wayback-tmp"

UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

HTML_SUFFIXES = {".html", ".htm", ".xhtml"}


def log(message: str) -> None:
    print(message, flush=True)


def fail(message: str) -> None:
    print(f"ERROR: {message}", file=sys.stderr, flush=True)
    sys.exit(1)


# --------------------------------------------------------------------------
# Wayback lookups
# --------------------------------------------------------------------------

def http_get_json(url: str, attempts: int = 3) -> dict:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": UA,
                    "Accept": "application/json,text/plain,*/*",
                },
            )
            with urllib.request.urlopen(request, timeout=90) as response:
                payload = response.read()
            return json.loads(payload.decode("utf-8", "replace"))
        except Exception as exc:  # noqa: BLE001 - report whatever happened
            last_error = exc
            log(f"  可用性接口第 {attempt}/{attempts} 次请求失败: {exc}")
            if attempt < attempts:
                time.sleep(5 * attempt)
    raise RuntimeError(f"无法连接 Wayback 可用性接口: {last_error}")


def lookup_snapshot(target: str, timestamp: str) -> tuple[str, str]:
    """Return (replay_url, timestamp) for the closest snapshot."""
    params = {"url": target}
    if timestamp:
        params["timestamp"] = timestamp
    api = "https://archive.org/wayback/available?" + urllib.parse.urlencode(params)
    log(f"查询快照: {api}")

    try:
        data = http_get_json(api)
    except RuntimeError as exc:
        fail(f"{exc}。请稍后重试。")

    closest = (data.get("archived_snapshots") or {}).get("closest") or {}
    if not closest.get("available") or not closest.get("url"):
        fail(
            "Wayback Machine 中没有找到这个 URL 的快照。"
            "请确认 URL 写法正确（必须带 http:// 或 https://），"
            "并且该页面确实被存档过；也可以把 timestamp 留空或换一个时间点再试。"
        )

    replay_url = str(closest["url"])
    if replay_url.startswith("http://"):
        replay_url = "https://" + replay_url[len("http://"):]

    ts = str(closest.get("timestamp") or timestamp or "")
    status = closest.get("status")
    if status and str(status) != "200":
        log(f"注意: 最接近的快照状态码是 {status}，将按原样抓取。")
    return replay_url, ts


# --------------------------------------------------------------------------
# Input handling
# --------------------------------------------------------------------------

def normalize_target(value: str) -> str:
    target = (value or "").strip()
    if not target:
        fail("缺少 TARGET_URL（要抓取的原始网页 URL）。")
    parsed = urllib.parse.urlparse(target)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        fail("TARGET_URL 必须以 http:// 或 https:// 开头，例如 https://example.com/")
    if parsed.netloc.lower().endswith("web.archive.org") and parsed.path.startswith("/web/"):
        fail(
            "这里需要的是原始网页 URL，不是 web.archive.org 的快照链接。"
            "例如应填写 https://example.com/ 。"
        )
    return target


def normalize_timestamp(value: str) -> str:
    raw = (value or "").strip()
    if not raw:
        return ""
    digits = re.sub(r"\D", "", raw)
    if not digits:
        fail("TIMESTAMP 只能包含数字（如 20240101 或 20240101120000）。")
    if len(digits) > 14:
        fail("TIMESTAMP 太长，最多 14 位（YYYYMMDDhhmmss）。")
    return digits


def choose_slug(value: str, target: str, timestamp: str) -> str:
    raw = (value or "").strip()
    if raw:
        slug = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip(".-")
        if not slug or ".." in slug:
            fail("SLUG 只能包含字母、数字、点、下划线、连字符，且不能包含 '..'。")
        return slug

    host = (urllib.parse.urlparse(target).hostname or "snapshot").lower()
    host = re.sub(r"[^a-z0-9.-]+", "-", host).strip(".-") or "snapshot"
    host = host[:48]
    digest = hashlib.sha1(target.encode("utf-8")).hexdigest()[:6]
    return f"{host}-{timestamp or 'latest'}-{digest}"


# --------------------------------------------------------------------------
# Download
# --------------------------------------------------------------------------

def download_snapshot(replay_url: str, tmp_dir: Path) -> tuple[str, Path]:
    """Download page + requisites. Return (wget output, directory)."""
    tmp_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        "wget",
        "-e", "robots=off",
        "--page-requisites",
        "--convert-links",
        "--adjust-extension",
        "--progress=dot:mega",
        "--tries=3",
        "--waitretry=10",
        "--timeout=60",
        "--retry-connrefused",
        f"--user-agent={UA}",
        "--header=Accept-Language: zh-CN,zh;q=0.9,en;q=0.8",
        f"--directory-prefix={tmp_dir}",
        replay_url,
    ]

    env = os.environ.copy()
    env["LC_ALL"] = "C"
    env["LANG"] = "C"

    log("开始下载页面及其静态资源...")
    log("wget " + " ".join(cmd))
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            check=False,
        )
    except FileNotFoundError:
        fail("未找到 wget。请确认 runner 是 ubuntu-latest（自带 wget）。")

    output = proc.stdout or ""
    if len(output) > 12000:
        log(output[:3000])
        log(f"...（省略 {len(output) - 6000} 个字符）...")
        log(output[-3000:])
    else:
        log(output)

    if proc.returncode != 0:
        log(f"wget 退出码为 {proc.returncode}；如果主页面已成功保存，将忽略部分资源下载失败。")

    return output, tmp_dir


def find_main_html(tmp_dir: Path, wget_output: str) -> Path:
    """Find the HTML file corresponding to the main page."""
    # wget prints the first saved file for the main document.
    match = re.search(
        r"Saving to:[ \t]*(?:['\u2018\"])(.+?)(?:['\u2019\"])(?=[ \t]*\r?$)",
        wget_output,
        re.M,
    )
    if match:
        candidate = Path(match.group(1))
        if not candidate.is_absolute():
            candidate = (ROOT / candidate).resolve()
        try:
            candidate.resolve().relative_to(tmp_dir.resolve())
            if candidate.is_file():
                log(f"主页面: {candidate}")
                return candidate
        except ValueError:
            pass

    # Fallback: pick the largest HTML file that was downloaded.
    candidates = [
        p for p in tmp_dir.rglob("*")
        if p.is_file() and p.suffix.lower() in HTML_SUFFIXES
    ]
    if not candidates:
        fail(
            "没有找到下载下来的 HTML 页面。可能是 URL 没有可用快照、"
            "页面不是 HTML，或 wget 下载主页面失败。请查看上面的日志。"
        )
    main = max(candidates, key=lambda p: p.stat().st_size)
    log(f"未能从 wget 输出定位主页面，回退到最大的 HTML 文件: {main}")
    return main


def strip_wayback_toolbar(main_html: Path) -> None:
    data = main_html.read_bytes()
    cleaned = re.sub(
        rb"<!--\s*BEGIN WAYBACK TOOLBAR INSERT\s*-->.*?"
        rb"<!--\s*END WAYBACK TOOLBAR INSERT\s*-->",
        b"",
        data,
        flags=re.S | re.I,
    )
    if cleaned != data:
        main_html.write_bytes(cleaned)
        log("已移除 Wayback 工具栏插入内容。")


# --------------------------------------------------------------------------
# Publishing
# --------------------------------------------------------------------------

def load_entries() -> list[dict]:
    if not META.exists():
        return []
    try:
        data = json.loads(META.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:  # noqa: BLE001 - corrupted metadata, rebuild it
        return []


def encode_path(path: str) -> str:
    return "/".join(urllib.parse.quote(part, safe="") for part in path.split("/"))


def render_index(entries: list[dict]) -> str:
    if entries:
        rows = []
        for entry in entries:
            href = encode_path(str(entry.get("entry", "")))
            target = html.escape(str(entry.get("target_url", "")))
            timestamp = html.escape(str(entry.get("timestamp", "")))
            added = html.escape(str(entry.get("added", "")).replace("T", " ").replace("Z", " UTC"))
            rows.append(
                "      <tr>\n"
                f"        <td><a href=\"{href}\">{target}</a></td>\n"
                f"        <td>{timestamp}</td>\n"
                f"        <td>{added}</td>\n"
                "      </tr>"
            )
        content = (
            "  <table>\n"
            "    <thead><tr><th>原始网页</th><th>快照时间</th><th>抓取时间</th></tr></thead>\n"
            "    <tbody>\n"
            + "\n".join(rows)
            + "\n    </tbody>\n  </table>"
        )
    else:
        content = (
            '  <p class="empty">还没有快照。请到仓库的 <b>Actions</b> 页面，'
            "运行 <b>Fetch Wayback snapshot</b>。</p>"
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>我的 Wayback 镜像</title>
  <style>
    :root {{ color-scheme: light dark; }}
    body {{ font-family: system-ui, -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
           margin: 2rem auto; max-width: 980px; padding: 0 1rem; line-height: 1.6; }}
    h1 {{ font-size: 1.6rem; margin-bottom: .3rem; }}
    .hint {{ opacity: .8; margin-top: 0; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 1rem; }}
    th, td {{ text-align: left; padding: .55rem .6rem;
             border-bottom: 1px solid rgba(127,127,127,.35); vertical-align: top;
             overflow-wrap: anywhere; }}
    th {{ white-space: nowrap; }}
    .empty {{ padding: 2rem 0; opacity: .75; }}
  </style>
</head>
<body>
  <h1>我的 Wayback 镜像</h1>
  <p class="hint">通过 GitHub Actions 从 web.archive.org 抓取的快照。点击“原始网页”打开本地副本。</p>
{content}
</body>
</html>
"""


def write_site(entries: list[dict]) -> None:
    DOCS.mkdir(parents=True, exist_ok=True)
    (DOCS / ".nojekyll").write_text("", encoding="utf-8")
    META.write_text(
        json.dumps(entries, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    (DOCS / "index.html").write_text(render_index(entries), encoding="utf-8")


def public_url(owner: str, repo: str, entry: str) -> str:
    if not owner or not repo:
        return ""
    if repo.lower() == f"{owner.lower()}.github.io":
        base = f"https://{owner}.github.io/"
    else:
        base = f"https://{owner}.github.io/{repo}/"
    return base + encode_path(entry)


def write_summary(target: str, timestamp: str, entry: str, owner: str, repo: str) -> None:
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return
    url = public_url(owner, repo, entry)
    lines = [
        "## Wayback 快照已发布",
        "",
        f"- 原始 URL: {target}",
        f"- 快照时间: {timestamp or '（未知）'}",
        f"- 输出目录: `{entry.rsplit('/', 1)[0]}/`",
    ]
    if url:
        lines.append(f"- 打开快照: [{url}]({url})")
        lines.append(
            f"- 镜像首页: [{public_url(owner, repo, '')}]({public_url(owner, repo, '')})"
        )
    try:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    except OSError:
        pass


# --------------------------------------------------------------------------
# Entry points
# --------------------------------------------------------------------------

def rebuild_index() -> None:
    entries = load_entries()
    write_site(entries)
    log("已根据 docs/snapshots.json 重建 docs/index.html。")


def fetch() -> None:
    target = normalize_target(os.environ.get("TARGET_URL", ""))
    timestamp = normalize_timestamp(os.environ.get("TIMESTAMP", ""))
    slug = choose_slug(os.environ.get("SLUG", ""), target, timestamp)

    log(f"目标页面: {target}")
    log(f"请求时间点: {timestamp or '（最近一次快照）'}")
    log(f"输出目录名: {slug}")

    replay_url, actual_ts = lookup_snapshot(target, timestamp)
    log(f"实际快照时间点: {actual_ts or '（未知）'}")
    log(f"快照 URL: {replay_url}")

    TMP_ROOT.mkdir(parents=True, exist_ok=True)
    # Create the working folder with the normal parent permissions. (tempfile.mkdtemp
    # applies a private 0o700 mode that some Windows sandboxes cannot traverse.)
    tmp_dir = TMP_ROOT / f"{slug}-{uuid.uuid4().hex[:10]}"
    tmp_dir.mkdir(parents=False, exist_ok=False)

    try:
        wget_output, tmp_dir = download_snapshot(replay_url, tmp_dir)
        main_html = find_main_html(tmp_dir, wget_output)
        strip_wayback_toolbar(main_html)

        main_rel = main_html.resolve().relative_to(tmp_dir.resolve())
        if not actual_ts:
            match = re.search(r"/web/(\d{8,14})", main_html.as_posix())
            if match:
                actual_ts = match.group(1)

        dest = SNAP_DIR / slug
        if dest.exists():
            shutil.rmtree(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(tmp_dir), str(dest))

        entry = f"snapshots/{slug}/{main_rel.as_posix()}"
        entries = [e for e in load_entries() if e.get("slug") != slug]
        entries.append(
            {
                "slug": slug,
                "target_url": target,
                "snapshot_url": replay_url,
                "timestamp": actual_ts,
                "entry": entry,
                "added": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
        )
        entries.sort(key=lambda e: str(e.get("added", "")), reverse=True)
        write_site(entries)

        owner = os.environ.get("OWNER", "")
        repo = os.environ.get("REPO", "")
        url = public_url(owner, repo, entry)
        log("")
        log("完成，快照已写入 docs/。")
        if url:
            log(f"发布后的地址（Pages 构建需要一点时间）: {url}")
        write_summary(target, actual_ts, entry, owner, repo)
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        if TMP_ROOT.exists():
            try:
                TMP_ROOT.rmdir()
            except OSError:
                pass


def main() -> None:
    if "--rebuild-index" in sys.argv[1:]:
        rebuild_index()
        return
    fetch()


if __name__ == "__main__":
    main()
