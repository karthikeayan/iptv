#!/usr/bin/env python3
"""
Test streams in streams/ and keep only working ones.

Incremental mode (--known-urls-file):
  URLs already known-working are kept without HTTP testing.
  Only brand-new URLs are tested. Use --full-retest to test everything.
"""
from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin

import requests

from m3u_utils import parse_blocks_from_file, write_m3u

UA = "Mozilla/5.0 (Linux; Android 11) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36"


class _Deadline(Exception):
    pass


def entry_header_opts(headers: list[str]) -> dict:
    h = {"User-Agent": UA}
    for m in headers:
        if m.lower().startswith("#extvlcopt:http-referrer="):
            h["Referer"] = m.split("=", 1)[1].strip()
        if m.lower().startswith("#extvlcopt:http-user-agent="):
            h["User-Agent"] = m.split("=", 1)[1].strip()
    return h


def _read_some(resp, max_bytes, deadline):
    buf = b""
    for chunk in resp.iter_content(chunk_size=4096):
        if chunk:
            buf += chunk
        if len(buf) >= max_bytes:
            break
        if time.time() > deadline:
            raise _Deadline()
    return buf[:max_bytes]


def _get(url, headers, timeout, deadline, max_bytes):
    if time.time() > deadline:
        raise _Deadline()
    resp = requests.get(
        url, headers=headers, timeout=(timeout, timeout), stream=True, allow_redirects=True
    )
    try:
        if resp.status_code not in (200, 206):
            return resp, b""
        return resp, _read_some(resp, max_bytes, deadline)
    finally:
        resp.close()


def check_lite(url: str, headers_lines: list[str], timeout: float) -> tuple[bool, str]:
    """Fast probe: one request, accept live playlist / media response."""
    headers = entry_header_opts(headers_lines)
    try:
        resp = requests.get(
            url,
            headers=headers,
            timeout=(timeout, timeout),
            stream=True,
            allow_redirects=True,
        )
        try:
            if resp.status_code not in (200, 206):
                return False, f"HTTP {resp.status_code}"
            body = b""
            for chunk in resp.iter_content(chunk_size=4096):
                if chunk:
                    body += chunk
                if len(body) >= 2048:
                    break
        finally:
            resp.close()
        if body.lstrip().startswith(b"#EXTM3U") or b"<MPD" in body[:512]:
            return True, "ok (lite)"
        ctype = resp.headers.get("Content-Type", "").lower()
        if body and ("video" in ctype or "mpegurl" in ctype or "octet-stream" in ctype):
            return True, "ok (lite media)"
        return False, "not a playlist"
    except requests.RequestException as e:
        return False, type(e).__name__
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:60]


def check(url: str, headers_lines: list[str], timeout: float) -> tuple[bool, str]:
    """Deep probe: playlist → variant → segment (slower, stricter)."""
    headers = entry_header_opts(headers_lines)
    deadline = time.time() + max(timeout * 3, 15)
    try:
        path = url.split("?")[0].lower()
        if path.endswith(".mpd"):
            resp, body = _get(url, headers, timeout, deadline, 4096)
            return (resp.status_code == 200 and b"<MPD" in body), f"HTTP {resp.status_code}"

        resp, body = _get(url, headers, timeout, deadline, 65536)
        if resp.status_code != 200:
            return False, f"HTTP {resp.status_code}"
        if not body.lstrip().startswith(b"#EXTM3U"):
            ctype = resp.headers.get("Content-Type", "").lower()
            if body and ("video" in ctype or "mpegurl" in ctype or "octet-stream" in ctype):
                return True, "ok (non-HLS stream)"
            return False, "not an HLS playlist"

        lines = [
            l.strip()
            for l in body.decode("utf-8", "ignore").splitlines()
            if l.strip() and not l.startswith("#")
        ]
        if not lines:
            return False, "empty playlist"
        nxt = urljoin(resp.url, lines[0])

        if ".m3u8" in nxt.lower():
            resp2, body2 = _get(nxt, headers, timeout, deadline, 65536)
            if resp2.status_code != 200:
                return False, f"variant HTTP {resp2.status_code}"
            segs = [
                l.strip()
                for l in body2.decode("utf-8", "ignore").splitlines()
                if l.strip() and not l.startswith("#")
            ]
            if not segs:
                return False, "empty variant"
            nxt = urljoin(resp2.url, segs[0])

        resp3, body3 = _get(nxt, headers, timeout, deadline, 4096)
        if resp3.status_code not in (200, 206):
            return False, f"segment HTTP {resp3.status_code}"
        return bool(body3), ("ok" if body3 else "empty segment")
    except _Deadline:
        return False, "timed out"
    except requests.RequestException as e:
        return False, type(e).__name__
    except Exception as e:  # noqa: BLE001
        return False, str(e)[:60]


def load_known(path: Path | None) -> set[str]:
    if not path or not path.is_file():
        return set()
    return {ln.strip() for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--streams-dir", default="streams")
    ap.add_argument("--known-urls-file", default=None, help="URLs to keep without retesting")
    ap.add_argument("--full-retest", action="store_true", help="Ignore known URLs; test all")
    ap.add_argument("--workers", type=int, default=60)
    ap.add_argument("--timeout", type=float, default=8)
    ap.add_argument(
        "--lite",
        action="store_true",
        help="Fast single-request probe (much quicker for large external lists)",
    )
    ap.add_argument("--failed-tsv", default="failed.tsv")
    ap.add_argument("--progress-every", type=int, default=100)
    args = ap.parse_args()

    streams_dir = Path(args.streams_dir)
    if not streams_dir.is_dir():
        sys.exit(f"streams dir not found: {streams_dir}")

    known = set() if args.full_retest else load_known(Path(args.known_urls_file) if args.known_urls_file else None)
    probe = check_lite if args.lite else check

    # Collect entries
    by_file: dict[str, list[dict]] = {}
    to_test: dict[str, dict] = {}  # url -> sample block headers
    reused = 0
    for path in sorted(streams_dir.glob("*.m3u")):
        blocks = parse_blocks_from_file(path)
        by_file[path.name] = blocks
        for b in blocks:
            url = b.get("url") or ""
            if not url:
                continue
            if url in known:
                reused += 1
                continue
            to_test.setdefault(url, b)

    print(
        f"Working filter: files={len(by_file)} entries={sum(len(v) for v in by_file.values())} "
        f"known_reuse={reused} to_test={len(to_test)} full_retest={args.full_retest} "
        f"mode={'lite' if args.lite else 'deep'} workers={args.workers} timeout={args.timeout}"
    )

    results: dict[str, tuple[bool, str]] = {}
    # Known URLs are automatically OK
    for url in known:
        results[url] = (True, "known")

    if to_test:
        lock = threading.Lock()
        done = [0]
        t0 = time.time()

        def work(url: str):
            b = to_test[url]
            return url, probe(url, b.get("headers") or [], args.timeout)

        with ThreadPoolExecutor(max_workers=args.workers) as ex:
            futs = [ex.submit(work, u) for u in to_test]
            for fut in as_completed(futs):
                url, (ok, why) = fut.result()
                with lock:
                    results[url] = (ok, why)
                    done[0] += 1
                    every = max(1, args.progress_every)
                    if done[0] % every == 0 or done[0] == len(to_test):
                        good = sum(1 for u in to_test if results.get(u, (False,))[0])
                        rate = done[0] / max(time.time() - t0, 0.1)
                        print(
                            f"  checked {done[0]}/{len(to_test)}  new working: {good}  "
                            f"{rate:.0f}/s",
                            file=sys.stderr,
                        )

    failed_rows = []
    kept_total = 0
    for name, blocks in by_file.items():
        kept = []
        for b in blocks:
            url = b.get("url") or ""
            if not url:
                failed_rows.append((b.get("name") or "?", "", name, "no URL"))
                continue
            ok, why = results.get(url, (False, "not tested"))
            if not ok:
                failed_rows.append((b.get("name") or "?", url, name, why))
                continue
            kept.append(b)
            kept_total += 1
        for b in kept:
            if not b.get("group"):
                b["group"] = b.get("group_title") or "Undefined"
        kept.sort(key=lambda x: (x.get("group", ""), x.get("name", "").lower()))
        write_m3u(streams_dir / name, kept)

    Path(args.failed_tsv).write_text(
        "\n".join("\t".join(r) for r in failed_rows) + ("\n" if failed_rows else ""),
        encoding="utf-8",
    )
    new_ok = sum(1 for u in to_test if results.get(u, (False,))[0])
    new_fail = len(to_test) - new_ok
    print(
        f"Working filter done. kept_entries={kept_total} "
        f"new_ok={new_ok} new_fail={new_fail} failed_tsv={args.failed_tsv}"
    )


if __name__ == "__main__":
    # Allow running as `python filter_working.py` from scripts/ci
    os.environ.setdefault("PYTHONUTF8", "1")
    main()
