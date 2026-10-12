"""Blind 2-up panels for hw_vs_sw.py (TEST-PLAN C5) — measuring-quality.md §5:
1:1 crop (never scaled), lossless montage, sides randomised, key withheld.

Each panel pairs the shipping x265 encode against one VideoToolbox arm on the same
clip and tier. Panel files are named by a neutral number only; KEY.txt maps them.

Usage:  python3 tools/calibration/panel_hw.py OUTDIR [SET]
SET: "c5" (default, the first round, 12 s), "hw075" (hardware at the 0.75 factor,
1.25x the old target, full 30 s — round 2) or "hw090" (0.90, 1.5x — round 3).
"""
from __future__ import annotations

import datetime
import json
import random
import subprocess
import sys
from pathlib import Path

FF = "/Applications/Very Thoughtful Compression.app/Contents/Frameworks/ffmpeg"
SEG_SS, SEG_T = 6, 12            # 12 s from 6 s in: lossless 2-up is large
CROP_X = 480                     # centre 960-wide band of a 1920 frame, at 1:1
# (clip, tier key, vt arm). Crown and ObiWan are in because VMAF was flat on them.
PANELS = [
    ("HistViolence", "h265_INSANE", "vt"),
    ("HistViolence", "h265_INSANE", "vt_x1.5"),
    ("HistViolence", "h265_INSANE", "vt_q80"),
    ("RedDwarf", "h265_EXCELLENT", "vt"),
    ("RedDwarf", "h265_EXCELLENT", "vt_q75"),
    ("ObiWan", "h265_EXCELLENT", "vt"),
    ("ObiWan", "h265_EXCELLENT", "vt_q80"),
    ("Crown", "h265_INSANE", "vt"),
    ("Crown", "h265_INSANE", "vt_q80"),
]
PANELS_HW075 = [
    ("Crown", "h265_EXCELLENT", "vt_x1.25"),
    ("RedDwarf", "h265_EXCELLENT", "vt_x1.25"),
    ("ObiWan", "h265_EXCELLENT", "vt_x1.25"),
    ("XMen97", "h265_EXCELLENT", "vt_x1.25"),
    ("HistViolence", "h265_EXCELLENT", "vt_x1.25"),
    ("HistViolence", "h265_INSANE", "vt_x1.25"),
]
RULE_HW075 = """PRE-REGISTERED RULE (written before viewing, 13 Oct 2026):
 Hardware H.265 now gets factor 0.75 (1.25x the old target). Each panel is x265 as
 shipped against hardware at 0.75, full 30 s clip.
 - For each panel: LEFT better / RIGHT better / can't tell. Write all six down before
   opening the key.
 - Keep 0.75 if hardware is NOT worse on 4 or more of the 6 ("can't tell" = not worse).
 - Otherwise move to 0.90 (1.5x) and test again.
"""
PANELS_HW090 = [(c, k, "vt_x1.5") for c, k, _ in PANELS_HW075]
RULE_HW090 = """PRE-REGISTERED RULE (written before viewing, 13 Oct 2026):
 Round 3. Round 2 (hardware at 0.75) was not worse on 3 of 6, short of 4. Hardware
 H.265 now gets factor 0.90 (1.5x the old target). Each panel: x265 as shipped against
 hardware at 0.90, full 30 s clip.
 - For each panel: LEFT better / RIGHT better / can't tell. Write all six down first.
 - Keep 0.90 if hardware is NOT worse on 4 or more of the 6 ("can't tell" = not worse).
 - Otherwise set hardware H.265 to 1.00 (the H.264 bitrate) and stop testing.
"""
RULE = """PRE-REGISTERED RULE (written before viewing, 11 Oct 2026):
 - For each panel, say LEFT better / RIGHT better / can't tell. Write all answers down
   before opening the key.
 - "vt" panels: if the shipping hardware encode is judged worse than x265 on 3 or more
   of its 4 clips, hardware gets its own treatment — the current 0.60 factor is wrong
   for it.
 - Fix adopted = the cheapest hardware arm judged NOT worse than x265 on 3 or more of
   the clips it was tested on: constant quality (vt_qNN) if it holds, else bitrate at
   1.5x (vt_x1.5).
 - A "can't tell" counts as not worse.
"""


def main(outdir: str, which: str = "c5") -> None:
    global SEG_SS, SEG_T
    out = Path(outdir)
    res = json.loads((out / "results.json").read_text())
    panels, rule = {"c5": (PANELS, RULE), "hw075": (PANELS_HW075, RULE_HW075),
                    "hw090": (PANELS_HW090, RULE_HW090)}[which]
    if which != "c5":
        SEG_SS, SEG_T = 0, 30                   # the whole clip
    pdir = out / ("panels" if which == "c5" else f"panels-{which}")
    pdir.mkdir(exist_ok=True)
    order = panels[:]
    random.shuffle(order)                       # viewing order carries no information
    lines = [rule, ""]
    for n, (clip, key, arm) in enumerate(order, 1):
        a = ("x265 shipping", out / f"{clip}__{key}__sw.mp4", res[clip][key]["sw"])
        # -q:v is tier-independent, so hw_cq_cap.py stored those arms under EXCELLENT only
        bkey = key if arm in res[clip][key] else "h265_EXCELLENT"
        b = (f"VideoToolbox {arm}", out / f"{clip}__{bkey}__{arm}.mp4", res[clip][bkey][arm])
        sides = [a, b]
        random.shuffle(sides)
        (ln, lf, lr), (rn, rf, rr) = sides
        dest = pdir / f"panel-{n:02d}.mp4"
        fc = (f"[0:v]crop=960:ih:{CROP_X}:0,setsar=1[l];[1:v]crop=960:ih:{CROP_X}:0,setsar=1[r];"
              f"[l][r]hstack=inputs=2[s];[s]drawbox=x=958:y=0:w=4:h=ih:color=gray@0.9:t=fill[v]")
        subprocess.run([FF, "-hide_banner", "-loglevel", "error", "-y",
                        "-ss", str(SEG_SS), "-t", str(SEG_T), "-i", str(lf),
                        "-ss", str(SEG_SS), "-t", str(SEG_T), "-i", str(rf),
                        "-filter_complex", fc, "-map", "[v]", "-c:v", "libx264", "-qp", "0",
                        "-preset", "veryfast", "-pix_fmt", "yuv420p", "-an", str(dest)],
                       check=True)
        lines.append(f"panel-{n:02d}  {clip} {key} (target {res[clip][key]['target_kbps']} kbps)\n"
                     f"   LEFT   {ln:24s} {lr['kbps']:6} kbps  VMAF {lr['vmaf']}\n"
                     f"   RIGHT  {rn:24s} {rr['kbps']:6} kbps  VMAF {rr['vmaf']}\n")
        print("built", dest.name, flush=True)
    stamp = datetime.datetime.now().strftime("%m%d-%H%M")
    (pdir / f"KEY-{stamp}.txt").write_text("\n".join(lines))
    (pdir / "README.txt").write_text(rule + "\nOpen KEY-*.txt only after writing down every answer.\n")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "c5")
