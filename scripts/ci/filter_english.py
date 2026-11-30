#!/usr/bin/env python3
"""Keep only English-language channels in streams/ (uses iptv-org API)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import requests

from m3u_utils import parse_blocks_from_file, write_m3u

API_CHANNELS = "https://iptv-org.github.io/api/channels.json"
API_FEEDS = "https://iptv-org.github.io/api/feeds.json"
API_CATEGORIES = "https://iptv-org.github.io/api/categories.json"


def load_api():
    channels = {c["id"]: c for c in requests.get(API_CHANNELS, timeout=120).json()}
    feeds = {(f["channel"], f["id"]): f for f in requests.get(API_FEEDS, timeout=120).json()}
    categories = {c["id"]: c["name"] for c in requests.get(API_CATEGORIES, timeout=120).json()}
    return channels, feeds, categories


def is_english(tvg_id: str, feeds) -> bool:
    if not tvg_id or "@" not in tvg_id:
        return False
    ch, feed = tvg_id.split("@", 1)
    row = feeds.get((ch, feed))
    return "eng" in ((row or {}).get("languages") or [])


def category_names(tvg_id: str, channels, categories) -> list[str]:
    if not tvg_id or "@" not in tvg_id:
        return ["Undefined"]
    ch_id = tvg_id.split("@", 1)[0]
    ids = (channels.get(ch_id) or {}).get("categories") or []
    if not ids:
        return ["Undefined"]
    return sorted({categories.get(i, i.title()) for i in ids})


def primary_category(names: list[str]) -> str:
    concrete = [n for n in names if n != "Undefined"]
    return (concrete or names or ["Undefined"])[0]


def filter_streams(streams_dir: Path) -> tuple[int, int]:
    print("Loading iptv-org API for language/category…")
    channels, feeds, categories = load_api()
    kept = dropped = 0
    for path in sorted(streams_dir.glob("*.m3u")):
        # External FAST sources are ingested separately (no iptv-org tvg-id language data)
        if path.name.startswith("ext_"):
            continue
        out = []
        for b in parse_blocks_from_file(path):
            if not is_english(b["tvg_id"], feeds):
                dropped += 1
                continue
            cats = category_names(b["tvg_id"], channels, categories)
            b["group"] = primary_category(cats)
            b["categories"] = cats
            out.append(b)
            kept += 1
        out.sort(key=lambda x: (x.get("group", ""), x.get("name", "").lower()))
        write_m3u(path, out)
    return kept, dropped


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--streams-dir", default="streams")
    args = ap.parse_args()
    streams = Path(args.streams_dir)
    if not streams.is_dir():
        sys.exit(f"streams dir not found: {streams}")
    kept, dropped = filter_streams(streams)
    print(f"English filter done. kept={kept} dropped={dropped}")


if __name__ == "__main__":
    main()
