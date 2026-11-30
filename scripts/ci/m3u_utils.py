#!/usr/bin/env python3
"""Shared M3U helpers for the daily CI pipeline."""
from __future__ import annotations

import re
from pathlib import Path


def parse_blocks(text: str) -> list[dict]:
    lines = text.splitlines()
    blocks: list[dict] = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.startswith("#EXTINF"):
            i += 1
            continue
        meta = [line]
        i += 1
        while i < len(lines) and not lines[i].startswith("#EXTINF") and lines[i] != "#EXTM3U":
            if lines[i].startswith("#") or lines[i].strip():
                meta.append(lines[i])
            i += 1
        tvg = ""
        m = re.search(r'tvg-id="([^"]*)"', meta[0])
        if m:
            tvg = m.group(1)
        name = meta[0].split(",", 1)[1] if "," in meta[0] else ""
        url = next((ln for ln in reversed(meta) if ln.strip() and not ln.startswith("#")), "")
        # URL may be on its own line after meta in file — included in meta walk above only if
        # it was appended; ensure we capture trailing URL line from parser loop.
        blocks.append({"tvg_id": tvg, "name": name, "lines": meta, "url": url})
    return blocks


def parse_blocks_from_file(path: Path) -> list[dict]:
    """Parse a playlist, attaching the stream URL even when it is a bare line after #EXT*."""
    lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
    blocks: list[dict] = []
    i = 0
    while i < len(lines):
        if not lines[i].startswith("#EXTINF"):
            i += 1
            continue
        meta = [lines[i]]
        i += 1
        url = ""
        while i < len(lines) and not lines[i].startswith("#EXTINF") and lines[i] != "#EXTM3U":
            ln = lines[i]
            if ln.startswith("#"):
                meta.append(ln)
            elif ln.strip():
                url = ln.strip()
                meta.append(ln.strip())
            i += 1
        tvg = ""
        m = re.search(r'tvg-id="([^"]*)"', meta[0])
        if m:
            tvg = m.group(1)
        g = ""
        gm = re.search(r'group-title="([^"]*)"', meta[0])
        if gm:
            g = gm.group(1).strip()
        name = meta[0].split(",", 1)[1] if "," in meta[0] else ""
        # Keep meta as header lines only + url separate for rewriting
        headers = [ln for ln in meta if ln.startswith("#")]
        blocks.append(
            {
                "tvg_id": tvg,
                "name": name,
                "group_title": g,
                "headers": headers,
                "url": url,
                "lines": headers + ([url] if url else []),
            }
        )
    return blocks


def set_group_title(extinf: str, group: str) -> str:
    cleaned = re.sub(r'\s*group-title="[^"]*"', "", extinf)
    if "," not in cleaned:
        return cleaned
    head, tail = cleaned.split(",", 1)
    return f'{head} group-title="{group}",{tail}'


def write_m3u(path: Path, blocks: list[dict], group: str | None = None) -> None:
    out = ["#EXTM3U"]
    for b in blocks:
        headers = list(b.get("headers") or [ln for ln in b.get("lines", []) if ln.startswith("#")])
        if not headers:
            continue
        g = group if group is not None else b.get("group") or "Undefined"
        headers[0] = set_group_title(headers[0], g)
        out.extend(headers)
        url = b.get("url") or next(
            (ln for ln in reversed(b.get("lines", [])) if ln.strip() and not ln.startswith("#")),
            "",
        )
        if url:
            out.append(url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(out) + "\n", encoding="utf-8")


def collect_urls_from_streams(streams_dir: Path) -> set[str]:
    urls: set[str] = set()
    if not streams_dir.is_dir():
        return urls
    for path in streams_dir.glob("*.m3u"):
        for b in parse_blocks_from_file(path):
            if b.get("url"):
                urls.add(b["url"])
    return urls
