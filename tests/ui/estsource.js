// Where an hours figure came from, and how honestly it says so.
//
// The app can price a night of encoding from four different sources, and they are
// not equally solid: a real run of the library, a benchmark of this machine, a
// five-second preview clip, or nothing at all. Quoting "about 46 hours" off a
// five-second clip in the same breath as a measured one would make a guess look
// like a measurement, at exactly the moment someone decides whether to commit a
// night to it. So the wording changes with the source, and the weak one says so.
const fs=require('fs'); const {JSDOM}=require('jsdom');
const dom=new JSDOM(fs.readFileSync(require('path').join(__dirname,'..','..','vtc','vtc_app_v3.html'),'utf8'),
 {runScripts:'dangerously',pretendToBeVisual:true,url:'http://127.0.0.1/x.html',
  beforeParse(w){w.matchMedia=(q)=>({matches:/prefers-reduced-motion/.test(String(q)),addListener(){},removeListener(){},addEventListener(){},removeEventListener(){}});
   w.HTMLMediaElement.prototype.play=()=>Promise.resolve();w.HTMLMediaElement.prototype.pause=()=>{};w.HTMLMediaElement.prototype.load=()=>{};}});
const w=dom.window, out=[];
const ck=(n,g,e)=>out.push({ok:JSON.stringify(g)===JSON.stringify(e),n,g,e});
setTimeout(async ()=>{
  const d=w.document;
  w.eval("ADV.reencodeModern=true;");
  const say = async (src, hours) => {
    await w.openModern(true);
    w.eval(`MR.data.rate_from=${JSON.stringify(src)}; MR.data.hours=${hours}; mrLead();`);
    return d.querySelector('#modern-sheet').textContent.replace(/\s+/g,' ');
  };

  let t = await say('your last run', 46.2);
  ck('a real run is named as such', /based on your last run/.test(t), true);
  ck('...and is not hedged as approximate', /approximate/i.test(t), false);

  t = await say('your benchmark', 46.2);
  ck('a benchmark says it benchmarked THIS MACHINE',
     /based on benchmarking this machine/.test(t), true);
  ck('...and "your benchmark" is not left as a bare label',
     /based on your benchmark/.test(t), false);
  ck('...and is not hedged either', /approximate/i.test(t), false);

  t = await say('a sample encode', 46.2);
  ck('a five-second clip is called approximate', /Treat that as approximate/.test(t), true);
  ck('...says the machine has not been benchmarked',
     /has not been benchmarked/.test(t), true);
  ck('...and points at where to fix that',
     /Settings . This machine/.test(t), true);
  ck('...and does NOT dress it up as "based on" a measurement',
     /based on a sample encode/.test(t), false);

  t = await say('', null);
  ck('with nothing measured it refuses to give a number',
     /can't put a number on it yet/.test(t), true);
  ck('...and still says the shape of the job', /hours per file, not minutes/.test(t), true);

  // ── Confirm: free space against the largest output (status item 3)
  const sp = o => w.eval(`confirmSpaceLine(${JSON.stringify(o)})`);
  const GB = 1e9;
  const roomy = sp({dest_volume:'/Volumes/Beast 8TB', dest_free:400*GB, scratch_free:200*GB,
                    need_max:12*GB, need_name:'Big.mkv'});
  ck('a destination with room names its free space and the largest need',
     /Beast 8TB<\/b> has <b>[^<]+<\/b> free; the largest file needs about/.test(roomy), true);
  ck('...and is not flagged', /short|Not enough room/.test(roomy), false);
  const full = sp({dest_volume:'/Volumes/Beast 8TB', dest_free:0.16*GB, scratch_free:200*GB,
                   need_max:3.3*GB, need_name:'Splash <1984>.mkv'});
  ck('a full destination says so before Start, naming the file',
     /Not enough room on Beast 8TB<\/b> for Splash &lt;1984>.mkv/.test(full), true);
  ck('...and says the run pauses rather than fails', /will pause at that file/.test(full), true);
  ck('a local run with a full Mac names this Mac',
     /Not enough room on this Mac<\/b>/.test(sp({dest_volume:'local', dest_free:1*GB, scratch_free:1*GB,
                                             need_max:5*GB, need_name:'x.mp4'})), true);
  ck('no measurement, no line', sp(null), '');

  // ── Report: a software result kept for review (Simon, 28 Oct)
  w.eval(`RUN={rows:[{f:'Splash.mkv', path:'/M/Splash.mkv', t:'fail', sev:'note', problem:true,
      review:true, noTrash:true, d:'your call · 20% smaller', detail:'kept beside the original'},
    {f:'Other.mkv', path:'/M/Other.mkv', t:'ok', d:'5 → 3 GB'}], done:1, skip:0, fail:1, tb:0, mins:1}; rTab='fail';`);
  let asked=null; w.__vtcReview=(p,k)=>{ asked=[p,k]; return Promise.resolve({ok:true, keep:k}); };
  w.__vtcTrash=()=>{};
  w.eval('drawReport()');
  const rl = () => w.document.querySelector('#r-list');
  ck('a kept result offers Keep new and Keep original',
     [...rl().querySelectorAll('.r-rbtn')].map(b=>b.textContent), ['Keep new','Keep original']);
  ck('...and never the Trash button (it would bin the original)', rl().querySelectorAll('.r-tbtn').length, 0);
  ck('...labelled your call', /your call/.test(rl().textContent), true);
  ck('the report says where the originals and copies are',
     /every original is still in its usual place/.test(w.document.querySelector('#r-review-note').textContent), true);
  rl().querySelector('.r-rbtn[data-keep="new"]').click();
  await new Promise(r=>setTimeout(r,30));
  ck('Keep new asks the engine for that file', asked, ['/M/Splash.mkv','new']);
  ck('...and the row moves to Success', [w.eval('RUN.done'), w.eval('RUN.fail')], [2,0]);
  ck('...and with nothing left to decide the note goes', w.document.querySelector('#r-review-note').hidden, true);

  // ── the AUDIO step (Simon, 28 Oct): three cumulative choices, the stereo toggle,
  //    and the engine's audio table once measured
  const ai = w.eval("M.findIndex(q=>q.id==='audio')");
  ck('there is an AUDIO step after FRAME SIZE', [ai, w.eval(`M[${ai-1}].id`)], [ai, 'resize']);
  ck('...with the three choices in order', w.eval(`M[${ai}].opts.map(o=>o.k)`),
     ['Passthrough all audio','Convert lossless audio','Convert high-bitrate audio']);
  ck('...and Convert lossless is tagged the default', w.eval(`M[${ai}].opts[1].tag`), 'Default');
  w.__vtcLastEst = {audio_files:2, audio_saved_bytes:1.5e9,
    audio_table:[{codec:'DTS', files:153, bytes:1.22e12, audio_bytes:1.93e11, converted:153, kept:0},
                 {codec:'AAC', files:525, bytes:1.32e12, audio_bytes:1.09e11, converted:0, kept:525}]};
  w.eval(`step=${ai}; armed=null; render();`);
  const ax = w.document.querySelector('#audio-extra');
  ck('the step shows the stereo-track switch, off by default',
     [!!ax.querySelector('#au-stereo[role="switch"]'), ax.querySelector('#au-stereo').classList.contains('on')], [true,false]);
  ck('...with Simon\'s label', /Add Stereo Track that plays on all devices if one does not exist/.test(ax.textContent), true);
  ck('...and the engine summary, DTS converted, AAC kept',
     /converts DTS in 153 files; AAC is kept\./.test(ax.textContent), true);
  ck('...and the audio-only count', /2 files whose picture is already at your tier/.test(ax.textContent), true);
  ax.querySelector('#au-stereo').click();
  ck('switching it on sets the Advanced key the engine reads', w.eval('ADV.audioAddStereo'), true);
  ck('...and the switch shows on', w.document.querySelector('#au-stereo').classList.contains('on'), true);
  // Every step needs an icon per choice and a texture recipe, or Confirm throws
  // (30 Oct: the new AUDIO step had neither and its Confirm did nothing).
  ck('every step has a glyph per choice and a texture',
     w.eval("M.filter(q=>!q.readout).every(q=>GLYPH[q.id] && GLYPH[q.id].length>=q.opts.filter(o=>!o.disabled).length && typeof TEX[q.id]==='function')"), true);
  w.eval(`step=${ai}; armed=1; render();`);
  w.document.querySelector('#commit').click();
  await new Promise(r=>setTimeout(r,1500));
  ck('Confirm on AUDIO records the answer', w.eval('answers.audio'), 1);

  process.stdout.write(JSON.stringify(out)); process.exit(0);
}, 1200);
