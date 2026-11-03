"""TEST-PLAN C8: is AV1's ~1.3 s quality pulse visible? Blind 2-up, full-motion playback.

SVT-AV1's mini-GOP is 32 frames (x265's is 8), and its frame-size autocorrelation peaks at
lag 32 at +0.75 against x265's ~+0.26 (docs/measuring-quality.md). The packet index cannot
say whether that cycle is visible; this asks the eye, at normal playback speed.

Clips: the two highest-motion clips of the 1080p calibration set by mean signalstats YDIF
over the 30 s clip (bundled ffmpeg, 3 Nov 2026): Rehearsal 5.49, Curb9 5.11; then
Westworld 3.98, XMen97 3.28, PandP 3.26, Shadows 2.92, Curb 2.68, TwinPeaks 2.29,
Moscow 1.37, BlackMirror 1.22. YDIF counts cuts and noise as well as movement, and both
clips are handheld television rather than dense action: the set has no high-motion clip.

Per clip: H.265 is the shipped software EXCELLENT encode as it lands (B kbps). AV1 is the
shipped software EXCELLENT arguments with the CRF varied and the rate cap removed (-maxrate
and mbr-overshoot-pct), bisected to B within 5% or refused. AV1's shipped target is 0.75 of
H.265's, so the panel shows AV1 above its shipped bitrate with its ceiling off: a pulse not
seen here is the safe direction, and one seen here may be stronger in shipping. The AV1
encode is 10-bit; the montage shows it converted to 8-bit. One panel
per clip plus one duplicate-control panel (the same AV1 file on both sides); sides and order randomised.

Rule (TEST-PLAN C8): if a pulse is seen on both clips, test --hierarchical-levels 4
(16-frame mini-GOP) at matched bitrate before C3's factor is adopted. "Seen" means the
viewer marked the AV1 side (or both sides) as pulsing on that clip's panel.

    python3 tools/calibration/c8_panels.py WORKDIR            # encodes + panels
    python3 tools/calibration/c8_panels.py WORKDIR --reveal   # after SCORESHEET.txt is filled
"""
from __future__ import annotations

import json
import random
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from c2_panels import CLIPS_DIR, FF, KEY_DIR, STRIP, TOL, encode, kbps, montage, pipeline, probe  # noqa: E402
from c6_panels import reference  # noqa: E402
from vtc.config import Encoder, RunConfig  # noqa: E402
from vtc.model import OutCodec, Tier  # noqa: E402
from vtc.result import Mode  # noqa: E402

CLIPS = {"Rehearsal": "handheld documentary, YDIF 5.49", "Curb9": "handheld sitcom, YDIF 5.11"}


def av1_args(clip: Path, crf: int) -> list[str]:
    """The shipped software AV1 EXCELLENT args, CRF set, rate cap removed."""
    info = probe(clip)
    cfg = pipeline.resolve_encoder(RunConfig(src=clip.parent, out_codec=OutCodec.AV1,
                                             tier=Tier.EXCELLENT, encoder=Encoder.SOFTWARE))
    a = encode.build_video_args(cfg, info, Mode.SHRINK,
                                pipeline.file_target_kbps(cfg, info, clamp=True), None)
    out, i = [], 0
    while i < len(a):
        if a[i] == "-maxrate":
            i += 2
            continue
        if a[i] == "-crf":
            out += ["-crf", str(crf)]
            i += 2
            continue
        if a[i] == "-svtav1-params":
            out += ["-svtav1-params",
                    ":".join(p for p in a[i + 1].split(":") if not p.startswith("mbr-overshoot-pct"))]
            i += 2
            continue
        out.append(a[i])
        i += 1
    return out


def av1_match(clip: Path, want: float, out: Path) -> dict:
    """Bisect the integer CRF until the output is within TOL of `want` kbps."""
    lo, hi, best = 10, 60, None
    tmp = out.with_suffix(".try.mp4")
    while lo <= hi:
        crf = (lo + hi) // 2
        args = av1_args(clip, crf)
        subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", "-i", str(clip),
                        *STRIP, *args, str(tmp)], check=True)
        got = kbps(tmp)
        err = got / want - 1
        print(f"      crf {crf:2d} -> {got:7.0f}k ({err * 100:+5.1f}%)", flush=True)
        if best is None or abs(err) < abs(best["err"]):
            best = {"crf": crf, "kbps": round(got), "err": err, "args": args}
            tmp.replace(out)
        if abs(err) <= 0.02:
            break
        if got > want:
            lo = crf + 1
        else:
            hi = crf - 1
    tmp.unlink(missing_ok=True)
    assert best is not None
    best["accepted"] = abs(best["err"]) <= TOL
    best["err"] = round(best["err"] * 100, 1)
    return best


def build(work: Path) -> None:
    enc, panels = work / "enc", work / "panels"
    enc.mkdir(parents=True, exist_ok=True)
    panels.mkdir(exist_ok=True)
    state_p = work / "encodes.json"
    state = json.loads(state_p.read_text()) if state_p.exists() else {}
    for name, what in CLIPS.items():
        clip = CLIPS_DIR / f"{name}.mp4"
        if name not in state:
            state[name] = {"content": what, "width": probe(clip).width,
                           "src_kbps": round((probe(clip).bit_rate or 0) / 1000),
                           "h265": reference(clip, enc / f"{name}_h265.mp4")}
            state_p.write_text(json.dumps(state, indent=1))
        r = state[name]["h265"]
        print(f"{name}: shipped H.265 EXCELLENT {r['kbps']}k of {r['target']}k target "
              f"({r['ratio']}{', cap-bound' if r['cap_bound'] else ''})", flush=True)
        if "av1" not in state[name]:
            print(f"   AV1 at {r['kbps']}k", flush=True)
            state[name]["av1"] = av1_match(clip, r["kbps"], enc / f"{name}_av1.mp4")
            state_p.write_text(json.dumps(state, indent=1))
    rng = random.SystemRandom()
    jobs = [n for n in CLIPS if state[n]["av1"]["accepted"]]
    jobs.append("control:" + rng.choice(list(CLIPS)))
    rng.shuffle(jobs)
    key = {}
    for i, job in enumerate(jobs, 1):
        pid = f"C8-{i:02d}"
        name = job.split(":")[-1]
        control = job.startswith("control:")
        av1 = enc / f"{name}_av1.mp4"
        sides = [("AV1", av1), ("AV1", av1) if control else ("H.265", enc / f"{name}_h265.mp4")]
        rng.shuffle(sides)
        montage(sides[0][1], sides[1][1], state[name]["width"], panels / f"{pid}.mp4")
        key[pid] = {"clip": name, "control": control, "left": sides[0][0], "right": sides[1][0]}
        print(f"built {pid}", flush=True)
    kd = work / KEY_DIR
    kd.mkdir(exist_ok=True)
    (kd / "KEY.json").write_text(json.dumps({"panels": key, "encodes": state}, indent=1))
    lines = ["C8 KEY — open only after SCORESHEET.txt is filled in.", ""]
    for pid, v in key.items():
        lines.append(f"{pid}  {v['clip']:10s} {'control ' if v['control'] else ''}LEFT {v['left']}  RIGHT {v['right']}")
    lines += ["", "Encodes (full argument lists). The AV1 encodes are 10-bit; the panels show them",
              "converted to 8-bit by the montage (-pix_fmt yuv420p)."]
    for n, s in state.items():
        r, a = s["h265"], s["av1"]
        lines.append(f"  {n} ({s['content']}), source {s['src_kbps']}k, H.265 target {r['target']}k")
        lines.append(f"    H.265 {r['kbps']}k ({r['ratio']} of target{', cap-bound' if r['cap_bound'] else ''})"
                     f"  ffmpeg -i CLIP {' '.join(STRIP)} {' '.join(r['args'])}")
        lines.append(f"    AV1 crf {a['crf']} -> {a['kbps']}k ({a['err']:+.1f}%)"
                     f"{'' if a['accepted'] else '  REFUSED (no panel)'}  ffmpeg -i CLIP {' '.join(STRIP)} {' '.join(a['args'])}")
    (kd / "KEY.txt").write_text("\n".join(lines) + "\n")
    sheet = ["C8 scoresheet. For each panel write which side pulses: L, R, B (both) or N (neither).",
             "Play at normal speed (see VIEWING.txt). Do not open the KEY folder until every",
             "line is filled in.", ""]
    sheet += [f"{pid}: " for pid in key]
    (work / "SCORESHEET.txt").write_text("\n".join(sheet) + "\n")
    (work / "VIEWING.txt").write_text(VIEWING.format(n=len(key), work=work))


VIEWING = """C8 — does one side pulse? (about 15 minutes)

What this decides: whether AV1's picture visibly breathes, getting sharper and softer
about once every 1.3 seconds, in moving footage. Each panel shows the same 30-second shot
twice, side by side, at the same file size. Which side is which is random, and so is the
order. The clips are The Rehearsal and Curb Your Enthusiasm, the two with the most
movement in the set.

1. Use the same IINA setup as for C2: "Use physical resolution on Retina displays"
   ticked, then Video > Actual Size (Cmd-1) on a playing video.

2. Open panels/C8-01.mp4 and PLAY it at normal speed, at least twice through. Do not
   step frames: this is about what is visible in motion. Watch textured areas (faces,
   hair, clothing, backgrounds) for a regular rhythm of sharpening and softening.

3. In SCORESHEET.txt, next to C8-01, write:
     L  the left half pulses        R  the right half pulses
     B  both halves pulse           N  neither pulses
   This is not about which side looks better; only whether one has a rhythm.

4. Repeat up to C8-{n:02d}. One panel is the same file on both sides, on purpose.

5. Save SCORESHEET.txt and tell Claude. Do not open the "KEY - open only after scoring"
   folder until every line has a letter.

Claude then runs:  python3 tools/calibration/c8_panels.py {work} --reveal
Rule, written before the panels were built: if a pulse is seen on the AV1 side of both
clips, a 16-frame AV1 mini-GOP is tested before AV1's size factor (C3) is adopted.
"""


def reveal(work: Path) -> None:
    key = json.loads((work / KEY_DIR / "KEY.json").read_text())["panels"]
    marks = dict(re.findall(r"^(C8-\d\d):\s*([LRBNlrbn])", (work / "SCORESHEET.txt").read_text(), re.M))
    missing = [p for p in key if p not in marks]
    if missing:
        sys.exit(f"not scored yet: {', '.join(missing)}")
    seen = set()
    for pid, v in key.items():
        m = marks[pid].upper()
        if v["control"]:
            print(f"control {pid} (same AV1 file both sides): scored {m}"
                  f"{'' if m in ('B', 'N') else '  -> one side of identical clips was marked; treat single-side marks as noise'}")
            continue
        av1_side = "L" if v["left"] == "AV1" else "R"
        h265_side = "R" if av1_side == "L" else "L"
        on_av1 = m in (av1_side, "B")
        print(f"{pid}  {v['clip']:10s} pulse on AV1: {'yes' if on_av1 else 'no'}"
              f"{'; on H.265: yes' if m in (h265_side, 'B') else ''}")
        if on_av1:
            seen.add(v["clip"])
    print()
    if len(seen) >= len(CLIPS):
        print("Pulse seen on AV1 on both clips: test --hierarchical-levels 4 at matched bitrate before C3's factor.")
    else:
        print(f"Pulse seen on AV1 on {len(seen)} of {len(CLIPS)} clips (rule: both): no mini-GOP test needed.")


if __name__ == "__main__":
    w = Path(sys.argv[1]).expanduser().resolve()
    reveal(w) if "--reveal" in sys.argv else build(w)
