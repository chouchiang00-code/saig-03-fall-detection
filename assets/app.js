'use strict';
const $=id=>document.getElementById(id);
const $all=q=>Array.from(document.querySelectorAll(q));
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icon=name=>'<svg class="ico" aria-hidden="true"><use href="/assets/icons.svg#'+name+'"/></svg>';
$all('i[data-ico]').forEach(i=>i.outerHTML=icon(i.dataset.ico));
const fmt=n=>Number.isFinite(n)?Number(n.toFixed(2)).toLocaleString('zh-CN'):'—';
const dur=n=>Number.isFinite(n)?n.toFixed(1):'—';
const modeName=m=>({fresh:'重新推理',realtime:'原速分析',recompute:'规则复算'})[m]||m;
const wall=t=>t?t.replace('T',' ').replace(/\.\d+(?=[+-]|Z)/,''):'未提供';
const when=t=>wall(t).replace(/([+-]\d\d:\d\d|Z)$/,'');
const ui={src:null,run:null,idx:0,track:'',busy:false,code:'',info:null,
  actions:[],csv:null,filter:'',page:0,query:'',deleting:null,follow:true,latencies:{}};
const curr=()=>ui.run?.frames?.[ui.idx];
const decision=()=>curr()?.decision;
const meta=()=>ui.src?.items?.[ui.idx]?.meta;
const subject=()=>decision()?.people.find(p=>p.track===ui.track)||decision()?.people.find(p=>p.track===decision()?.focus);
const imageUrl=(source,i,thumb=false)=>'/api/image/'+source+'/'+i+(thumb?'?thumb=true':'');
const imageAt=(i,thumb)=>imageUrl(ui.src.source,i,thumb);
const events=()=>ui.run?.frames?.flatMap(f=>f.decision.events.map(e=>({...e,seq:f.seq})))||[];
const focusedEvent=()=>events().find(e=>e.event_id===subject()?.event_id);
const reviews=(seq,event)=>ui.run?.reviews.filter(r=>event?r.event_id===event:!r.event_id&&r.seq===seq)||[];
const currentReviews=()=>reviews(focusedEvent()?.seq??ui.idx,focusedEvent()?.event_id);
const tone=state=>state==='已提示'?'event':['疑似倒地','持续观察'].includes(state)?'pending':['未见倒地','已恢复'].includes(state)?'clear':'';
const detail=entries=>'<div class="details">'+entries.map(([k,v])=>'<div><span>'+esc(k)+'</span><b>'+esc(v)+'</b></div>').join('')+'</div>';
const tag=(s,style='')=>'<span class="smalltag '+style+'">'+esc(s)+'</span>';
let to;
function toast(s){$('toast').textContent=s;$('toast').hidden=false;clearTimeout(to);to=setTimeout(()=>$('toast').hidden=true,3600)}
async function api(path,data,stream=false){
  const opts={cache:'no-store'};
  if(data!==undefined){
    opts.method='POST';opts.headers={'X-Workbench':'03'};
    if(data instanceof FormData) opts.body=data;
    else{opts.headers['Content-Type']='application/json';opts.body=JSON.stringify(data)}
  }
  let r;
  try{r=await fetch('/api/'+path,opts)}catch{throw Error('本机服务未连接，请启动工作台后重试。')}
  if(!r.ok){
    const msg=await r.json().catch(()=>null);
    throw Error(msg?.error||'操作未成功，请检查本机服务或重新导入。');
  }
  return stream?r:r.json();
}
function showStatus(info){
  ui.info=info;
  $('modelText').textContent=info.ready?info.models.length+' 个模型已加载 · CPU':'模型未加载';
  $('modelStatus').querySelector('.dot').classList.toggle('bad',!info.ready);
  $('modelMode').options[0].disabled=!info.optional_ready;
  if(!info.optional_ready||!ui.run)$('modelMode').value=info.optional_ready?'combined':'pose';
  $('modelError').hidden=info.ready&&info.optional_ready;
  $('modelError').querySelector('span').textContent=info.error||info.optional_error||'';
  sync();
}
function sync(){
  const active=!!ui.src,busy=ui.busy,ran=ui.run?.status==='完成';
  $all('[data-lock],[data-open]').forEach(el=>el.disabled=busy);
  $('start').disabled=busy||!active||!ui.info?.ready;
  $('fresh').disabled=busy||!active||!ui.info?.ready;
  $('recompute').disabled=busy||!ran;
  $('realtime').disabled=busy||!active||ui.src.total===1;
  $('export').disabled=busy||!ran;
  $('prev').disabled=!active||ui.idx===0;
  $('next').disabled=!active||ui.idx>=ui.src.total-1;
  $('trigger').disabled=events().length===0;
  $('zoom').disabled=!active;
  $('review').disabled=!curr()||busy;
  $('details').disabled=!curr();
  $('navHistory').disabled=busy;$('allHistory').disabled=busy;
  $('persons').disabled=busy&&ui.follow;
  $('reload').disabled=busy;
  $('start').querySelector('span').textContent=busy?'处理中':($('realtime').checked&&active&&ui.src.total>1?'原速分析':'开始分析');
  if(ran){
    $('exportCsv').href='/api/export/'+ui.run.run+'/csv';
    $('exportJson').href='/api/export/'+ui.run.run+'/json';
  }
}
function lock(value){ui.busy=value;sync()}
async function discardPending(){
  if(ui.src&&!ui.run){
    await api('clear/'+ui.src.source+'?pending=true',{}).catch(()=>null)
  }
}
function mount(src,code='',run=null,idx=0){
  ui.src=src;ui.code=code;ui.run=run;ui.idx=idx;ui.track='';ui.follow=true;
  if(src?.total===1)$('realtime').checked=false;
  if(run)$('threshold').value=run.params.threshold;
  film();render();
  if(src?.warnings.length)toast(src.warnings[0]+(src.warnings.length>1?' 等 '+src.warnings.length+' 处':''));
}
function film(){
  $('frames').innerHTML=ui.src?ui.src.items.map(({seq,meta:m})=>'<button data-seq="'+seq+'" class="frame" title="'+esc(m.relative_path+' · '+wall(m.captured_at))+'"><img src="'+imageAt(seq,true)+'" alt="第 '+(seq+1)+' 张"><small></small></button>').join(''):'';
  $all('.frame').forEach(b=>b.onclick=()=>jump(+b.dataset.seq));
}
function markFilm(){
  const nodes=$all('.frame');
  const panel=$('frames');
  const visible=Math.max(1,Math.floor((panel.clientWidth+4)/75));
  const itemW=(panel.clientWidth-2-(visible-1)*6)/visible;
  nodes.forEach((b,i)=>{
    const d=ui.run?.frames?.[i]?.decision;
    if(itemW>0)b.style.flexBasis=itemW+'px';
    b.classList.toggle('active',ui.idx===i);
    b.classList.toggle('event',!!d?.events.length);
    b.querySelector('small').textContent=d?.events.length?'触发 '+fmt(d.duration)+'s':(d&&['持续观察','已提示','疑似倒地'].includes(d.state)&&ui.src.total>1?fmt(d.duration)+'s':'#'+String(ui.src.items[i].meta.frame_id).padStart(2,'0'));
  });
  const selected=nodes[ui.idx], track=$('frames');
  if(selected){
    const x=selected.getBoundingClientRect(),p=track.getBoundingClientRect();
    if(x.left<p.left||x.right>p.right) track.scrollLeft=(ui.idx-Math.floor(visible/2))*(itemW+6);
  }
}
function jump(i,manual=true){
  if(!ui.src||i<0||i>=ui.src.total)return;
  if(manual)ui.follow=false;
  ui.idx=i;ui.track='';render();
}
function draw(svg,enabled){
  const f=curr();
  svg.innerHTML='';
  if(!f||!enabled)return;
  const w=f.raw.width,h=f.raw.height,size=Math.max(1.2,Math.max(w,h)/355);
  const kp=ui.run.params.keypoint_floor;
  svg.setAttribute('viewBox','0 0 '+w+' '+h);
  const lines=[[0,1],[0,2],[2,4],[1,3],[3,5],[0,6],[1,7],[6,7],[6,8],[8,10],[7,9],[9,11]];
  const markup=[],labels=[];
  const conf = p=>Math.round(p.conf*100)+'%';
  for(const p of f.decision.people){
    const [x,y,r,b]=p.box;
    const color=p.state==='已提示'?'#ff8d3f':p.kind==='down'?'#ffd665':p.kind==='uncertain'?'#abc5e1':'#47f9c6';
    const focus=subject()?.track===p.track;
    const s=size*(focus?1:.78);
    const left=Math.min(x,Math.max(0,w-s*54)),top=y>17*s?y-16*s:y+2*s;
    markup.push('<g opacity="'+(focus?1:.67)+'">');
    markup.push('<rect x="'+x+'" y="'+y+'" width="'+(r-x)+'" height="'+(b-y)+'" stroke="'+color+'" stroke-width="'+(s*1.45)+'" fill="'+color+'" fill-opacity=".045" rx="'+s*1.5+'"/>');
    labels.push('<rect x="'+left+'" y="'+top+'" width="'+s*54+'" height="'+s*15+'" rx="'+s*2+'" fill="'+color+'"/><text x="'+(left+4*s)+'" y="'+(top+10.6*s)+'" font-size="'+s*8.6+'" font-family="Consolas, monospace" font-weight="bold" fill="#092635">'+p.track+' '+conf(p)+'</text>');
    const visible=i=>p.points[i][2]>=kp;
    for(const [a,b] of lines){
      if(!visible(a)||!visible(b))continue;
      const [x1,y1]=p.points[a],[x2,y2]=p.points[b];
      const line='<line x1="'+x1+'" y1="'+y1+'" x2="'+x2+'" y2="'+y2+'"';
      markup.push(line+' stroke="#0c2636" stroke-opacity=".6" stroke-width="'+s*2.7+'"/>',line+' stroke="'+color+'" stroke-width="'+s*1.55+'"/>');
    }
    p.points.forEach(([x,y],i)=>{if(visible(i))markup.push('<circle cx="'+x+'" cy="'+y+'" r="'+s*2.15+'" fill="#fff" stroke="#0c4e53" stroke-width="'+s*.8+'"/>')});
    markup.push('</g>');
  }
  for(const p of f.raw.fall?.hits||[]){
    const [x,y,r,b]=p.box,s=size;
    markup.push('<rect x="'+x+'" y="'+y+'" width="'+(r-x)+'" height="'+(b-y)+'" stroke="#54c8ff" stroke-width="'+(s*1.35)+'" stroke-dasharray="'+(s*4)+','+(s*2)+'" fill="none"/>');
    const tx=Math.max(0,Math.min(w-s*58,r-s*58)),ty=y>17*s?y-5*s:Math.min(h-4*s,y+12*s);
    labels.push('<rect x="'+tx+'" y="'+(ty-10*s)+'" width="'+s*58+'" height="'+s*13+'" rx="'+2*s+'" fill="#113b5d"/><text x="'+(tx+3*s)+'" y="'+ty+'" font-size="'+s*8.3+'" font-family="Consolas, monospace" fill="#c8f1ff">fall '+conf(p)+'</text>');
  }
  svg.innerHTML=markup.concat(labels).join('');
}
function reason(d,p){
  if(p)return p.reason;
  if(d)return d.state==='低质量'?d.reset:'没有找到可分析的人体，请检查画面、方向或遮挡。';
  return ui.src?'开始分析后显示人体框、肩髋姿态和持续观察结果。':'请选择合规图片。单图仅提供姿态候选，图组可判断持续时间。';
}
function result(){
  const run=ui.run,f=curr(),d=decision(),p=subject(),e=focusedEvent(),r=currentReviews().at(-1);
  const state=p?.state||d?.state||(ui.run?.status==='分析中'?'正在分析':ui.src?'等待分析':'等待导入');
  const style=tone(state),th=run?.params?.threshold??+$('threshold').value;
  const count=p?.duration??0, single=!meta()?.captured_at||ui.src?.total===1, m=p?.metrics;
  const pct=Math.min(100,100*count/(th||10));
  const ico=style==='event'?'target':style==='clear'?'check':style==='pending'?'clock':'info';
  $('stateTag').className='smalltag '+style;
  $('stateTag').textContent=r?r.verdict:e?'待复核':(d?d.people.length+' 个目标':'仅供复核');
  $('persons').hidden=!d||d.people.length<2;
  $('persons').innerHTML=d?.people.map(t=>'<option value="'+t.track+'" '+(p?.track===t.track?'selected':'')+'>'+t.track+'</option>').join('')||'';
  let sub=single?'单图持续时间未知，不生成事件。':!d?'依据 CSV 采集时间，不使用上传耗时。':p?.state==='已提示'?'首次提示后本段不再重复。':count===th?'恰好达到阈值，继续观察。':p?.kind==='down'?'超过 '+fmt(th)+' 秒后生成一次提示。':'当前未累计倒地时长。';
  if(d?.reset&&d.state!=='低质量')sub=d.reset;
  const timer='<div><div class="meterhead">已观察时长<span><b>'+(single?'—':dur(count))+'</b> <small>秒 / 阈值 '+fmt(th)+' 秒</small></span></div><div class="meter"><i class="'+style+'" style="width:'+pct+'%"></i></div><p class="hint">'+esc(sub)+'</p></div>';
  const metrics=[['人体检测',p?fmt(p.conf*100)+'%':'—'],['躯干倾角',m?.trunk!=null?fmt(m.trunk)+'°':'—'],['规则分',p?.score??'—']];
  const items=[
    ['可用骨骼点',m?m.visible+' / 12':'—'],
    ['髋角 / 膝角',m?.hip!=null?fmt(m.hip)+'° / '+fmt(m.knee)+'°':'—'],
    ['当前图片耗时',f?(f.timing.inference?'':'复算 ')+fmt(f.timing.frame_ms)+' ms':'—']
  ];
  if(f?.raw.fall)items.unshift(['YOLO26m · fall',p?.fall_conf?fmt(p.fall_conf*100)+'% · 已匹配':f.raw.fall.hits?.length?'候选未匹配':'未见候选']);
  if(p?.first_seen&&!single)items.push(['实际倒地起点','未知 · 从首次观察计时']);
  let extra='';
  if(e)extra='<div class="eventmini" id="eventMini" title="回到触发图片"><img src="'+imageAt(e.seq,true)+'" alt="触发截图"><div><b>'+esc(e.event_id)+'</b><small>'+esc(e.site_name+' · '+e.site_id)+'</small><small>'+esc(when(e.trigger_at)+' · '+fmt(e.duration)+' 秒')+'</small></div></div>';
  else if(!d)extra='<p class="hint">识别结果仅作提示。请结合原图、采集时间与点位进行人工复核。</p>';
  $('result').innerHTML='<div class="statebox '+style+'"><strong>'+icon(ico)+esc(state)+'</strong><p>'+esc(reason(d,p))+'</p></div>'+timer+
    '<div class="metrics">'+metrics.map(([k,v])=>'<div><small>'+esc(k)+'</small><b>'+esc(v)+'</b></div>').join('')+'</div>'+detail(items)+extra;
  if(e)$('eventMini').onclick=()=>{jump(e.seq);ui.track=e.track;render()};
  $('review').innerHTML=icon('review')+(r?'查看复核':'人工复核');
}
function render(){
  const active=!!ui.src, metaNow=meta(),f=curr(),run=ui.run;
  $('title').textContent=ui.src?.title||'等待导入';
  $('file').textContent=metaNow?metaNow.relative_path+(run?'  /  '+run.run.slice(0,10).toUpperCase():''):'';
  $('empty').hidden=active;$('composite').hidden=!active;$('idxLabel').hidden=!active;$('imageLabel').hidden=!active;
  if(active){
    const url=imageAt(ui.idx);
    if($('photo').getAttribute('src')!==url)$('photo').src=url;
    $('idxLabel').textContent=String(ui.idx+1).padStart(2,'0')+' / '+String(ui.src.total).padStart(2,'0');
    $('imageLabel').textContent=ui.src.provenance+(metaNow.time_source==='simulated'&&!ui.src.provenance.includes('模拟')?' · 模拟时间':'');
  }else $('photo').removeAttribute('src');
  draw($('marks'),$('overlay').checked);
  $('location').textContent=metaNow?metaNow.site_name+' · '+metaNow.site_id:'未指定点位';
  $('clock').textContent=metaNow?.captured_at?wall(metaNow.captured_at):'无采集时间';
  $('progress').style.width=(run?.frames.length||0)/Math.max(1,ui.src?.total||1)*100+'%';
  $('filmCount').textContent=active?(run?.frames.length||0)+' / '+ui.src.total+' 张已分析':'';
  $('runLabel').textContent=run?((run.params.model_mode==='combined'?'联合':'姿态')+' · '+modeName(run.mode)+' · '+(run.status==='完成'?(run.elapsed/1000).toFixed(2)+' 秒':run.status)):active?'已校验 '+ui.src.total+' 张图片':'';
  result();markFilm();sync();
}


async function execute(mode='fresh'){
  if(ui.busy||!ui.src)return;
  const threshold=Number($('threshold').value);
  if(!Number.isFinite(threshold)||threshold<1||threshold>120){toast('持续阈值应在 1 至 120 秒之间。');return}
  const run=crypto.randomUUID().replace(/-/g,'');
  const parent=mode==='recompute'?ui.run?.run:null;
  const payload={source:ui.src.source,run,threshold,mode,parent};
  if($('modelMode')&&mode!=='recompute')payload.model_mode=$('modelMode').value;
  lock(true);ui.follow=true;
  const begin=performance.now();
  try{
    const response=await api('run',payload,true);
    const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending='',gotDone=false;
    for(;;){
      const {value,done}=await reader.read();
      if(done)break;
      pending+=value;
      const rows=pending.split('\n');pending=rows.pop();
      for(const row of rows){
        if(!row)continue;
        const msg=JSON.parse(row);
        if(msg.type==='error')throw Error(msg.error);
        if(msg.type==='previous'){ui.run=await api('run/'+run);gotDone=true;continue}
        if(msg.type==='start'){
          ui.run={run,mode,parent,params:msg.params,status:'分析中',frames:[],reviews:[]};
          ui.idx=0;ui.track='';render();
        }else if(msg.type==='frame'){
          ui.run.frames.push(msg.frame);
          if(ui.follow)jump(msg.frame.seq,false);else render();
          if(msg.frame.decision.events.length&&!ui.latencies[run]&&ui.idx===msg.frame.seq){
            const stamp=msg.persisted_ms;
            $('photo').decode().then(()=>requestAnimationFrame(()=>requestAnimationFrame(()=>{
              if(ui.run?.run===run&&ui.idx===msg.frame.seq&&$('eventMini')&&!ui.latencies[run]){
                ui.latencies[run]={paint:performance.now()-begin,persisted:stamp,seq:msg.frame.seq};
              }
            }))).catch(()=>{});
          }
        }else if(msg.type==='done'){
          ui.run.status='完成';ui.run.elapsed=msg.elapsed;gotDone=true;
        }
      }
    }
    if(!gotDone)throw Error('分析连接中断，结果可能未完整保存。请重新推理。');
    if(ui.follow&&events().length)jump(events()[0].seq,false);
    const count=events().length;
    toast((mode==='recompute'?'规则复算完成':'分析完成')+' · '+ui.src.total+' 张图片 · '+count+' 次提示');
    await updateQueue();
  }catch(e){
    if(ui.run?.run===run)ui.run.status='已中断';
    toast(e.message);
    try{showStatus((await api('status')).info)}catch{}
  }finally{lock(false);render()}
}
function table(rows,compact=false){
  if(!rows.length)return '<div class="none">'+(compact?'暂无待复核提示，分析结果可在历史中查询。':'没有符合条件的记录。')+'</div>';
  const ths=['图片与批次','提示编号','点位与时间','观察 / 阈值','复核状态','操作'];
  return '<div class="tablewrap"><table><thead><tr>'+ths.map(t=>'<th>'+t+'</th>').join('')+'</tr></thead><tbody>'+rows.map((r,i)=>{
    const status=r.status!=='完成'?r.status:r.verdict;
    const c=status==='待复核'||status==='需关注'?'event':status==='误报'?'clear':'';
    return '<tr><td><div class="row"><img class="thumb" src="'+imageUrl(r.source,r.seq,true)+'" alt="本机证据"><div><b>'+esc(r.title)+'</b><small>'+esc(modeName(r.mode))+' · '+r.total+' 张 · '+esc(r.run.slice(0,8).toUpperCase())+'</small></div></div></td>'+
      '<td>'+esc(r.event_id||'—')+'<small>'+esc(when(r.created))+' 入库</small></td>'+
      '<td class="truncate">'+esc(r.site_name)+'<small>'+esc(r.site_id+'  '+(r.trigger_at?when(r.trigger_at):''))+'</small></td>'+
      '<td>'+fmt(r.duration)+' / '+fmt(r.threshold)+' 秒</td><td>'+tag(status,c)+'<small>'+esc(r.note)+'</small></td>'+
      '<td><button class="text" data-open="'+i+'">'+(r.event_id?'查看提示':'查看记录')+'</button>'+
      (!compact?'<button class="square" title="清理该次导入和相关记录" data-delete="'+i+'">'+icon('trash')+'</button>':'')+'</td></tr>';
  }).join('')+'</tbody></table></div>';
}
function attachTable(el,rows){
  el.querySelectorAll('[data-open]').forEach(b=>{
    b.disabled=ui.busy;
    b.onclick=()=>openRun(rows[+b.dataset.open]);
  });
  el.querySelectorAll('[data-delete]').forEach(b=>b.onclick=()=>{
    ui.deleting=rows[+b.dataset.delete];
    $('deleteTarget').textContent=ui.deleting.title+' · '+ui.deleting.total+' 张图片';
    $('deleteDialog').showModal();
  });
}
async function openRun(row){
  if(ui.busy)return;
  lock(true);
  try{
    const data=await api('run/'+row.run);
    await discardPending();
    mount(data.input,'',data,row.seq);
    if($('modelMode'))$('modelMode').value=data.params.model_mode||'pose';
    if(row.event_id){
      const e=events().find(t=>t.event_id===row.event_id);
      ui.track=e?.track||'';
    }
    tab('work');render();window.scrollTo(0,0);
    if(data.error)toast(data.error)
  }catch(e){toast(e.message)}
  finally{lock(false)}
}
async function updateQueue(){
  const data=await api('history?status='+encodeURIComponent('待复核'));
  $('pending').textContent=data.pending;
  $('pending').classList.toggle('zero',!data.pending);
  $('queueCount').textContent=data.pending;
  const rows=data.rows.slice(0,4);
  $('queue').innerHTML=table(rows,true);attachTable($('queue'),rows);
}
let historyReq=0;
async function updateLibrary(){
  const id=++historyReq;
  const path='history?'+new URLSearchParams({status:ui.filter,q:ui.query,offset:ui.page*30}).toString();
  try{
    const data=await api(path);
    if(id!==historyReq)return;
    if(!data.total&&ui.page){ui.page=0;return updateLibrary()}
    $('records').innerHTML=table(data.rows);
    attachTable($('records'),data.rows);
    $('libraryCount').textContent='共 '+data.total+' 条 · 第 '+(ui.page+1)+' 页';
    $('older').disabled=!ui.page;$('newer').disabled=(ui.page+1)*30>=data.total;
  }catch(e){toast(e.message)}
}
function tab(key){
  const hist=key==='history';
  $('workspace').hidden=hist;$('library').hidden=!hist;
  $('navWork').classList.toggle('active',!hist);
  $('navHistory').classList.toggle('active',hist);
  if(hist)updateLibrary();else markFilm();
}
function drawer(title,body){
  $('toast').hidden=true;
  $('drawerTitle').textContent=title;
  $('drawerBody').innerHTML=body;
  if(!$('drawer').open)$('drawer').showModal();
  $('drawer').scrollTop=0;
}
function modelInfo(info){
  return detail([['执行设备',info.device+' · '+info.threads+' 线程'],['推理引擎','ONNX Runtime '+info.onnxruntime],['本进程加载',fmt(info.load_ms)+' ms']])+
    info.models.map(m=>'<div class="modelitem"><b>'+esc(m.name)+'</b><p>'+esc(m.file)+' · '+esc(m.size)+'</p><code>SHA-256  '+esc(m.sha256)+'</code></div>').join('');
}
function inference(){
  const f=curr(),p=subject();
  if(!f)return;
  const a=ui.run.params,r=f.raw,d=f.decision,t=f.timing;
  const heading=detail([['请求编号',ui.run.run],['模式',modeName(ui.run.mode)+(ui.run.parent?' · 读取旧输出':' · 实际调用')],['识别组合',a.model_mode==='combined'?'人体姿态 + YOLO26m':'人体姿态'],['原始图片',r.width+' × '+r.height],['采集时间',wall(meta().captured_at)],['点位',meta().site_name+' · '+meta().site_id],
    ['规则版本',a.rules],['持续阈值','严格超过 '+fmt(a.threshold)+' 秒'],['最大间隔',a.max_gap+' 秒'],
    ['人体分数 / NMS',a.min_detection+' / '+a.nms],['关键点下限',a.keypoint_floor],['当前判断',p?.state||d.state],['本图原因',reason(d,p)]]);
  const lat=ui.latencies[ui.run.run];
  const times=[['图片读取与解码',fmt(t.decode_ms)+' ms'],['整次模型调用',fmt(t.model_ms)+' ms'],
    ['事件规则',fmt(t.rule_ms)+' ms'],['单图处理',fmt(t.frame_ms)+' ms'],['批次处理至本图',fmt(t.elapsed_ms)+' ms']];
  if(t.inference)times.splice(1,0,['检测预处理',fmt(r.views.reduce((s,v)=>s+v.pre_ms,0))+' ms'],
    ['人体检测',fmt(r.views.reduce((s,v)=>s+v.det_ms,0))+' ms'],['姿态估计',fmt(r.pose_ms)+' ms']);
  if(r.fall&&t.inference)times.push(['YOLO26m',fmt(r.fall.ms)+' ms']);
  if(lat&&lat.seq===ui.idx)times.push(['批次开始至提示入库',fmt(lat.persisted)+' ms'],['点击至提示刷新',fmt(lat.paint)+' ms']);
  const viewed=r.views.map(v=>[(v.verification?'复查 ':'')+v.angle+'° · '+v.above+' 个原始框',v.kept+' 个保留 · 峰值 '+fmt(v.peak*100)+'%']);
  const match=detail([['肩髋倾角',p?.metrics.trunk!=null?fmt(p.metrics.trunk)+'°':'—'],['人体框宽高比',fmt(p?.metrics.ratio)],
    ['规则分',p?.score!=null?fmt(p.score)+' / 100':'证据不足'],['事件编号',p?.event_id||'未产生提示']]);
  drawer('本次推理',heading+
    '<section><h3>'+icon('clock')+'分段耗时</h3>'+detail(times)+'<p class="hint">单图处理截止规则判断，不含写库和页面刷新。整次模型调用包含预处理、网络运行及坐标还原。</p></section>'+
    '<section><h3>'+icon('target')+'原始候选</h3>'+detail(viewed)+match+
      (r.fall?detail([['类别映射','0 fall · 1 fight（忽略）'],['fall 阈值',r.fall.threshold],['候选总数',r.fall.hits.length],['人体匹配阈值 / 补证分',a.fall_iou+' / '+a.fall_support],['本目标匹配 IoU',fmt(p?.fall_iou)],['fall 峰值',fmt(r.fall.peak*100)+'%']]):'')+
      '<p class="hint">规则分仅表示倾角、关节伸展和框比例的几何证据强度。候选需满足关节组合条件，提示还需通过连续时间判断。</p>'+
      '<details><summary>查看原始框与身体关键点</summary><pre>'+esc(JSON.stringify(r,null,2))+'</pre></details></section>'+
    '<section><h3>'+icon('cpu')+'实际调用</h3><code>'+esc(a.source_code)+'</code>'+modelInfo(a.model)+'</section>');
}
function review(){
  if(!curr())return;
  const event=focusedEvent(),seq=event?.seq??ui.idx,old=currentReviews().slice().reverse();
  let verdict=old[0]?.verdict||'';
  const f=ui.run.frames[seq];
  const m=ui.src.items[seq].meta;
  const p=f.decision.people.find(p=>p.track===ui.track||p.track===event?.track)||subject();
  const options=['需关注','误报','无法判断'];
  drawer('人工复核',
    '<div class="proof"><img id="proofImg" src="'+imageAt(seq,true)+'" alt="证据图片"><div><b>'+esc(event?.event_id||'单图复核 · 无提示事件')+'</b><p>'+esc(m.site_name+' · '+m.site_id)+'</p><p>'+esc(wall(m.captured_at))+'</p></div></div>'+
    detail([['批次编号',ui.run.run],['目标状态',p?.state||f.decision.state],
      ['已观察 / 阈值',m.captured_at?fmt(p?.duration)+' / '+fmt(ui.run.params.threshold)+' 秒':'持续时间未知'],
      ['本图处理',modeName(ui.run.mode)+' · '+fmt(f.timing.frame_ms)+' ms'],
      ['本图模型耗时',fmt(f.timing.model_ms)+' ms'],['整组处理',fmt(ui.run.elapsed)+' ms'],
      ['人体检测 / 规则分',p?fmt(p.conf*100)+'% / '+fmt(p.score):'—'],
      ...(f.raw.fall?[['匹配 fall / IoU',p?.fall_conf?fmt(p.fall_conf*100)+'% / '+fmt(p.fall_iou):'未匹配']]:[]),
      ...(ui.latencies[ui.run.run]?.seq===seq?[['点击至提示刷新',fmt(ui.latencies[ui.run.run].paint)+' ms']]:[])])+
    '<section><h3>复核意见</h3><div id="verdictBtns">'+options.map(v=>'<button class="'+(v===verdict?'active':'')+'">'+v+'</button>').join('')+'</div>'+
    '<textarea id="notes" maxlength="400" placeholder="记录可观察的依据，请勿填写任何身份信息">'+esc(old[0]?.note||'')+'</textarea>'+
    '<button id="saveReview" class="primary wide">'+icon('check')+'保存复核记录</button><p class="error" role="alert" id="reviewError"></p></section>'+
    '<section><h3>复核记录 · '+old.length+'</h3>'+(old.length?old.map(r=>'<div class="historyline"><b>'+esc(r.verdict)+'</b><time>'+esc(when(r.created))+'</time><p>'+esc(r.note||'无备注')+'</p></div>').join(''):'<p class="hint">尚未保存人工结论。所有操作仅记录在本机。</p>')+'</section>');
  $('proofImg').onclick=()=>{jump(seq);large()};
  $all('#verdictBtns button').forEach(b=>b.onclick=()=>{
    verdict=b.textContent;$all('#verdictBtns button').forEach(b=>b.classList.toggle('active',b.textContent===verdict));
  });
  $('saveReview').onclick=async()=>{
    if(!verdict){$('reviewError').textContent='请选择一项复核意见。';return}
    $('saveReview').disabled=true;
    try{
      const saved=await api('review',{run:ui.run.run,seq,event:event?.event_id||null,verdict,note:$('notes').value});
      if(!ui.run.reviews.some(r=>r.id===saved.id))ui.run.reviews.push(saved);
      result();await updateQueue();review();
      $('reviewError').className='reviewed';$('reviewError').textContent='✓ 已保存到本机，历史与复核可查询。';
    }catch(e){$('reviewError').textContent=e.message;$('saveReview').disabled=false}
  };
}
function large(){
  if(!ui.src)return;
  $('bigPhoto').src=imageAt(ui.idx);
  $('largeTitle').textContent=meta().relative_path;
  $('bigMarks').hidden=false;
  draw($('bigMarks'),$('overlay').checked);
  $('largeOverlay').textContent=$('overlay').checked?'隐藏依据':'显示依据';
  $('largeOverlay').onclick=()=>{
    const enabled=$('largeOverlay').textContent==='显示依据';
    draw($('bigMarks'),enabled);
    $('largeOverlay').textContent=enabled?'隐藏依据':'显示依据';
  };
  if(!$('large').open)$('large').showModal();
}


function selected(files,keepImages=false){
  const list=Array.from(files), csv=list.filter(f=>/\.csv$/i.test(f.name));
  const images=list.filter(f=>/\.(png|jpe?g|webp|bmp)$/i.test(f.name));
  if(csv.length>1||list.some(f=>/\.(mp4|mov|mkv|avi|m4v|webm|gif|apng|mpeg)$/i.test(f.name))){
    $('inputError').textContent='一次只选一份 CSV。请移除动图和视频。';
    ui.actions=[];ui.csv=null;$('selection').textContent='选择已清除';return;
  }
  if(!keepImages&&images.length)ui.actions=images;
  if(csv.length)ui.csv=csv[0];
  $('selection').textContent=(ui.actions.length?ui.actions.length+' 张 · '+ui.actions[0].name+(ui.actions.length>1?' 等':''):'尚未选图')+'  /  '+(ui.csv?.name||'尚未选清单');
  $('site').hidden=!!ui.csv||ui.actions.length>1;
  $('inputError').textContent='';
}
function openImport(){
  ui.actions=[];ui.csv=null;$('consent').checked=false;
  for(const id of ['imageInput','folderInput','csvInput'])$(id).value='';
  selected([]);$('importDialog').showModal();
}
async function submitImport(){
  if(ui.busy)return;
  if(!$('consent').checked){$('inputError').textContent='请先确认图片来源与本机保存许可。';return}
  if(!ui.actions.length){$('inputError').textContent='请先选择一张或多张静态图片。';return}
  if(ui.actions.length>1&&!ui.csv){$('inputError').textContent='连续图片必须同时选择 CSV 清单。';return}
  const data=new FormData();
  ui.actions.forEach(f=>data.append('images',f,f.name));
  if(ui.csv)data.append('manifest',ui.csv,ui.csv.name);
  data.append('paths',JSON.stringify(ui.actions.map(f=>f.webkitRelativePath||f.name)));
  data.append('site_id',$('siteId').value);data.append('site_name',$('siteName').value);
  data.append('origin',$('origin').value);
  $('confirmImport').disabled=true;$('confirmImport').textContent='校验中…';
  lock(true);
  try{
    const src=await api('import',data);
    await discardPending();
    mount(src);$('importDialog').close();
    if(!src.warnings.length)toast('已校验并导入 '+src.total+' 张图片。');
  }catch(e){$('inputError').textContent=e.message}
  finally{$('confirmImport').disabled=false;$('confirmImport').textContent='校验并导入';lock(false)}
}
$('choose').onclick=openImport;
$('confirmImport').onclick=submitImport;
for(const [button,input] of [['pickImages','imageInput'],['pickFolder','folderInput'],['pickCsv','csvInput']]){
  $(button).onclick=()=>{$(input).value='';$(input).click()};
  $(input).onchange=()=>selected($(input).files,input==='csvInput');
}
$('drop').ondragover=e=>{e.preventDefault();$('drop').classList.add('over')};
$('drop').ondragleave=()=>$('drop').classList.remove('over');
$('drop').ondrop=e=>{e.preventDefault();$('drop').classList.remove('over');selected(e.dataTransfer.files)};
document.addEventListener('dragover',e=>e.preventDefault());
document.addEventListener('drop',e=>{
  e.preventDefault();
  if(!ui.busy&&!document.querySelector('dialog[open]')&&e.dataTransfer.files.length){
    tab('work');openImport();selected(e.dataTransfer.files);
  }
});
$('prev').onclick=()=>jump(ui.idx-1);$('next').onclick=()=>jump(ui.idx+1);
$('trigger').onclick=()=>{const es=events();if(es.length)jump((es.find(e=>e.seq>ui.idx)||es[0]).seq)};
$('persons').onchange=()=>{ui.track=$('persons').value;render()};
$('overlay').onchange=()=>draw($('marks'),$('overlay').checked);
$('zoom').onclick=large;$('photo').ondblclick=large;
$('start').onclick=()=>execute($('realtime').checked&&!$('realtime').disabled?'realtime':'fresh');
$('fresh').onclick=()=>execute('fresh');
$('recompute').onclick=()=>execute('recompute');
$('realtime').onchange=sync;
$('modelMode').onchange=()=>{
  if(ui.run)toast('下一次推理使用新模型组合。复算时沿用本次模型输出。');
};
window.addEventListener('resize',markFilm);
$('threshold').onchange=()=>{if(!ui.run)result()};
for(const [id,n] of [['minus',-1],['plus',1]])$(id).onclick=()=>{
  $('threshold').value=Math.min(120,Math.max(1,+$('threshold').value+n));$('threshold').onchange();
};
$('reset').onclick=async()=>{
  if(ui.busy)return;
  lock(true);await discardPending();mount(null);lock(false);
  toast('已复位本轮，历史分析和原始图片保留。');
};
$('details').onclick=inference;
$('review').onclick=review;
$('modelStatus').onclick=()=>drawer('本机模型与运行环境',modelInfo(ui.info)+'<section><p class="hint">所有模型在本机 CPU 执行，启动时核对 SHA-256。只记录肩部以下的身体关键点。模型分数与人工意见分别保存。</p></section>');
$('reload').onclick=async()=>{
  lock(true);
  try{showStatus(await api('reload',{}));toast(ui.info.ready?'模型已通过校验并重载。':'模型未加载，请恢复文件后重试。')}
  catch(e){toast(e.message)}finally{lock(false)}
};
$('navHistory').onclick=()=>tab('history');$('allHistory').onclick=()=>tab('history');
$('navWork').onclick=()=>tab('work');$('back').onclick=()=>tab('work');
$('export').onclick=()=>$('exports').hidden=!$('exports').hidden;
document.addEventListener('click',e=>{
  if(!e.target.closest('.dropdown')||e.target.closest('a'))$('exports').hidden=true;
});
$('filterOpts').innerHTML=['','全部提示','待复核','需关注','误报','无法判断','无提示'].map((f,i)=>'<button class="'+(!i?'active':'')+'" data-filter="'+f+'">'+(f||'全部记录')+'</button>').join('');
$all('[data-filter]').forEach(b=>b.onclick=()=>{
  ui.filter=b.dataset.filter;
  ui.page=0;$all('[data-filter]').forEach(el=>el.classList.toggle('active',el===b));updateLibrary();
});
let findDelay;
$('search').oninput=()=>{
  ui.query=$('search').value.trim();ui.page=0;clearTimeout(findDelay);findDelay=setTimeout(updateLibrary,180);
};
$('older').onclick=()=>{ui.page--;updateLibrary()};$('newer').onclick=()=>{ui.page++;updateLibrary()};
$('confirmDelete').onclick=async()=>{
  const row=ui.deleting;
  $('confirmDelete').disabled=true;
  try{
    const res=await api('clear/'+row.source+'?pending=false',{});
    if(res.removed&&ui.src?.source===row.source)mount(null);
    $('deleteDialog').close();
    await Promise.all([updateLibrary(),updateQueue()]);
    toast(res.removed?'已清理关联记录与本机图片副本。':'记录已被清理。');
  }catch(e){$('deleteDialog').close();toast(e.message)}
  finally{$('confirmDelete').disabled=false}
};
$all('[data-close]').forEach(b=>b.onclick=()=>b.closest('dialog').close());
$all('dialog').forEach(d=>d.addEventListener('click',e=>{
  if(e.target===d){const r=d.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)d.close()}
}));
document.addEventListener('keydown',e=>{
  if(document.querySelector('dialog[open]')||$('workspace').hidden||/INPUT|TEXTAREA|SELECT/.test(e.target.tagName))return;
  if(e.key==='ArrowLeft'){e.preventDefault();jump(ui.idx-1)}
  if(e.key==='ArrowRight'){e.preventDefault();jump(ui.idx+1)}
});
async function init(){
  sync();
  try{
    const data=await api('status');showStatus(data.info);
    render();await updateQueue();
  }catch(e){toast(e.message);$('modelText').textContent='连接失败';render()}
}
init();
