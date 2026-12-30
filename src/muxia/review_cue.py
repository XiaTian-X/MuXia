"""离线提词和跟读练习。"""

CUE_HTML = r"""
<section id="cue" class="panel" aria-label="录音提词">
  <div class="row cue-bar">
    <div class="row">
      <strong id="cueSource"></strong>
      <span id="cueBasis" class="muted"></span>
    </div>
    <div class="row cue-format">
      <label>字号 <input type="range" id="cueSize" min="20" max="70" value="36"></label>
      <label>行距 <input type="range" id="cueSpacing" min="1.2" max="2" step="0.1" value="1.5"></label>
      <label id="cuePlainRow" hidden><input type="checkbox" id="cuePlain"> 纯文字</label>
      <button id="cueFull" hidden>全屏</button>
    </div>
  </div>
  <div class="row" id="cueControls">
    <button id="cuePrev">上一句</button>
    <button class="primary" id="cuePlay">开始跟读</button>
    <button id="cueNext">下一句</button>
    <button id="cueFirst">首句</button>
    <button id="cueBack">回开头</button>
  </div>
  <div id="cueStage" tabindex="-1" aria-label="提词画面">
    <video id="cueVideo" playsinline preload="metadata" hidden></video>
    <audio id="cueMusic" preload="metadata" hidden></audio>
    <div id="cueCopy" tabindex="0" aria-label="跟读正文，长句可上下滚动">
      <div id="cueName"></div>
      <div id="cueDirection"></div>
      <div id="cueText" aria-live="polite"></div>
      <div id="cueFollowing"></div>
    </div>
    <div id="cueCountdown" hidden role="status"></div>
  </div>
  <div id="cueOverflow" class="muted" hidden>正文可上下滚动，也可选纯文字。
    <button id="cueFit">按本句调整字号</button>
  </div>
  <div class="row cue-axis">
    <output id="cueClock">00:00.000</output>
    <input id="cueSeek" aria-label="跟读进度" type="range" min="0" value="0" step="1" hidden>
    <span id="cueDuration" class="muted"></span>
  </div>
  <div class="row cue-bar">
    <div class="row">
      <label>个人标记 <select id="cueMark">
        <option value="">未标记</option><option>已录</option><option>待补录</option><option>重读</option>
      </select></label>
      <button id="cueToBoard" hidden>看分镜</button>
      <button id="cueToWatch" hidden>看片</button>
    </div>
    <div class="row">
      <label>倒数 <select id="cueCount"><option value="0">关闭</option>
        <option value="3" selected>3 秒</option><option value="5">5 秒</option></select></label>
      <label>语速 <select id="cueRate"><option value="0.5">0.5×</option>
        <option value="0.75">0.75×</option><option value="0.9">0.9×</option>
        <option value="1" selected>原速</option><option value="1.25">1.25×</option>
        <option value="1.5">1.5×</option><option value="2">2×</option></select></label>
    </div>
  </div>
  <div id="cuePractice" hidden>
    <div class="row">
      <button id="cueRepeat">重读本句</button>
      <button id="cueShot">练本镜</button>
      <label>从 <select id="cueFrom"></select></label>
      <label>到 <select id="cueTo"></select></label>
      <button id="cueRange">练选段</button>
      <button id="cueAll">全片跟读</button>
    </div>
    <div class="row">
      <label><input type="checkbox" id="cueLoop"> 循环选段</label>
      <label><input type="checkbox" id="cueLead"> 选段前置 2 秒</label>
      <strong id="cueScope" role="status"></strong>
    </div>
  </div>
  <div id="cueMix" class="row" hidden>
    <label id="cueSoundRow" hidden><input type="checkbox" id="cueSound" checked> 视频原声</label>
    <label id="cueTrackRow" hidden><input type="checkbox" id="cueTrack" checked> 伴奏</label>
    <label id="cueGainRow" hidden>伴奏音量 <input type="range" id="cueGain" min="0" max="100" value="50"></label>
    <span id="cueMixInfo" class="muted"></span>
  </div>
  <p class="muted" id="cueHint"></p>
  <p class="warn" id="cueError" role="alert"></p>
  <div class="row cue-bar">
    <strong id="cueCountText"></strong>
    <div class="row">
      <select id="cueFilter" aria-label="筛选个人标记">
        <option value="">全部台词</option><option>已录</option><option>待补录</option><option>重读</option><option>未标记</option>
      </select>
      <input type="search" id="cueFind" aria-label="搜索台词" placeholder="台词号、说话人或原文">
      <button id="cueReset" hidden>清除筛选</button>
    </div>
  </div>
  <div id="cueOutside" class="warn" hidden></div>
  <div id="cueList" aria-label="台词列表"></div>
</section>
"""

CUE_CSS = r"""
#cue{overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
#cue .row{gap:9px;align-items:center}
#cue .cue-bar{justify-content:space-between}
#cue button,#cue select{padding:8px 12px;min-height:40px}
#cue label{display:inline-flex;align-items:center;gap:6px}
#cue input[type=range]{accent-color:var(--accent);padding:0}
#cue input[type=checkbox]{accent-color:var(--accent);width:18px;height:18px}
#cue:fullscreen{max-width:none;width:100%;height:100%;overflow:auto;border-radius:0;padding:16px}
#cue .cue-format input[type=range]{width:88px}
#cueControls{position:sticky;top:0;z-index:1;background:white;padding:8px 0}
#cueStage{position:relative;display:flex;background:#12242b;color:#fff;scroll-margin-top:65px;
  border-radius:12px;overflow:hidden}
#cueVideo{width:43%;max-height:50dvh;object-fit:contain;align-self:center;background:#071216}
#cueCopy{flex:1;min-width:0;display:flex;flex-direction:column;padding:22px;
  min-height:min(260px,33dvh);max-height:52dvh;overflow-y:auto}
#cueName{margin-top:auto}
#cueFollowing{margin-bottom:auto}
#cueName{font-size:15px;color:#86e7d4;font-weight:600}
#cueDirection{font-size:15px;color:#ffda96}
#cueText{font-size:clamp(26px,3.2vw,42px);line-height:1.5;white-space:pre-wrap;font-weight:600;margin:10px 0}
#cueCopy>*{flex:none}
#cueFollowing{color:#bbd3d4;line-height:1.6}
#cueCountdown{position:absolute;inset:0;background:#102328e8;display:grid;place-items:center;
  font-size:clamp(48px,10vh,96px);color:#8effe1;font-weight:600}
#cue .cue-axis{margin:10px 0;flex-wrap:nowrap}
#cueSeek{flex:1;min-width:36px}
#cuePractice{background:var(--wash);padding:10px;border-radius:8px;margin-top:10px}
#cuePractice .row+.row{margin-top:8px}
#cuePractice select{max-width:9em}
#cueScope{font-size:14px;color:var(--accent)}
#cueMix{margin-top:14px}
#cueHint{margin-top:10px}
#cueHint,#cueError,#cueMix{font-size:14px;line-height:1.6}
#cueError:empty{display:none}
#cueFind{width:15em;max-width:100%}
#cueList{margin-top:10px;max-height:36vh;overflow-y:auto;overscroll-behavior:contain}
#cueList button{width:100%;display:grid;grid-template-columns:20% 1fr auto;align-items:center;
  gap:10px;text-align:left;border-radius:0;border:0;border-top:1px solid var(--line);
  background:transparent;color:var(--ink);font-weight:400;white-space:pre-wrap;line-height:1.6}
#cueList button strong{color:var(--accent)}
#cueList button:hover{background:var(--wash)}
#cueList button:focus-visible{outline-offset:-3px}
#cueList button[aria-current=true]{background:#e3f4ef;box-shadow:inset 4px 0 0 var(--accent)}
@media(max-width:720px){
  #cueStage{flex-direction:column}
  #cueVideo{width:100%;max-height:22dvh}
  #cueCopy{flex:auto;padding:14px}
  #cueVideo:not([hidden])~#cueCopy{max-height:35dvh}
  #cueList button{grid-template-columns:1fr auto}
  #cueList button span{grid-row:2;grid-column:1/-1}
  #cue .row{gap:6px}
  #cue button{font-size:14px;padding:7px}
}
@media(max-height:500px){
  #cueStage{flex-direction:row}
  #cueVideo{width:36%;max-height:48dvh}
  #cueCopy,#cueVideo:not([hidden])~#cueCopy{flex:1;max-height:64dvh;padding:10px}
  #cueText{margin:4px 0}
  #cueName,#cueDirection{font-size:13px}
}
@media(max-width:520px){
  #cueControls button{padding:6px}
  #cueBack{margin-left:auto}
  #cueStage{scroll-margin-top:110px}
}
"""

CUE_JS = r"""
const lines=data.lines, video=$('cueVideo'), music=$('cueMusic'), seek=$('cueSeek');
const timed=lines.every(l=>Number.isFinite(l.start_ms)&&Number.isFinite(l.end_ms));
const end=data.primary?.duration_ms??Math.max(data.music?.duration_ms??0,timed?lines.at(-1).end_ms:0);
const list=$('cueList'), play=$('cuePlay'), count=$('cueCountdown');
const short=l=>l.id+' · '+l.speaker+(l.revision?' · 修订试排':'');
const rate=()=>Number($('cueRate').value);
let position=0, anchor=0, start=0, selected=-1, running=false, starting=false, serial=0, raf=0;
let driftSince=null, settling=false;
let segment=null;
const marks=new Map(), indexOf=id=>lines.findIndex(l=>l.id===id);
const mark=$('cueMark'), from=$('cueFrom'), to=$('cueTo');
const textSize=$('cueSize'), spacing=$('cueSpacing'), plain=$('cuePlain');
function format(){
  $('cueText').style.fontSize=textSize.value+'px';
  $('cueText').style.lineHeight=spacing.value;
  video.hidden=!data.primary||plain.checked;
}
function overflowHint(){
  const copy=$('cueCopy');
  $('cueOverflow').hidden=copy.scrollHeight<=copy.clientHeight+1;
  $('cueFit').disabled=Number(textSize.value)<=Number(textSize.min);
}
$('cueFit').onclick=()=>{
  const copy=$('cueCopy');
  while(copy.scrollHeight>copy.clientHeight+1&&Number(textSize.value)>Number(textSize.min)){
    textSize.stepDown();format();
  }
  copy.scrollTop=0;overflowHint();focusStage();
};
const observer=new ResizeObserver(overflowHint);
observer.observe($('cueCopy'));
observer.observe($('cueText'));

$('cueSource').textContent=(data.primary?'对画跟读 · '+data.primary.version:'跟读练习')+
  (data.task?' · 语音任务 '+data.task:'');
$('cueBasis').textContent=timed?'逐句时码':'手动切句';
$('cueHint').textContent=(timed?'按台词时码跟读，点选台词从该句起点准备。':
  '没有台词时码，手动切句，不自动调整播放位置。')+
  '在提词画面按左右键切句，空格播放或暂停。换句会退出选段。个人标记只供练习，不采集麦克风，不登记录音。';
if(end){
  seek.hidden=false;seek.max=end;
  $('cueDuration').textContent=time(end);
}
const buttons=lines.map((l,i)=>{
  const b=el('button','');
  b.append(el('strong',short(l)),el('span',l.text));
  if(timed)b.append(el('small',time(l.start_ms),'muted'));
  b.onclick=()=>choose(i);
  list.append(b);
  from.add(new Option(l.id,l.id));to.add(new Option(l.id,l.id));
  return b;
});
to.value=lines.at(-1).id;
function showSelection(){
  const btn=buttons[selected];
  if(!btn)return;
  $('cueOutside').hidden=!btn.hidden;
  if(btn.hidden){
    $('cueOutside').textContent='当前 '+lines[selected].id+' 不在筛选结果中。筛选只影响列表。';
    return;
  }
  const r=btn.getBoundingClientRect(), box=list.getBoundingClientRect();
  if(r.top<box.top||r.bottom>box.bottom)list.scrollTop+=r.top-box.top-box.height/3;
}
function filter(){
  const q=$('cueFind').value.trim().toLowerCase();
  const status=$('cueFilter').value;
  let matches=0;
  lines.forEach((l,i)=>{
    const tag=marks.get(l.id);
    buttons[i].firstChild.textContent=short(l)+(tag?' · '+tag:'');
    buttons[i].hidden=!!(status&&status!==(tag||'未标记'))||!(short(l)+' '+l.text).toLowerCase().includes(q);
    if(!buttons[i].hidden)matches++;
  });
  $('cueCountText').textContent=matches?'台词　'+matches+' / '+lines.length:'没有匹配的台词';
  $('cueReset').hidden=!q&&!status;
  showSelection();
}
$('cueFind').oninput=filter;
$('cueFilter').onchange=filter;
$('cueReset').onclick=()=>{$('cueFind').value=$('cueFilter').value='';filter();$('cueFind').focus()};
mark.onpointerdown=mark.onkeydown=()=>{if(running||starting)stop()};
mark.onchange=()=>{
  const id=lines[selected].id;
  if(mark.value)marks.set(id,mark.value);else marks.delete(id);
  filter();desk.changed();
};
textSize.value=Math.round(parseFloat(getComputedStyle($('cueText')).fontSize));
textSize.oninput=spacing.oninput=plain.onchange=format;
$('cuePlainRow').hidden=!data.primary;
const root=$('cue');
if(document.fullscreenEnabled){
  $('cueFull').hidden=false;
  $('cueFull').onclick=async()=>{
    try{
      if(document.fullscreenElement===root)await document.exitFullscreen();
      else await root.requestFullscreen();
    }catch{$('cueError').textContent='此浏览器未允许全屏，请在原窗口继续练习。'}
  };
  document.addEventListener('fullscreenchange',()=>{
    if(desk.active==='cue')$('cueFull').textContent=document.fullscreenElement===root?'退出全屏':'全屏';
  });
}

function promptAt(i){
  if(i===selected)return;
  if(selected>=0)buttons[selected].removeAttribute('aria-current');
  selected=i;
  const l=lines[i], next=lines[i+1];
  $('cueName').textContent=short(l);
  $('cueDirection').textContent=[l.shot,l.hint].filter(Boolean).join(' · ');
  $('cueText').textContent=l.text;
  $('cueFollowing').textContent=next?'下一句　'+short(next)+'　'+next.text:'最后一句';
  $('cueCopy').scrollTop=0;
  overflowHint();
  $('cuePrev').disabled=i===0;
  $('cueNext').disabled=!next;
  mark.value=marks.get(l.id)||'';
  $('cueShot').hidden=!l.shot;
  $('cueToBoard').hidden=!desk.has('board')||!l.shot;
  $('cueToWatch').hidden=!desk.has('watch')||!timed;
  buttons[i].setAttribute('aria-current','true');
  showSelection();
}
function lineAt(ms,range){
  // 前置只为听清背景，不改变重读、批注与跨页定位的目标。
  if(range&&ms<lines[range.first].start_ms)return range.first;
  if(range&&ms>=lines[range.last].end_ms)return range.last;
  const i=lines.findIndex(l=>ms<l.end_ms);
  return i<0?lines.length-1:i;
}
function update(ms){
  position=Math.max(beginAt(),end?Math.min(end,ms):ms);
  $('cueClock').textContent=time(Math.floor(position));
  if(end)seek.value=Math.floor(position);
  if(!timed)return;
  const current=lineAt(position,segment), l=lines[current];
  promptAt(current);
  // 空白间隙预告下一句，右端点不再标为当前发声。
  const label=position>=l.end_ms?(segment?'选段结束':'台词结束'):
    segment&&position<lines[segment.first].start_ms?'前置':position<l.start_ms?'准备':'跟读';
  $('cueName').textContent=label+' · '+short(l);
}
function stop(){
  serial++;
  running=starting=false;
  driftSince=null;
  if(settling)video.playbackRate=rate();
  settling=false;
  cancelAnimationFrame(raf);
  count.hidden=true;
  video.pause();music.pause();
  play.textContent='开始跟读';
}
// 连续切句时只保留最后一次定位。浏览器完成上一次 seek 后再定位，避免交错请求悬停。
function align(track){
  if(track.readyState<1||track.seeking)return false;
  const target=Math.min(lineLanding(position)/1000,track.duration);
  if(Math.abs(track.currentTime-target)>.002){
    track.currentTime=target;
    return false;
  }
  return track.readyState>=3;
}
function locate(ms){
  stop();update(ms);
  if(data.primary)align(video);
  if(useMusic())align(music);
}
function choose(i){
  if(i<0||i>=lines.length)return;
  setSegment(null);
  if(timed)locate(lines[i].start_ms);
  else promptAt(i);
  // 落点移回提词画面，空格不会再次触发刚才点过的旧台词按钮。
  focusStage();
}
function focusStage(){
  $('cueStage').focus({preventScroll:true});
  $('cueStage').scrollIntoView({block:'nearest'});
}
// 练习区间取自已核对的台词时码。提前播放只影响起点，不改动原始时码。
function clipStart(range,lead){
  return Math.max(0,lines[range.first].start_ms-(lead?2000:0));
}
function beginAt(){
  return segment?clipStart(segment,$('cueLead').checked):0;
}
function finishAt(){
  return segment?lines[segment.last].end_ms:end;
}
function setSegment(next){
  segment=next;
  const scope=$('cueScope');
  if(!next){scope.textContent='全片';return}
  const a=lines[next.first], b=lines[next.last];
  scope.textContent=(a===b?a.id:a.id+' 至 '+b.id)+' · '+time(beginAt())+' – '+time(finishAt())+
    ($('cueLoop').checked?' · 循环':' · 到尾暂停');
}
function rehearse(first,last){
  if(!timed)return;
  if(first>last){failed('选段终句在起句之前，请重新选择。');return}
  setSegment({first,last});
  locate(beginAt());
  focusStage();
  startTogether(Number($('cueCount').value));
}
function finish(){
  if(!segment){update(end);stop();return}
  if($('cueLoop').checked){
    locate(beginAt());startTogether(0);
  }else locate(finishAt());
}
$('cuePractice').hidden=!timed;
$('cueRepeat').onclick=()=>rehearse(selected,selected);
$('cueShot').onclick=()=>{
  const shot=lines[selected].shot;
  if(!shot)return;
  let first=selected,last=selected;
  while(lines[first-1]?.shot===shot)first--;
  while(lines[last+1]?.shot===shot)last++;
  rehearse(first,last);
};
$('cueRange').onclick=()=>rehearse(from.selectedIndex,to.selectedIndex);
$('cueAll').onclick=()=>{
  setSegment(null);locate(0);focusStage();
  startTogether(Number($('cueCount').value));
};
$('cueLead').onchange=()=>{if(segment){setSegment(segment);locate(beginAt())}};
$('cueLoop').onchange=()=>setSegment(segment);
function failed(msg){
  stop();$('cueError').textContent=msg;
}
function useMusic(){
  return data.music && $('cueTrack').checked && position<data.music.duration_ms;
}
function frame(){
  if(!running)return;
  const now=performance.now();
  const backing=useMusic()&&!music.paused;
  const ms=data.primary?video.currentTime*1000:backing?music.currentTime*1000:anchor+(now-start)*rate();
  if(finishAt()&&ms>=finishAt()){finish();return}
  update(ms);
  if(backing&&!data.primary){anchor=position;start=now}
  // 无声画面可先于音频设备开始推进。只在起播缓冲期短暂放慢领先的画面，
  // 让已从同一点启动的伴奏跟上。绝不向前跳过声音，也不改变伴奏语速。
  const gap=data.primary&&useMusic()?video.currentTime-music.currentTime:0;
  const settle=now-start<1000&&(!data.primary?.has_audio||video.muted)&&gap>(settling ? .02 : .07);
  if(settle!==settling){
    settling=settle;
    try{video.playbackRate=settling ? .1 : rate()}
    catch{settling=false}  // 不支持低速的浏览器仍按下方的持续偏离保护处理。
  }
  // 双轨起播和变速时可能先后更新时钟。持续偏离才回退，绝不向前跳过声音。
  if(Math.abs(gap)>.15){
    driftSince??=now;
    if(now-driftSince>=300){
      locate(Math.min(music.currentTime,video.currentTime)*1000);
      $('cueError').textContent='声画进度偏离，已停回较早的位置。请从这里继续或关闭伴奏。';
      return;
    }
  }else driftSince=null;
  raf=requestAnimationFrame(frame);
}
function startTogether(seconds){
  const id=++serial;
  const tracks=[];
  if(data.primary)tracks.push(video);
  if(useMusic())tracks.push(music);
  starting=true;
  $('cueError').textContent='';
  for(const track of tracks){
    track.preload='auto';
    track.playbackRate=rate();
  }
  let readyAt=null, waitingSince=performance.now();
  function tick(){
    if(id!==serial)return;
    const now=performance.now();
    if(tracks.some(track=>track.error)){
      failed('所选媒体无法播放，请核对副本和编码。可取消伴奏或手动切句。');
      return;
    }
    if(!tracks.map(align).every(Boolean)){
      if(now-waitingSince>12000){
        failed('等待媒体定位超时。请重试、取消伴奏或手动切句。');
        return;
      }
      readyAt=null;
      count.hidden=true;
      play.textContent='准备中，点击取消';
    }else{
      waitingSince=now;
      if(readyAt===null)readyAt=now;
      const left=Math.ceil(seconds-(now-readyAt)/1000);
      if(left<=0){
        count.hidden=true;
        play.textContent='暂停';
        // 同一轮事件中发出所有播放请求，不等待一条先走再开启另一条。
        Promise.all(tracks.map(track=>track.play())).then(()=>{
          if(id!==serial)return;
          starting=false;running=true;anchor=position;start=performance.now();
          frame();
        }).catch(()=>{
          if(id===serial)failed('播放未能启动，请核对副本及编码，或关闭倒数、取消伴奏后重试。');
        });
        return;
      }
      play.textContent='取消倒数';
      count.hidden=false;count.textContent=left;
    }
    raf=requestAnimationFrame(tick);
  }
  tick();
}
function toggle(){
  if(running||starting){stop();return}
  if(finishAt()&&position>=finishAt())locate(beginAt());
  startTogether(Number($('cueCount').value));
}
for(const track of [video,music]){
  track.onloadedmetadata=track.onseeked=()=>{
    if(track.paused&&!running&&!starting&&(track===video||useMusic()))align(track);
  };
}
if(data.primary){
  video.hidden=false;
  video.preload='auto';
  video.onerror=()=>failed('无法读取对画视频，仍可手动查看提词。');
  video.onended=()=>{if(running&&video.ended)finish()};
  video.src=data.primary.url;
  $('cueSoundRow').hidden=!data.primary.has_audio;
  $('cueSound').checked=!(data.mixed&&data.music);
  video.muted=!$('cueSound').checked;
  $('cueSound').onchange=e=>video.muted=!e.target.checked;
}
if(data.music){
  music.volume=.5;
  music.onerror=()=>{if($('cueTrack').checked)failed('无法读取伴奏，取消伴奏后可继续。')};
  music.src=data.music.url;
  $('cueTrackRow').hidden=$('cueGainRow').hidden=false;
  $('cueMixInfo').textContent=data.music.version+' · '+time(data.music.duration_ms)+' · 从起点同步';
  if(data.mixed)$('cueMixInfo').textContent+=' · 默认只听独立伴奏';
  $('cueGain').oninput=e=>music.volume=Number(e.target.value)/100;
  $('cueTrack').onchange=e=>{
    if(starting){stop();return}
    if(!e.target.checked)music.pause();
    else if(running&&useMusic()){
      stop();startTogether(0);
    }
  };
}
$('cueMix').hidden=!data.primary?.has_audio&&!data.music;
$('cuePrev').onclick=()=>choose(selected-1);
$('cueNext').onclick=()=>choose(selected+1);
$('cueFirst').onclick=()=>choose(0);
$('cueBack').onclick=()=>{setSegment(null);locate(0);if(!timed)promptAt(0);focusStage()};
$('cueRate').onchange=()=>{
  anchor=position;start=performance.now();
  settling=false;
  video.playbackRate=music.playbackRate=rate();
};
play.onclick=toggle;
seek.oninput=()=>{
  const ms=Number(seek.value);
  if(ms<beginAt()||ms>finishAt())setSegment(null);
  locate(ms);
};
document.addEventListener('keydown',e=>{
  if(desk.active!=='cue'||e.defaultPrevented||e.isComposing||e.altKey||e.ctrlKey||e.metaKey||
    e.target.closest('input,textarea,select,button,summary,a,[contenteditable]'))return;
  if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
    e.preventDefault();choose(selected+(e.key==='ArrowLeft'?-1:1));
  }else if(e.code==='Space'){
    e.preventDefault();if(!e.repeat)toggle();
  }
});
// 只保存选中的台词、时钟、个人标记与显示偏好，绝不恢复播放或启动全屏。
function save(){
  return {
    line:lines[selected].id,ms:Math.floor(position),marks:[...marks].map(([line,status])=>({
      line,status,base:lines[indexOf(line)].text
    })),
    query:$('cueFind').value,filter:$('cueFilter').value,rate:$('cueRate').value,count:$('cueCount').value,
    size:Number(textSize.value),spacing:Number(spacing.value),plain:plain.checked,
    gain:Number($('cueGain').value),sound:$('cueSound').checked,track:$('cueTrack').checked,
    loop:$('cueLoop').checked,lead:$('cueLead').checked,from:from.value,to:to.value,
    segment:segment?{first:lines[segment.first].id,last:lines[segment.last].id}:null
  };
}
function asRange(value){
  return value?{first:indexOf(value.first),last:indexOf(value.last)}:null;
}
function validate(s){
  const fields=(v,keys)=>v&&typeof v==='object'&&!Array.isArray(v)&&
    Object.keys(v).length===keys.length&&keys.every(k=>Object.hasOwn(v,k));
  const option=(e,v)=>[...e.options].some(o=>o.value===v);
  const integer=(v,low,high)=>Number.isSafeInteger(v)&&v>=low&&v<=high;
  const keys=['line','ms','marks','query','filter','rate','count','size','spacing','plain',
              'gain','sound','track','loop','lead','from','to','segment'];
  if(!fields(s,keys)||indexOf(s.line)<0||indexOf(s.from)<0||indexOf(s.to)<0||typeof s.query!=='string'||
    /[\r\n]/.test(s.query)||
    !option($('cueFilter'),s.filter)||!option($('cueRate'),s.rate)||!option($('cueCount'),s.count)||
    !integer(s.gain,0,100)||!integer(s.size,20,70)||typeof s.spacing!=='number'||!integer(s.spacing*10,12,20)||
    !['plain','sound','track','loop','lead'].every(k=>typeof s[k]==='boolean')||
    (!data.primary&&s.plain)||!integer(s.ms,0,end||Number.MAX_SAFE_INTEGER)||!Array.isArray(s.marks)){
    throw Error('提词位置、显示或播放设置不适用于当前副本。');
  }
  if(s.segment!==null){
    const r=asRange(s.segment);
    if(!timed||!fields(s.segment,['first','last'])||r.first<0||r.last<r.first||
      s.ms<clipStart(r,s.lead)||s.ms>lines[r.last].end_ms)throw Error('练习选段或时码冲突。');
  }
  if(timed&&lines[lineAt(s.ms,asRange(s.segment))].id!==s.line)throw Error('提词台词与时码不符。');
  const seen=new Set();
  for(const row of s.marks){
    if(!fields(row,['line','base','status'])||indexOf(row.line)<0||seen.has(row.line)||
      row.base!==lines[indexOf(row.line)].text||!row.status||!option(mark,row.status)){
      throw Error('个人标记与台词或原值冲突。');
    }
    seen.add(row.line);
  }
}
function restore(s){
  stop();$('cueError').textContent='';
  marks.clear();s.marks.forEach(m=>marks.set(m.line,m.status));
  $('cueFind').value=s.query;$('cueFilter').value=s.filter;
  $('cueRate').value=s.rate;$('cueCount').value=s.count;
  textSize.value=s.size;spacing.value=s.spacing;plain.checked=s.plain;format();
  $('cueGain').value=s.gain;music.volume=s.gain/100;
  $('cueSound').checked=s.sound;video.muted=!s.sound;$('cueTrack').checked=s.track;
  $('cueLoop').checked=s.loop;$('cueLead').checked=s.lead;from.value=s.from;to.value=s.to;
  setSegment(asRange(s.segment));locate(s.ms);promptAt(indexOf(s.line));mark.value=marks.get(s.line)||'';
  filter();
}
function jump(target){
  if(!target)return;
  const i=target.line?indexOf(target.line):target.shot?lines.findIndex(l=>l.shot===target.shot):-1;
  if(i>=0)choose(i);
  else if(Number.isFinite(target.ms)&&end){setSegment(null);locate(target.ms);focusStage()}
}
function here(){
  const l=lines[selected], point={line:l.id};
  if(l.shot)point.shot=l.shot;
  if(timed||data.primary)point.ms=segment&&(position<l.start_ms||position>=l.end_ms)
    ?l.start_ms:Math.floor(position);
  return point;
}
$('cueToBoard').onclick=()=>desk.go('board',here());
$('cueToWatch').onclick=()=>desk.go('watch',here());
function leave(){
  stop();
  if(document.fullscreenElement===root)document.exitFullscreen().catch(()=>{});
}
setSegment(null);filter();promptAt(0);update(0);
desk.register('cue',{stop:leave,save,validate,restore,jump,position:here,count:()=>marks.size});
// 合集中的看片视图可能晚于提词注册。
queueMicrotask(()=>{
  $('cueToBoard').hidden=!desk.has('board')||!lines[selected].shot;
  $('cueToWatch').hidden=!desk.has('watch')||!timed;
});
"""
