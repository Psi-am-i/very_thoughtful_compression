// Several files are in flight at once whenever jobs>1. This drives the real
// progress modal with three concurrent workers and checks none of them is lost.
const fs=require('fs'); const {JSDOM}=require('jsdom');
const dom=new JSDOM(fs.readFileSync(require('path').join(__dirname,'..','..','vtc','vtc_app_v3.html'),'utf8'),
 {runScripts:'dangerously',pretendToBeVisual:true,url:'http://127.0.0.1/x.html',
  beforeParse(w){w.matchMedia=()=>({matches:false,addListener(){},removeListener(){},addEventListener(){},removeEventListener(){}});
   w.HTMLMediaElement.prototype.play=()=>Promise.resolve();w.HTMLMediaElement.prototype.pause=()=>{};w.HTMLMediaElement.prototype.load=()=>{};}});
const w=dom.window; const out=[];
const ck=(n,g,e)=>out.push({ok:JSON.stringify(g)===JSON.stringify(e),n,g,e});
setTimeout(()=>{
  const d=w.document, $=s=>d.querySelector(s);
  // a run of 4 work files, 3 encoding at once (jobs=3)
  w.pgStart(4, 600, ['a.mkv','b.mkv','c.mkv','d.mkv']);
  w.pgFile('a.mkv', 0.10, {});
  w.pgFile('b.mkv', 0.40, {});
  w.pgFile('c.mkv', 0.75, {});
  const rows=[...d.querySelectorAll('#pg-recent .pg-r')];
  const proc=rows.filter(r=>/processing/.test(r.textContent)).map(r=>r.querySelector('span').textContent);
  ck('all three in-flight files show as processing', proc.sort(), ['a.mkv','b.mkv','c.mkv']);
  ck('each row carries its own percentage',
     rows.filter(r=>/processing · \d+%/.test(r.textContent)).length, 3);
  // Each worker's encoder numbers land on its OWN row. There used to be one shared
  // line above the list, which two workers overwrote in turn every frame.
  w.pgFile('a.mkv', 0.12, {fps:'108', bitrate:'8000', speed:'3.6x'});
  w.pgFile('c.mkv', 0.80, {fps:'41', bitrate:'2500', speed:'1.4x'});
  const rowOf=n=>[...d.querySelectorAll('#pg-recent .pg-r')].find(r=>r.querySelector('span').textContent===n);
  const statsOf=n=>{ const s=rowOf(n).querySelector('.pg-r-s'); return s ? s.textContent : ''; };
  ck('a.mkv row shows its own numbers', statsOf('a.mkv'), '108 fps · 8.0 Mbps · 3.6×');
  ck('c.mkv row shows its own numbers', statsOf('c.mkv'), '41 fps · 2.5 Mbps · 1.4×');
  ck('a row updates its percentage in place', /processing · 12%/.test(rowOf('a.mkv').textContent), true);
  // ffmpeg follows every out_time line with a `progress=` line, which arrives as a
  // null frac. It used to reset the row to 0% (25 Oct: four rows all at "0%").
  w.pgFile('a.mkv', null, {fps:'110', bitrate:'8000', speed:'3.7x'});
  ck('a stats-only frame keeps the percentage', /processing · 12%/.test(rowOf('a.mkv').textContent), true);
  ck('the shared single-file line is gone', !!$('#pg-stats') || !!$('#pg-cur-n'), false);
  // one finishes: it leaves the flight, the others stay
  w.pgDone1({f:'b.mkv', t:'ok'});
  const rows2=[...d.querySelectorAll('#pg-recent .pg-r')];
  const proc2=rows2.filter(r=>/processing/.test(r.textContent)).map(r=>r.querySelector('span').textContent);
  ck('a finished file leaves the flight', proc2.sort(), ['a.mkv','c.mkv']);
  ck('...and is marked done', /done/.test(rows2.find(r=>/b\.mkv/.test(r.textContent)).textContent), true);
  ck('progress counts the work cohort', $('#pg-done').textContent+' of '+$('#pg-total').textContent, '1 of 4');

  // After the encode, the copy onto the destination reports on the same row.
  w.pgFile('c.mkv', 1, {});
  w.pgFile('c.mkv', 0.4, {phase:'copy', to:'/Volumes/Beast 8TB'});
  ck('the copy back shows on the row', /copying to Beast 8TB · 40%/.test(rowOf('c.mkv').textContent), true);
  ck('...without pulling the encode figure back', w.eval("PG.flight['c.mkv']"), 1);
  // Reported from a real run: a `converted/` folder beside the originals puts the
  // SAME filename in the queue twice. Keying in-flight by name lit up every copy,
  // so one encoding file showed as two rows both saying "processing".
  const dup=['a.mkv','dup.mkv','b.mkv','dup.mkv','c.mkv'];
  w.pgStart(dup.length, 600, dup);
  w.pgFile('dup.mkv', 0.2, {});
  const procRows=[...d.querySelectorAll('#pg-recent .pg-r')].filter(r=>/processing/.test(r.textContent));
  ck('a duplicated filename shows ONE processing row', procRows.length, 1);
  process.stdout.write(JSON.stringify(out)); process.exit(0);
}, 1200);
