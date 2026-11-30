# Playlist refresh CI pipeline

Maintains this fork as **English + working + category-grouped** playlists.

## Order

1. Snapshot known-working stream URLs from the current repo
2. Replace `streams/` from [iptv-org/iptv](https://github.com/iptv-org/iptv)
3. Keep English-only channels (iptv-org API)
4. Ingest free FAST external playlists (`scripts/ci/external_sources.yml`) into `streams/ext_*.m3u`
5. Working check (**incremental**): only HTTP-test URLs not already in the snapshot
6. Rebuild `categories/`, `categories_1080/`, `working_all.m3u`, `working_1080.m3u`, README / PLAYLISTS

External channels are merged into `working_all.m3u` / `working_1080.m3u` (not kept as a separate top-level playlist).

If any step fails, the workflow exits without committing, so GitHub stays unchanged.

## Local run

```bash
pip install -r scripts/ci/requirements.txt
# incremental (default)
python scripts/ci/daily_update.py
# force re-test every English stream
python scripts/ci/daily_update.py --full-retest
# reuse current streams/ (no upstream sync)
python scripts/ci/daily_update.py --skip-sync
```

## Workflow

`.github/workflows/daily_update.yml` runs twice weekly (Monday and Thursday at 01:00 UTC) and on manual dispatch.
