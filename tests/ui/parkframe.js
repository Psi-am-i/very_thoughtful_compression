// PAUSED panels must park on a frame's CENTRE, not its boundary. Measured 7 Dec:
// source frame 1 has PTS 0.0400 s, but a hardware tier's PTS drifts to 0.0400781 s
// on every 4th frame (VideoToolbox's 1/12800 s timescale) — so parking exactly ON
// a boundary (0.04, which PV_ANCHOR and the frame-step buttons both land on) showed
// source frame 1 while every tier still showed frame 0, and every re-encode read
// "softer/brighter" than source regardless of bitrate. pvSnapFrame fixes this by
// landing paused positions on (k+0.5)/fps instead.
const fs=require('fs'); const {JSDOM}=require('jsdom');
const dom=new JSDOM(fs.readFileSync(require('path').join(__dirname,'..','..','vtc','vtc_app_v3.html'),'utf8'),
 {runScripts:'dangerously',pretendToBeVisual:true,url:'http://127.0.0.1/x.html',
  beforeParse(w){w.matchMedia=(q)=>({matches:/prefers-reduced-motion/.test(String(q)),addListener(){},removeListener(){},addEventListener(){},removeEventListener(){}});
   w.HTMLMediaElement.prototype.play=()=>Promise.resolve();w.HTMLMediaElement.prototype.pause=()=>{};w.HTMLMediaElement.prototype.load=()=>{};}});
const w=dom.window, out=[];
const ck=(n,g,e)=>out.push({ok:JSON.stringify(g)===JSON.stringify(e),n,g,e});
setTimeout(()=>{
  const d=w.document, $=s=>d.querySelector(s);
  // A fresh set of previews (2 panels: Source + one tier), fps 25 so 1 frame = 0.04s.
  w.__vtcPreviewStart({w:1920,h:1080,n:2,codec:'H.264',fps:25,srcSize:1e9,srcBpp:0.1,
                       dur:5,seg:5,name:'clip.mp4'});
  // Jsdom has no real media engine: readyState/currentTime are plain properties
  // that never advance on their own, and 'seeked' never fires. Drive the transport
  // math directly (pvSeek, the step buttons, pvPlay's pause branch) rather than via
  // canplay/pvPark's seek-and-wait nudge, which only a real decoder can complete.
  w.eval('PV.ready.add(0); PV.ready.add(1);');
  const times=()=>[...d.querySelectorAll('#grid video')].map(v=>v.currentTime);

  ck('a fresh set of previews parks on the frame CENTRE (0.06), not PV_ANCHOR (0.04)',
     w.eval('PV.pos'), 0.06);

  w.eval('pvSeek(0.04)');
  ck('parking at a frame BOUNDARY (0.04) snaps every panel to its CENTRE (0.06)',
     times(), [0.06, 0.06]);

  $('#next').onclick();
  ck('stepping one frame from a centre lands on the NEXT centre (0.10), not a half-step',
     times(), [0.1, 0.1]);

  $('#prev').onclick();
  ck('...and a step back lands back on 0.06', times(), [0.06, 0.06]);

  // The pause branch re-syncs from the leader's own currentTime, not from PV.pos —
  // so it needs its own snap. Simulate having played to an arbitrary mid-frame time.
  $('#play').onclick();                          // false -> true: starts playing
  d.querySelectorAll('#grid video').forEach(v => v.currentTime = 0.083);
  $('#play').onclick();                          // true -> false: the pause branch
  ck('pausing mid-frame (0.083) snaps to that frame\'s centre (0.10)',
     w.eval('PV.pos'), 0.1);
  ck('...and every panel together', times(), [0.1, 0.1]);

  // fps unknown (0): behaviour must be unchanged (no snap at all).
  w.eval('PV.fps=0;');
  w.eval('pvSeek(0.04)');
  ck('fps unknown: no snap, old behaviour (parks exactly where asked)',
     times(), [0.04, 0.04]);

  process.stdout.write(JSON.stringify(out)); process.exit(0);
}, 1200);
