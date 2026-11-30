#!/usr/bin/env python3
"""Rebuild categories/, working_all.m3u, 1080p+ playlists, and playlist docs from streams/."""
from __future__ import annotations

import argparse
import re
import sys
from collections import defaultdict
from pathlib import Path

import requests

from ingest_external import choose_group, load_sources
from m3u_utils import parse_blocks_from_file, write_m3u

RAW = "https://raw.githubusercontent.com/karthikeayan/iptv/master"
API_CHANNELS = "https://iptv-org.github.io/api/channels.json"
API_CATEGORIES = "https://iptv-org.github.io/api/categories.json"
API_COUNTRIES = "https://iptv-org.github.io/api/countries.json"

RES_IN_NAME = re.compile(r"\((\d{3,4})p\)", re.I)
UHD_IN_NAME = re.compile(r"\b(4k|uhd|2160p?)\b", re.I)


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


def is_min_1080(name: str) -> bool:
    """True when the display name advertises 1080p or higher."""
    if UHD_IN_NAME.search(name or ""):
        return True
    m = RES_IN_NAME.search(name or "")
    return bool(m and int(m.group(1)) >= 1080)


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


def write_category_dir(categories_dir: Path, by_category: dict[str, list[dict]]) -> dict[str, int]:
    if categories_dir.exists():
        for old in categories_dir.glob("*.m3u"):
            old.unlink()
    categories_dir.mkdir(parents=True, exist_ok=True)
    cat_counts: dict[str, int] = {}
    for cname, blocks in by_category.items():
        uniq, seen_u = [], set()
        for b in blocks:
            if not b["url"] or b["url"] in seen_u:
                continue
            seen_u.add(b["url"])
            uniq.append(b)
        if not uniq:
            continue
        uniq.sort(key=lambda x: x.get("name", "").lower())
        fname = re.sub(r"[^a-z0-9]+", "", cname.lower()) or "undefined"
        write_m3u(categories_dir / f"{fname}.m3u", uniq, group=cname)
        cat_counts[cname] = len(uniq)
    return cat_counts


def category_table(cat_counts: dict[str, int], base: str) -> list[str]:
    lines = [
        "<details>",
        "<summary>Expand</summary>",
        "",
        "<!-- prettier-ignore -->",
        "<table>",
        "  <thead>",
        '    <tr><th align="left">Category</th><th align="left">Channels</th><th align="left">URL</th></tr>',
        "  </thead>",
        "  <tbody>",
    ]
    for name, n in sorted(cat_counts.items(), key=lambda x: (-x[1], x[0])):
        fname = re.sub(r"[^a-z0-9]+", "", name.lower()) or "undefined"
        url = f"{RAW}/{base}/{fname}.m3u"
        lines.append(
            f'    <tr><td>{name}</td><td align="right">{n}</td><td nowrap><code>{url}</code></td></tr>'
        )
    lines += ["  </tbody>", "</table>", "", "</details>", ""]
    return lines


def update_docs(
    root: Path,
    cat_counts: dict[str, int],
    hd_cat_counts: dict[str, int],
    stream_rows: list[tuple],
    total: int,
    hd_total: int,
) -> None:
    readme = root / "README.md"
    if readme.is_file():
        text = readme.read_text(encoding="utf-8")
        # Keep main playlist as working_all; mention HD below if section exists
        text = re.sub(
            r"https://raw\.githubusercontent\.com/karthikeayan/iptv/master/working_all\.m3u",
            f"{RAW}/working_all.m3u",
            text,
            count=1,
        )
        if f"{RAW}/working_all.m3u" not in text:
            text = text.replace(
                "https://iptv-org.github.io/iptv/index.m3u",
                f"{RAW}/working_all.m3u",
            )
        hd_blurb = (
            "\n1080p+ only (same channels, HD-labeled):\n\n"
            f"```\n{RAW}/working_1080.m3u\n```\n"
        )
        if "working_1080.m3u" not in text:
            text = text.replace(
                "Links to other playlists can be found in the [PLAYLISTS.md](PLAYLISTS.md) file.",
                hd_blurb
                + "\nLinks to other playlists can be found in the [PLAYLISTS.md](PLAYLISTS.md) file.",
            )
        else:
            text = re.sub(
                r"https://raw\.githubusercontent\.com/karthikeayan/iptv/master/working_1080\.m3u",
                f"{RAW}/working_1080.m3u",
                text,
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
        "### 1080p+ only",
        "",
        "Channels whose title advertises **1080p or higher** (2160p / 4K included). "
        "Streams with no resolution in the name are omitted.",
        "",
        "```",
        f"{RAW}/working_1080.m3u",
        "```",
        "",
        f"**{hd_total}** HD channels across **{len(hd_cat_counts)}** categories.",
        "",
        "#### 1080p+ by category",
        "",
    ]
    lines += category_table(hd_cat_counts, "categories_1080")
    lines += [
        "### By category (all resolutions)",
        "",
    ]
    lines += category_table(cat_counts, "categories")
    lines += [
        "### By country / source (English only)",
        "",
        "<details>",
        "<summary>Expand</summary>",
        "",
        "<!-- prettier-ignore -->",
        "<table>",
        "  <thead>",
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
        f"{RAW}/working_1080.m3u",
        f"{RAW}/categories/<category>.m3u",
        f"{RAW}/categories_1080/<category>.m3u",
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
                    f"{RAW}/working_1080.m3u",
                    f"{RAW}/categories/<category>.m3u",
                    f"{RAW}/categories_1080/<category>.m3u",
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
    ap.add_argument("--categories-1080-dir", default="categories_1080")
    args = ap.parse_args()

    root = Path(args.root)
    streams_dir = root / args.streams_dir if not Path(args.streams_dir).is_absolute() else Path(args.streams_dir)
    categories_dir = (
        root / args.categories_dir
        if not Path(args.categories_dir).is_absolute()
        else Path(args.categories_dir)
    )
    categories_1080_dir = (
        root / args.categories_1080_dir
        if not Path(args.categories_1080_dir).is_absolute()
        else Path(args.categories_1080_dir)
    )
    if not streams_dir.is_dir():
        sys.exit(f"streams dir not found: {streams_dir}")

    print("Loading category/country maps…")
    channels, categories, countries = load_maps()

    # Map ext_<id>.m3u → source display name (for collapsing country buckets)
    ext_source_names: dict[str, str] = {}
    sources_yml = Path(__file__).resolve().parent / "external_sources.yml"
    if sources_yml.is_file():
        try:
            for src in load_sources(sources_yml):
                sid = re.sub(r"[^a-z0-9_]+", "", (src.get("id") or "").lower())
                name = (src.get("name") or sid or "External").strip()
                if sid:
                    ext_source_names[f"ext_{sid}.m3u"] = name
        except Exception as e:  # noqa: BLE001
            print(f"  !! external_sources.yml: {e}")

    by_category: dict[str, list[dict]] = defaultdict(list)
    by_category_hd: dict[str, list[dict]] = defaultdict(list)
    kept_by_file: dict[str, list[dict]] = {}
    all_kept: list[dict] = []
    hd_kept: list[dict] = []
    seen: set[str] = set()
    seen_hd: set[str] = set()

    for path in sorted(streams_dir.glob("*.m3u")):
        blocks = []
        for b in parse_blocks_from_file(path):
            cats = cats_for(b["tvg_id"], channels, categories)
            existing = (b.get("group_title") or "").strip()
            # External FAST: keep Source | Genre; never keep Source | Country
            if path.name.startswith("ext_"):
                source_name = ext_source_names.get(path.name) or path.stem
                # group may already be "Source | …" from ingest — peel suffix
                suffix = existing
                if " | " in existing:
                    head, tail = existing.split(" | ", 1)
                    if head.strip().lower() == source_name.lower():
                        suffix = tail.strip()
                    else:
                        # unexpected shape — treat whole string as upstream group
                        suffix = existing
                cats = [choose_group(source_name, suffix)]
            elif cats == ["Undefined"] and existing:
                cats = [existing]
            b["categories"] = cats
            b["group"] = primary(cats)
            b["is_1080"] = is_min_1080(b.get("name") or "")
            blocks.append(b)
            for cname in cats:
                by_category[cname].append(b)
                if b["is_1080"]:
                    by_category_hd[cname].append(b)
            if b["url"] and b["url"] not in seen:
                seen.add(b["url"])
                all_kept.append(b)
            if b["is_1080"] and b["url"] and b["url"] not in seen_hd:
                seen_hd.add(b["url"])
                hd_kept.append(b)
        blocks.sort(key=lambda x: (x.get("group", ""), x.get("name", "").lower()))
        write_m3u(path, blocks)
        kept_by_file[path.name] = blocks

    cat_counts = write_category_dir(categories_dir, by_category)
    for cname, n in sorted(cat_counts.items(), key=lambda x: -x[1]):
        print(f"  category {cname}: {n}")

    hd_cat_counts = write_category_dir(categories_1080_dir, by_category_hd)
    for cname, n in sorted(hd_cat_counts.items(), key=lambda x: -x[1]):
        print(f"  hd category {cname}: {n}")

    all_kept.sort(key=lambda x: (x.get("group", ""), x.get("name", "").lower()))
    hd_kept.sort(key=lambda x: (x.get("group", ""), x.get("name", "").lower()))
    write_m3u(root / "working_all.m3u", all_kept)
    write_m3u(root / "working_1080.m3u", hd_kept)

    stream_rows = []
    for name, blocks in sorted(kept_by_file.items()):
        if not blocks:
            continue
        stem = name[:-4] if name.endswith(".m3u") else name
        stream_rows.append((stream_label(stem, countries), len(blocks), name))
    stream_rows.sort(key=lambda r: r[0].lower())
    update_docs(root, cat_counts, hd_cat_counts, stream_rows, len(all_kept), len(hd_kept))
    print(
        f"Regroup done. working_all={len(all_kept)} working_1080={len(hd_kept)} "
        f"categories={len(cat_counts)} categories_1080={len(hd_cat_counts)}"
    )


if __name__ == "__main__":
    main()
