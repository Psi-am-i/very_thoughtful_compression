"""Phase 2 of hw_vs_sw.py: VideoToolbox constant quality (-q:v) at higher values, and
whether -maxrate still caps it — the shape a 'capped constant quality' hardware path
would need, mirroring software capped CRF. Reuses hw_vs_sw's clips and results.json.

Usage:  python3 tools/calibration/hw_cq_cap.py OUTDIR   (same OUTDIR as hw_vs_sw.py)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hw_vs_sw as H  # noqa: E402

QS = [75, 80, 85]


def main(outdir: str) -> None:
    out = Path(outdir)
    res = json.loads((out / "results.json").read_text())
    for name in H.SOURCES:
        clip = out / f"{name}.mkv"
        for key in ("h265_EXCELLENT", "h265_INSANE"):
            row = res[name][key]
            T = row["target_kbps"]
            arms = {}
            if key == "h265_EXCELLENT":                 # -q:v alone is tier-independent
                for q in QS:
                    arms[f"vt_q{q}"] = ["-c:v", "hevc_videotoolbox", "-q:v", str(q),
                                        "-tag:v", "hvc1", "-bf", "2", "-profile:v", "main"]
            for q in (70, 80, 85):                      # capped at this tier's target
                arms[f"vt_q{q}_cap"] = ["-c:v", "hevc_videotoolbox", "-q:v", str(q),
                                        "-maxrate", f"{T}k", "-bufsize", f"{T}k",
                                        "-tag:v", "hvc1", "-bf", "2", "-profile:v", "main"]
            for arm, args in arms.items():
                if arm in row:
                    continue
                dst = out / f"{name}__{key}__{arm}.mp4"
                H.run(args, clip, dst)
                row[arm] = {"kbps": round(H.kbps(dst)), "vmaf": round(H.vmaf(dst, clip), 2)}
                (out / "results.json").write_text(json.dumps(res, indent=1))
                print(name, key, arm, row[arm], flush=True)
    H.report(res)


if __name__ == "__main__":
    main(sys.argv[1])
