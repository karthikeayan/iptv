#!/usr/bin/env python3
"""Rebuild categories/, working_all.m3u, and playlist docs from streams/."""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

import requests

from m3u_utils import parse_blocks_from_file, write_m3u

RAW = "https://raw.githubusercontent.com/karthikeayan/iptv/master"
API_CHANNELS = "https://iptv-org.github.io/api/channels.json"
API_CATEGORIES = "https://iptv-org.github.io/api/categories.json"
API_COUNTRIES = "https://iptv-org.github.io/api/countries.json"


def load_maps():
    channels = {c["id"]: c for c in requests.get(API_CHANNELS, timeout=120).json()}
    categories = {c["id"]: c["name"] for c in requests.get(API_CATEGORIES, timeout=120).json()}
    countries = {
        c["code"].upper(): (c["flag"], c["name"])
        for c in requests.get(API_COUNTRIES, timeout=120).json()
    }
    return channels, categories, countries


def cats_for(tvg_id: str, channels, categories) -> list[str]:
    if not tvg_id or "@" not in tvg_id:
        return ["Undefined"]
    ch = channels.get(tvg_id.split("@", 1)[0]) or {}
    ids = ch.get("categories") or []
    if not ids:
        return ["Undefined"]
    return sorted({categories.get(i, i.title()) for i in ids})


def primary(names: list[str]) -> str:
    concrete = [n for n in names if n != "Undefined"]
    return (concrete or names or ["Undefined"])[0]


def stream_label(stem: str, countries: dict) -> str:
    if "_" in stem:
        code, suffix = stem.split("_", 1)
    else:
        code, suffix = stem, ""
    flag, name = countries.get(code.upper(), ("", code.upper()))
    if not suffix:
        return f"{flag} {name}".strip()
    svc = re.sub(r"[_\-]+", " ", suffix).title().replace(" ", "")
    return f"{flag} {name} | {svc}".strip()


def update_docs(root: Path, cat_counts: dict[str, int], stream_rows: list[tuple], total: int) -> None:
    readme = root / "README.md"
    if readme.is_file():
        text = readme.read_text(encoding="utf-8")
        text = re.sub(
            r"https://raw\.githubusercontent\.com/karthikeayan/iptv/master/\S+",
            f"{RAW}/working_all.m3u",
            text,
            count=1,
        )
        # Ensure playlists section points at working_all
        if f"{RAW}/working_all.m3u" not in text:
            text = text.replace(
                "https://iptv-org.github.io/iptv/index.m3u",
                f"{RAW}/working_all.m3u",
            )
        readme.write_text(text, encoding="utf-8")

    lines = [
        "## Playlists",
        "",
        "English-language working channels only, grouped by category for easier browsing.",
        "",
        "### All channels",
        "",
        "```",
        f"{RAW}/working_all.m3u",
        "```",
        "",
        f"**{total}** English channels across **{len(cat_counts)}** categories.",
        "",
        "### By category",
        "",
        "<details>",
        "<summary>Expand</summary>",
        "",
        "<!-- prettier-ignore -->",
        "<table>",
        '  <thead>',
        '    <tr><th align="left">Category</th><th align="left">Channels</th><th align="left">URL</th></tr>',
        "  </thead>",
        "  <tbody>",
    ]
    for name, n in sorted(cat_counts.items(), key=lambda x: (-x[1], x[0])):
        fname = re.sub(r"[^a-z0-9]+", "", name.lower()) or "undefined"
        url = f"{RAW}/categories/{fname}.m3u"
        lines.append(
            f'    <tr><td>{name}</td><td align="right">{n}</td><td nowrap><code>{url}</code></td></tr>'
        )
    lines += [
        "  </tbody>",
        "</table>",
        "",
        "</details>",
        "",
        "### By country / source (English only)",
        "",
        "<details>",
        "<summary>Expand</summary>",
        "",
        "<!-- prettier-ignore -->",
        "<table>",
        '  <thead>',
        '    <tr><th align="left">Playlist</th><th align="left">Channels</th><th align="left">URL</th></tr>',
        "  </thead>",
        "  <tbody>",
    ]
    for label, n, fname in stream_rows:
        url = f"{RAW}/streams/{fname}"
        lines.append(
            f'    <tr><td>{label}</td><td align="right">{n}</td><td nowrap><code>{url}</code></td></tr>'
        )
    lines += [
        "  </tbody>",
        "</table>",
        "",
        "</details>",
        "",
        "### URL patterns",
        "",
        "```",
        f"{RAW}/working_all.m3u",
        f"{RAW}/categories/<category>.m3u",
        f"{RAW}/streams/<FILENAME>.m3u",
        "```",
        "",
    ]
    (root / "PLAYLISTS.md").write_text("\n".join(lines), encoding="utf-8")

    template = root / ".readme" / "template.md"
    if template.parent.is_dir():
        template.write_text(
            "\n".join(
                [
                    "## Playlists",
                    "",
                    "English-language working channels, grouped by category.",
                    "",
                    "```",
                    f"{RAW}/working_all.m3u",
                    f"{RAW}/categories/<category>.m3u",
                    f"{RAW}/streams/<FILENAME>.m3u",
                    "```",
                    "",
                ]
            ),
            encoding="utf-8",
        )


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=".")
    ap.add_argument("--streams-dir", default="streams")
    ap.add_argument("--categories-dir", default="categories")
    args = ap.parse_args()

    root = Path(args.root)
    streams_dir = root / args.streams_dir if not Path(args.streams_dir).is_absolute() else Path(args.streams_dir)
    categories_dir = (
        root / args.categories_dir
        if not Path(args.categories_dir).is_absolute()
        else Path(args.categories_dir)
    )
    if not streams_dir.is_dir():
        sys.exit(f"streams dir not found: {streams_dir}")

    print("Loading category/country maps…")
    channels, categories, countries = load_maps()

    by_category: dict[str, list[dict]] = defaultdict(list)
    kept_by_file: dict[str, list[dict]] = {}
    all_kept: list[dict] = []
    seen: set[str] = set()

    for path in sorted(streams_dir.glob("*.m3u")):
        blocks = []
        for b in parse_blocks_from_file(path):
            cats = cats_for(b["tvg_id"], channels, categories)
            b["categories"] = cats
            b["group"] = primary(cats)
            blocks.append(b)
            for cname in cats:
                by_category[cname].append(b)
            if b["url"] and b["url"] not in seen:
                seen.add(b["url"])
                all_kept.append(b)
        blocks.sort(key=lambda x: (x.get("group", ""), x.get("name", "").lower()))
        write_m3u(path, blocks)
        kept_by_file[path.name] = blocks

    if categories_dir.exists():
        for old in categories_dir.glob("*.m3u"):
            old.unlink()
    categories_dir.mkdir(parents=True, exist_ok=True)

    cat_counts = {}
    for cname, blocks in by_category.items():
        uniq, seen_u = [], set()
        for b in blocks:
            if not b["url"] or b["url"] in seen_u:
                continue
            seen_u.add(b["url"])
            uniq.append(b)
        uniq.sort(key=lambda x: x.get("name", "").lower())
        fname = re.sub(r"[^a-z0-9]+", "", cname.lower()) or "undefined"
        write_m3u(categories_dir / f"{fname}.m3u", uniq, group=cname)
        cat_counts[cname] = len(uniq)
        print(f"  category {cname}: {len(uniq)}")

    all_kept.sort(key=lambda x: (x.get("group", ""), x.get("name", "").lower()))
    write_m3u(root / "working_all.m3u", all_kept)

    stream_rows = []
    for name, blocks in sorted(kept_by_file.items()):
        if not blocks:
            continue
        stem = name[:-4] if name.endswith(".m3u") else name
        stream_rows.append((stream_label(stem, countries), len(blocks), name))
    stream_rows.sort(key=lambda r: r[0].lower())
    update_docs(root, cat_counts, stream_rows, len(all_kept))
    print(f"Regroup done. working_all={len(all_kept)} categories={len(cat_counts)}")


if __name__ == "__main__":
    main()
