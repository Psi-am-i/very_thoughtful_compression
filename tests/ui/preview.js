// PREVIEWS: they start as the run will encode (codec + encoder follow the walkthrough
// until the user changes them), mark tiers the run would leave alone on this file,
// and say outright when no tier can differ from the source.
const fs=require('fs'); const {JSDOM}=require('jsdom');
const dom=new JSDOM(fs.readFileSync(require('path').join(__dirname,'..','..','vtc','vtc_app_v3.html'),'utf8'),
 {runScripts:'dangerously',pretendToBeVisual:true,url:'http://127.0.0.1/x.html',
  beforeParse(w){w.matchMedia=(q)=>({matches:/prefers-reduced-motion/.test(String(q)),addListener(){},removeListener(){},addEventListener(){},removeEventListener(){}});
   w.HTMLMediaElement.prototype.play=()=>Promise.resolve();w.HTMLMediaElement.prototype.pause=()=>{};w.HTMLMediaElement.prototype.load=()=>{};}});
const w=dom.window, out=[];
const ck=(n,g,e)=>out.push({ok:JSON.stringify(g)===JSON.stringify(e),n,g,e});
setTimeout(()=>{
  const d=w.document, $=s=>d.querySelector(s);
  const regen=[]; w.__vtcRegenPreviews=(c,p,e)=>regen.push([c,e]);
  w.eval("SRC={k:'/x/Lib',tb:1,files:1};");
  const commit=(id,oi)=>{ const i=w.eval('M').findIndex(q=>q.id===id);
    w.eval(`step=${i}; armed=${oi};`); w.render(); $('#commit').dispatchEvent(new w.MouseEvent('click',{bubbles:true})); };
  commit('codec',0);
  ck('choosing H.264 makes the previews H.264', w.eval('pvCodec'), 'h264');
  ck('...and regenerates them', regen.slice(-1)[0], ['h264','hw']);
  commit('encoder',1);
  ck('choosing software makes the previews software', w.eval('pvEnc'), 'sw');
  ck('the note says it follows the run', /as the run is set/.test($('#pv-follow').textContent), true);
  // the user overrides the codec: the run no longer drives it
  $('#pv-codec button[data-c="h265"]').click();
  ck('a manual codec pick sticks', w.eval('pvCodec'), 'h265');
  commit('codec',0);
  ck('...even when the codec step is answered again', w.eval('pvCodec'), 'h265');
  ck('the note says it is your choice', /your choice/.test($('#pv-follow').textContent), true);
  w.eval('resetAll()');
  ck('start over hands the previews back to the run', w.eval('PV.codecPicked'), false);

  // Panels are never dimmed. Sizes and tags come from the engine with each panel
  // (fullBytes = predict_output_bytes, runs = decide(), aboveSource = target ≥ source).
  w.__vtcPreviewStart({w:1920,h:1040,n:6,codec:'H.264',fps:23.976,srcSize:8.22e9,srcBpp:0.176,dur:6587,seg:5,name:'splash.mkv'});
  const P=[['Source',0.176,null],['OK',0.0965,{fullBytes:5.10e9,runs:true,aboveSource:false}],
           ['Good',0.1286,{fullBytes:6.35e9,runs:true,aboveSource:false}],
           ['Excellent',0.1688,{fullBytes:7.94e9,runs:false,aboveSource:false}],
           ['Stellar',0.209,{fullBytes:9.53e9,runs:false,aboveSource:true}],
           ['Insane',0.2492,{fullBytes:11.1e9,runs:false,aboveSource:true}]];
  P.forEach(([l,b,x],i)=>w.__vtcPreviewPanel(Object.assign({i,key:l.toLowerCase(),label:l,codec:'H.264',bytes:3e6,bpp:b,url:'about:blank'}, x||{})));
  const meta=i=>d.querySelector(`#grid .cell-m[data-mrow="${i}"]`).textContent;
  ck('no panel is dimmed', d.querySelectorAll('#grid .cell.alone').length, 0);
  ck('the size is the engine prediction, not the clip scaled up', /5\.10 GB/.test(meta('1')), true);
  ck('a real saving reads as a size reduction', /38% size reduction/.test(meta('1')), true);
  ck('...with no tag', /wasteful|little to no/.test(meta('1')), false);
  ck('a tier the run would not re-encode is similar to source', /similar to source · little to no savings/.test(meta('3')), true);
  ck('...and still states its size reduction', /3% size reduction/.test(meta('3')), true);
  ck('a tier above the source density is wasteful for it', /wasteful for this source/.test(meta('4')), true);
  ck('...and says how much larger', /16% larger/.test(meta('4')), true);
  ck('the old words are gone', /left alone|above source/i.test(d.querySelector('#grid').textContent), false);
  process.stdout.write(JSON.stringify(out)); process.exit(0);
}, 1200);
