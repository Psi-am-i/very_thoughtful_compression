"""TEST-PLAN C1: does the shipped AV1 band still converge on the BUNDLED encoder?

The band was fitted on SVT-AV1 v4.1.0; the app ships v4.2.0. This encodes the 8-clip
1080p set (mkclips.py's list, 30 s at 40% depth, -c copy) at all 5 tiers with the
app's own arguments (encode.build_video_args, so variance boost, the overshoot cap,
10-bit and the preset are exactly what ships) through the ffmpeg bundled in the
installed app, and reports output kbps / target kbps per encode.

Rule (TEST-PLAN C1, written before the run): 40/40 inside the 1.10 gate -> the band
stands; any breach -> re-fit (grid.py + analyze.py) before C3.

    python3 tools/calibration/c1_bundled.py WORKDIR [APP_FFMPEG_DIR]

WORKDIR gets clips/ and c1.json (resumable: finished encodes are kept).

TEST-PLAN C9 is the same check on the 720p set (mkclips.SRC_720) for all three codecs,
rule as C1:

    VTC_SET=720 VTC_CODECS=av1,h265,h264 python3 tools/calibration/c1_bundled.py WORKDIR

which writes c9.json. Sources are read from the protected reference copies
(/Volumes/RAID/VTC-reference/originals/TV, which VTC never scans) when present,
else from the library.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from vtc import encode, pipeline  # noqa: E402
from vtc.config import Encoder, RunConfig  # noqa: E402
from vtc.ffprobe import probe  # noqa: E402
from vtc.model import OutCodec, Tier  # noqa: E402
from vtc.result import Mode  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
GATE = 1.10
REF = "/Volumes/RAID/VTC-reference/originals/TV/"
LIB = "/Volumes/RAID/TV/"
SET = os.environ.get("VTC_SET", "1080")
CODECS = [OutCodec(c) for c in os.environ.get("VTC_CODECS", "av1").split(",")]


def clip_list() -> dict[str, str]:
    """mkclips.py's SRC (or SRC_720) table, read from the file so the two cannot drift."""
    src = Path(__file__).with_name("mkclips.py").read_text()
    ns: dict = {}
    exec(src.split("for name, rel in SRC.items()")[0], ns)  # noqa: S102 — our own file
    return ns["SRC_720" if SET == "720" else "SRC"]


def source(rel: str) -> str | None:
    for root in (REF, LIB):
        if Path(root + rel).exists():
            return root + rel
    return None


def main() -> int:
    work = Path(sys.argv[1]).resolve()
    tools = Path(sys.argv[2] if len(sys.argv) > 2 else
                 "/Applications/Very Thoughtful Compression.app/Contents/Frameworks")
    ffmpeg, ffprobe = str(tools / "ffmpeg"), str(tools / "ffprobe")
    (work / "clips").mkdir(parents=True, exist_ok=True)
    out_json = work / ("c9.json" if SET == "720" else "c1.json")
    res = json.loads(out_json.read_text()) if out_json.exists() else {}
    ver = subprocess.run([ffmpeg, "-hide_banner", "-v", "info", "-f", "lavfi", "-i",
                          "nullsrc=s=64x64:d=0.04", "-c:v", "libsvtav1", "-f", "null", "-"],
                         capture_output=True, text=True).stderr
    svt = next((ln.split("Lib")[-1].strip() for ln in ver.splitlines() if "Encoder Lib" in ln), "?")
    print(f"SVT-AV1 {svt} via {ffmpeg}", flush=True)
    res["_svt"] = svt

    for name, rel in clip_list().items():
        clip = work / "clips" / f"{name}.mp4"
        if not clip.exists():
            p = source(rel)
            if p is None:
                print(f"MISSING {name} (not in the library any more; reported, not replaced)", flush=True)
                res.setdefault("_missing", []).append(name) if name not in res.get("_missing", []) else None
                continue
            dur = probe(Path(p), ffprobe).duration
            subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
                            "-ss", str(round(dur * 0.40)), "-t", "30", "-i", p,
                            "-map", "0:v:0", "-map_chapters", "-1", "-dn", "-an", "-sn",
                            "-c", "copy", str(clip)], check=True)
        info = probe(clip, ffprobe)
        for codec, tier in ((c, t) for c in CODECS for t in Tier):
            key = (f"{name}/{tier.name}" if CODECS == [OutCodec.AV1]
                   else f"{codec.value}/{name}/{tier.name}")
            if key in res:
                continue
            cfg = pipeline.resolve_encoder(RunConfig(src=clip.parent, out_codec=codec,
                                                     tier=tier, encoder=Encoder.SOFTWARE,
                                                     ffmpeg=ffmpeg, ffprobe=ffprobe))
            target = pipeline.file_target_kbps(cfg, info)            # unclamped: the gate's target
            would_run = pipeline.file_target_kbps(cfg, info, clamp=True) < (info.bit_rate or 0) / 1000
            vargs = encode.build_video_args(cfg, info, Mode.SHRINK, target, None)
            out = work / "tmp_c1.mp4"
            r = subprocess.run([ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(clip),
                                "-map", "0:v:0", "-an", "-sn", "-dn", *vargs, str(out)],
                               capture_output=True, text=True)
            if r.returncode:
                print("FAIL", key, r.stderr[-300:], flush=True)
                return 1
            o = probe(out, ffprobe)
            kbps = out.stat().st_size * 8 / o.duration / 1000
            res[key] = {"target": target, "kbps": round(kbps, 1), "ratio": round(kbps / target, 3),
                        "src_kbps": round((info.bit_rate or 0) / 1000), "would_run": would_run,
                        "args": vargs}
            out_json.write_text(json.dumps(res, indent=1))
            print(f"{key:26s} target {target:5d}k  out {kbps:7.0f}k  ratio {kbps / target:.3f}"
                  f"{'' if would_run else '  (source under target: app would skip)'}", flush=True)
    rows = [v for k, v in res.items() if not k.startswith("_")]
    if res.get("_missing"):
        print(f"missing source(s): {', '.join(res['_missing'])}", flush=True)
    breaches = [k for k, v in res.items() if not k.startswith("_") and v["ratio"] > GATE]
    print(f"\n{len(rows) - len(breaches)}/{len(rows)} inside the {GATE} gate"
          + (f"; breaches: {', '.join(breaches)}" if breaches else ""), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
