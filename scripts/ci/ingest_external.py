#!/usr/bin/env python3
"""
Fetch free FAST / public M3U sources and write them as streams/ext_<id>.m3u.

These files are skipped by the English API filter and merged into working_all /
working_1080 after the working-channel check.
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import requests
import yaml

from m3u_utils import parse_blocks_from_file, set_group_title, write_m3u

UA = "Mozilla/5.0 (compatible; iptv-fork-ci/1.0)"


def load_sources(path: Path) -> list[dict]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    sources = data.get("sources") or []
    if not sources:
        sys.exit(f"No sources in {path}")
    return sources


def extract_group(extinf: str) -> str:
    m = re.search(r'group-title="([^"]*)"', extinf or "")
    return (m.group(1).strip() if m else "") or ""


def normalize_blocks(raw_path: Path, source_name: str) -> list[dict]:
    blocks = parse_blocks_from_file(raw_path)
    out = []
    seen = set()
    for b in blocks:
        url = (b.get("url") or "").strip()
        if not url or not url.lower().startswith(("http://", "https://")):
            continue
        if url in seen:
            continue
        seen.add(url)
        headers = list(b.get("headers") or [])
        if not headers:
            continue
        existing = extract_group(headers[0])
        # Prefer source as primary group; keep original genre as "Source | Genre" when useful
        if existing and existing.lower() not in {source_name.lower(), "undefined", ""}:
            group = f"{source_name} | {existing}"
        else:
            group = source_name
        headers[0] = set_group_title(headers[0], group)
        b["headers"] = headers
        b["group"] = group
        b["name"] = headers[0].split(",", 1)[1] if "," in headers[0] else b.get("name", "")
        out.append(b)
    return out


def fetch(url: str, dest: Path, timeout: float = 90) -> None:
    r = requests.get(url, timeout=timeout, headers={"User-Agent": UA})
    r.raise_for_status()
    text = r.content.decode("utf-8", errors="ignore")
    if "#EXTINF" not in text:
        raise RuntimeError(f"not a playlist (no #EXTINF): {url}")
    dest.write_text(text, encoding="utf-8", newline="\n")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--sources", default="scripts/ci/external_sources.yml")
    ap.add_argument("--streams-dir", default="streams")
    ap.add_argument("--tmp-dir", default=".ci-external-tmp")
    args = ap.parse_args()

    root = Path.cwd()
    sources_path = Path(args.sources)
    if not sources_path.is_file():
        sources_path = root / args.sources
    streams_dir = Path(args.streams_dir)
    streams_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = Path(args.tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    # Remove previous external files so stale sources disappear
    for old in streams_dir.glob("ext_*.m3u"):
        old.unlink()

    sources = load_sources(sources_path)
    total = 0
    for src in sources:
        sid = re.sub(r"[^a-z0-9_]+", "", (src.get("id") or "").lower())
        name = (src.get("name") or sid or "External").strip()
        url = (src.get("url") or "").strip()
        if not sid or not url:
            print(f"! skip invalid source entry: {src}")
            continue
        raw_path = tmp_dir / f"{sid}.m3u"
        out_path = streams_dir / f"ext_{sid}.m3u"
        try:
            print(f"Fetching {name} …")
            fetch(url, raw_path)
            blocks = normalize_blocks(raw_path, name)
            write_m3u(out_path, blocks)
            print(f"  -> {out_path.name}: {len(blocks)} channels")
            total += len(blocks)
        except Exception as e:  # noqa: BLE001
            print(f"  !! failed {name}: {e}")
            if out_path.exists():
                out_path.unlink()

    # cleanup tmp
    for p in tmp_dir.glob("*"):
        p.unlink()
    try:
        tmp_dir.rmdir()
    except OSError:
        pass

    print(f"External ingest done. total_channels={total}")


if __name__ == "__main__":
    main()
