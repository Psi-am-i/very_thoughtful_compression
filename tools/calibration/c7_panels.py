"""TEST-PLAN C7: psychovisual RDOQ at x265 preset medium, blind 2-up, matched bitrate, timed.

At preset medium (SHRINK) x265 runs with rdoq-level 0, so psy-rdoq has nothing to act on;
preset slow sets rdoq-level 2 and psy-rdoq 1.00. Nobody chose that for the common path.
The challenger is the shipped medium arguments plus `-x265-params rdoq-level=2:psy-rdoq=1.0`,
the pair slow uses, confirmed in the x265 4.0 banner ("rdoq=2 psy-rdoq=1.00").
Speed cost accepted in principle by Simon, 5 Nov 2026 (up to the rule's 15%).

Tier: EXCELLENT, at the C2-corrected factor (HEVC_FACTOR_HD 0.70). Clips: the C2 four.

Per clip: the reference is the shipped software H.265 EXCELLENT encode as it lands (B kbps).
The challenger has the cap removed and its CRF bisected to B within 5%, or is refused (as
in C6). Speed: the shipped arguments with and without the RDOQ pair (same CRF, same cap,
so the setting is the only difference) are each encoded three times, alternating so load
drift hits both alike, and the fastest of each is kept. Time on a quiet machine
(`--retime`; the first timing on 5 Nov ran at load average 36). The rule's cost is total
seconds over the four clips, with RDOQ / without, less 1. One panel per clip plus one duplicate control.

Rule (TEST-PLAN C7): ship if it wins on 3 of 4 and costs <= 15% speed. A win is the
rdoq side judged better; S is not a win.

    python3 tools/calibration/c7_panels.py WORKDIR            # encodes, timing, panels
    python3 tools/calibration/c7_panels.py WORKDIR --reveal   # after SCORESHEET.txt is filled
    python3 tools/calibration/c7_panels.py WORKDIR --retime   # speed only, panels untouched
"""
from __future__ import annotations

import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from c2_panels import CLIPS_DIR, FF, KEY_DIR, STRIP, h265_rung, montage, probe  # noqa: E402
from c6_panels import reference  # noqa: E402

CLIPS = {"BlackMirror": "dark, black and white", "Rehearsal": "bright documentary",
         "XMen97": "animation", "TwinPeaks": "film grain (1440x1080)"}
RDOQ = ("-x265-params", "rdoq-level=2:psy-rdoq=1.0")
SPEED_LIMIT = 0.15


def timed(clip: Path, ref_args: list[str], scratch: Path, rounds: int = 3) -> dict:
    """Shipped args with and without RDOQ, alternated so load drift hits both alike;
    the fastest run of each is kept."""
    best = {"ref": None, "rdoq": None}
    for _ in range(rounds):
        for k, args in (("ref", ref_args), ("rdoq", [*ref_args, *RDOQ])):
            t = time.monotonic()
            subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y", "-i", str(clip),
                            *STRIP, *args, str(scratch)], check=True)
            dt = time.monotonic() - t
            best[k] = dt if best[k] is None else min(best[k], dt)
    scratch.unlink(missing_ok=True)
    out = {k: round(v, 2) for k, v in best.items()}
    out["cost"] = round(out["rdoq"] / out["ref"] - 1, 3)
    out["load"] = round(os.getloadavg()[0], 1)
    return out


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
        if "rdoq" not in state[name]:
            print(f"   rdoq at {r['kbps']}k", flush=True)
            state[name]["rdoq"] = h265_rung(clip, r["kbps"], enc / f"{name}_rdoq.mp4", RDOQ)
            state_p.write_text(json.dumps(state, indent=1))
        if "seconds" not in state[name]:
            state[name]["seconds"] = timed(clip, r["args"], enc / "time.mp4")
            state_p.write_text(json.dumps(state, indent=1))
        s = state[name]["seconds"]
        print(f"   time: shipped {s['ref']} s, rdoq {s['rdoq']} s ({s['cost'] * 100:+.1f}%)", flush=True)
    rng = random.SystemRandom()
    jobs = [n for n in CLIPS if state[n]["rdoq"]["accepted"]]
    jobs.append("control:" + rng.choice(list(CLIPS)))
    rng.shuffle(jobs)
    key = {}
    for i, job in enumerate(jobs, 1):
        pid = f"C7-{i:02d}"
        name = job.split(":")[-1]
        ref = enc / f"{name}_ref.mp4"
        control = job.startswith("control:")
        other = ref if control else enc / f"{name}_rdoq.mp4"
        sides = [("shipped", ref), ("shipped" if control else "rdoq", other)]
        rng.shuffle(sides)
        montage(sides[0][1], sides[1][1], state[name]["width"], panels / f"{pid}.mp4")
        key[pid] = {"clip": name, "control": control, "left": sides[0][0], "right": sides[1][0]}
        print(f"built {pid}", flush=True)
    write_key(work, key, state)
    sheet = ["C7 scoresheet. For each panel write L (left better), S (same) or R (right better).",
             "Same IINA setup as C2 (see VIEWING.txt). Do not open the KEY folder until every",
             "line is filled in.", ""]
    sheet += [f"{pid}: " for pid in key]
    (work / "SCORESHEET.txt").write_text("\n".join(sheet) + "\n")
    (work / "VIEWING.txt").write_text(VIEWING.format(n=len(key), work=work))


def write_key(work: Path, key: dict, state: dict) -> None:
    kd = work / KEY_DIR
    kd.mkdir(exist_ok=True)
    (kd / "KEY.json").write_text(json.dumps({"panels": key, "encodes": state}, indent=1))
    lines = ["C7 KEY — open only after SCORESHEET.txt is filled in.", ""]
    for pid, v in key.items():
        lines.append(f"{pid}  {v['clip']:12s} {'control ' if v['control'] else ''}LEFT {v['left']}  RIGHT {v['right']}")
    lines += ["", "Encodes (full argument lists):"]
    for n, s in state.items():
        r, q, t = s["ref"], s["rdoq"], s["seconds"]
        lines.append(f"  {n} ({s['content']}), source {s['src_kbps']}k, target {r['target']}k; "
                     f"time shipped {t['ref']} s, rdoq {t['rdoq']} s ({t['cost'] * 100:+.1f}%)")
        lines.append(f"    shipped {r['kbps']}k ({r['ratio']} of target{', cap-bound' if r['cap_bound'] else ''})"
                     f"  ffmpeg -i CLIP {' '.join(STRIP)} {' '.join(r['args'])}")
        lines.append(f"    rdoq crf {q['crf']} -> {q['kbps']}k ({q['err']:+.1f}%)"
                     f"{'' if q['accepted'] else '  REFUSED (no panel)'}  ffmpeg -i CLIP {' '.join(STRIP)} {' '.join(q['args'])}")
    (kd / "KEY.txt").write_text("\n".join(lines) + "\n")


def retime(work: Path) -> None:
    """Re-measure the speed cost only; panels and their key mapping are left as built."""
    data = json.loads((work / KEY_DIR / "KEY.json").read_text())
    state = data["encodes"]
    for name, s in state.items():
        s["seconds"] = timed(CLIPS_DIR / f"{name}.mp4", s["ref"]["args"], work / "enc" / "time.mp4")
        t = s["seconds"]
        print(f"{name}: shipped {t['ref']} s, rdoq {t['rdoq']} s ({t['cost'] * 100:+.1f}%), load {t['load']}", flush=True)
    (work / "encodes.json").write_text(json.dumps(state, indent=1))
    write_key(work, data["panels"], state)
    cost = sum(s["seconds"]["rdoq"] for s in state.values()) / sum(s["seconds"]["ref"] for s in state.values()) - 1
    print(f"total: {cost * 100:+.1f}% (rule: <= +15%)")


VIEWING = """C7 — x265 psychovisual RDOQ blind panels (about 20 minutes)

What this decides: whether a slower x265 setting (psychovisual rate-distortion
quantisation, which preset slow uses) keeps more detail than the app's current H.265
settings at the same file size. Each panel shows the same 30-second shot twice, side by
side, at the Excellent tier. Which side is which is random, and so is the order. The
clips are the four from C2: Black Mirror, The Rehearsal, X-Men '97 and Twin Peaks.

1. Use the same IINA setup as for C2: "Use physical resolution on Retina displays"
   ticked, then Video > Actual Size (Cmd-1) on a playing video.

2. Open panels/C7-01.mp4. Watch it through at least once; pause and step frames
   (. and , keys) wherever you like. Look at fine texture, grain, dark areas, edges and
   faces.

3. In SCORESHEET.txt, next to C7-01, write one letter: L (left better), S (cannot tell
   them apart, or equally good) or R (right better). If you lean but cannot say, write S.

4. Repeat up to C7-{n:02d}. One panel is the same file on both sides, on purpose.

5. Save SCORESHEET.txt and tell Claude. Do not open the "KEY - open only after scoring"
   folder until every line has a letter.

Claude then runs:  python3 tools/calibration/c7_panels.py {work} --reveal
Rule, written before the panels were built: the setting ships only if it is judged
better on 3 of the 4 clips and costs no more than 15% encode time.
"""


def reveal(work: Path) -> None:
    data = json.loads((work / KEY_DIR / "KEY.json").read_text())
    key, enc = data["panels"], data["encodes"]
    marks = dict(re.findall(r"^(C7-\d\d):\s*([LSRlsr])", (work / "SCORESHEET.txt").read_text(), re.M))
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
        side = "L" if v["left"] == "rdoq" else "R"
        verdict = "WIN" if m == side else ("same" if m == "S" else "loss")
        print(f"{pid}  {v['clip']:12s} rdoq: {verdict}")
        if verdict == "WIN":
            wins.add(v["clip"])
    cost = sum(s["seconds"]["rdoq"] for s in enc.values()) / sum(s["seconds"]["ref"] for s in enc.values()) - 1
    per = ", ".join(f"{n} {s['seconds']['cost'] * 100:+.1f}%" for n, s in enc.items())
    print()
    print(f"rdoq won on {len(wins)} of {len(CLIPS)} clips (rule: 3+); encode time {cost * 100:+.1f}% "
          f"over the four ({per}; rule: <= +15%)")
    print("Ships." if len(wins) >= 3 and cost <= SPEED_LIMIT else "Tested and declined.")


if __name__ == "__main__":
    w = Path(sys.argv[1]).expanduser().resolve()
    if "--reveal" in sys.argv:
        reveal(w)
    elif "--retime" in sys.argv:
        retime(w)
    else:
        build(w)
