"""Hardware (VideoToolbox) against software at VTC's own targets — TEST-PLAN C5.

Question: at the bitrate a tier hands the hardware encoder, how does its quality
compare with the shipping software encode, and what bitrate does the hardware need
to match it? Scored by VMAF against the clip it was encoded from. VMAF is a guide,
not the arbiter (measuring-quality.md §1): the blind panel decides.

Arms per clip, per tier (EXCELLENT, INSANE), codec H.265:
  x265      shipping software args (capped CRF at the tier band)       — reference
  vt        shipping VideoToolbox args (-b:v T, -bf 2)
  vt2       the same command again — VideoToolbox is nondeterministic
  vt_prio   + -prio_speed 0
  vt_xN     -b:v N*T for N in MULTS                                    — the ladder
  vt_qQ     -q:v Q constant quality, no bitrate                         — for scale
and at EXCELLENT, codec H.264: x264 shipping vs h264_videotoolbox shipping.

Clips: 30 s from 40% in, -c copy, video only (test-clips-30s-minimum).
Usage:  python3 tools/calibration/hw_vs_sw.py OUTDIR
Writes OUTDIR/results.json; prints a table.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from vtc import encode  # noqa: E402
from vtc.config import RunConfig  # noqa: E402
from vtc.ffprobe import probe  # noqa: E402
from vtc.model import OutCodec, Tier, target_kbps  # noqa: E402
from vtc.result import Mode  # noqa: E402

FF = "/Applications/Very Thoughtful Compression.app/Contents/Frameworks/ffmpeg"
FP = "/Applications/Very Thoughtful Compression.app/Contents/Frameworks/ffprobe"
SOURCES = {
    "Crown": "/Volumes/RAID/TV/The Crown (2016) {tvdb-305574}",
    "RedDwarf": "/Volumes/RAID/TV/Red Dwarf",
    "ObiWan": "/Volumes/RAID/TV/Obi-Wan Kenobi",
    "XMen97": "/Volumes/RAID/TV/X-Men '97 (2024) {tvdb-412432}",
    "HistViolence": "/Volumes/Beast 8TB/Movies/A History of Violence (2005) {tmdb-59}",
}
TIERS = [Tier.EXCELLENT, Tier.INSANE]
MULTS = [1.25, 1.5, 2.0, 2.5, 3.0]
QS = [50, 60, 70]
CLIP_S = 30


def first_video(d: str) -> Path:
    for p in sorted(Path(d).rglob("*")):
        if p.suffix.lower() in (".mkv", ".mp4") and not p.name.startswith("._"):
            return p
    raise FileNotFoundError(d)


def cut(name: str, src: Path, out: Path) -> Path:
    clip = out / f"{name}.mkv"
    if not clip.exists():
        dur = probe(src, FP).duration or 0
        ss = max(0.0, dur * 0.40)
        subprocess.run([FF, "-v", "error", "-y", "-ss", f"{ss:.1f}", "-i", str(src),
                        "-t", str(CLIP_S), "-map", "0:v:0", "-c", "copy", str(clip)],
                       check=True)
    return clip


def run(args: list[str], src: Path, dst: Path) -> None:
    if dst.exists() and dst.stat().st_size:
        return
    subprocess.run([FF, "-v", "error", "-y", "-i", str(src), *args, "-an", str(dst)],
                   check=True)


def kbps(p: Path) -> float:
    i = probe(p, FP)
    return (p.stat().st_size * 8 / 1000) / (i.duration or CLIP_S)


def vmaf(dist: Path, ref: Path) -> float:
    log = dist.with_suffix(".vmaf.json")
    if not log.exists():
        subprocess.run([FF, "-v", "error", "-i", str(dist), "-i", str(ref), "-lavfi",
                        "[0:v]setpts=PTS-STARTPTS[d];[1:v]setpts=PTS-STARTPTS[r];"
                        f"[d][r]libvmaf=n_threads=8:log_fmt=json:log_path={log}",
                        "-f", "null", "-"], check=True)
    return json.loads(log.read_text())["pooled_metrics"]["vmaf"]["mean"]


def main(outdir: str) -> None:
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    res = json.loads((out / "results.json").read_text()) if (out / "results.json").exists() else {}
    for name, d in SOURCES.items():
        src = first_video(d)
        clip = cut(name, src, out)
        info = probe(clip, FP)
        res.setdefault(name, {"source": src.name, "src_kbps": round(kbps(clip))})
        for tier in TIERS:
            for codec in (OutCodec.H265, OutCodec.H264):
                if codec is OutCodec.H264 and tier is not Tier.EXCELLENT:
                    continue
                cfg = RunConfig(src=clip.parent, out_codec=codec, tier=tier, ffmpeg=FF)
                T = target_kbps(tier, info.pixels, info.fps, codec,
                                floor_kbps=cfg.bitrate_floor_kbps, bpp=cfg.bpp_for(tier),
                                hevc=cfg.hevc_factors(), av1=cfg.av1_factors())
                hw = "hevc_videotoolbox" if codec is OutCodec.H265 else "h264_videotoolbox"
                sw = encode.build_video_args(cfg, info, Mode.SHRINK, T, None)
                vt = encode.build_video_args(cfg, info, Mode.SHRINK, T, hw)
                arms = {"sw": sw, "vt": vt}
                if codec is OutCodec.H265:
                    arms["vt2"] = vt
                    arms["vt_prio"] = [*vt, "-prio_speed", "0"]
                    for m in MULTS:
                        vtm = encode.build_video_args(cfg, info, Mode.SHRINK, int(T * m), hw)
                        arms[f"vt_x{m}"] = vtm
                    for q in QS:
                        arms[f"vt_q{q}"] = ["-c:v", hw, "-q:v", str(q), "-tag:v", "hvc1",
                                            "-bf", "2", "-profile:v", "main"]
                key = f"{codec.value}_{tier.name}"
                row = res[name].setdefault(key, {"target_kbps": T})
                for arm, args in arms.items():
                    if arm in row:
                        continue
                    dst = out / f"{name}__{key}__{arm}.mp4"
                    run(args, clip, dst)
                    row[arm] = {"kbps": round(kbps(dst)), "vmaf": round(vmaf(dst, clip), 2)}
                    (out / "results.json").write_text(json.dumps(res, indent=1))
                    print(name, key, arm, row[arm], flush=True)
    report(res)


def report(res: dict) -> None:
    for name, r in res.items():
        print(f"\n{name}  source {r['src_kbps']} kbps  ({r['source'][:60]})")
        for key, row in r.items():
            if not isinstance(row, dict) or "target_kbps" not in row:
                continue
            print(f"  {key}  target {row['target_kbps']} kbps")
            for arm, v in row.items():
                if isinstance(v, dict):
                    print(f"    {arm:10} {v['kbps']:6} kbps  VMAF {v['vmaf']:6.2f}")


if __name__ == "__main__":
    main(sys.argv[1])
