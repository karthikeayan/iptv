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
import unicodedata
from functools import lru_cache
from pathlib import Path

import requests
import yaml

from m3u_utils import parse_blocks_from_file, set_group_title, write_m3u

UA = "Mozilla/5.0 (compatible; iptv-fork-ci/1.0)"
API_COUNTRIES = "https://iptv-org.github.io/api/countries.json"

# Upstream _all playlists often use country names as group-title — not useful genres.
_USELESS_GROUPS = {
    "",
    "undefined",
    "uncategorized",
    "other",
    "misc",
    "miscellaneous",
    "various",
    "all",
}

# English / alternate spellings when iptv-org uses a different official name
_COUNTRY_ALIASES = {
    "usa",
    "u.s.",
    "u.s.a.",
    "u.s.a",
    "united states of america",
    "uk",
    "u.k.",
    "u.k",
    "great britain",
    "britain",
    "england",
    "holland",
    "korea",
    "republic of korea",
    "russia",
    "viet nam",
    "turkey",  # API: Turkiye
    "türkiye",
    "czechia",
    "ivory coast",
    "swaziland",
    "east timor",
    "bosnia",
    "macedonia",
    "vatican",
    "laos",
    "syria",
    "brunei",
    "bolivia",
    "venezuela",
    "iran",
    "moldova",
    "tanzania",
    "vietnam",
}


def load_sources(path: Path) -> list[dict]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    sources = data.get("sources") or []
    if not sources:
        sys.exit(f"No sources in {path}")
    return sources


def _fold(text: str) -> str:
    """Lowercase ASCII fold for fuzzy country / brand compares."""
    norm = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in norm if not unicodedata.combining(ch)).lower().strip()


def _alnum(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", _fold(text))


@lru_cache(maxsize=1)
def country_labels() -> set[str]:
    labels = {_fold(x) for x in _COUNTRY_ALIASES}
    try:
        rows = requests.get(API_COUNTRIES, timeout=60, headers={"User-Agent": UA}).json()
        for c in rows:
            name = _fold(c.get("name") or "")
            code = _fold(c.get("code") or "")
            if name:
                labels.add(name)
            if code:
                labels.add(code)
    except Exception as e:  # noqa: BLE001
        print(f"  !! country list fetch failed ({e}); using aliases only")
    return labels


def extract_group(extinf: str) -> str:
    m = re.search(r'group-title="([^"]*)"', extinf or "")
    return (m.group(1).strip() if m else "") or ""


def _strip_source_brand(source_name: str, group: str) -> str:
    """Turn 'XUMO🇺🇸: Local News' / stylized 'LᴏᴄᴀʟNᴏᴡ: …' into a cleaner genre label."""
    s = group.strip()
    s = re.sub(r"[\U0001F1E0-\U0001F1FF]+", "", s).strip()
    sn = source_name.strip()
    s = re.sub(rf"^{re.escape(sn)}\s*[:|\-–]?\s*", "", s, flags=re.I).strip(" :|-–")
    m = re.match(r"^([^:|\-–]+)[:|\-–]\s*(.+)$", s)
    if m and _alnum(m.group(1)) == _alnum(sn):
        return m.group(2).strip()
    if _alnum(s) == _alnum(sn):
        return ""
    return s or group.strip()


_BRAND_FILLERS = {
    "tv",
    "plus",
    "fast",
    "free",
    "app",
    "channel",
    "channels",
    "media",
    "network",
}


def is_redundant_brand(source_name: str, group: str) -> bool:
    """True when upstream group is just the source brand (e.g. VIDAA, Fast Tubi)."""
    sn = _alnum(source_name)
    ex = _alnum(group)
    if not sn or not ex:
        return False
    if ex == sn or ex in sn:
        return True
    if sn in ex:
        extra = ex.replace(sn, "", 1)
        return extra in _BRAND_FILLERS
    return False


def is_country_or_useless(group: str, source_name: str) -> bool:
    g = (group or "").strip()
    if not g:
        return True
    low = _fold(g)
    if low in _USELESS_GROUPS or low == _fold(source_name):
        return True
    if is_redundant_brand(source_name, g):
        return True
    labels = country_labels()
    if low in labels:
        return True
    # "VOD Italy", "News US", etc. — still country-bucketed upstream
    tokens = [t for t in re.split(r"[\s/_|,+\-]+", low) if t]
    if tokens and tokens[-1] in labels and len(tokens) <= 3:
        return True
    return False


def choose_group(source_name: str, existing: str) -> str:
    """Source alone, or Source | Genre when upstream group is a real category."""
    cleaned = _strip_source_brand(source_name, existing or "")
    if is_country_or_useless(cleaned, source_name) or is_country_or_useless(existing, source_name):
        return source_name
    genre = cleaned.strip() or (existing or "").strip()
    if not genre or _fold(genre) == _fold(source_name):
        return source_name
    return f"{source_name} | {genre}"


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
        group = choose_group(source_name, existing)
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
