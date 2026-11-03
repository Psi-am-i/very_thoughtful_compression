"""TEST-PLAN C2: H.264 vs H.265 at 1080p, EXCELLENT, blind 2-up staircase.

Per clip: H.264 is the shipped software EXCELLENT encode (build_video_args, capped CRF,
clamped target), landing at B kbps. H.265 is encoded at 0.50, 0.60, 0.70 and 0.80 x B
by plain-CRF bisection (the shipped libx265 args with the CRF varied and no -maxrate /
-bufsize, so a cap does not shape the rung), accepted within 5% of the rung's bitrate
or refused (docs/measuring-quality.md section 5). One panel per clip and rung, plus one
duplicate-control panel (the same H.264 file on both sides). Panels: 960x1080 crop at
1:1 per side, hstack, lossless (-qp 0); sides randomised, panel order randomised across
clips and rungs, neutral names (C2-01.mp4 ...). KEY.json / KEY.txt hold the mapping and
every encode's full argument list; open them only after scoring.

Rule (TEST-PLAN C2, written before the run): the factor is the lowest rung judged NOT
WORSE than H.264 on at least 3 of 4 clips. If that is 0.60 the model stands; otherwise
HEVC_FACTOR_HD moves to it.

    python3 tools/calibration/c2_panels.py WORKDIR            # encodes + panels
    python3 tools/calibration/c2_panels.py WORKDIR --reveal   # after SCORESHEET.txt is filled
"""
from __future__ import annotations

import json
import random
import re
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

FF = "/Applications/Very Thoughtful Compression.app/Contents/Frameworks/ffmpeg"
CLIPS_DIR = Path.home() / "vtc-calibration/C1-20261102/clips"
# Chosen 2 Nov 2026 by where the shipped H.264 EXCELLENT encode lands against the source
# (0.79-0.93 of it): leaner clips land at 0.95-1.01, re-describing their own artefacts.
CLIPS = {"BlackMirror": "dark, black and white", "Rehearsal": "bright documentary",
         "XMen97": "animation", "TwinPeaks": "film grain (1440x1080)"}
RUNGS = (0.50, 0.60, 0.70, 0.80)
TOL = 0.05
STRIP = ["-map", "0:v:0", "-map_chapters", "-1", "-an", "-sn", "-dn"]


def kbps(p: Path) -> float:
    return p.stat().st_size * 8 / probe(p).duration / 1000


def h264_ref(clip: Path, out: Path) -> tuple[float, list[str]]:
    info = probe(clip)
    cfg = pipeline.resolve_encoder(RunConfig(src=clip.parent, out_codec=OutCodec.H264,
                                             tier=Tier.EXCELLENT, encoder=Encoder.SOFTWARE))
    args = encode.build_video_args(cfg, info, Mode.SHRINK,
                                   pipeline.file_target_kbps(cfg, info, clamp=True), None)
    if not out.exists():
        subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", "-i", str(clip),
                        *STRIP, *args, str(out)], check=True)
    return kbps(out), args


def h265_args(clip: Path, crf: float, extra: tuple[str, ...] = ()) -> list[str]:
    """The shipped software H.265 EXCELLENT args, CRF set, rate cap removed, `extra` appended."""
    info = probe(clip)
    cfg = pipeline.resolve_encoder(RunConfig(src=clip.parent, out_codec=OutCodec.H265,
                                             tier=Tier.EXCELLENT, encoder=Encoder.SOFTWARE))
    a = encode.build_video_args(cfg, info, Mode.SHRINK,
                                pipeline.file_target_kbps(cfg, info, clamp=True), None)
    out, i = [], 0
    while i < len(a):
        if a[i] in ("-maxrate", "-bufsize"):
            i += 2
            continue
        if a[i] == "-crf":
            out += ["-crf", f"{crf:g}"]
            i += 2
            continue
        if a[i] == "-x265-params":            # vbv settings ride here when capped
            kept = ":".join(p for p in a[i + 1].split(":") if not p.startswith("vbv-"))
            if kept:
                out += ["-x265-params", kept]
            i += 2
            continue
        out.append(a[i])
        i += 1
    return out + list(extra)


def h265_rung(clip: Path, want: float, out: Path, extra: tuple[str, ...] = ()) -> dict:
    """Bisect the CRF (0.25 steps) until the output is within TOL of `want` kbps."""
    lo, hi, best = 8.0, 45.0, None
    tmp = out.with_suffix(".try.mp4")
    for _ in range(10):
        crf = round(((lo + hi) / 2) * 4) / 4
        args = h265_args(clip, crf, extra)
        subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", "-i", str(clip),
                        *STRIP, *args, str(tmp)], check=True)
        got = kbps(tmp)
        err = got / want - 1
        print(f"      crf {crf:5.2f} -> {got:7.0f}k ({err * 100:+5.1f}%)", flush=True)
        if best is None or abs(err) < abs(best["err"]):
            best = {"crf": crf, "kbps": round(got), "err": err, "args": args}
            tmp.replace(out)
        if abs(err) <= 0.02:
            break
        if got > want:
            lo = crf + 0.25
        else:
            hi = crf - 0.25
        if lo > hi:
            break
    tmp.unlink(missing_ok=True)
    best["accepted"] = abs(best["err"]) <= TOL
    best["err"] = round(best["err"] * 100, 1)
    return best


def montage(left: Path, right: Path, width: int, dest: Path) -> None:
    x = (width - 960) // 2
    fc = (f"[0:v]crop=960:1080:{x}:0,setsar=1[l];[1:v]crop=960:1080:{x}:0,setsar=1[r];"
          f"[l][r]hstack=inputs=2[s];[s]drawbox=x=958:y=0:w=4:h=1080:color=gray@0.9:t=fill[v]")
    subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", "-i", str(left), "-i", str(right),
                    "-filter_complex", fc, "-map", "[v]", "-c:v", "libx264", "-qp", "0",
                    "-preset", "veryfast", "-pix_fmt", "yuv420p", "-map_chapters", "-1",
                    "-an", "-sn", "-dn", str(dest)], check=True)


def build(work: Path) -> None:
    enc, panels = work / "enc", work / "panels"
    enc.mkdir(parents=True, exist_ok=True)
    panels.mkdir(exist_ok=True)
    state_p = work / "encodes.json"
    state = json.loads(state_p.read_text()) if state_p.exists() else {}
    for name, what in CLIPS.items():
        clip = CLIPS_DIR / f"{name}.mp4"
        B, a264 = h264_ref(clip, enc / f"{name}_h264.mp4")
        state.setdefault(name, {"content": what, "h264": {"kbps": round(B), "args": a264},
                                "width": probe(clip).width, "src_kbps": round((probe(clip).bit_rate or 0) / 1000)})
        print(f"{name}: H.264 EXCELLENT {B:.0f}k", flush=True)
        for k in RUNGS:
            key = f"{k:.2f}"
            if key in state[name]:
                continue
            print(f"   H.265 at {k:.2f} x B = {k * B:.0f}k", flush=True)
            state[name][key] = h265_rung(clip, k * B, enc / f"{name}_h265_{key}.mp4")
            state_p.write_text(json.dumps(state, indent=1))
    # Panels: every accepted rung + one duplicate control, in random order.
    rng = random.SystemRandom()
    jobs = [(n, f"{k:.2f}") for n in CLIPS for k in RUNGS if state[n][f"{k:.2f}"]["accepted"]]
    jobs.append((rng.choice(list(CLIPS)), "control"))
    rng.shuffle(jobs)
    key = {}
    for i, (name, rung) in enumerate(jobs, 1):
        pid = f"C2-{i:02d}"
        h264 = enc / f"{name}_h264.mp4"
        other = h264 if rung == "control" else enc / f"{name}_h265_{rung}.mp4"
        sides = [("H.264", h264), ("H.265" if rung != "control" else "H.264", other)]
        rng.shuffle(sides)
        montage(sides[0][1], sides[1][1], state[name]["width"], panels / f"{pid}.mp4")
        key[pid] = {"clip": name, "rung": rung, "left": sides[0][0], "right": sides[1][0]}
        print(f"built {pid}", flush=True)
    (work / KEY_DIR).mkdir(exist_ok=True)
    (work / KEY_DIR / "KEY.json").write_text(json.dumps({"panels": key, "encodes": state}, indent=1))
    lines = ["C2 KEY — open only after SCORESHEET.txt is filled in.", ""]
    for pid, v in key.items():
        lines.append(f"{pid}  {v['clip']:12s} rung {v['rung']:8s}  LEFT {v['left']}  RIGHT {v['right']}")
    lines += ["", "Encodes (full argument lists):"]
    for n, s in state.items():
        lines.append(f"  {n} ({s['content']}), source {s['src_kbps']}k: H.264 {s['h264']['kbps']}k  "
                     f"ffmpeg -i CLIP {' '.join(STRIP)} {' '.join(s['h264']['args'])}")
        for k in RUNGS:
            r = s[f"{k:.2f}"]
            lines.append(f"    H.265 {k:.2f}: crf {r['crf']} -> {r['kbps']}k ({r['err']:+.1f}% of rung)"
                         f"{'' if r['accepted'] else '  REFUSED (no panel)'}  ffmpeg -i CLIP {' '.join(STRIP)} {' '.join(r['args'])}")
    (work / KEY_DIR / "KEY.txt").write_text("\n".join(lines) + "\n")
    sheet = ["C2 scoresheet. For each panel write L (left better), S (same) or R (right better).",
             "Watch in the order below, full screen at 100% (no scaling). Do not open KEY.txt until",
             "every line is filled in.", ""]
    sheet += [f"{pid}: " for pid in key]
    (work / "SCORESHEET.txt").write_text("\n".join(sheet) + "\n")


KEY_DIR = "KEY - open only after scoring"


def reveal(work: Path) -> None:
    kp = work / KEY_DIR / "KEY.json"
    key = json.loads((kp if kp.exists() else work / "KEY.json").read_text())["panels"]
    marks = dict(re.findall(r"^(C2-\d\d):\s*([LSRlsr])", (work / "SCORESHEET.txt").read_text(), re.M))
    missing = [p for p in key if p not in marks]
    if missing:
        sys.exit(f"not scored yet: {', '.join(missing)}")
    not_worse: dict[str, set[str]] = {}
    for pid, v in key.items():
        m = marks[pid].upper()
        if v["rung"] == "control":
            print(f"control {pid} (same file both sides): scored {m}"
                  f"{'' if m == 'S' else '  -> a difference was seen between identical clips; treat close calls as noise'}")
            continue
        h265_side = "L" if v["left"] == "H.265" else "R"
        ok = m == "S" or m == h265_side
        print(f"{pid}  {v['clip']:12s} H.265 at {v['rung']}: {'not worse' if ok else 'WORSE'} than H.264")
        if ok:
            not_worse.setdefault(v["rung"], set()).add(v["clip"])
    passing = [r for r in sorted(not_worse) if len(not_worse[r]) >= 3]
    print()
    print(f"Lowest rung not worse on 3+ of {len(CLIPS)} clips: {passing[0] if passing else 'none'}"
          " (rule: 0.60 -> model stands; otherwise HEVC_FACTOR_HD moves to it)")


if __name__ == "__main__":
    w = Path(sys.argv[1]).expanduser().resolve()
    reveal(w) if "--reveal" in sys.argv else build(w)
