# Tunable Constants

Every constant in `vtc/model.py` and `vtc/encode.py` that shapes output quality
carries its measurement in the comment above it. A wrong number produces a file
that probes valid, matches play length and is smaller — nothing downstream
catches it. The comment is the only guard.

Before a constant ships, its block states:

- **What was measured, on what, when** — real library footage, clip length, date.
  Never `lavfi`.
- **The harness, and the full encoder argument list** —
  `tools/calibration/fps_term_hardest.py`, so it can be re-run rather than
  re-invented. The argument list goes in the key file too: a winning config
  called "shadowTools" existed for six hours and is now unreproducible, because
  the script was cleared from `/tmp` and the file's metadata carried only
  "Lavf".
- **Which direction is safe to be wrong** — what too-generous costs vs what
  too-tight costs, and therefore why the number sits where it does.

```python
# ⚠️ THIS CONSTANT IS SET AT THE HARDEST CASE, NOT THE AVERAGE …
#   too generous -> CRF binds, quality is the tier's. Cost: a shrink not offered.
#   too tight    -> the ceiling binds and quality is lost, silently.
# Measured on a 30s sample. Harness: tools/calibration/fps_term_hardest.py.
FPS_PRICE_EXPONENT = 1.0 - 0.678
```

- `⚠️` marks a number whose reasoning is easy to get backwards; `⛔` marks one
  that must not be changed without re-fitting.
- A constant you cannot source this way does not ship. Say it is unmeasured in
  the comment (see `AV1_FACTOR_*`) rather than letting it read as fitted.
