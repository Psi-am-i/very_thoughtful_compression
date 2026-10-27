"""Warm-up vs hard content for the hardware preview (PROJECT-STATUS item 4, 28 Oct).

Encodes a 30 s clip alone and twice back to back as one file with the shipping
hardware H.265 INSANE arguments, then scores the first 12 s of each pass with VMAF.
Run:  PYTHONPATH=. python3 tools/calibration/warmup.py OUTDIR SOURCE_CLIP
"""
import json, subprocess, sys
from pathlib import Path
from vtc import encode
from vtc.config import RunConfig, Encoder
from vtc.ffprobe import probe
from vtc.model import OutCodec, Tier
from vtc.pipeline import decide
from vtc.result import Mode
from vtc.model import target_kbps

S = Path(sys.argv[1]); SRC = Path(sys.argv[2])   # out dir, source clip
cfg = RunConfig(src=SRC.parent, out_codec=OutCodec.H265, tier=Tier.INSANE, encoder=Encoder.HARDWARE)
info = probe(SRC, "ffprobe")
tgt = target_kbps(cfg.tier, info.pixels, info.fps, cfg.out_codec, bpp=cfg.bpp_for(),
                  hevc=cfg.hevc_factors(SRC), floor_kbps=cfg.bitrate_floor_kbps)
hw = encode.select_hw_encoder(cfg)
vargs = encode.build_video_args(cfg, info, Mode.SHRINK, tgt, hw)
print("target", tgt, "kbps; hw", hw); print("args", " ".join(vargs))
# lossless 30 s reference, then the same twice back to back
ref = S / "ref30.mkv"; dbl = S / "ref60.mkv"
subprocess.run(["ffmpeg","-v","error","-y","-i",str(SRC),"-t","30","-an","-c:v","ffv1",str(ref)], check=True)
(S/"list.txt").write_text(f"file '{ref}'\nfile '{ref}'\n")
subprocess.run(["ffmpeg","-v","error","-y","-f","concat","-safe","0","-i",str(S/"list.txt"),"-c","copy",str(dbl)], check=True)
for name, inp in (("solo", ref), ("twice", dbl)):
    subprocess.run(["ffmpeg","-v","error","-y","-i",str(inp),*vargs,"-an",str(S/f"{name}.mp4")], check=True)
def vmaf(dist, ss, t, ref_ss=0):
    out = S / f"v_{dist.stem}_{ss}.json"
    subprocess.run(["ffmpeg","-v","error","-ss",str(ss),"-t",str(t),"-i",str(dist),
                    "-ss",str(ref_ss),"-t",str(t),"-i",str(ref),
                    "-lavfi",f"[0:v]setpts=PTS-STARTPTS[d];[1:v]setpts=PTS-STARTPTS[r];[d][r]libvmaf=log_fmt=json:log_path={out}:n_threads=8",
                    "-f","null","-"], check=True)
    fr = json.loads(out.read_text())["frames"]
    per_s = [round(sum(f["metrics"]["vmaf"] for f in fr[i:i+24])/len(fr[i:i+24]),1) for i in range(0, len(fr), 24)]
    return round(sum(f["metrics"]["vmaf"] for f in fr)/len(fr),1), per_s
for label, f, ss in (("solo first 12 s", S/"solo.mp4", 0), ("2nd pass first 12 s", S/"twice.mp4", 30),
                     ("1st pass first 12 s", S/"twice.mp4", 0), ("solo 18-30 s", S/"solo.mp4", 18)):
    ref_ss = 18 if "18-30" in label else 0
    m, per = vmaf(f, ss, 12, ref_ss)
    print(f"{label:22s} VMAF {m}  per second {per}")
print("sizes kB:", {p.name: p.stat().st_size//1000 for p in S.glob('*.mp4')})
