#!/usr/bin/env python3
"""
Daily fork maintenance pipeline:

  1. Snapshot known-working stream URLs from the current repo
  2. Replace streams/ with upstream iptv-org/iptv streams
  3. Keep English-only channels (iptv-org streams)
  4. Ingest free FAST external playlists into streams/ext_*.m3u
  5. Working check (incremental: only HTTP-test URLs not already known-working)
  6. Rebuild categories/, working_all.m3u, working_1080.m3u, and playlist docs

On any failure the process exits non-zero so the workflow does not commit/push
(remote stays unchanged).
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]  # repo root
UPSTREAM = "https://github.com/iptv-org/iptv.git"
CI_DIR = Path(__file__).resolve().parent
if str(CI_DIR) not in sys.path:
    sys.path.insert(0, str(CI_DIR))

from filter_english import filter_streams  # noqa: E402
from m3u_utils import collect_urls_from_streams  # noqa: E402


def run(cmd: list[str], cwd: Path | None = None) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd or ROOT, check=True)


def sync_upstream_streams(streams_dir: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="iptv-upstream-") as tmp:
        tmp_path = Path(tmp)
        up = tmp_path / "upstream"
        run(
            [
                "git",
                "clone",
                "--depth",
                "1",
                "--filter=blob:none",
                "--sparse",
                UPSTREAM,
                str(up),
            ]
        )
        run(["git", "sparse-checkout", "set", "streams"], cwd=up)
        src = up / "streams"
        if not src.is_dir():
            sys.exit("upstream streams/ missing after sparse checkout")
        if streams_dir.exists():
            shutil.rmtree(streams_dir)
        shutil.copytree(src, streams_dir)
        print(f"Synced streams/ from upstream ({len(list(streams_dir.glob('*.m3u')))} files)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default=str(ROOT))
    ap.add_argument("--workers", type=int, default=120)
    ap.add_argument("--timeout", type=float, default=4)
    ap.add_argument(
        "--deep-check",
        action="store_true",
        help="Use slow deep stream probe instead of fast lite probe",
    )
    ap.add_argument(
        "--full-retest",
        action="store_true",
        help="HTTP-test every English channel (ignore known-working snapshot)",
    )
    ap.add_argument("--skip-sync", action="store_true", help="Do not replace streams/ from upstream")
    ap.add_argument("--skip-external", action="store_true", help="Skip free FAST external playlist ingest")
    args = ap.parse_args()

    root = Path(args.root).resolve()
    streams_dir = root / "streams"
    ci = CI_DIR

    # 1) Snapshot known-working URLs before overwriting streams/
    known_file = root / ".ci-known-working-urls.txt"
    known = collect_urls_from_streams(streams_dir)
    known_file.write_text("\n".join(sorted(known)) + ("\n" if known else ""), encoding="utf-8")
    print(f"Snapshot known-working URLs: {len(known)} -> {known_file.name}")

    # 2) Sync upstream streams
    if not args.skip_sync:
        sync_upstream_streams(streams_dir)
    else:
        print("Skipping upstream sync (--skip-sync)")

    # 3) English-only (iptv-org files only; ext_* skipped inside filter)
    kept, dropped = filter_streams(streams_dir)
    print(f"English filter: kept={kept} dropped={dropped}")

    # 4) External FAST sources -> streams/ext_*.m3u
    if not args.skip_external:
        run(
            [
                sys.executable,
                str(ci / "ingest_external.py"),
                "--sources",
                str(ci / "external_sources.yml"),
                "--streams-dir",
                str(streams_dir),
                "--tmp-dir",
                str(root / ".ci-external-tmp"),
            ],
            cwd=root,
        )
    else:
        print("Skipping external ingest (--skip-external)")

    # 5) Working filter (incremental unless --full-retest)
    fw = [
        sys.executable,
        str(ci / "filter_working.py"),
        "--streams-dir",
        str(streams_dir),
        "--workers",
        str(args.workers),
        "--timeout",
        str(args.timeout),
        "--failed-tsv",
        str(root / "failed.tsv"),
        "--progress-every",
        "200",
    ]
    if not args.deep_check:
        fw.append("--lite")
    if args.full_retest:
        fw.append("--full-retest")
    else:
        fw.extend(["--known-urls-file", str(known_file)])
    run(fw, cwd=ci)

    # 5) Category regroup + docs
    run(
        [
            sys.executable,
            str(ci / "regroup_categories.py"),
            "--root",
            str(root),
            "--streams-dir",
            str(streams_dir),
            "--categories-dir",
            str(root / "categories"),
            "--categories-1080-dir",
            str(root / "categories_1080"),
        ],
        cwd=ci,
    )

    # Cleanup ephemeral snapshot (optional keep for debugging — delete so it isn't committed)
    if known_file.exists():
        known_file.unlink()
    failed = root / "failed.tsv"
    if failed.exists():
        failed.unlink()

    print("Daily update pipeline finished successfully.")


if __name__ == "__main__":
    main()
