// "Start when measured": armed while the folder is still being measured, the run
// starts by itself once it is — and never when measuring finds nothing to do.
const fs=require('fs'); const {JSDOM}=require('jsdom');
const dom=new JSDOM(fs.readFileSync(require('path').join(__dirname,'..','..','vtc','vtc_app_v3.html'),'utf8'),
 {runScripts:'dangerously',pretendToBeVisual:true,url:'http://127.0.0.1/x.html',
  beforeParse(w){w.matchMedia=()=>({matches:false,addListener(){},removeListener(){},addEventListener(){},removeEventListener(){}});
   w.HTMLMediaElement.prototype.play=()=>Promise.resolve();w.HTMLMediaElement.prototype.pause=()=>{};w.HTMLMediaElement.prototype.load=()=>{};}});
const w=dom.window; const out=[];
const ck=(n,g,e)=>out.push({ok:JSON.stringify(g)===JSON.stringify(e),n,g,e});
const wait=ms=>new Promise(r=>setTimeout(r,ms));
const measured={measured:true,work_files:12,work_bytes:5e10,work_out_bytes:3e10,work_saved_bytes:2e10,work_saved_pct:40,skipped:100};
async function scenario(result){
  let calls=0, started=0;
  w.pywebview={api:{estimate:()=>Promise.resolve(++calls<3?{error:'probing',measured:false}:result)}};
  w.runNow=()=>{started++;};
  w.pickFolder(0);
  w.eval("M.forEach(q=>answers[q.id]=0)");
  w.openConfirm();
  const go=w.document.querySelector('#c-go');
  return {go, started:()=>started};
}
setTimeout(async ()=>{
  try{
    // 1. armed while measuring -> starts once measured
    let s=await scenario(measured);
    ck('while measuring the button offers to start when measured', [s.go.disabled, s.go.textContent], [false,'Start when measured']);
    s.go.click();
    ck('clicking arms it', s.go.textContent, 'Will start when measured · cancel');
    await wait(3000);
    ck('measured -> the run starts by itself', s.started(), 1);
    w.eval("shutSheet('#confirm-sheet')");
    // 2. not armed -> waits for Yes, start
    s=await scenario(measured);
    await wait(3000);
    ck('not armed -> nothing starts', s.started(), 0);
    ck('not armed -> plain Yes, start once measured', [s.go.disabled, s.go.textContent], [false,'Yes, start']);
    w.eval("shutSheet('#confirm-sheet')");
    // 3. armed, but nothing to re-encode -> does not start
    s=await scenario(Object.assign({}, measured, {work_files:0}));
    s.go.click();
    await wait(3000);
    ck('armed but nothing to do -> not started', s.started(), 0);
    w.eval("shutSheet('#confirm-sheet')");
    // 4. armed then cancelled
    s=await scenario(measured);
    s.go.click(); s.go.click();
    await wait(3000);
    ck('armed then cancelled -> not started', s.started(), 0);
  }catch(e){ out.push({ok:false,n:'exception',g:String(e),e:''}); }
  process.stdout.write(JSON.stringify(out)); process.exit(0);
}, 1200);
