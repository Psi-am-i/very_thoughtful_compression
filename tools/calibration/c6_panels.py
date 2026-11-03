"""TEST-PLAN C6: x265 `--tune grain` against the shipped settings, blind 2-up, matched bitrate.

Tier: EXCELLENT, the C2 anchor tier and the SHRINK band the rule's re-fit refers to.

Clips: the two grainiest of the 1080p calibration set, chosen 3 Nov 2026 by luma PSNR of
each clip against its own denoised copy (hqdn3d, 30 s, bundled ffmpeg), read against its
motion (mean signalstats YDIF), and by eye on a 1:1 crop. Spatial-only / temporal-only
denoise PSNR (dB) and YDIF:

    Curb9 47.41 / 47.21 / 5.11    Rehearsal 47.66 / 47.32 / 5.49    TwinPeaks 47.52 / 47.79 / 2.29
    Shadows 48.01 / 47.77 / 2.92  Westworld 48.29 / 47.57 / 3.98    PandP 48.30 / 49.23 / 3.26
    Curb 48.69 / 48.16 / 2.68     BlackMirror 49.42 / 49.91 / 1.22  XMen97 49.94 / 50.77 / 3.28
    Moscow 50.54 / 50.44 / 1.37

Temporal denoise also removes motion, so the temporal figure tracks YDIF: Curb9 and
Rehearsal rank first on it because they move most. Twin Peaks and Shadows lose the most
to the temporal denoiser for their amount of motion, and grain is visible in both crops.

Per clip: the reference is the shipped software H.265 EXCELLENT encode (capped CRF, clamped
target), landing at B kbps; above 0.95 of its target it is recorded as cap-bound (its
bits placed by the rate cap, not the CRF). The challenger is the same arguments plus
`-tune grain` with the cap removed, CRF bisected to B within 5% (docs/measuring-quality.md
section 5), or refused. Equal bits, and tune grain places its own, which is the most
favourable fair test it can get; the cap is tested in the rule's second clause. One panel per clip plus one
duplicate-control panel; sides and order randomised; key in KEY_DIR.

Rule (TEST-PLAN C6, pre-registered 8 Sep): ship it only if it wins blind on 2+ clips
*and* the re-fitted band clears the 1.10 gate on all 8. Otherwise record it as tested
and declined. A win is the tune-grain side judged better; S is not a win.

    python3 tools/calibration/c6_panels.py WORKDIR            # encodes + panels
    python3 tools/calibration/c6_panels.py WORKDIR --reveal   # after SCORESHEET.txt is filled
"""
from __future__ import annotations

import json
import random
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from c2_panels import (CLIPS_DIR, FF, KEY_DIR, STRIP, encode, h265_args, h265_rung,  # noqa: E402
                       kbps, montage, pipeline, probe)
from vtc.config import Encoder, RunConfig  # noqa: E402
from vtc.model import OutCodec, Tier  # noqa: E402
from vtc.result import Mode  # noqa: E402

CLIPS = {"TwinPeaks": "film grain, Blu-ray (1440x1080)", "Shadows": "dark, visible noise"}
GRAIN = ("-tune", "grain")
CAP_BOUND = 0.95


def ffmpeg(clip: Path, args: list[str], out: Path) -> None:
    subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", "-i", str(clip),
                    *STRIP, *args, str(out)], check=True)


def reference(clip: Path, out: Path) -> dict:
    info = probe(clip)
    cfg = pipeline.resolve_encoder(RunConfig(src=clip.parent, out_codec=OutCodec.H265,
                                             tier=Tier.EXCELLENT, encoder=Encoder.SOFTWARE))
    target = pipeline.file_target_kbps(cfg, info, clamp=True)
    args = encode.build_video_args(cfg, info, Mode.SHRINK, target, None)
    ffmpeg(clip, args, out)
    got = kbps(out)
    return {"target": round(target), "kbps": round(got), "ratio": round(got / target, 3),
            "cap_bound": got / target > CAP_BOUND, "args": args}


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
                           "ref": reference(clip, enc / f"{name}_ref.mp4")}
            state_p.write_text(json.dumps(state, indent=1))
        r = state[name]["ref"]
        print(f"{name}: shipped H.265 EXCELLENT {r['kbps']}k of {r['target']}k target "
              f"({r['ratio']}{', cap-bound' if r['cap_bound'] else ''})", flush=True)
        if "grain" not in state[name]:
            print(f"   tune grain at {r['kbps']}k", flush=True)
            state[name]["grain"] = h265_rung(clip, r["kbps"], enc / f"{name}_grain.mp4", GRAIN)
            state_p.write_text(json.dumps(state, indent=1))
    rng = random.SystemRandom()
    jobs = [n for n in CLIPS if state[n]["grain"]["accepted"]]
    jobs.append("control:" + rng.choice(list(CLIPS)))
    rng.shuffle(jobs)
    key = {}
    for i, job in enumerate(jobs, 1):
        pid = f"C6-{i:02d}"
        name = job.split(":")[-1]
        ref = enc / f"{name}_ref.mp4"
        control = job.startswith("control:")
        other = ref if control else enc / f"{name}_grain.mp4"
        sides = [("shipped", ref), ("shipped" if control else "tune grain", other)]
        rng.shuffle(sides)
        montage(sides[0][1], sides[1][1], state[name]["width"], panels / f"{pid}.mp4")
        key[pid] = {"clip": name, "control": control, "left": sides[0][0], "right": sides[1][0]}
        print(f"built {pid}", flush=True)
    kd = work / KEY_DIR
    kd.mkdir(exist_ok=True)
    (kd / "KEY.json").write_text(json.dumps({"panels": key, "encodes": state}, indent=1))
    lines = ["C6 KEY — open only after SCORESHEET.txt is filled in.", ""]
    for pid, v in key.items():
        lines.append(f"{pid}  {v['clip']:10s} {'control ' if v['control'] else ''}LEFT {v['left']}  RIGHT {v['right']}")
    lines += ["", "Encodes (full argument lists):"]
    for n, s in state.items():
        r, g = s["ref"], s["grain"]
        lines.append(f"  {n} ({s['content']}), source {s['src_kbps']}k, target {r['target']}k")
        lines.append(f"    shipped {r['kbps']}k ({r['ratio']} of target{', cap-bound: VBV-shaped against a CRF-shaped challenger' if r['cap_bound'] else ''})"
                     f"  ffmpeg -i CLIP {' '.join(STRIP)} {' '.join(r['args'])}")
        lines.append(f"    tune grain crf {g['crf']} -> {g['kbps']}k ({g['err']:+.1f}%)"
                     f"{'' if g['accepted'] else '  REFUSED (no panel)'}  ffmpeg -i CLIP {' '.join(STRIP)} {' '.join(g['args'])}")
    (kd / "KEY.txt").write_text("\n".join(lines) + "\n")
    sheet = ["C6 scoresheet. For each panel write L (left better), S (same) or R (right better).",
             "Same IINA setup as C2 (see VIEWING.txt). Do not open the KEY folder until every",
             "line is filled in.", ""]
    sheet += [f"{pid}: " for pid in key]
    (work / "SCORESHEET.txt").write_text("\n".join(sheet) + "\n")
    (work / "VIEWING.txt").write_text(VIEWING.format(n=len(key), work=work))


VIEWING = """C6 — x265 'tune grain' blind panels (about 10 minutes)

What this decides: whether x265's grain tuning keeps film grain better than the app's
current H.265 settings at the same file size. Each panel shows the same 30-second shot
twice, side by side, at the Excellent tier: one half is the current settings, the other
is tune grain at the same bitrate. Which side is which is random, and so is the order.
The clips are Twin Peaks (film grain) and What We Do in the Shadows (dark, noisy).

1. Use the same IINA setup as for C2: "Use physical resolution on Retina displays"
   ticked, then Video > Actual Size (Cmd-1) on a playing video.

2. Open panels/C6-01.mp4. Watch it through at least once; pause and step frames
   (. and , keys) wherever you like. Look at the grain itself: is it kept, smeared into
   blotches, or frozen in place while the picture moves; and at dark areas and faces.

3. In SCORESHEET.txt, next to C6-01, write L (left better), S (cannot tell / equally
   good) or R (right better).

4. Repeat for every panel up to C6-{n:02d}. One panel is the same file on both sides, on
   purpose: it checks how much of what you see is noise.

5. Save SCORESHEET.txt and tell Claude. Do not open the "KEY - open only after scoring"
   folder until every line has a letter.

Claude then runs:  python3 tools/calibration/c6_panels.py {work} --reveal
Rule, written 8 Sep before any panel was built: tune grain ships only if it wins on both
clips (S is not a win) and a re-fitted CRF band then passes the convergence check on all
8 calibration clips. Otherwise it is recorded as tested and declined.
"""


def reveal(work: Path) -> None:
    key = json.loads((work / KEY_DIR / "KEY.json").read_text())["panels"]
    marks = dict(re.findall(r"^(C6-\d\d):\s*([LSRlsr])", (work / "SCORESHEET.txt").read_text(), re.M))
    missing = [p for p in key if p not in marks]
    if missing:
        sys.exit(f"not scored yet: {', '.join(missing)}")
    wins = set()
    for pid, v in key.items():
        m = marks[pid].upper()
        if v["control"]:
            print(f"control {pid} (same file both sides): scored {m}"
                  f"{'' if m == 'S' else '  -> a difference was seen between identical clips; treat close calls as noise'}")
            continue
        grain_side = "L" if v["left"] == "tune grain" else "R"
        verdict = "WIN" if m == grain_side else ("same" if m == "S" else "loss")
        print(f"{pid}  {v['clip']:10s} tune grain: {verdict}")
        if verdict == "WIN":
            wins.add(v["clip"])
    print()
    if len(wins) >= 2:
        print(f"tune grain won on {len(wins)} clips: blind half of the rule met. Next: re-fit the "
              "x265 SHRINK band with tune grain and run it through the 1.10 gate on all 8 clips.")
    else:
        print(f"tune grain won on {len(wins)} of {len(CLIPS)} clips (rule: 2+): tested and declined.")


if __name__ == "__main__":
    w = Path(sys.argv[1]).expanduser().resolve()
    reveal(w) if "--reveal" in sys.argv else build(w)
