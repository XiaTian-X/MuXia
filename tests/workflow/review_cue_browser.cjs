// 开发验收。依赖本地 Node、Playwright、Chromium、FFmpeg 和已装好幕夏依赖的 Python。
// 从仓库根执行 node tests/workflow/review_cue_browser.cjs [Python路径] [Chromium路径]。
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright');

function fixture(tmp) {
  const root = path.join(tmp, '车站');
  const folder = path.join(root, '分集', 'EP11');
  const out = path.join(tmp, '跟读');
  const env = {...process.env, HOME:tmp, USERPROFILE:tmp};
  const cli = (...args) => execFileSync(process.argv[2] || 'python',
    ['-B', 'scripts/muxia_cli.py', ...args, '--json'], {env});
  cli('init', root, '--kind', 'series');
  cli('episode', 'add', root, '--episode', 'EP11');
  const words = ['还有多久？', '快到了。', '看见灯了！'];
  fs.writeFileSync(path.join(folder, '剧本.fountain'),
    words.map((w,i) => '[[line:L'+i+']]\n@禾\n'+w).join('\n\n'));
  fs.writeFileSync(path.join(folder, '练习.srt'),
    words.map((w,i) => (i+1)+'\n00:00:0'+i*2+',000 --> 00:00:0'+(i+1)*2+',000\n'+w).join('\n\n'));
  function media(...args) {
    execFileSync('ffmpeg', ['-v','error','-nostdin','-f','lavfi','-i',...args], {cwd:folder,env});
  }
  media('color=teal:size=128x96:rate=25:duration=8','-c:v','libvpx-vp9','对画.mp4');
  media('anullsrc=duration=8','伴奏.wav');
  cli('review','cue',root,'--episode','EP11','--version','练习','--out',out,
      '--subtitles','分集/EP11/练习.srt','--video','分集/EP11/对画.mp4','--music','分集/EP11/伴奏.wav');
  return pathToFileURL(path.join(out,'index.html')).href;
}

async function check(browser, url, mode) {
  const page = await browser.newPage({offline:true});
  page.setDefaultTimeout(10000);
  await page.goto(url);
  await page.click('#cueNext');
  await page.click('#cueNext');
  await page.click('#cueBack');
  await page.click('#cuePlay');
  await page.waitForSelector('#cueCountdown');
  await page.click('#cuePlay');
  await page.selectOption('#cueCount','0');
  await page.selectOption('#cueRate','0.5');
  if (mode==='without') await page.uncheck('#cueTrack');
  // 保留真实解码器，固定模拟其中一路尚未完成定位，检查是否提前启动和事后追时。
  await page.evaluate(()=>{
    const a=document.querySelector('audio'),v=document.querySelector('video');
    window.starts=[];window.jumps=[];
    window.waiting=true;
    const state=Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype,'readyState');
    Object.defineProperty(a,'readyState',{get:()=>window.waiting?1:state.get.call(a)});
    for(const t of [a,v]){
      const play=t.play.bind(t);
      t.play=()=>{
        window.starts.push({id:t.id,position:t.currentTime,waiting:window.waiting});
        return play();
      };
      t.addEventListener('seeking',()=>{if(window.starts.length)window.jumps.push(t.currentTime)});
    }
  });
  await page.click('#cuePlay');
  if(mode==='cancel')await page.click('#cuePlay');
  if(mode==='without')await page.waitForFunction(()=>document.querySelector('video').currentTime>.1);
  else {
    await page.waitForTimeout(700);
    assert.equal(await page.evaluate(()=>window.starts.length),0);
  }
  await page.evaluate(()=>{window.waiting=false});
  if(mode==='together')await page.waitForFunction(()=>document.querySelector('audio').currentTime>.1);
  if(mode==='cancel')await page.waitForTimeout(250);
  const result=await page.evaluate(()=>({starts:window.starts,jumps:window.jumps}));
  const expected=mode==='cancel'?[]:mode==='without'?['cueVideo']:['cueMusic','cueVideo'];
  assert.deepEqual(result.starts.map(s=>s.id).sort(),expected);
  assert(result.starts.every(s=>s.position<.003 && (mode==='without'||!s.waiting)));
  assert.deepEqual(result.jumps,[]);
  await page.close();
}

// 一份命中非整毫秒帧的连续审阅，练习前置不会把目标移到前一镜。
function linked(tmp){
  const root=path.join(tmp,'车站'), folder=path.join(root,'分集','EP11'), out=path.join(tmp,'连续');
  const env={...process.env,HOME:tmp,USERPROFILE:tmp};
  const cli=(...args)=>JSON.parse(execFileSync(process.argv[2]||'python',
    ['-B','scripts/muxia_cli.py',...args,'--json'],{env})).data;
  const write=(name,text)=>fs.writeFileSync(path.join(folder,name),text);
  const hash=name=>require('node:crypto').createHash('sha256').update(fs.readFileSync(path.join(folder,name))).digest('hex');
  execFileSync('ffmpeg',['-v','error','-nostdin','-f','lavfi','-i','color=blue:size=96x128:rate=30:duration=8',
    '-c:v','libvpx-vp9','正片.mp4'],{cwd:folder,env});
  write('分镜.yaml','shots:\n- {id: S1, scene: 车站, picture: {method: capture, intent: 车到}}\n'+
    '- {id: S2, scene: 车厢, picture: {method: existing, intent: 进门}}\n');
  write('字.srt','1\n00:00:00,000 --> 00:00:01,067\n来啦\n\n2\n00:00:01,067 --> 00:00:02,000\n上车');
  const video_sha256=hash('正片.mp4'), subtitles_sha256=hash('字.srt'), plan=path.join(tmp,'选择.json');
  fs.writeFileSync(plan,JSON.stringify({
    project_id:cli('status',root).project_id,episode:'EP11',title:'早班车',version:'v1',
    board_sha256:hash('分镜.yaml'),video_sha256,subtitles_sha256,
    subtitle_frames:{video_sha256,subtitles_sha256,frames:[[0,32],[32,60]]},
    sync:{basis:'同一时序',primary_sha256:video_sha256,secondary_sha256:hash('对画.mp4'),points:[[0,0],[8000,8000]]},
    shots:[{id:'S1',start_ms:0,end_ms:1067},{id:'S2',start_ms:1067,end_ms:8000,frames:[{frame:32}]}],
    lines:[{id:'L1',shot:'S1',text:'来啦',start_ms:0,end_ms:1067},{id:'L2',shot:'S2',text:'上车',start_ms:1067,end_ms:2000}]
  }));
  cli('review','desk',root,'--episode','EP11','--version','v1','--out',out,'--plan',plan,
    '--subtitles','分集/EP11/字.srt','--video','分集/EP11/正片.mp4','--compare','分集/EP11/对画.mp4','--compare-version','v2');
  return pathToFileURL(path.join(out,'board.html')).href;
}

async function continuity(browser,url){
  const page=await browser.newPage({offline:true});
  page.setDefaultTimeout(8000);
  const click=id=>page.click('#'+id), nav=k=>page.click('[data-view="'+k+'"]');
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.goto(url);
  await page.selectOption('#shotJump','1');
  // 第 32 帧从 1066.667 ms 开始，S2 和 L2 的毫秒入点为 1067。
  // 不先选台词时，切页也必须保留本镜，不能借到前一句。
  await nav('cue');assert.match(await page.textContent('#cueName'),/L2/);
  await click('deskBack');await nav('watch');
  assert.match(await page.textContent('#watch-frame'),/ 32 /);
  await nav('board');assert.equal(await page.inputValue('#shotJump'),'1');
  await page.click('.board-line');
  await page.check('#questionOnly');await page.fill('#comment','听得清吗？');
  await nav('watch');assert.match(await page.textContent('#watch-frame'),/ 32 /);
  await nav('board');assert.equal(await page.inputValue('#shotJump'),'1');
  assert.equal(await page.inputValue('#comment'),'听得清吗？');
  await nav('cue');await click('cueRepeat');await page.check('#cueLead');
  assert.match(await page.textContent('#cueName'),/前置.*L2/);
  await page.selectOption('#cueMark','待补录');
  const [download]=await Promise.all([page.waitForEvent('download'),click('saveDesk')]);
  const progress=JSON.parse(fs.readFileSync(await download.path()));
  assert.equal(progress.states.cue.ms,0);
  assert.equal(progress.states.cue.marks[0].line,'L2');
  await page.reload();
  await page.setInputFiles('#deskFile',await download.path());await click('applyImport');
  assert.match(await page.textContent('#cueName'),/前置.*L2/);
  await click('cueToWatch');assert.match(await page.textContent('#watch-frame'),/ 32 /);
  await click('watch-b');await click('watch-cues');
  await page.locator('#watch-list button').last().click();
  assert.match(await page.textContent('#watch-frame'),/ 26 /);
  await page.fill('#watch-memo','核对');await click('watch-a');await click('watch-add');
  const [d]=await Promise.all([page.waitForEvent('download'),click('watch-export')]);
  const mark=JSON.parse(fs.readFileSync(await d.path())).marks[0];
  assert.equal(mark.index,1);assert.equal(mark.frame,26);assert.equal(mark.version,'v2');
  assert.deepEqual(errors,[]);
  await page.close();
}

(async()=>{
  const tmp=fs.mkdtempSync(path.join(require('node:os').tmpdir(),'muxia-cue-'));
  try{
    const url=fixture(tmp);
    const browser=await chromium.launch({executablePath:process.argv[3]});
    try{
      for(const mode of ['together','without','cancel'])await check(browser,url,mode);
      await continuity(browser,linked(tmp));
      console.log('提词双轨、取消准备、前置选句、跨页草稿、跨帧率及标记锁定通过');
    }finally{await browser.close()}
  }finally{fs.rmSync(tmp,{recursive:true,force:true})}
})().catch(error=>{console.error(error);process.exitCode=1});
