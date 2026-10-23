# VTC Tags — Recognising Our Own Work

Every output carries `VTC_*` metadata (`vtc_metadata()` in `encode.py`). Never
infer authorship from a codec or a folder name — that inference is what let a
second run do source → H.264 → H.265, an entire extra lossy generation,
invisible until someone read a report closely.

**A marker present is definitive. A marker absent is not.** Four layers, in
order:

1. **Scan-time prune** — the run's own `output_dir` and `archive_dir` are skipped
   by **resolved path**, never by name. The default output dir is
   `<src>/converted`, which a name-based list missed; a folder merely *named*
   `converted` is still processed.
2. **`VTC_MODE`** in `("shrink", "transcode")` → `SKIP_SECOND_GEN`. A remux is a
   stream copy and does not count.
3. **The `comment`** — checked because a third-party remux can drop custom keys
   while leaving the comment intact. This is a load-bearing second marker, not a
   courtesy note.
4. **The ledger** — keyed by settings signature + resolved path + size + mtime,
   so it does not survive a settings change, a rename or a move.

Two requirements for anything that writes a container:

- **`-movflags use_metadata_tags`** — MP4 silently drops unknown keys without it.
  The tags appear to be written and are simply not there. Matroska takes them
  as-is. (This is exactly why layer 3 exists.)
- **Clear the source's stream statistics** off the new video stream
  (`BPS`, `NUMBER_OF_BYTES`, `NUMBER_OF_FRAMES`, `_STATISTICS_*`, and their
  `-eng` variants, set to empty). ffmpeg copies stream tags verbatim, so a
  re-encoded file otherwise tells every tool that its video weighs more than the
  whole file.

`comment` is written **only when the source has none** — a release group's own
notes are never overwritten.
