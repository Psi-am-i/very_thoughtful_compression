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

  // left-alone tiers (Uncut Gems: 0.057 BPP source, every tier above it)
  w.eval("answers.saving=1; answers.quality=2;");
  w.__vtcPreviewStart({w:1920,h:1040,n:6,codec:'H.264',fps:23.976,srcSize:3.2e9,srcBpp:0.057,dur:8100,seg:5,name:'gems.mkv'});
  [['Source',0.057],['OK',0.0965],['Good',0.1286],['Excellent',0.1688],['Stellar',0.209],['Insane',0.2492]]
    .forEach(([l,b],i)=>w.__vtcPreviewPanel({i,key:l.toLowerCase(),label:l,codec:'H.264',bytes:2e6,bpp:b,url:'about:blank'}));
  ck('every tier is marked', d.querySelectorAll('#grid .cell.alone').length, 5);
  ck('the note says the previews cannot differ', /cannot show a difference/.test($('#prev-note').textContent), true);
  ck('the deck pairs Source with the run\'s tier', [w.eval("$('#cmp-a-sel').value"), w.eval("$('#cmp-b-sel').value")], ['0','3']);
  // a fat source: only tiers near it are left alone
  w.__vtcPreviewStart({w:1920,h:1040,n:6,codec:'H.264',fps:23.976,srcSize:9e9,srcBpp:0.2,dur:8100,seg:5,name:'fat.mkv'});
  [['Source',0.2],['OK',0.0965],['Good',0.1286],['Excellent',0.1688],['Stellar',0.209],['Insane',0.2492]]
    .forEach(([l,b],i)=>w.__vtcPreviewPanel({i,key:l.toLowerCase(),label:l,codec:'H.264',bytes:2e6,bpp:b,url:'about:blank'}));
  ck('only the tiers the run would skip are marked',
     [...d.querySelectorAll('#grid .cell.alone')].map(c=>c.dataset.i), ['3','4','5']);
  ck('...and the note is not the all-identical warning', /cannot show a difference/.test($('#prev-note').textContent), false);
  process.stdout.write(JSON.stringify(out)); process.exit(0);
}, 1200);
