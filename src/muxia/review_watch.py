"""离线看片。所有时码以毫秒表示，章节和字幕归主片，手工标记归当前文件。"""

HTML = r"""
<section id="watch" class="panel" aria-label="看片与对照">
  <div id="watch-dock" class="row" hidden>
    <button id="watch-return" title="回到当前画面"></button>
    <button id="watch-toggle" class="primary">播放</button>
    <button id="watch-write">写意见</button>
  </div>
  <div id="watch-confirm" class="w-alert" hidden>
    <p id="watch-question" role="status"></p>
    <button id="watch-confirm-a">切到主片定位</button>
    <button id="watch-cancel">取消</button>
  </div>
  <div class="row w-bar">
    <div class="row" aria-label="当前操作版本">
      <button id="watch-a" aria-pressed="true"></button>
      <button id="watch-b" aria-pressed="false" hidden></button>
      <button id="watch-side" aria-pressed="false" hidden>同屏对照</button>
    </div>
    <div class="row">
      <label>放大 <select id="watch-zoom">
        <option value="1">原图</option><option value="2">2 倍</option><option value="4">4 倍</option>
      </select></label>
      <button id="watch-draw" aria-pressed="false">标记避让</button>
      <button id="watch-overlay" hidden>叠加字幕</button>
    </div>
  </div>
  <div class="w-desk">
    <div class="w-player">
      <div id="watch-stage" tabindex="0" role="group" aria-label="当前画面，空格播放或暂停"></div>
      <div id="watch-hint" role="status"></div>
      <div id="watch-axis">
        <input id="watch-position" type="range" aria-label="播放进度" min="0" value="0" step="1">
        <div id="watch-ticks" aria-hidden="true"></div>
      </div>
      <div class="row w-bar">
        <div class="row">
          <button id="watch-prev">上一帧</button>
          <button class="primary" id="watch-play">播放</button>
          <button id="watch-next">下一帧</button>
          <select id="watch-rate" aria-label="播放速度">
            <option>0.5</option><option>0.75</option><option value="1" selected>原速</option>
            <option>1.25</option><option>1.5</option><option>2</option>
          </select>
        </div>
        <div class="w-stats"><strong id="watch-clock"></strong> <span id="watch-frame"></span></div>
      </div>
      <div class="row w-extra">
        <button id="watch-start">设起点</button><button id="watch-end">至此结束</button>
        <button id="watch-loop">循环区间</button>
        <button id="watch-before">上一问题</button><button id="watch-after">下一问题</button>
      </div>
      <form id="watch-jump" class="row">
        <label>毫秒 <input id="watch-goto" type="number" min="0" value="0" required></label>
        <button id="watch-seek">定位</button>
        <span class="muted">画面聚焦时空格播放或暂停，左右键逐帧，Shift 加左右键跳 1 秒</span>
      </form>
      <details class="w-tools">
        <summary>键盘设定放大中心与避让区</summary>
        <p class="muted">按当前原画面百分比填写，左上角为零。</p>
        <form id="watch-focus" class="row">
          <label>横向 <input id="watch-x" type="number" min="0" max="100" step="any" required value="50"></label>
          <label>纵向 <input id="watch-y" type="number" min="0" max="100" step="any" required value="50"></label>
          <button>应用放大中心</button>
        </form>
        <form id="watch-rect" class="row">
          <label>左 <input id="watch-left" type="number" min="0" max="100" step="any" required value="25"></label>
          <label>上 <input id="watch-top" type="number" min="0" max="100" step="any" required value="25"></label>
          <label>宽 <input id="watch-width" type="number" min="0" max="100" step="any" required value="50"></label>
          <label>高 <input id="watch-height" type="number" min="0" max="100" step="any" required value="50"></label>
          <button>添加避让区</button>
        </form>
      </details>
      <p id="watch-sync" class="muted" hidden></p>
      <p id="watch-message" class="warn" role="status"></p>
    </div>
    <aside class="w-notes">
      <div class="row w-tabs" aria-label="定位与标记">
        <button id="watch-nav">时间点</button>
        <button id="watch-cues">字幕节奏</button>
        <button id="watch-marks">我的标记</button>
      </div>
      <div class="row w-bar">
        <span id="watch-target" class="muted"></span>
        <button id="watch-follow" aria-pressed="true">跟随播放</button>
      </div>
      <div id="watch-list" tabindex="0" aria-label="时间点及标记"></div>
      <div id="watch-draft" hidden>
        <div id="watch-bound" role="status"></div>
        <div class="row">
          <button id="watch-back">回到原位</button>
          <button id="watch-rebind">改绑到当前</button>
          <button id="watch-clear-end">取消终点</button>
          <button id="watch-discard">撤销草稿</button>
        </div>
      </div>
      <form id="watch-save" class="row">
        <input id="watch-memo" aria-label="标记说明" maxlength="300" placeholder="此处要留意什么？">
        <button id="watch-add" type="submit">加关键点</button>
      </form>
      <button id="watch-export" disabled>导出标记</button>
      <div class="muted">写首字即锁定画面。导出标记只含已添加项，草稿请保存进度。避让框不自动判断遮挡。</div>
    </aside>
  </div>
</section>
"""

CSS = r"""
#watch {margin-block:16px;font-variant-numeric:tabular-nums}
#watch .row {gap:7px;align-items:center}
#watch .w-bar {justify-content:space-between}
#watch button,#watch select,#watch input {font-size:14px;min-height:36px;max-width:100%}
#watch button {padding:7px 11px;overflow-wrap:anywhere}
#watch button[aria-pressed=true] {color:var(--accent);background:#e3f4ef;border-color:var(--accent)}
#watch .w-desk {display:grid;grid-template-columns:minmax(0,1fr) minmax(310px,29%);gap:16px;margin-top:12px}
#watch-stage {background:#101a20;border-radius:10px 10px 0 0;display:flex;align-items:center;justify-content:center;gap:4px;min-height:205px}
#watch .w-pane {flex:1 1 0;min-width:0;display:flex;flex-direction:column;align-items:center}
#watch .w-source {font-size:13px;padding:7px 9px;color:#c2d1d6;overflow-wrap:anywhere;text-align:center}
#watch .w-source[data-current=yes] {color:#79e9ce;font-weight:700}
#watch .w-clip {position:relative;overflow:hidden;touch-action:pan-y;width:min(100%, calc(45vh * var(--ratio)));aspect-ratio:var(--ratio);background:#040909}
#watch .w-film,#watch video {position:absolute;inset:0;width:100%;height:100%;display:block}
#watch .w-film {transform-origin:0 0}
#watch .w-clip[data-action=zoom] {cursor:zoom-in}
#watch .w-clip[data-action=draw] {cursor:crosshair;touch-action:none}
#watch .w-box {position:absolute;box-shadow:inset 0 0 0 2px #ffd47e;background:#ffb63822;outline:1px solid #322814;pointer-events:none}
#watch .w-sub {position:absolute;bottom:6%;left:5%;right:5%;text-align:center;pointer-events:none}
#watch .w-sub span:not(:empty) {white-space:pre-wrap;overflow-wrap:anywhere;background:#000d;color:white;font-weight:600;padding:.12em .35em;box-decoration-break:clone}
#watch-hint {font-size:13px;color:#cfdfdf;background:#1a2a30;padding:8px 13px;border-radius:0 0 10px 10px}
#watch-axis {position:relative;margin:6px 0 10px}
#watch-position {width:100%;cursor:pointer;accent-color:var(--accent);margin:0;padding:0;display:block}
#watch-ticks {position:absolute;bottom:1px;left:8px;right:8px;pointer-events:none}
#watch-ticks i {position:absolute;width:2px;height:6px;background:var(--muted)}
#watch .w-stats {font-size:14px}
#watch-frame {color:var(--muted);margin-left:4px}
#watch-jump,#watch .w-tools,#watch .w-extra {margin-top:10px}
#watch .w-tools input {width:74px}
#watch .w-tools form {margin-top:8px}
#watch .w-tools summary {font-size:14px;color:var(--accent)}
#watch-dock {position:fixed;top:4px;left:50%;transform:translateX(-50%);width:min(97%,440px);z-index:8;
 background:white;box-shadow:0 2px 7px #12262122;padding:5px;border-radius:8px}
#watch-confirm {margin-bottom:10px}
#watch-dock button {padding:5px 7px}
#watch-return {flex:1;min-width:0;white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
#watch-stage {scroll-margin-top:100px}
#watch-goto {width:110px}
#watch .muted,#watch .warn {font-size:13px;line-height:1.6}
#watch .w-notes {display:flex;flex-direction:column;gap:10px;min-width:0}
#watch .w-tabs button {padding:6px 8px;flex:auto}
#watch-list {min-height:12em;flex:1 1 0;overflow:auto;overscroll-behavior:contain;scrollbar-gutter:stable}
#watch-list button {text-align:left;width:100%;color:var(--ink);background:transparent;border:1px solid transparent;border-radius:7px}
#watch-list button:hover {background:var(--wash)}
#watch-list button[aria-current=true] {background:#e0f3ed;border-color:#95cdbd}
#watch-list small {display:block;color:var(--accent);font-size:12px;line-height:1.6}
#watch-list p {margin:6px 9px;overflow-wrap:anywhere}
#watch-list .row {flex-wrap:nowrap}
#watch-list .w-remove {flex:0 0 auto;width:auto;color:var(--muted)}
#watch-draft,#watch-confirm {padding:9px;background:var(--wash);border-radius:8px;font-size:14px;overflow-wrap:anywhere}
#watch-bound {margin-bottom:6px}
#watch .w-alert {background:#fff1cf}
#watch-draft button,#watch-list .w-remove {font-size:13px;padding:5px 6px}
#watch-list .w-actions {display:flex;flex-wrap:wrap}
#watch-memo {flex:1;min-width:80px}
#watch-sync,#watch-message {overflow-wrap:anywhere;margin:8px 0 0}
@media(max-width:920px){
 #watch .w-desk {grid-template-columns:minmax(0,1fr)}
 #watch-list {min-height:0;max-height:15em;flex:auto}
 #watch .w-clip {width:min(100%, calc(38vh * var(--ratio)))}
}
@media(max-width:540px){
 #watch {padding:10px}
 #watch button {padding:6px 8px}
 #watch-a,#watch-b {max-width:30vw!important;white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
 #watch .w-source {padding:5px 3px}
 #watch .w-bar label select {padding-inline:4px}
 #watch .w-clip {width:min(100%, calc(34vh * var(--ratio)))}
 #watch-stage {min-height:118px}
 #watch .row {gap:5px}
 #watch .w-extra button {flex:auto}
 #watch .w-sub {font-size:12px}
}
@media(max-height:530px) {
 #watch-stage {min-height:0}
 #watch .w-clip {width:min(100%,calc(36vh * var(--ratio)))}
}
"""

JS = r"""
(() => {
  const ui = key => $('watch-' + key);
  const chapters = data.chapters, points = data.points, cues = data.subtitles;
  const files = [data.primary, data.secondary].filter(Boolean);
  const marks = [], entries = [];
  const clamp = (x, hi) => Math.min(hi, Math.max(0, x));
  const pressed = (key, on) => ui(key).setAttribute('aria-pressed', String(on));
  const notice = text => {ui('message').textContent = text};
  const exact = f => f.cfr && f.frames > 0 && f.fps > 0;
  const frame = (f, ms) => Math.min(f.frames-1, Math.floor(ms * f.fps / 1000 + 1e-7));
  const shape = f => f.width===f.height ? '方形' : f.width>f.height ? '横版':'竖版';
  const name = i => (i ? 'B · ' : 'A · ') + shape(files[i])+' · '+files[i].version;
  const videoEnd = f => f.video_duration_ms || f.duration_ms;
  const frameAt = (i,ms) => exact(files[i]) && ms<videoEnd(files[i]) ? frame(files[i],ms):null;
  const hasTab = {nav:!!(chapters.length||points.length),cues:!!cues.length,marks:true};
  let active = 0, split = false, linked = false, drawing = false, drag = null;
  let draft = null, editing = null, loop = null, pending = null;
  let overlay = !!cues.length && !data.burned_in, auto = true;
  let tab = chapters.length || points.length ? 'nav' : cues.length ? 'cues' : 'marks';
  let raf = 0, lastTick = -1;

  // 只在两锚点覆盖的区间内按时间插值，两版帧率可不同。
  function mapped(i, ms) {
    if (!data.sync) return null;
    const pairs = data.sync.points;
    for (let n = 1; n < pairs.length; n++) {
      const a = pairs[n-1], b = pairs[n], j = 1-i;
      if (a[i] <= ms && ms <= b[i]) {
        const slope = (b[j] - a[j]) / (b[i]-a[i]);
        const at=a[j]+slope*(ms-a[i]);
        return {ms:Math.abs(at-Math.round(at))<1e-7 ? Math.round(at) : at, slope};
      }
    }
    return null;
  }

  const panes = files.map((f,i) => {
    const pane = el('div','','w-pane'), title = el('div','','w-source');
    const clip = el('div','','w-clip'), film = el('div','','w-film');
    const sub = el('div','','w-sub'), text = el('span','');
    const video = document.createElement('video');
    video.playsInline = true;
    video.preload = 'metadata';
    video.setAttribute('aria-label', name(i));
    const item = {pane,title,clip,film,text,video,ms:0,zoom:1,x:.5,y:.5,failed:false};
    const choice=ui(i ? 'b' : 'a');
    choice.title=choice.textContent=name(i);
    clip.style.setProperty('--ratio',f.width / f.height);
    film.append(video);
    sub.append(text);
    clip.append(film,sub);
    pane.append(title,clip);
    ui('stage').append(pane);
    video.addEventListener('loadedmetadata', () => {
      const duration = video.duration * 1000;
      if (!Number.isFinite(duration) || Math.abs(duration - f.duration_ms) > Math.max(50, 1000/(f.fps || 25))) {
        failed('播放时长与核查记录不符，请复核原件');
        return;
      }
      if (video.videoWidth && video.videoHeight) clip.style.setProperty('--ratio', video.videoWidth / video.videoHeight);
      video.currentTime = item.ms / 1000;
      refresh();
    });
    function failed(reason) {
      item.failed = true;
      title.textContent = name(i) + ' · ' + reason;
      clip.hidden = true;
      stop();
      refresh();
    }
    video.addEventListener('error',()=>failed('文件缺失或浏览器不能解码，请核对离线包'));
    video.addEventListener('seeking',refresh);
    video.addEventListener('seeked',refresh);
    video.addEventListener('ended',()=>{
      if (active!==i || desk.active!=='watch' || !video.ended) return;
      stop();
      if (loop) {seek(loop.ms);toggle()}
      else seek(f.duration_ms);
    });
    video.src = f.url;
    clip.addEventListener('pointerdown', e => startBox(i,e));
    clip.addEventListener('pointermove', e => moveBox(i,e));
    clip.addEventListener('pointerup', e => finishBox(i,e));
    clip.addEventListener('pointercancel', cancelBox);
    return item;
  });
  const current = () => panes[active];
  const pairReady = () => panes.length===2 && !panes.some(p=>p.failed);
  const mapping = () => pairReady() ? mapped(active,current().ms) : null;
  const primaryTime = () => active===0 ? current().ms : mapping()?.ms;
  const now = () => current().video.paused ? current().ms : clamp(current().video.currentTime*1000,files[active].duration_ms);
  function reveal() {
    ui('stage').focus({preventScroll:true});
    const rect=ui('stage').getBoundingClientRect();
    if(rect.top<80 || rect.bottom>innerHeight-100) ui('stage').scrollIntoView({block:'center'});
  }
  function locate(i,ms) {
    const p = panes[i];
    p.ms = clamp(ms,files[i].duration_ms);
    if (p.video.readyState && !p.failed && p.video.currentTime!==p.ms/1000) p.video.currentTime = p.ms / 1000;
  }
  function follow() {
    const other = panes[1-active], link = mapping();
    linked = link !== null;
    if (!other) return;
    if (!link) {other.video.pause(); return}
    if (!split && !current().video.paused) return;
    const v = other.video, speed = current().video.playbackRate * link.slope;
    if (!split || current().video.paused || speed < .25 || speed > 4) {
      v.pause();
      locate(1-active,link.ms);
    } else {
      // 同屏播放时解码器可能漂移。暂停后重新核对对应时刻。
      if (Math.abs(v.currentTime*1000-link.ms) > 60 || v.paused) locate(1-active,link.ms);
      other.ms = v.currentTime*1000;
      if (v.playbackRate!==speed) v.playbackRate = speed;
      if (v.paused && v.readyState && link.ms < files[1-active].duration_ms)
        v.play().catch(err=>{if (err.name!=='AbortError') notice('对照播放受限，可暂停后核对对应时刻。')});
    }
  }
  function stop() {
    cancelAnimationFrame(raf);
    raf = 0;
    const p = current();
    const playing = !p.video.paused;
    if (playing) p.ms = now();
    panes.forEach(q=>q.video.pause());
    // 仅切换版本时，保留已移出映射范围的另一版位置。
    if (playing) follow();
    refresh();
  }
  function seek(ms) {
    cancelBox();
    pending=null;
    if (loop && (ms<loop.ms || ms>=loop.end_ms)) loop=null;
    stop();
    locate(active,ms);
    follow();
    refresh();
  }
  function tick() {
    const v = current().video;
    if (v.paused || desk.active!=='watch') {raf=0;return}
    current().ms = now();
    if (loop && current().ms>=loop.end_ms) locate(active,loop.ms);
    follow();
    refresh();
    raf = requestAnimationFrame(tick);
  }
  function toggle() {
    const p = current(), v = p.video;
    if (!v.paused) {stop();return}
    if (p.failed) return;
    if (loop && (p.ms<loop.ms || p.ms>=loop.end_ms)) seek(loop.ms);
    else if (p.ms >= files[active].duration_ms || v.ended) seek(0);
    setDrawing(false);
    v.playbackRate = Number(ui('rate').value);
    v.play().then(()=>{if (v===current().video && !v.paused && !raf) tick()})
      .catch(err=>{if (err.name!=='AbortError') notice('浏览器无法播放此版本，请核对文件与编码。')});
  }
  function select(i) {
    stop();
    setDrawing(false);
    pending=null;
    if (i!==active) loop=null;
    active = i;
    panes.forEach((p,n)=>{p.video.muted = n!==i});
    ui('zoom').value = current().zoom;
    fillCenter();
    lastTick = -1;
    notice('');
    ticks();
    refresh();
  }
  function step(delta) {
    const f = files[active];
    if (!exact(f) || current().failed) return;
    stop();
    const at = current().ms;
    const n = (at>=videoEnd(f) ? f.frames : frame(f,at)) + delta;
    // 帧内定位，避免浏览器时基舍入落到前帧。
    if (n>=0 && n<f.frames) seek((n+.5)*1000/f.fps);
  }

  function refresh() {
    const p = current(), f = files[active], synced = linked && pairReady();
    const ms = Math.floor(p.ms + 1e-6), main=primaryTime();
    const paused = p.video.paused;
    panes.forEach((q,i)=>{
      q.pane.hidden = !split && i!==active;
      q.title.dataset.current = i===active ? 'yes':'no';
      if (q.failed) return;
      const source = files[i], pos = Math.floor(q.ms + 1e-6);
      const count = exact(source) && q.ms < videoEnd(source) ? ' · 帧 '+frame(source,q.ms) : '';
      q.title.textContent = name(i)+' · '+time(pos)+count+(split && i===active?' · 当前':'')+
        (q.video.seeking?' · 定位中':'');
      q.clip.dataset.action = i!==active ? '' : drawing ? 'draw' : q.zoom>1 ? 'zoom':'';
    });
    pressed('a',active===0);
    pressed('b',active===1);
    pressed('side',split);
    pressed('draw',drawing);
    ui('play').disabled = p.failed || !p.video.readyState;
    ui('play').textContent = paused ? '播放':'暂停';
    ui('prev').disabled = p.failed || !exact(f) || (ms < videoEnd(f) && !frame(f,p.ms));
    ui('next').disabled = p.failed || !exact(f) || frame(f,p.ms)>=f.frames-1;
    ui('draw').disabled = p.failed || p.ms>=videoEnd(f) || !p.video.readyState;
    ui('add').disabled = panes[draft?.index??active].failed;
    ui('position').max = ui('goto').max = f.duration_ms;
    ui('position').value = ms;
    ui('position').setAttribute('aria-valuetext',time(ms));
    if (document.activeElement!==ui('goto')) ui('goto').value = ms;
    ui('clock').textContent = time(ms)+' / '+time(f.duration_ms);
    ui('toggle').textContent = paused ? '播放':'暂停';
    ui('toggle').disabled = ui('play').disabled;
    ui('return').textContent = (active?'B ':'A ')+shape(f)+' '+time(ms)+' · 回看';
    ui('frame').textContent = p.failed ? '无法核对画面' : !exact(f) ? '可变或未核帧率，仅按时间定位' :
      p.ms>=videoEnd(f) ? '画面已结束' : '第 '+frame(f,p.ms)+' 帧（从 0 起）';
    const mode = !pairReady() ? '对照不可用' : !synced ? '独立定位' :
      paused ? '已按时码定位' : '按时码跟随，暂停后核对';
    ui('hint').textContent = p.failed ? '当前仅显示导出时的时间记录，无法播放或标记此版本。' :
      drawing ? '在当前画面拖出避让区域，Esc 取消' :
      p.zoom>1 ? '点击当前画面选择放大中心' :
      panes.length>1 ? mode+' · 切换 A / B 选择操作对象' : '画面按原比例显示';
    ui('sync').textContent = data.sync ? '对应依据 · '+data.sync.basis+'。仅在标定范围内联动，超出范围独立定位。' :
      '缺少时间对应依据。两个版本分别保留位置，切换时不联动。';
    ui('confirm').hidden = pending===null;
    ui('target').textContent = tab==='marks' ? '标记归各自版本' :
      active ? main===undefined ? '主片时间点 · 暂无对应' : '主片时间点 · 定位到 B' : '主片时间点 · 定位到 A';
    pressed('overlay',overlay);
    if (cues.length) panes.forEach((q,i)=>{
      const at = i===active ? main : i===0 ? q.ms : mapped(1,q.ms)?.ms;
      const live = overlay ? cues.filter(c=>c.start_ms<=at && at<c.end_ms) : [];
      const line=live.map(c=>c.text).join('\n');
      if (q.text.textContent!==line) q.text.textContent=line;
    });
    if (lastTick!==ms) {
      for (const {i,button,start,end} of entries) {
        const at = i===null ? main : i===active ? p.ms : undefined;
        const on = String(start<=at && at<end);
        if (button.getAttribute('aria-current')!==on) {
          button.setAttribute('aria-current',on);
          if (on==='true' && auto && desk.active==='watch') {
            const list=ui('list'), rect=list.getBoundingClientRect(), box=button.getBoundingClientRect();
            if (box.top<rect.top || box.bottom>rect.bottom) list.scrollTop+=box.top-rect.top-rect.height/4;
          }
        }
      }
      lastTick = ms;
    }
    renderDraft();
    drawSaved();
  }

  function jumpTo(i,ms) {
    if (i!==active) select(i);
    seek(ms);
    reveal();
  }
  function jumpPrimary(ms) {
    if (!active) return jumpTo(0,ms);
    const target=pairReady() && mapped(0,ms);
    if (target) return jumpTo(1,target.ms);
    stop();
    pending=ms;
    ui('question').textContent='B 无法对应主片 '+time(ms)+'，要切到 A 吗？草稿仍保留在原版。';
    ui('confirm').hidden=false;
    ui('confirm-a').focus({preventScroll:true});
    ui('confirm').scrollIntoView({block:'start'});
  }
  function row(i,text,detail,start,end=start+1,landing=start) {
    const button=el('button',text);
    button.append(el('small',detail));
    button.onclick=()=>i===null ? jumpPrimary(landing) : jumpTo(i,start);
    entries.push({i,button,start,end});
    return button;
  }
  function hint(text) {ui('list').append(el('p',text,'muted'))}
  function tabs(key) {
    tab=key;
    const list = ui('list');
    list.replaceChildren();
    entries.length=0;
    lastTick = -1;
    pending=null;
    for (const id of Object.keys(hasTab)) pressed(id,id===key);
    if (key==='nav') {
      if (chapters.length) {
        hint('主片章节');
        chapters.forEach(({label,ms},i)=>{
          list.append(row(null,label,time(ms),ms,chapters[i+1]?.ms ?? files[0].duration_ms));
        });
      }
      if (points.length) {
        hint('主片关键点');
        points.forEach(({label,ms})=>list.append(row(null,label,time(ms),ms)));
      }
    } else if (key==='cues') {
      hint('原始入出点 · 选句跳至首个有效帧，无帧依据时按入点定位');
      cues.forEach(c=>{
        const span = c.end_ms-c.start_ms;
        const rate = Array.from(c.text.replace(/\s/g,'')).length*1000/span;
        const first = exact(files[0]) && Number.isInteger(c.frame) ? ' · 帧 '+c.frame : '';
        const detail = time(c.start_ms)+'–'+time(c.end_ms)+first+' · '+rate.toFixed(1)+' 字/秒';
        list.append(row(null,c.text,detail,c.start_ms,c.end_ms,captionLanding(c)));
      });
    } else {
      if (!marks.length) hint('添加关键点，或设起点后移动至终点，添加区间意见。');
      marks.forEach((m,n)=>{
        const area = el('div','','w-actions');
        const label = m.rect ? '避让区' : m.end_ms ? '区间' : '关键点';
        list.append(row(m.index,m.label||label,label+' · '+describe(m),m.ms,m.end_ms),area);
        function action(label,fn){
          const b=el('button',label,'w-remove');
          b.setAttribute('aria-label',label+' '+time(m.ms));
          b.onclick=fn;
          area.append(b);
        }
        if (m.end_ms) action('循环此段',()=>repeat(m));
        action('修改',()=>{
          if (draft) return alertDraft('请先保存或撤销当前草稿。');
          editing=n;
          draft={...m};
          ui('memo').value=m.label;
          jumpTo(m.index,m.ms);
          ui('memo').focus();
          changed();
        });
        action('移除',()=>{
          if (editing===n) return alertDraft('请先结束这条标记的修改。');
          if (editing!==null && editing>n) editing--;
          marks.splice(n,1);
          loop=null;
          tabs('marks');
          changed();
        });
      });
    }
    ui('export').disabled = !marks.length;
    ui('export').textContent = marks.length ? '导出标记（'+marks.length+'）':'导出标记';
    refresh();
  }
  function ticks() {
    const frag = document.createDocumentFragment();
    const duration=files[active].duration_ms;
    function add(ms) {
      if (ms===undefined) return;
      const t=el('i','');
      t.style.left=(100*ms/duration)+'%';
      frag.append(t);
    }
    for (const {ms} of [...chapters,...points]) add(active ? mapped(0,ms)?.ms : ms);
    for (const m of marks) if (m.index===active) {add(m.ms);add(m.end_ms)}
    ui('ticks').replaceChildren(frag);
  }
  function autoFollow(on) {
    auto=on;
    pressed('follow',auto);
    ui('follow').textContent=auto?'跟随播放':'恢复跟随';
    if (on) {
      for (const entry of entries) entry.button.removeAttribute('aria-current');
      lastTick=-1;
      refresh();
    }
  }

  function describe(m) {
    return name(m.index)+' · '+time(m.ms)+(m.frame===null?'':' · 帧 '+m.frame)+(m.end_ms?' 至 '+time(m.end_ms):'');
  }
  function anchor() {
    const f=files[active],ms=current().ms;
    return {index:active,version:f.version,sha256:f.sha256,ms,frame:frameAt(active,ms),label:ui('memo').value};
  }
  function renderDraft() {
    const moved=draft && (draft.index!==active || draft.ms!==current().ms);
    ui('draft').hidden=!draft;
    if (draft) {
      ui('draft').classList.toggle('w-alert',!!moved);
      const msg=(editing===null?'草稿锁定 ':'修改锁定 ')+describe(draft);
      if (ui('bound').textContent!==msg) ui('bound').textContent=msg;
      ui('back').disabled=!moved;
      ui('rebind').disabled=!moved || !!draft.rect || current().failed;
      ui('clear-end').hidden=!draft.end_ms;
    }
    const action=editing!==null?'保存修改':draft?.end_ms?'添加区间':'加关键点';
    if (action!==ui('add').textContent) ui('add').textContent=action;
    ui('start').disabled=!!draft || current().failed;
    ui('end').disabled=!draft || draft.index!==active || draft.rect || draft.ms>=current().ms;
    ui('loop').disabled=!loop && !draft?.end_ms;
    ui('loop').textContent=loop?'退出循环':'循环区间';
    ui('before').disabled=ui('after').disabled=!marks.length;
  }
  function changed() {
    ticks();
    refresh();
    desk.changed();
  }
  function alertDraft(msg) {
    notice(msg);
    ui('message').scrollIntoView({block:'nearest'});
  }
  function begin() {
    if (!draft) {stop();notice('');draft=anchor()}
    draft.label=ui('memo').value;
    changed();
  }
  function discard() {
    draft=editing=loop=null;
    ui('memo').value='';
    notice('');
    changed();
  }
  function commit(rect) {
    stop();
    if (rect && ui('draw').disabled) return;
    if (rect && draft && (draft.index!==active || draft.ms!==current().ms || draft.end_ms || editing!==null))
      return alertDraft('避让区需要当前画面。请先处理原草稿，或回到锁定的原位置。');
    const m=draft || anchor();
    if (panes[m.index].failed) return alertDraft('原版无法播放，请核对离线副本。');
    if (rect) m.rect=rect;
    if (editing!==null) marks[editing]=m;
    else marks.push(m);
    discard();
    tabs('marks');
    ui('list').scrollTop=ui('list').scrollHeight;
    notice('已添加至 '+describe(m));
  }
  function repeat(m) {
    jumpTo(m.index,m.ms);
    loop={index:m.index,ms:m.ms,end_ms:m.end_ms};
    toggle();
  }
  function adjacent(dir) {
    const sorted=marks.filter(m=>m.index===active).sort((a,b)=>dir*(a.ms-b.ms));
    const next=sorted.find(m=>dir*(m.ms-current().ms)>0)||sorted[0];
    if (next) jumpTo(next.index,next.ms);
    else alertDraft('当前版本暂无问题，请在“我的标记”中选取其他版本。');
  }
  ui('export').onclick = ()=>download('看片标记.json',{
    basis:data.basis, coordinates:'相对原图左上角，宽高及位置均为 0 到 1 的比例', marks
  });
  function fillCenter() {
    ui('x').value=current().x*100;
    ui('y').value=current().y*100;
  }
  function zoom() {
    const p=current(), z=Number(ui('zoom').value);
    p.zoom=z;
    transform(p);
    refresh();
  }
  function transform(p) {
    const z=p.zoom;
    const x=clamp(p.x*z-.5,z-1), y=clamp(p.y*z-.5,z-1);
    p.film.style.transform='translate('+(-x*100)+'%,'+(-y*100)+'%) scale('+z+')';
  }
  function coord(e) {
    const box=current().film.getBoundingClientRect();
    return [clamp((e.clientX-box.left)/box.width,1),clamp((e.clientY-box.top)/box.height,1)];
  }
  function place(box,r) {
    for (const [k,v] of Object.entries(r)) box.style[k]=v*100+'%';
  }
  function drawSaved() {
    panes.forEach((p,index)=>{
      p.film.querySelectorAll('.w-saved').forEach(box=>box.remove());
      for (const m of marks) {
        if (!m.rect || m.index!==index) continue;
        const f=files[index];
        const same = exact(f) ? p.ms<videoEnd(f) && frame(f,m.ms)===frame(f,p.ms) : Math.abs(m.ms-p.ms)<1;
        if (!same) continue;
        const box=el('div','','w-box w-saved');
        place(box,m.rect);
        p.film.append(box);
      }
    });
  }
  function cancelBox() {
    if (drag) drag.box.remove();
    drag=null;
  }
  function setDrawing(on) {
    cancelBox();
    drawing=on;
    refresh();
  }
  function startBox(i,e) {
    if (e.button!==0 || !e.isPrimary || drag || panes[i].failed) return;
    if (i!==active) {select(i); return}
    const [x,y]=coord(e);
    if (!drawing) {
      current().x=x;
      current().y=y;
      fillCenter();zoom();
      return;
    }
    const box=el('div','','w-box');
    current().clip.setPointerCapture(e.pointerId);
    current().film.append(box);
    drag={x,y,box};
    moveBox(i,e);
  }
  function moveBox(i,e) {
    if (!drag || i!==active || !e.isPrimary) return;
    const [x,y]=coord(e);
    drag.rect={left:Math.min(x,drag.x),top:Math.min(y,drag.y),width:Math.abs(x-drag.x),height:Math.abs(y-drag.y)};
    place(drag.box,drag.rect);
  }
  function finishBox(i,e) {
    if (!drag || i!==active || !e.isPrimary) return;
    moveBox(i,e);
    const rect=drag.rect;
    cancelBox();
    if (rect.width*files[i].width < 1 || rect.height*files[i].height < 1) return;
    setDrawing(false);
    commit(rect);
  }


  function snapshot() {
    return JSON.parse(JSON.stringify({
      active,split,tab,auto,overlay,editing,draft,marks,loop,rate:ui('rate').value,
      panes:panes.map(({ms,zoom,x,y},i)=>({ms:i===active?now():ms,zoom,x,y}))
    }));
  }
  function validate(obj) {
    function check(ok) {if (!ok) throw Error('看片进度与当前版本、时码或标记不符。')}
    function shapeOf(value,keys) {
      check(value && typeof value==='object' && !Array.isArray(value) &&
        Object.keys(value).sort().join(' ')===keys.split(' ').sort().join(' ') &&
        keys.split(' ').every(k=>Object.hasOwn(value,k)));
    }
    const index=i=>Number.isInteger(i) && i>=0 && i<files.length;
    const inRange=(n,max)=>Number.isFinite(n) && n>=0 && n<=max;
    function timing(m) {
      check(index(m.index) && inRange(m.ms,files[m.index].duration_ms));
      if ('end_ms' in m) check(inRange(m.end_ms,files[m.index].duration_ms) && m.end_ms>m.ms);
    }
    function validMark(m) {
      shapeOf(m,'index version sha256 ms frame label'+(m?.rect?' rect':'')+(m?.end_ms?' end_ms':''));
      timing(m);
      const f=files[m.index];
      check(m.version===f.version && m.sha256===f.sha256 && m.frame===frameAt(m.index,m.ms));
      check(typeof m.label==='string' && m.label.length<=300 && !/[\r\n]/.test(m.label));
      if (m.rect) {
        shapeOf(m.rect,'left top width height');
        check(!m.end_ms && m.ms<videoEnd(f) && fits(m.rect));
      }
    }
    shapeOf(obj,'active split tab auto overlay editing draft marks loop rate panes');
    check(index(obj.active) && typeof obj.split==='boolean' && (!obj.split || files.length===2));
    check(typeof obj.auto==='boolean' && typeof obj.overlay==='boolean' && (!obj.overlay || cues.length>0));
    check(typeof obj.tab==='string' && Object.hasOwn(hasTab,obj.tab) && hasTab[obj.tab]);
    check([...ui('rate').options].some(o=>o.value===obj.rate));
    check(Array.isArray(obj.panes) && obj.panes.length===files.length);
    obj.panes.forEach((p,i)=>{
      shapeOf(p,'ms zoom x y');
      check(inRange(p.ms,files[i].duration_ms) && [1,2,4].includes(p.zoom) && inRange(p.x,1) && inRange(p.y,1));
    });
    check(Array.isArray(obj.marks));
    obj.marks.forEach(validMark);
    if (obj.draft!==null) validMark(obj.draft);
    if (obj.editing!==null) {
      check(obj.draft && Number.isInteger(obj.editing) && obj.editing>=0 && obj.editing<obj.marks.length);
      const original=obj.marks[obj.editing];
      if (original.rect || obj.draft.rect)
        check(obj.draft.index===original.index && obj.draft.ms===original.ms &&
          JSON.stringify(obj.draft.rect)===JSON.stringify(original.rect));
    } else check(!obj.draft?.rect);
    if (obj.loop!==null) {
      shapeOf(obj.loop,'index ms end_ms');
      timing(obj.loop);
      check(obj.loop.index===obj.active && [obj.draft,...obj.marks].some(m=>m && m.index===obj.active &&
        m.ms===obj.loop.ms && m.end_ms===obj.loop.end_ms));
    }
  }
  function restore(saved) {
    const obj=JSON.parse(JSON.stringify(saved));
    stop();
    setDrawing(false);
    marks.splice(0,marks.length);
    for (const m of obj.marks) marks.push(m);
    ({active,split,tab,overlay,editing,draft,loop,auto}=obj);
    pending=null;
    ui('memo').value=draft?.label||'';
    ui('rate').value=obj.rate;
    obj.panes.forEach(({ms,zoom:z,x,y},i)=>{
      const p=panes[i];
      Object.assign(p,{zoom:z,x,y});
      p.video.muted=i!==active;
      p.video.playbackRate=Number(obj.rate);
      transform(p);
      locate(i,ms);
    });
    ui('zoom').value=current().zoom;
    linked=!!mapping() && Math.abs(mapping().ms-panes[1-active].ms)<.001;
    fillCenter();
    notice('');
    tabs(tab);
    ticks();
    autoFollow(auto);
  }
  function position() {
    const ms=active ? mapped(1,now())?.ms : now();
    return ms===undefined ? {} : {ms:Math.floor(ms+1e-6)};
  }
  function fits(r) {
    return Object.values(r).every(n=>Number.isFinite(n) && n>=0 && n<=1) &&
      r.width>0 && r.height>0 && r.left+r.width<=1 && r.top+r.height<=1;
  }

  ui('b').hidden=ui('side').hidden=ui('sync').hidden=files.length<2;
  ui('overlay').hidden=!cues.length;
  if(data.burned_in) ui('overlay').title='原片已有烧录字幕，默认不重复叠加';
  ui('overlay').onclick=()=>{overlay=!overlay;refresh()};
  for(const k of Object.keys(hasTab)){
    ui(k).hidden=!hasTab[k];
    ui(k).onclick=()=>tabs(k);
  }
  ui('a').onclick=()=>select(0);
  ui('b').onclick=()=>select(1);
  ui('side').onclick=()=>{stop(); split=!split; refresh()};
  ui('prev').onclick=()=>step(-1);
  ui('next').onclick=()=>step(1);
  ui('play').onclick=toggle;
  ui('rate').onchange=()=>{current().video.playbackRate=Number(ui('rate').value)};
  ui('position').oninput=()=>seek(Number(ui('position').value));
  ui('jump').onsubmit=e=>{e.preventDefault();seek(Number(ui('goto').value));reveal()};
  ui('confirm-a').onclick=()=>{if(pending!==null)jumpTo(0,pending)};
  ui('cancel').onclick=()=>{pending=null;refresh()};
  ui('memo').oninput=begin;
  ui('save').onsubmit=e=>{e.preventDefault();commit()};
  ui('back').onclick=()=>jumpTo(draft.index,draft.ms);
  ui('rebind').onclick=()=>{
    stop();
    if (!draft || draft.rect) return;
    const next=anchor();
    if (draft.end_ms) {
      next.end_ms=next.ms+(draft.end_ms-draft.ms);
      if (next.end_ms>files[active].duration_ms) return alertDraft('区间超出片长，请先取消终点。');
    }
    draft=next;
    loop=null;
    changed();
  };
  ui('discard').onclick=discard;
  ui('start').onclick=begin;
  ui('end').onclick=()=>{
    stop();
    if (draft && !draft.rect && draft.index===active && draft.ms<current().ms) {
      draft.end_ms=current().ms;
      loop=null;
      changed();
    }
  };
  ui('clear-end').onclick=()=>{delete draft.end_ms;loop=null;changed()};
  ui('loop').onclick=()=>{if(loop){loop=null;stop()}else if(draft?.end_ms)repeat(draft)};
  ui('before').onclick=()=>adjacent(-1);
  ui('after').onclick=()=>adjacent(1);
  ui('draw').onclick=()=>{stop(); setDrawing(!drawing)};
  ui('zoom').onchange=zoom;
  const pct=id=>Number(ui(id).value)/100;
  ui('focus').onsubmit=e=>{
    e.preventDefault();
    current().x=pct('x');
    current().y=pct('y');
    if (ui('zoom').value==='1') ui('zoom').value='2';
    zoom();
    reveal();
  };
  ui('rect').onsubmit=e=>{
    e.preventDefault();
    const rect={left:pct('left'),top:pct('top'),width:pct('width'),height:pct('height')};
    if (!fits(rect)) return alertDraft('请输入有面积且完整位于画面内的区域。');
    if (ui('draw').disabled) return alertDraft('请先定位至可播放的画面。');
    commit(rect);
  };
  ui('follow').onclick=()=>autoFollow(!auto);
  for(const type of ['wheel','touchmove','keydown']) ui('list').addEventListener(type,()=>{
    if(auto && desk.active==='watch') autoFollow(false);
  },{passive:true});
  ui('list').onpointerdown=e=>{if(e.target===ui('list'))autoFollow(false)};
  function showDock(){
    if (desk.active!=='watch') return;
    const rect=ui('stage').getBoundingClientRect();
    ui('dock').hidden=rect.bottom>90 || $('watch').getBoundingClientRect().bottom<80;
  }
  window.addEventListener('scroll',showDock,{passive:true});
  ui('return').onclick=reveal;
  ui('toggle').onclick=toggle;
  ui('write').onclick=()=>ui('memo').focus();
  document.addEventListener('keydown',e=>{
    if (desk.active!=='watch' || e.defaultPrevented || e.isComposing || e.altKey || e.ctrlKey || e.metaKey ||
        e.target.closest('input,select,textarea,summary,button,a,[contenteditable]')) return;
    if (e.key==='Escape') {setDrawing(false); return}
    if (e.key===' ') {if (!e.repeat) toggle()}
    else if (e.key==='ArrowLeft' || e.key==='ArrowRight') {
      const dir = e.key==='ArrowLeft' ? -1 : 1;
      if (e.shiftKey) seek(current().ms+dir*1000);
      else step(dir);
    } else return;
    e.preventDefault();
  });
  tabs(tab);
  follow();
  select(0);
  desk.register('watch',{
    stop,save:snapshot,validate,restore,position,
    jump:target=>{if (Number.isFinite(target?.ms)) jumpPrimary(target.ms)},
    count:()=>marks.length+Number(!!draft)
  });
})();
"""
