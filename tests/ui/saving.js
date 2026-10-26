// SAVING: the Custom option reveals a percentage box, writes ADV.savingCustom (which
// the engine reads for answer 3), explains the kept-at margin, and the recap names
// the number the way the presets do.
const fs=require('fs'); const {JSDOM}=require('jsdom');
const dom=new JSDOM(fs.readFileSync(require('path').join(__dirname,'..','..','vtc','vtc_app_v3.html'),'utf8'),
 {runScripts:'dangerously',pretendToBeVisual:true,url:'http://127.0.0.1/x.html',
  beforeParse(w){w.matchMedia=(q)=>({matches:/prefers-reduced-motion/.test(String(q)),addListener(){},removeListener(){},addEventListener(){},removeEventListener(){}});
   w.HTMLMediaElement.prototype.play=()=>Promise.resolve();w.HTMLMediaElement.prototype.pause=()=>{};w.HTMLMediaElement.prototype.load=()=>{};}});
const w=dom.window, out=[];
const ck=(n,g,e)=>out.push({ok:JSON.stringify(g)===JSON.stringify(e),n,g,e});
setTimeout(()=>{
  const d=w.document, $=s=>d.querySelector(s);
  const M=w.eval('M');
  const SV=M.findIndex(q=>q.id==='saving');
  const opts=M[SV].opts;
  ck('Custom is the fourth saving option', [opts.length, opts[3].preset], [4, 'custom']);
  ck('it has its own glyph', typeof w.eval('GLYPH').saving[3], 'function');

  w.eval(`step=${SV}; armed=1;`); w.render();
  ck('a preset shows no box', $('#saving-extra').hidden, true);

  w.eval(`step=${SV}; armed=3;`); w.render();
  ck('Custom shows the box', !!$('#sv-custom') && !$('#saving-extra').hidden, true);
  ck('empty box explains the 25% default', /Empty means 25%/.test($('#sv-hint').textContent), true);

  const inp=$('#sv-custom');
  inp.value='30'; inp.dispatchEvent(new w.Event('input'));
  ck('typing sets ADV.savingCustom', w.eval('ADV.savingCustom'), 30);
  ck('the hint gives the kept-at figure', /at least 27%/.test($('#sv-hint').textContent), true);
  inp.value='150'; inp.dispatchEvent(new w.Event('input'));
  ck('clamped to 90%', w.eval('ADV.savingCustom'), 90);
  inp.value=''; inp.dispatchEvent(new w.Event('input'));
  ck('cleared means empty', w.eval('ADV.savingCustom'), '');

  // The recap names the custom number.
  w.eval('ADV.savingCustom=18;');
  w.eval(`for(const q of M) if(answers[q.id]===undefined) answers[q.id]=0; answers.saving=3; SRC={k:'/x/Lib',tb:1,files:1};`);
  try { w.openConfirm(); } catch(e) {}
  const row=[...d.querySelectorAll('#recap .recap-row')].find(r=>/SAVING/.test(r.textContent));
  ck('recap shows the custom bar', row ? /Must be 18% smaller/.test(row.textContent) : 'no row', true);
  process.stdout.write(JSON.stringify(out)); process.exit(0);
}, 1200);
