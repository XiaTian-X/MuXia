"""在同一离线文档内导航。进度由创作者显式导入导出，无浏览器存储依赖。"""

from html import escape

LABELS = {"board": "互动分镜", "cue": "录音提词", "watch": "看片审阅"}


def shell(data, modes):
    basis = data["basis"]
    suite = basis["mode"] == "desk"
    label = "离线审阅" if suite else LABELS[modes[0]]
    version = escape(basis["version"])
    meta = f'<span class="stamp">{basis["episode"]}　·　{version}</span>'
    top = '<div class="desk-bar"><div class="desk-tools">'
    if suite:
        top += '<button data-view="home" class="home-btn">首页</button>'
        names = {"board": "分镜", "cue": "提词", "watch": "看片"}
        top += ''.join(f'<button data-view="{k}">{names[k]}</button>' for k in modes)
        top += '<button id="deskBack" disabled>返回</button>'
    else:
        top += f'<b>{label}</b>'
    top += f'''</div>{meta}
<div class="desk-tools">
<span id="deskState" role="status"></span>
<button id="saveDesk" class="primary">保存进度</button>
<button id="loadDesk">载入进度</button>
<input id="deskFile" type="file" accept=".json,application/json" hidden>
<button id="undoDesk" hidden>恢复载入前</button>
</div></div>
<div id="deskHint" hidden role="status"></div>
<dialog id="importDialog" aria-labelledby="importTitle"><h2 id="importTitle">确认审阅进度</h2>
<p id="importSummary"></p><p id="importReason" class="warn"></p>
<details id="importDetails" hidden><summary>逐项比较本页意见与文件</summary><div id="importRows"></div></details>
<div class="row"><button id="cancelImport" autofocus>保留当前</button>
<button id="backupDesk">先下载当前进度</button>
<button id="applyImport" class="primary">载入这份进度</button></div></dialog>'''
    if not suite:
        return top
    shots, lines = data["shots"], data["lines"]
    cover = next((s["image"]["url"] for s in shots if s["image"]), None)
    blurb = {
        "board": f'{len(shots)} 镜，逐镜预演、批注和打印',
        "cue": f'{len(lines)} 段，跟读、循环与补录清单',
        "watch": ("双版对照" if data["secondary"] else "按时定位") + "、字幕与区间标记",
    }
    cards = "".join(f'<button class="desk-card" data-open="{k}"><small>0{i}</small>'
                    f'<span><strong>{LABELS[k]}</strong><span>{blurb[k]}</span></span>'
                    f'<small id="count-{k}"></small></button>' for i, k in enumerate(modes, 1))
    return top + f'''
<section id="page-home" hidden>
<div class="titleline"><div><small>幕夏　/　离线审阅</small><h1>{escape(data["title"])}</h1></div>
<div id="runningTime"></div></div>
<div class="desk-cards">{f'<img alt="本集首张参考图" src="{escape(cover)}">' if cover else ""}
<div>{cards}</div></div>
<div class="row continue"><button class="primary" id="deskResume" hidden>继续上次审阅</button>
<span class="muted">换页保留草稿。关闭前请保存进度，下次选择下载的 JSON 文件继续。</span></div>
</section>'''


CSS = """
:root{--accent:#066756;--wash:#eef4ef;--line:#d9dfd9}
body{background:#f8f7f1}
main{padding-top:12px;max-width:1320px}
.desk-bar,.desk-tools,.titleline,.desk-card{display:flex;align-items:center;gap:9px;flex-wrap:wrap}
.desk-bar,.titleline{justify-content:space-between}
.desk-bar{border-bottom:1px solid #dadccf;padding-bottom:11px;margin-bottom:15px}
.desk-bar button{font-size:14px;min-height:37px}
.desk-tools button[aria-current=page]{color:#fff;background:var(--ink);border-color:var(--ink)}
.stamp,#deskState,#runningTime{color:var(--muted);font-size:14px;overflow-wrap:anywhere}
#deskState[data-dirty=yes]{color:#954015}
#deskHint,.continue{margin:12px 0;padding:10px 12px;border-radius:9px;background:#fff0d9;color:#773e0b}
.titleline{padding:25px 0 20px;align-items:end;overflow-wrap:anywhere}
.titleline small,.desk-card small:first-child{font-weight:700;color:#a14410;letter-spacing:.08em}
.titleline h1{margin:6px 0 0;font-size:clamp(26px,3vw,40px)}
.desk-cards{display:grid;grid-template-columns:minmax(0,1.55fr) minmax(360px,1fr);gap:28px;align-items:center}
.desk-cards>div{display:grid;gap:13px;grid-template-rows:repeat(3,1fr);align-self:stretch}
.desk-cards>div:only-child{grid-column:1/-1}
.desk-cards>img{width:100%;max-height:54vh;object-fit:contain;border-radius:14px;background:#102723}
button.desk-card{width:100%;text-align:left;display:flex;flex-wrap:nowrap;gap:16px;
 padding:18px 22px;border-radius:14px;border-color:var(--line);font-weight:400;background:#fffefa}
button.desk-card:hover{background:#f0f6ef}
.desk-card strong{display:block;font-size:21px;color:var(--ink)}
.desk-card span span,.desk-card small:last-child{font-size:14px;color:var(--muted)}
.desk-card small:last-child{margin-left:auto;min-width:3em;white-space:nowrap}
.continue{background:transparent;padding:9px 0;margin-top:18px}
dialog{color:var(--ink);border:1px solid var(--line);border-radius:14px;padding:22px;max-width:min(94vw,580px);overflow-wrap:anywhere}
dialog::backdrop{background:#10212577}dialog p{white-space:pre-line}
#importDetails{margin:0 0 14px}#importRows{max-height:32vh;overflow:auto}
#importRows p{white-space:pre-wrap;padding:8px 0;border-bottom:1px solid var(--line)}
@media(max-width:880px){
 .desk-cards{grid-template-columns:1fr;gap:14px}.desk-cards>img{max-height:38vh}
 .desk-cards>div{gap:8px}.stamp{font-size:12px}
 .desk-tools{gap:5px}.desk-bar{gap:6px;margin-bottom:8px;padding-bottom:8px}
 .desk-bar button{padding:5px 8px;font-size:13px;min-height:34px}
 button.desk-card{padding:11px 14px;gap:10px}.desk-card strong{font-size:17px}
 .titleline{padding:10px 0;gap:6px}#deskState{font-size:12px}
}
@media(max-width:680px){
 .desk-bar .stamp{order:3}.desk-bar>.desk-tools:nth-last-child(1){margin-left:auto}
 .desk-tools:first-child{width:100%}.desk-tools:first-child button{flex:auto}
 .desk-bar{display:grid;grid-template-columns:auto 1fr}.desk-tools:first-child{grid-column:1/-1}
 .desk-bar .stamp{grid-column:1;grid-row:2;max-width:28vw}
 .desk-bar>.desk-tools:last-child{grid-column:2;grid-row:2;justify-content:end}
}
@media(max-height:500px) and (orientation:landscape){
 main{padding-top:3px}.desk-bar{padding:0 0 4px;margin-bottom:4px}.desk-bar button{min-height:30px;padding:3px 6px}
}
@media screen and (min-height:560px){
 .desk-bar{position:sticky;top:0;z-index:9;background:#f8f7f1;padding:6px 0}
 main #cue:not(:fullscreen) #cueControls{top:var(--desk-height)}
 main #watch-dock{top:calc(var(--desk-height) + 3px)}
 html{scroll-padding-top:var(--desk-height)}
}
@media screen and (min-height:561px) and (min-width:801px){
 main .board-notes{top:calc(var(--desk-height) + 8px);max-height:calc(100vh - var(--desk-height) - 20px)}
}
@media print{.desk-tools,#deskHint,dialog,.continue{display:none!important}.desk-bar{display:block}}
"""

JS = r"""
const desk=(()=>{
 const parts=new Map(), labels={home:'首页',board:'分镜',cue:'提词',watch:'看片'};
 const suite=data.basis.mode==='desk', lastScroll={}, stack=[];
 let active='', latest='', dirty=false, undo=null, pending=null, epoch=0, hintTimer;
 function hint(message){
   const box=$('deskHint');
   box.hidden=false;box.textContent=message;
   clearTimeout(hintTimer);hintTimer=setTimeout(()=>{box.hidden=true},6000);
 }
 function counts(){
   let n=0;
   for(const [k,view] of parts){
     const total=view.count(); n+=total;
     if($('count-'+k))$('count-'+k).textContent=total?total+' 项':'';
   }
   $('deskState').dataset.dirty=dirty?'yes':'no';
   $('deskState').textContent=(n?n+' 项':'')+(dirty?' 待保存':'');
   if(suite){
     $('deskBack').disabled=!stack.length;
     $('deskResume').hidden=!latest;
     if(latest)$('deskResume').textContent='继续上次审阅 · '+labels[latest];
   }
 }
 function changed(){dirty=true;epoch++;counts()}
 function point(pos){
   const result={...pos};
   // 分镜代表帧保留小数毫秒，镜头入点则按毫秒取整。先对齐已选镜头，再查台词。
   const chosen=data.shots.find(x=>x.id===pos.shot);
   if(chosen&&Number.isFinite(result.ms))result.ms=Math.max(chosen.start_ms,result.ms);
   let l=data.lines.find(x=>x.id===pos.line);
   if(!l && Number.isFinite(result.ms))l=data.lines.find(x=>
     (!chosen||x.shot===chosen.id)&&x.start_ms<=result.ms && result.ms<x.end_ms);
   const shot=chosen||data.shots.find(x=>x.id===l?.shot)||
      data.shots.find(x=>x.start_ms<=result.ms&&result.ms<x.end_ms);
   if(shot)result.shot=shot.id;
   if(l)result.line=l.id;
   if(!Number.isFinite(result.ms))result.ms=l?.start_ms??shot?.start_ms;
   if(l && result.ms===l.start_ms)result.ms=lineLanding(result.ms);
   return result;
 }
 function display(to,pos,top){
   if(!parts.has(to)&&!(suite&&to==='home'))return;
   active=to;
   $('deskHint').hidden=true;
   if(parts.has(to))latest=to;
   for(const panel of document.querySelectorAll('[data-pane]'))panel.hidden=panel.dataset.pane!==to;
   if(suite)$('page-home').hidden=to!=='home';
   for(const button of document.querySelectorAll('[data-view]')){
     if(button.dataset.view===to)button.setAttribute('aria-current','page');
     else button.removeAttribute('aria-current');
   }
   if(suite&&pos&&parts.has(to)){
     const target=point(pos);
     if(to==='cue' && !target.line && target.shot){
       target.line=data.lines.find(l=>l.shot===target.shot)?.id;
     }
     if((to==='cue'&&!target.line)||(to==='board'&&!target.shot)||(to==='watch'&&!Number.isFinite(target.ms))){
       hint('当前位置没有可靠的对应项，已保留该页原位置。');
     }else parts.get(to).jump(target);
   }
   if(suite)history.replaceState(null,'','#'+to);
   counts();
   window.scrollTo(0,top||0);
 }
 function remember(){
   parts.get(active)?.stop();
   lastScroll[active]=window.scrollY;
 }
 function go(to,pos){
   if(!suite||to===active||(!parts.has(to)&&to!=='home'))return;
   remember();
   stack.push({view:active,top:window.scrollY});
   if(stack.length>30)stack.shift();
   display(to,pos,pos?0:lastScroll[to]);
 }
 function snapshot(){
   lastScroll[active]=window.scrollY;
   const states={};
   for(const [k,view] of parts)states[k]=view.save();
   return JSON.parse(JSON.stringify({schema:1,basis:data.basis,view:active,latest,states,scroll:lastScroll}));
 }
 function save(){
   parts.get(active)?.stop();
   const file=snapshot();
   if(!download('审阅进度.json',file))return;
   dirty=false;counts();hint('已请求下载进度，请在下载目录确认文件后再关闭。');
 }
 function same(a,b){
   if(a===b)return true;
   if(!a||!b||typeof a!=='object'||typeof b!=='object'||Array.isArray(a)!==Array.isArray(b))return false;
   return Object.keys(a).length===Object.keys(b).length &&
     Object.keys(a).every(k=>Object.hasOwn(b,k)&&same(a[k],b[k]));
 }
 function overview(states){
   const b=states.board,c=states.cue,w=states.watch;
   return [b&&('分镜 '+b.shot+' · '+b.notes.length+' 条批注，'+b.drafts.length+' 份草稿'),
     c&&('提词 '+c.line+' · '+c.marks.length+' 条个人标记'),
     w&&('看片 '+(w.active?'B':'A')+' '+time(w.panes[w.active].ms)+' · '+w.marks.length+' 条标记'+(w.draft?'，有草稿':''))].filter(Boolean).join('\n');
 }
 function differences(current,incoming){
   function rows(s){
     const found=new Map();
     function add(id,description){
       const list=found.get(id)||[];
       list.push(description);found.set(id,list);
     }
     const b=s.board,c=s.cue,w=s.watch;
     for(const note of [...b?.notes||[],...b?.drafts||[]]){
       const kind=Object.hasOwn(note,'question')?'草稿':'已记';
       add(note.object+' · '+note.field,[kind,note.value,note.comment].filter(Boolean).join(' / '));
     }
     for(const m of c?.marks||[])add('提词 '+m.line,m.status);
     for(const m of [...w?.marks||[],w?.draft].filter(Boolean)){
       const label=(m.index?'B ':'A ')+time(m.ms)+(m.end_ms?' – '+time(m.end_ms):'');
       add(label,[m===w.draft?'草稿':'已记',m.label,m.rect?'避让区 '+JSON.stringify(m.rect):''].filter(Boolean).join(' / '));
     }
     return found;
   }
   const a=rows(current),b=rows(incoming),items=$('importRows');
   items.replaceChildren();
   for(const k of new Set([...a.keys(),...b.keys()])){
     if(same(a.get(k),b.get(k)))continue;
     items.append(el('p',k+'\n当前　'+(a.get(k)?.join('、')||'无')+'\n文件　'+(b.get(k)?.join('、')||'无')));
   }
   $('importDetails').hidden=!items.childElementCount;
 }
 function compare(file){
   const b=data.basis, before=file?.basis;
   if(!before)throw Error('缺少审阅依据，请选完整的审阅进度文件。');
   const errors=[];
   for(const [key,title] of Object.entries({project_id:'作品',episode:'分集',episode_id:'分集身份',mode:'工具组合',version:'版次',sheet:'工单'})){
     if(b[key]!==before[key])errors.push(title+'不同');
   }
   const changed=Object.keys({...before.sources,...b.sources}).filter(k=>{
     const a=before.sources?.[k],z=b.sources[k];return a?.sha256!==z?.sha256||a?.path!==z?.path;
   });
   if(changed.length)errors.push('原件变化 · '+changed.slice(0,5).map(k=>b.sources[k]?.path||k).join('、'));
   if(b.selection_sha256!==before.selection_sha256)errors.push('时码、选取内容或版本依据改变');
   if(errors.length||!same(before,b))
     throw Error(errors.join('。')||'外置台词绑定或核对依据不同');
   const validPage=k=>parts.has(k)||(suite&&k==='home');
   if(file.schema!==1||!validPage(file.view)||!(file.latest===''||parts.has(file.latest))||
      !file.scroll||Object.entries(file.scroll).some(([k,v])=>!validPage(k)||!Number.isFinite(v)||v<0)||
      !file.states||Object.keys(file.states).length!==parts.size)throw Error('进度结构不完整，未更改当前工作。');
   for(const [k,view] of parts){
     try{view.validate(file.states[k])}
     catch(e){throw Error(labels[k]+'进度无法核对。'+e.message)}
   }
 }
 function restore(file){
   parts.get(active)?.stop();
   for(const [k,view] of parts)view.restore(file.states[k]);
   latest=file.latest;
   Object.assign(lastScroll,file.scroll);
   stack.length=0;
   display(file.view,null,file.scroll[file.view]);
 }
 function prompt(file){
   pending=null;
   $('importDetails').hidden=true;$('importDetails').open=false;
   $('applyImport').hidden=$('backupDesk').hidden=true;
   try{
     compare(file);
     const current=snapshot();
     differences(current.states,file.states);
     const diff=[...parts.keys()].filter(k=>!same(current.states[k],file.states[k]));
     $('importSummary').textContent=labels[file.view]+' · '+data.basis.episode+' · '+data.basis.version+
       (diff.length?'\n位置、筛选或记录不同 · '+diff.map(k=>labels[k]).join('、')+
        '\n\n当前\n'+overview(current.states)+'\n\n待载入\n'+overview(file.states):'\n内容与当前一致。');
     $('importReason').textContent=diff.length?'载入将切换到文件里的整份进度，不自动合并。可先下载当前进度，载入后可撤回一次。':'不会重复添加相同记录。';
     pending={file,epoch};
     $('applyImport').hidden=$('backupDesk').hidden=false;
   }catch(e){
     $('importSummary').textContent='无法载入这份进度。';
     $('importReason').textContent=e.message+'。请保留旧版，返回原审阅包核对。';
   }
   $('importDialog').showModal();
 }
 function init(){
   const bar=document.querySelector('.desk-bar');
   new ResizeObserver(()=>document.documentElement.style.setProperty('--desk-height',bar.offsetHeight+'px')).observe(bar);
   $('saveDesk').onclick=save;
   $('loadDesk').onclick=()=>$('deskFile').click();
   $('deskFile').onchange=async e=>{
     const input=e.target,file=input.files[0];input.value='';if(!file)return;
     parts.get(active)?.stop();
     try{
       if(file.size>8*1024*1024)throw Error();
       prompt(JSON.parse(await file.text()));
     }catch{hint('请选择完整且小于 8 MB 的审阅进度 JSON 文件。')}
   };
   $('cancelImport').onclick=()=>$('importDialog').close();
   $('backupDesk').onclick=save;
   $('applyImport').onclick=()=>{
     $('importDialog').close();
     if(!pending||pending.epoch!==epoch){hint('当前内容变化，请重读进度。');return}
     const prior=snapshot();
     try{
       compare(pending.file);
       restore(pending.file);
       undo=prior; $('undoDesk').hidden=false; dirty=false;epoch++;counts();hint('已载入，仍可恢复载入前的进度。');
     }catch(e){restore(prior);hint('未能载入，已保留当前进度。')}
     pending=null;
   };
   $('undoDesk').onclick=()=>{
     if(!undo||dirty&&!confirm('恢复载入前的进度会放弃当前未保存的修改。确定继续？'))return;
     restore(undo);undo=null;$('undoDesk').hidden=true;changed();
   };
   window.addEventListener('beforeunload',e=>{if(dirty){e.preventDefault();e.returnValue=true}});
   if(suite){
     history.scrollRestoration='manual';
     $('runningTime').textContent=time(data.primary.duration_ms)+'　/　'+data.shots.length+' 镜';
     $('deskResume').onclick=()=>go(latest);
     $('deskBack').onclick=()=>{
       if(!stack.length)return;
       remember();
       const prev=stack.pop();
       display(prev.view,null,prev.top);
     };
     for(const button of document.querySelectorAll('[data-view],[data-open]')){
       button.onclick=()=>{
         const k=button.dataset.view||button.dataset.open;
         go(k,k!=='home'?parts.get(active)?.position():null);
       };
     }
     window.addEventListener('hashchange',()=>{
       const key=location.hash.slice(1)||'home';
       if(key!==active)go(key);
     });
   }
   const entry=location.hash.slice(1);
   display(suite?(parts.has(entry)?entry:'home'):data.basis.mode);
 }
 return {get active(){return active},has:k=>suite&&(k==='board'||k==='watch'||(k==='cue'&&data.lines.length>0)),register:(k,view)=>parts.set(k,view),
         changed,go,init};
})();
"""
