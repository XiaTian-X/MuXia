"""离线分镜和审阅批注。"""

BOARD_HTML = r"""
<section class="board-layout">
  <article class="panel board-reader">
    <div class="row board-nav">
      <button id="prevShot">上一镜</button>
      <select id="shotJump" aria-label="跳到镜头"></select>
      <button id="nextShot">下一镜</button>
    </div>
    <div class="row board-filters">
      <select id="shotScene" aria-label="按场景筛选"><option value="">全部场景</option></select>
      <select id="shotFilter" aria-label="按状态筛选">
        <option value="all">全部镜头</option><option value="marked">有批注</option>
        <option value="blank">无批注</option><option value="draft">有草稿</option>
        <option value="todo">待看</option><option value="seen">已看</option>
      </select>
      <span id="shotCount" role="status" class="muted"></span>
    </div>
    <div id="shotStrip" aria-label="镜头缩略图"></div>
    <div class="row board-play">
      <button id="playShots">从本镜预演</button>
      <span id="planStatus" class="muted" role="status"></span>
      <button id="seenShot" aria-pressed="false">标为已看</button>
    </div>
    <div id="shotStage" aria-live="polite"></div>
    <div class="row">
      <select id="printScope" aria-label="打印范围">
        <option value="all">全部镜头</option><option value="marked">仅有批注的镜头</option>
        <option value="filter">当前筛选</option><option value="current">当前镜头</option>
      </select>
      <button id="printShots">打印分镜</button>
    </div>
    <p class="muted" id="printState" role="status"></p>
    <p class="muted">点击画面或台词可批注。焦点在控件外时用左右键换镜。预演按原顺序和预计时长播放全部后续镜头，遇到时长待定会停止。已看仅作个人标记。</p>
  </article>
  <aside class="panel board-notes" id="boardEditor">
    <h2 id="editorTitle">镜头与台词批注</h2>
    <label for="noteField">批注对象</label>
    <select id="noteField"></select>
    <div class="board-base"><small class="muted">原值</small><div id="original"></div></div>
    <label><input type="checkbox" id="questionOnly"> 只提问题，不改原值</label>
    <div id="proposeEdit"><label for="suggestion">建议改为</label>
      <textarea rows="2" id="suggestion"></textarea></div>
    <label for="comment" id="commentLabel">批注说明</label>
    <textarea rows="2" id="comment"></textarea>
    <div class="row">
      <button id="addNote" class="primary">添加批注</button>
      <button id="clearNote">撤销草稿</button>
    </div>
    <p id="noteState" role="status"></p>
    <div class="row">
      <button id="exportNotes" disabled>导出批注</button>
      <button id="checkNotes">核对旧批注</button>
      <input type="file" id="oldNotes" accept="application/json,.json" hidden>
    </div>
    <div id="noteCheck" role="status"></div>
    <p id="pendingNotes" class="muted"></p>
    <div id="notes"></div>
    <p id="sheetHint" class="muted"></p>
  </aside>
  <div class="board-dock">
    <button id="backToShot">回到本镜</button>
    <button id="quickNote" class="primary">批注</button>
    <button id="quickNext">下一镜</button>
  </div>
  <dialog id="boardDecision" aria-labelledby="decisionTitle">
    <h2 id="decisionTitle">还有未记下的草稿</h2>
    <p id="draftWarning" role="status"></p>
    <div class="row">
      <button id="reviewDraft" class="primary">逐条处理</button>
      <button id="commitDrafts">全部记下并继续</button>
      <button id="cancelOutput">取消</button>
    </div>
  </dialog>
</section>
<section id="boardPrint"></section>
"""

BOARD_CSS = r"""
.board-layout{display:grid;grid-template-columns:minmax(0,1.8fr) minmax(300px,1fr);gap:16px;align-items:start}
.board-layout>*{min-width:0;overflow-wrap:anywhere}
#shotJump{flex:1;min-width:0}
.board-nav{flex-wrap:nowrap}
.board-filters,.board-play{margin:10px 0}
.board-filters select{min-width:0;max-width:47%}
#seenShot{margin-left:auto}
#shotStrip,.board-frames{display:flex;gap:6px;overflow:auto;padding:4px;scrollbar-width:thin}
#shotStrip button,.board-frames button{flex:none;font-size:13px;padding:5px 7px;max-width:130px}
#shotStrip img,.board-frames img{display:block;width:100%;height:44px;object-fit:contain;background:var(--wash);margin-bottom:3px}
#shotStrip img{width:74px}
#shotStrip [aria-current=true],.board-frames [aria-current=true],#seenShot[aria-pressed=true]{
  color:var(--accent);border-color:var(--accent);background:var(--wash);box-shadow:inset 0 0 0 1px var(--accent)}
.board-reader h2,.board-notes h2{margin:0 0 10px}
#shotStage{margin:14px 0;scroll-margin-top:100px}
#shotStage article>.row{margin-bottom:10px}
.board-reader button.board-frame{display:grid;width:100%;place-items:center;background:var(--wash);border-color:transparent;padding:0}
.board-frame img{display:block;max-width:100%;max-height:42vh;object-fit:contain}
.board-empty{margin:10px;padding:16px;text-align:center}
.board-reader button.board-intent,.board-reader button.board-line{display:block;white-space:pre-wrap;text-align:left;
  background:transparent;border:1px dashed var(--line);width:100%;font-weight:400}
.board-reader button.board-intent{font-size:1.1em;line-height:1.6;margin:10px 0}
.board-reader button.board-line:hover,.board-reader button.board-intent:hover{background:var(--wash)}
.board-item{display:grid;grid-template-columns:minmax(5em,25%) minmax(0,1fr);padding:9px 0;border-top:1px solid var(--line);gap:10px}
.board-item strong{font-size:.94em}
.board-item span,.board-base div,.board-note{white-space:pre-wrap}
.board-notes{position:sticky;top:12px;max-height:calc(100vh - 24px);overflow:auto;scroll-padding:16px}
.board-notes label{display:block;font-weight:600;margin-bottom:5px}
.board-notes textarea,.board-notes select{width:100%;margin-bottom:10px;resize:vertical}
.board-base,.board-note{padding:10px;background:var(--wash);border-radius:8px;margin-bottom:10px}
.board-note button,#noteCheck button{margin-top:6px}
.board-base div{max-height:7em;overflow:auto}
#noteState,#noteCheck,#pendingNotes,#printState{margin:8px 0}
#boardDecision{color:var(--ink);border:1px solid var(--line);border-radius:14px;padding:20px;width:min(92%,480px)}
#boardDecision::backdrop{background:#102e3655}
#boardPrint,.board-dock{display:none}
@media(max-width:800px),(max-height:560px){
  .board-layout{grid-template-columns:minmax(0,1fr);padding-bottom:60px}
  .board-notes{position:static;max-height:none;overflow:visible;scroll-margin-top:95px}
  .board-notes textarea,.board-notes select,.board-reader select{font-size:16px}
  .board-layout button,.board-layout textarea,.board-layout select{scroll-margin-bottom:80px}
  .board-dock{position:fixed;z-index:3;display:flex;justify-content:center;gap:6px;bottom:0;left:0;right:0;
    background:#fff;border-top:1px solid var(--line);padding:7px 5px calc(7px + env(safe-area-inset-bottom))}
  .board-dock button{font-size:14px;padding:6px 9px}
  .board-item{gap:6px}
}
@media print{
  .board-layout,#boardDecision{display:none!important}
  #boardPrint{display:block;overflow-wrap:anywhere;font-size:11pt}
  #boardPrint table{border-collapse:collapse;table-layout:fixed;width:100%;margin-bottom:6mm}
  #boardPrint thead{display:table-header-group;break-inside:avoid}
  #boardPrint th{border-top:2px solid;padding:2mm 0;text-align:left;font-size:12pt}
  #boardPrint td{border-top:1px solid #ccc;padding:1.5mm 0;white-space:pre-wrap}
  #boardPrint img{display:block;max-width:100%;max-height:55mm}
}
"""

BOARD_JS = r"""
const shots=data.shots, notes=new Map(), drafts=new Map(), seen=new Set();
const labels={intent:'画面',camera:'机位',sound:'声音',check:'检查点',text:'台词',
  transition:'转场',planned_duration_s:data.basis.mode==='desk'?'选段时长':'预计时长',subtitle:'字幕',notice:'标识'};
const key=n=>JSON.stringify([n.target,n.object,n.field]);
const title=n=>n.object+' · '+labels[n.field];
const onlyQuestion=n=>['transition','planned_duration_s','subtitle','notice'].includes(n.field);
const lineKey=id=>key({target:'line',object:id,field:'text'});
const fields=shots.map(s=>[
  ...['intent','camera','sound','check'].map(field=>({target:'shot',object:s.id,field,base:s[field]??null})),
  ...s.lines.map(l=>({target:'line',object:l.id,field:'text',base:l.text})),
  ...['transition','planned_duration_s','subtitle','notice'].map(field=>({
    target:'shot',object:s.id,field,base:['subtitle','notice'].includes(field)?null:s[field]??null
  }))
]);
const targets=new Map(fields.flat().map(n=>[key(n),n]));
const keys=fields.map(row=>row.map(key));
const pick=$('shotJump'), select=$('noteField'), suggestion=$('suggestion'), comment=$('comment');
const scene=$('shotScene'), filter=$('shotFilter'), scope=$('printScope'), question=$('questionOnly');
const play=$('playShots'), plan=$('planStatus'), decision=$('boardDecision');
const current=()=>targets.get(select.value);
const has=(i,collection)=>keys[i].some(k=>collection.has(k));
const cue=desk.has('cue'), watch=desk.has('watch');
const hasReference=s=>!!s.image&&!s.frames?.some(f=>f.url===s.image.url);
let index=0, frame=-1, preview=0, previousFocus=null;
for(const name of new Set(shots.map(s=>s.scene)))scene.add(new Option(name,name));
$('sheetHint').textContent=data.basis.sheet
  ? '批注仅供交接，合入前须核对原工单和现稿。'
  : '未绑定分镜工单，仅可交回意见。不得当作已登记的批注。';

function button(text,action,cls=''){
  const node=el('button',text,cls);
  node.onclick=action;
  return node;
}
function display(n){
  if(n.field==='transition'&&n.base)return n.base.from+' · '+n.base.kind;
  if(n.field==='planned_duration_s')return n.base?n.base+' 秒':'待定';
  if(['subtitle','notice'].includes(n.field))return '仅定位到本镜，请在问题中说明位置';
  return n.base||'未填写';
}
function matches(i){
  if(scene.value&&scene.value!==shots[i].scene)return false;
  switch(filter.value){
    case 'marked':return has(i,notes);
    case 'blank':return !has(i,notes);
    case 'draft':return has(i,drafts);
    case 'todo':return !seen.has(shots[i].id);
    case 'seen':return seen.has(shots[i].id);
    default:return true;
  }
}
const all=shots.map((_,i)=>i);
function shift(dir){
  const i=dir>0?all.find(i=>i>index&&matches(i)):all.slice(0,index).reverse().find(matches);
  if(i!==undefined)showShot(i);
}
const thumbs=shots.map((s,i)=>{
  const item=button('',()=>showShot(i));
  const url=s.image?.url||s.frames?.[0]?.url;
  if(url){
    const picture=el('img','');
    picture.alt='';picture.loading='lazy';picture.src=url;
    picture.onerror=()=>picture.remove();
    item.append(picture);
  }
  item.append(el('span',''));
  $('shotStrip').append(item);
  return item;
});
function navigation(){
  const active=all.filter(matches);
  const selected=active.includes(index);
  pick.replaceChildren(...active.map(i=>new Option((i+1)+' / '+shots.length+'　'+shots[i].id,i)));
  if(!selected)pick.add(new Option(shots[index].id+'（保留本镜）',index));
  pick.value=index;
  $('shotCount').textContent=active.length+' 镜'+(selected?'':' · 当前镜不在筛选内');
  $('prevShot').disabled=!active.some(i=>i<index);
  $('quickNext').disabled=$('nextShot').disabled=!active.some(i=>i>index);
  const viewed=seen.has(shots[index].id);
  $('seenShot').textContent=viewed?'已看 · 改待看':'标为已看';
  $('seenShot').setAttribute('aria-pressed',String(viewed));
  thumbs.forEach((node,i)=>{
    node.hidden=!matches(i);
    node.setAttribute('aria-current',String(i===index));
    node.lastChild.textContent=shots[i].id+(has(i,drafts)?' 草稿':has(i,notes)?' 有注':'')+(seen.has(shots[i].id)?' ✓':'');
  });
  const strip=$('shotStrip'), thumb=thumbs[index].getBoundingClientRect(), area=strip.getBoundingClientRect();
  if(selected&&(thumb.left<area.left||thumb.right>area.right))strip.scrollLeft+=thumb.left-area.left;
}
function stopPlan(message=''){
  cancelAnimationFrame(preview);
  preview=0;
  play.textContent='从本镜预演';
  plan.textContent=message;
}
function stop(){
  stopPlan();
  if(decision.open)decision.close();
}
function openEditor(k){
  stopPlan();
  if(!keys[index].includes(k))showShot(keys.findIndex(list=>list.includes(k)),k);
  previousFocus=document.activeElement;
  select.value=k;
  edit();
  const input=question.checked?comment:suggestion;
  input.focus({preventScroll:true});
  if(getComputedStyle($('boardEditor')).position==='static'){
    $('boardEditor').scrollIntoView({block:'start'});
    if(input.getBoundingClientRect().bottom>innerHeight-72)input.scrollIntoView({block:'center'});
  }else $('boardEditor').scrollTop=0;
}
function picture(url,alt){
  const img=el('img','');
  img.alt=alt;
  img.onerror=()=>img.replaceWith(el('span','图像无法显示，请核对副本','board-empty muted'));
  img.src=url;
  return img;
}
function shotCard(){
  const s=shots[index], card=el('article',''), frames=s.frames||[];
  const when=()=>frame<0?s.start_ms:frames[frame].ms;
  const head=el('div','','row');
  head.append(el('h2',s.id+'　'+s.scene));
  const stage=button('',()=>openEditor(keys[index][0]),'board-frame');
  stage.setAttribute('aria-label','批注画面 '+s.id);
  const variants=el('div','','board-frames');
  const view=button('',()=>desk.go('watch',{shot:s.id,ms:when()}));
  function paint(f){
    frame=f;
    for(const b of variants.children)b.setAttribute('aria-current',String(Number(b.dataset.frame)===frame));
    const image=frame===-1?s.image:frames[frame];
    stage.replaceChildren(image?picture(image.url,s.id+' '+(image.label||'参考图')):
      el('span','本镜未提供参考图 · 点击批注画面','board-empty muted'));
    view.hidden=!watch||!Number.isFinite(when());
    if(!view.hidden)view.textContent='看片 · '+time(when());
  }
  function choice(item,i){
    const name=i<0?'分镜图':(item.label||'关键帧')+' '+time(item.ms);
    const b=button(name,()=>{
      stopPlan();paint(i);
      if(current().target==='line'){select.value=keys[index][0];edit()}
    });
    b.dataset.frame=i;
    b.prepend(picture(item.url,''));
    variants.append(b);
  }
  if(frames.length&&hasReference(s))choice(s.image,-1);
  frames.forEach(choice);
  paint(frame);
  head.append(view);
  card.append(head,stage);
  if(frames.length)card.append(variants);
  card.append(button(s.intent,()=>openEditor(keys[index][0]),'board-intent'));
  function detail(name,text,line){
    const row=el('div','','board-item');
    row.append(el('strong',name));
    if(!line)row.append(el('span',text));
    else{
      const body=el('div','');
      body.append(button(text,()=>openEditor(lineKey(line.id)),'board-line'));
      if(line.hint)body.append(el('div',line.hint,'muted'));
      if(cue)body.append(button('去提词',()=>desk.go('cue',{line:line.id,shot:s.id})));
      if(watch)body.append(button('去看片',()=>desk.go('watch',{line:line.id,shot:s.id})));
      row.append(body);
    }
    card.append(row);
  }
  detail('画面来源',s.method);
  for(const n of fields[index]){
    if(['planned_duration_s','transition','sound','camera','check'].includes(n.field)&&
       (n.base||n.field==='planned_duration_s'))detail(labels[n.field],display(n));
  }
  if(s.revision_hint)card.append(el('p','此镜另有修订引用，须核对增补原件。仅显示本次明确选入的台词。','warn'));
  for(const l of s.lines)detail(l.id+'　'+l.speaker+(l.revision?' · 修订试排':''),l.text,l);
  return card;
}
function showShot(i,k,f){
  stopPlan();
  if(!shots[i])return;
  index=i;
  frame=f??(!hasReference(shots[i])&&shots[i].frames?.length?0:-1);
  $('shotStage').replaceChildren(shotCard());
  select.replaceChildren(...fields[i].map(n=>new Option(title(n),key(n))));
  if(k)select.value=k;
  navigation();
  edit();
}
function playShot(){
  const seconds=shots[index].planned_duration_s;
  if(!seconds){stopPlan('时长待定，请手动换镜');return}
  play.textContent='停止预演';
  const start=performance.now();
  function tick(){
    const left=seconds-(performance.now()-start)/1000;
    if(left>0){
      plan.textContent='预计剩余 '+left.toFixed(1)+' 秒';
      preview=requestAnimationFrame(tick);
    }else if(index+1<shots.length){
      showShot(index+1);
      playShot();
    }else stopPlan('本次预演结束');
  }
  tick();
}
play.onclick=()=>preview?stopPlan():playShot();
document.addEventListener('visibilitychange',()=>{
  if(desk.active==='board'&&document.hidden&&preview)stopPlan('已停止预演');
});
$('boardEditor').addEventListener('focusin',()=>stopPlan());
pick.onchange=()=>showShot(Number(pick.value));
scene.onchange=filter.onchange=()=>{
  stopPlan();
  if(matches(index)||!all.some(matches))navigation();
  else showShot(all.find(matches));
};
$('seenShot').onclick=()=>{
  stopPlan();
  const id=shots[index].id;
  if(seen.has(id))seen.delete(id);else seen.add(id);
  navigation();desk.changed();
};
$('prevShot').onclick=()=>shift(-1);
$('quickNext').onclick=$('nextShot').onclick=()=>{
  shift(1);
  if(getComputedStyle($('boardEditor')).position==='static')$('shotStage').scrollIntoView();
};
$('quickNote').onclick=()=>openEditor(select.value);
$('backToShot').onclick=()=>{
  const anchor=previousFocus?.isConnected&&$('shotStage').contains(previousFocus)?previousFocus:$('shotStage').querySelector('button');
  anchor.focus({preventScroll:true});
  anchor.scrollIntoView({block:'center'});
};
document.addEventListener('keydown',e=>{
  if(desk.active!=='board'||e.defaultPrevented||e.isComposing||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey||
    e.target.isContentEditable||e.target.closest?.('input,textarea,select,button,a,summary,dialog,[role=button]'))return;
  if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
    e.preventDefault();shift(e.key==='ArrowLeft'?-1:1);
  }
});

function equal(a,b){
  if(a===b)return true;
  if(!a||!b||typeof a!=='object'||typeof b!=='object'||Array.isArray(a)!==Array.isArray(b))return false;
  return Object.keys(a).length===Object.keys(b).length &&
    Object.keys(a).every(k=>Object.hasOwn(b,k)&&equal(a[k],b[k]));
}
const clean=s=>typeof s==='string'&&!s.includes('\0');
const filled=s=>clean(s)&&s.trim().length>0;
function validRow(n,kind){
  if(!n||typeof n!=='object')return false;
  const target=targets.get(key(n));
  if(!target||!clean(n.comment))return false;
  const row={...target,comment:n.comment};
  if(kind==='draft')return clean(n.value)&&typeof n.question==='boolean'&&(!onlyQuestion(n)||n.question&&!n.value)&&
    equal(n,{...row,value:n.value,question:n.question});
  if(!filled(n.comment))return false;
  if(kind==='question')return equal(n,row);
  return !onlyQuestion(n)&&filled(n.value)&&n.value!==n.base&&equal(n,{...row,value:n.value});
}
function draftOf(n){
  const item=notes.get(key(n));
  return {...n,value:item?.value??'',comment:item?.comment??'',question:onlyQuestion(n)||!!item&&!Object.hasOwn(item,'value')};
}
function mode(){
  $('proposeEdit').hidden=question.checked;
  $('commentLabel').textContent=question.checked?'问题或观察':'批注说明';
}
function edit(){
  const n=current(), k=select.value, d=drafts.get(k)??draftOf(n);
  $('editorTitle').textContent=shots[index].id+' · 批注';
  $('original').textContent=display(n);
  suggestion.value=d.value;
  comment.value=d.comment;
  question.disabled=onlyQuestion(n);
  question.checked=d.question;
  mode();
  $('addNote').textContent=notes.has(k)?'更新批注':'添加批注';
  $('noteState').textContent=drafts.has(k)?'此处有尚未记下的修改。':'';
  $('clearNote').disabled=!drafts.has(k);
}
select.onchange=edit;
function summary(){
  navigation();
  const list=$('notes');
  list.replaceChildren();
  for(const k of new Set([...drafts.keys(),...notes.keys()])){
    const n=notes.get(k), draft=drafts.get(k);
    const row=el('div','','board-note'), actions=el('div','','row');
    row.append(el('strong',title(targets.get(k))));
    if(draft)row.append(el('div',n?'草稿未更新，以下是旧值':'待处理草稿','warn'));
    if(n)row.append(el('div',n.value??'仅提问题'),el('div',n.comment,'muted'));
    actions.append(button(draft?'处理草稿':'编辑',()=>openEditor(k)));
    if(n&&!draft)actions.append(button('移除',()=>{
      notes.delete(k);summary();desk.changed();
      if(select.value===k)edit();
      $('noteState').textContent='已移除 '+title(n)+' 的批注。';
      (notes.size?$('exportNotes'):$('addNote')).focus();
    }));
    row.append(actions);list.append(row);
  }
  $('exportNotes').disabled=!notes.size&&!drafts.size;
  $('exportNotes').textContent='导出批注（'+notes.size+'）';
  $('pendingNotes').textContent=(drafts.size?drafts.size+' 条草稿尚未记下。':'')+'保存进度可带走草稿，导出批注只交回已记意见。';
}
suggestion.oninput=comment.oninput=question.onchange=()=>{
  stopPlan();mode();
  const hadDraft=drafts.has(select.value);
  const d={...current(),value:suggestion.value,comment:comment.value,question:question.checked};
  if(equal(d,draftOf(current())))drafts.delete(select.value);
  else drafts.set(select.value,d);
  $('clearNote').disabled=!drafts.has(select.value);
  $('noteState').textContent=question.checked&&d.value?'只提问题时不保留建议，记下前请切回并清空建议。':'';
  if(hadDraft!==drafts.has(select.value))summary();
  desk.changed();
};
$('clearNote').onclick=()=>{
  drafts.delete(select.value);
  summary();edit();desk.changed();
  $('noteState').textContent=notes.has(select.value)?'已恢复原先记下的批注。':'草稿已撤销。';
  (question.checked?comment:suggestion).focus();
};
function commit(wanted){
  const updates=[];
  for(const k of wanted){
    const d=drafts.get(k)??draftOf(targets.get(k)), row={...targets.get(k),comment:d.comment};
    if(!d.question)row.value=d.value;
    if((d.question&&d.value)||!validRow(row,d.question?'question':'note')){
      openEditor(k);
      $('noteState').textContent=d.question?(d.value?'请切回建议模式并清空建议后再只提问题。':'请填写具体问题。'):
        '请填写有别于原值的建议和批注说明。';
      if(d.question&&d.value)question.focus();
      else if(!d.question&&(!filled(d.value)||d.value===d.base))suggestion.focus();
      else comment.focus();
      return false;
    }
    updates.push([k,row]);
  }
  for(const [k,n] of updates){notes.set(k,n);drafts.delete(k)}
  summary();edit();desk.changed();
  $('noteState').textContent='已记下 '+updates.length+' 条批注，导出后可交接。';
  return true;
}
$('addNote').onclick=()=>commit([select.value]);
function withDrafts(action){
  stopPlan();
  if(!drafts.size){action();return}
  $('draftWarning').textContent='还有 '+drafts.size+' 条草稿。为避免误交旧值，请先处理或全部记下。草稿不完整时会返回对应位置。';
  $('reviewDraft').onclick=()=>{decision.close();openEditor(drafts.keys().next().value)};
  $('commitDrafts').onclick=()=>{decision.close();if(commit(drafts.keys()))action()};
  $('cancelOutput').onclick=()=>decision.close();
  decision.showModal();
}
function packet(){
  const rows=[...notes.values()];
  const result={basis:data.basis,notes:rows.filter(n=>Object.hasOwn(n,'value'))};
  const questions=rows.filter(n=>!Object.hasOwn(n,'value'));
  if(questions.length)result.observations=questions;
  return result;
}
$('exportNotes').onclick=()=>withDrafts(()=>download('分镜批注.json',packet()));

// 校对完整快照和每一条原值。合并前再查本页草稿及冲突，不能覆盖更新。
function readRows(list,observations=[]){
  if(!Array.isArray(list)||!Array.isArray(observations))throw Error('批注格式错误');
  const result=new Map();
  for(const [rows,kind] of [[list,'note'],[observations,'question']])for(const n of rows){
    if(!validRow(n,kind)||result.has(key(n)))throw Error('批注目标、原值或建议冲突');
    result.set(key(n),n);
  }
  return result;
}
const check=$('noteCheck');
function conflict(message){
  check.className='warn';
  check.textContent=message+'。未导入批注，请保留旧稿另核。';
}
$('checkNotes').onclick=()=>$('oldNotes').click();
$('oldNotes').onchange=async e=>{
  const file=e.target.files[0];
  if(!file)return;
  e.target.value='';
  $('checkNotes').disabled=true;
  check.replaceChildren();
  try{
    if(file.size>8*1024*1024)return conflict('文件过大');
    const old=JSON.parse(await file.text());
    if(!old||!equal(old.basis,data.basis))return conflict('来源、分集或版本冲突');
    const shape={basis:data.basis,notes:old.notes};
    if(Object.hasOwn(old,'observations'))shape.observations=old.observations;
    if(!equal(old,shape))return conflict('批注字段冲突');
    const rows=readRows(old.notes,old.observations);
    if(!rows.size)return conflict('无可载入批注');
    function offer(apply){
      const additions=[];
      for(const [k,row] of rows){
        if(drafts.has(k)||notes.has(k)&&!equal(notes.get(k),row))return conflict(title(row)+' 与本页批注或草稿冲突');
        if(!notes.has(k))additions.push([k,row]);
      }
      check.className='muted';
      check.textContent=rows.size+' 条批注与此页快照依据及原值相符。交回前另核作品现稿。';
      if(!additions.length){check.append('已在本页，无需重复载入。');return}
      if(!apply){
        check.append(button('载入 '+additions.length+' 条批注',()=>offer(true)));
        return;
      }
      for(const [k,row] of additions)notes.set(k,row);
      check.append('已载入 '+additions.length+' 条。');
      summary();edit();desk.changed();$('exportNotes').focus();
    }
    offer(false);
  }catch{conflict('批注格式、对象或原值冲突')}
  finally{$('checkNotes').disabled=false}
};

// 每镜单独成表。使用重复表头，长段落拆作短行，避免打印续页丢失镜号和版本。
function printShot(i){
  const s=shots[i], t=el('table',''), header=t.createTHead().insertRow();
  const span=Number.isFinite(s.start_ms)?'　'+time(s.start_ms)+' – '+time(s.end_ms):'';
  const id=data.basis.episode+' · '+data.basis.version+'　'+s.id+'　'+s.scene+span;
  header.append(el('th',id+(s.revision_hint?'　含修订引用，请另核原件':'')));
  const body=t.createTBody();
  function row(name,text){
    const chunks=String(text).match(/[^\n]{1,180}\n?|\n/gu)||[''];
    chunks.forEach((chunk,j)=>{
      const cell=body.insertRow().insertCell();
      cell.append(el('strong',name+(j?'（续）':'')+'　'),chunk);
    });
  }
  if(hasReference(s))body.insertRow().insertCell().append(picture(s.image.url,s.id+' 参考图'));
  else if(!s.frames?.length)row('参考图','本镜未提供参考图');
  for(const f of s.frames||[]){
    const cell=body.insertRow().insertCell();
    cell.append(picture(f.url,f.label),f.label+'　'+time(f.ms));
  }
  row('画面来源',s.method);
  for(const n of fields[i]){
    if(n.target==='line'){
      const l=s.lines.find(l=>l.id===n.object);
      row(l.id+'　'+l.speaker+(l.revision?' · 修订试排':''),l.text);
      if(l.hint)row('提示',l.hint);
    }else if(n.base||n.field==='planned_duration_s')row(labels[n.field],display(n));
    const note=notes.get(key(n));
    if(note){
      if(note.value)row(title(n)+' 建议',note.value);
      row(title(n)+(note.value?' 说明':' 问题'),note.comment);
    }
  }
  return t;
}
const paper=$('boardPrint');
function printCards(){
  stopPlan();
  const chosen=all.filter(i=>scope.value==='all'||scope.value==='current'&&i===index||
    scope.value==='filter'&&matches(i)||scope.value==='marked'&&has(i,notes));
  const warning=drafts.size?'仍有未记下的草稿，请返回分镜先处理。':!chosen.length?'打印范围内没有镜头。':'';
  $('printState').textContent=warning;
  if(warning){paper.replaceChildren(el('p',warning));return false}
  paper.replaceChildren(el('p','本次审阅依据　'+data.basis.selection_sha256+'　·　建议仅供核对','muted'),
    ...chosen.map(printShot));
  return true;
}
let printing=false;
window.addEventListener('beforeprint',()=>{
  if(desk.active==='board'&&(!printing||drafts.size))printCards();
});
window.addEventListener('afterprint',()=>{if(desk.active==='board')paper.replaceChildren()});
$('printShots').onclick=()=>withDrafts(async()=>{
  if(!printCards())return;
  const request=save();
  $('printShots').disabled=true;
  try{
    await Promise.allSettled([...paper.querySelectorAll('img')].map(img=>img.decode()));
    if(!equal(request,save()))$('printState').textContent='打印内容已变，请重新核对后打印。';
    else if(desk.active==='board'){
      printing=true;
      window.print();
    }
  }finally{printing=false;$('printShots').disabled=false}
});

function position(){
  const s=shots[index], n=current(), ms=frame>=0?s.frames[frame].ms:s.start_ms;
  const pos={shot:s.id};
  if(n.target==='line')pos.line=n.object;
  else if(Number.isFinite(ms))pos.ms=ms;
  return pos;
}
function save(){
  return structuredClone({shot:shots[index].id,field:select.value,frame,scene:scene.value,filter:filter.value,
    scope:scope.value,seen:[...seen],notes:[...notes.values()],drafts:[...drafts.values()]});
}
function validate(state){
  const error=()=>{throw Error('分镜进度与此页镜头、筛选、批注对象或原值冲突')};
  if(!state||!equal(Object.keys(state).sort(),['drafts','field','filter','frame','notes','scene','scope','seen','shot']))error();
  for(const [control,value] of [[scene,state.scene],[filter,state.filter],[scope,state.scope]]){
    if(!Array.from(control.options).some(o=>o.value===value))error();
  }
  const i=shots.findIndex(s=>s.id===state.shot);
  if(i<0||!keys[i].includes(state.field)||!Number.isInteger(state.frame)||state.frame< -1||
     state.frame>=(shots[i].frames?.length||0)||
     state.frame===-1&&shots[i].frames?.length&&!hasReference(shots[i]))error();
  if(!Array.isArray(state.seen)||new Set(state.seen).size!==state.seen.length||
     state.seen.some(id=>!shots.some(s=>s.id===id)))error();
  for(const [rows,kind] of [[state.notes,'note'],[state.drafts,'draft']]){
    if(!Array.isArray(rows))error();
    const used=new Set();
    for(const row of rows){
      if(!validRow(row,kind)&&!(kind==='note'&&validRow(row,'question'))||used.has(key(row)))error();
      used.add(key(row));
    }
  }
}
function restore(state){
  stop();
  check.replaceChildren();
  notes.clear();drafts.clear();seen.clear();
  for(const row of state.notes)notes.set(key(row),row);
  for(const row of state.drafts)drafts.set(key(row),row);
  for(const id of state.seen)seen.add(id);
  scene.value=state.scene;filter.value=state.filter;scope.value=state.scope;
  showShot(shots.findIndex(s=>s.id===state.shot),state.field,state.frame);
  summary();
}
function jump(pos){
  const i=shots.findIndex(s=>(!pos.shot||s.id===pos.shot)&&
    (pos.shot||pos.line&&s.lines.some(l=>l.id===pos.line)||
      Number.isFinite(pos.ms)&&s.start_ms<=pos.ms&&pos.ms<s.end_ms));
  if(i<0)return;
  const k=pos.line&&lineKey(pos.line);
  const f=shots[i].frames?.findIndex(f=>f.ms===pos.ms);
  showShot(i,keys[i].includes(k)?k:null,f>=0?f:undefined);
}
showShot(0);summary();
desk.register('board',{stop,save,validate,restore,jump,position,count:()=>notes.size+drafts.size});
"""
