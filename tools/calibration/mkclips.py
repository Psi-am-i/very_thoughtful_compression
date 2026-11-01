import json, subprocess, os
T='/Volumes/RAID/TV/'
SRC = {
 'Shadows':   'What We Do in the Shadows (2019) {tvdb-358211}/Season 01/What We Do in the Shadows (2019) - S01E01 - Pilot [WEBDL-1080p][EAC3 5.1][h264]-playWEB.mp4',
 'PandP':     'Pride and Prejudice (1995)/Season 01/Pride and Prejudice (1995) - S01E01 - Episode 1 [HDTV-1080p][AC3 2.0][x264].mp4',
 'Moscow':    'A Gentleman in Moscow/Season 01/A Gentleman in Moscow (2024) - S01E01 - A Master of Circumstance [WEBDL-1080p][EAC3 5.1][h264]-FLUX copy.mp4',
 'Curb':      'Curb Your Enthusiasm/Season 01/Curb Your Enthusiasm (2000) - S01E01 - The Pants Tent [WEBDL-1080p][AC3 2.0][h264]-ELEVATE.mp4',
 'ObiWan':    'Obi-Wan Kenobi/Season 01/Obi-Wan Kenobi (2022) - S01E01 - Part I [WEBDL-1080p][EAC3 Atmos 5.1][h264]-KOGi.mp4',   # deleted from the library (Simon, 2 Nov 2026): no source
 'XMen97':    "X-Men '97 (2024) {tvdb-412432}/Season 01/X-Men '97 (2024) - S01E01 - To Me My X-Men [WEBDL-1080p][EAC3 5.1][h264]-TURG.mp4",   # VTC remuxed it to MP4 on 31 Oct (stream copy: same video)
 'Rehearsal': 'The Rehearsal/Season 01/The Rehearsal (2022) - S01E01 - Orange Juice No Pulp [WEBDL-1080p][EAC3 5.1][h264]-NTb.mp4',
 'RedDwarf':  'Red Dwarf/Season 03/Red Dwarf (1988) - S03E01 - Backwards [Bluray-1080p][DTS 2.0][x264]-latency.mp4',   # every Red Dwarf episode was re-encoded by VTC 1.7.2 on 30 Oct (delete original): no source
 'TwinPeaks': 'Twin Peaks/Season 01/twin.peaks.s01e01.1080p.bluray.x264-reward.mkv',   # grainy Blu-ray in Red Dwarf's place (Simon, 2 Nov 2026); 1440x1080
 'Westworld': 'Westworld/Season 04/Westworld (2016) - S04E06 - Fidelity [WEBDL-1080p][AC3 5.1][x264]-KOGi.mp4',   # in Obi-Wan's place (Simon, 2 Nov 2026)
 'BlackMirror': 'Black Mirror/Season 07/Black Mirror (2011) - S07E03 - Hotel Reverie [WEBDL-1080p][EAC3 Atmos 5.1][x264]-APEX.mp4',   # 25 fps, partly black and white (Simon, 2 Nov 2026)
 'Curb9': 'Curb Your Enthusiasm/Season 09/Curb Your Enthusiasm (2000) - S09E01 - Foisted! [WEBDL-1080p][EAC3 5.1][h264]-FUZEER.mp4',   # VTC 1.7.2 remux, stream copy (Simon, 2 Nov 2026)
}
# TEST-PLAN C9: the 720p set (chosen 2 Nov 2026 for different content; all original
# H.264 at the time, checked for VTC tags). Copies of every source are kept under
# /Volumes/RAID/VTC-reference/originals/, which VTC never scans.
SRC_720 = {
 'Wire720':     'The Wire/Season 01/The Wire (2002) - S01E01 - The Target [Bluray-720p][DTS 5.1][x264]-REWARD.mp4',
 'CloneWars720': 'Star Wars The Clone Wars/Season 01/Star Wars - The Clone Wars (2008) - S01E01 - Ambush [HDTV-720p][AAC 2.0][x264].mp4',
 'PlanetEarth720': 'Planet Earth II/Season 01/Planet Earth II (2016) - S01E01 - Islands [HDTV-720p][AAC 2.0][x264].mp4',
 'Farm720':     "Clarksons Farm/Season 01/Clarkson's Farm (2021) - S01E01 - Tractoring [WEBRip-720p][AAC 2.0][x264]-GalaxyTV.mp4",
 'Halt720':     'Halt and Catch Fire/Season 01/Halt and Catch Fire (2014) - S01E01 - I O [WEBDL-720p][AC3 5.1][h264]-ABH.mp4',
}
for name, rel in SRC.items():
    p = T + rel
    if not os.path.exists(p):
        print('MISSING', name); continue
    d = json.loads(subprocess.run(['ffprobe','-v','quiet','-print_format','json','-show_format',p],
                                  capture_output=True,text=True).stdout)
    dur = float(d['format']['duration'])
    ss = round(dur*0.40)
    out = f'clips/{name}.mp4'
    r = subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-y','-ss',str(ss),'-t','30',
                        '-i',p,'-map','0:v:0','-map_chapters','-1','-dn','-an','-sn','-c','copy',out],
                       capture_output=True,text=True)
    if r.returncode: print('FAIL',name,r.stderr[:200]); continue
    print(f'{name:10s} ss={ss:5d}s -> {os.path.getsize(out)/1e6:7.1f} MB')
