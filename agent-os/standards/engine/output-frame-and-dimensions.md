# Output Frame & Dimensions

Price every target against the frame you are about to **write**, measured in
**display** dimensions.

A tier is a bits-per-pixel density, so the frame size *is* part of the price:

```python
scaled = capped_dims(info.display_width, info.display_height, config.max_short_edge)
out_pixels = (scaled[0] * scaled[1]) if scaled else info.pixels
```

- Use `out_pixels` for the target **and** for `hevc_factor` / `av1_factor` — a
  downscaled 4K file earns the HD factor, not the 4K one. 4K→1080p is **3.33x**,
  not 4x, because the factor moves 0.50 → 0.60 as well.
- Never inflate: `target_kbps()` clamps with `min(target, src_kbps)`. The legacy
  rescue (`src * 0.85`) scales down with the frame and is **never floored back
  up** — the floor would hand a small legacy file more bitrate than its source.
- Geometry is computed in Python (`capped_dims`), never as an ffmpeg expression
  like `scale=-2:min(ih,1080)`. One arithmetic path feeds the target, the filter
  and the report, so the report cannot disagree with the file.

**Display, not stored.** ffprobe reports stored dimensions; ffmpeg autorotates
before any `-vf` we add. A portrait phone clip is stored 3840x2160 and watched
2160x3840 — sizing the filter from the stored dims squashes the picture.
`decide()`, `_scale_args()`, `_build_detail()` and the tier previews all read
`display_width` / `display_height`. The cap is on the **short edge**. Pixel
*count* is unchanged by rotation, so target arithmetic is unaffected — only the
filter and the reported "p" follow the picture.
