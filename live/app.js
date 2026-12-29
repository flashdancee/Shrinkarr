'use strict'
const $=s=>document.querySelector(s)
const dialog=$('#dialog'), popup=$('#popup')
const pages=['Dashboard','Library','Queue','Profiles','History','Logs','Quality Lab','Library Health','Analytics','Automation','Settings']
const page=()=>location.hash==='#settings/workers'?'Settings':pages.find(p=>p.toLowerCase().replace(' ','-')===location.hash.slice(1))||'Dashboard'
const selected=new Set()
let query='',filter='All',toastTimer,dragId
const collator=new Intl.Collator(undefined,{numeric:true,sensitivity:'base'})
const byTitle=(a,b)=>collator.compare(a.title,b.title)||collator.compare(a.subtitle,b.subtitle)||collator.compare(a.path,b.path)
const sorts={
 Title:byTitle,
 Source:(a,b)=>a.width*a.height-b.width*b.height||collator.compare(a.codec,b.codec)||Number(a.hdr)-Number(b.hdr),
 Size:(a,b)=>a.size-b.size,
 Bitrate:(a,b)=>a.kbps-b.kbps,
 Savings:(a,b)=>(savings(a)??-Infinity)-(savings(b)??-Infinity),
 Profile:(a,b)=>collator.compare(state.profiles[profileId(a.id)].name,state.profiles[profileId(b.id)].name)
}
const columns=Object.keys(sorts)
const directions=['ascending','descending']
const [lastColumn,lastDirection]=(localStorage.getItem('lab.sort')||'').split(':')
let order=columns.includes(lastColumn)?lastColumn:'Title'
let direction=directions.includes(lastDirection)?lastDirection:'ascending'
function toast(message){
 clearTimeout(toastTimer)
 $('#toast').hidden=false
 $('#toast').textContent=message
 toastTimer=setTimeout(()=>$('#toast').hidden=true,3400)
}
function button(action,label,symbol='',cls='',id=''){
 return `<button type="button" class="${cls}" data-action="${action}" data-id="${id}">${symbol?icon(symbol):''}${label}</button>`
}
function tool(action,label,symbol,id='',cls=''){
 const safe=escapeText(label)
 return `<button type="button" class="tool ${cls}" data-action="${action}" data-id="${id}" aria-label="${safe}" title="${safe}">${icon(symbol,19)}</button>`
}
function options(list,value){
 return list.map(item=>`<option ${item==value?'selected':''}>${item}</option>`).join('')
}
function num(label,name,value,min,max,step=1){
 return `<label>${label}<input type="number" name="${name}" value="${value}" step="${step}" min="${min}" max="${max}" required></label>`
}
function clock(seconds){
 return [Math.floor(seconds/3600),Math.floor(seconds/60)%60,Math.floor(seconds)%60].map(t=>String(t).padStart(2,'0')).join(':')
}
const encoderNames={x265:'x265 · CPU',x264:'x264 · CPU',qsv:'Intel QSV',radeon:'AMD Radeon · VA-API',nvenc:'NVIDIA NVENC'}
const qualityLabels={x265:'CRF',x264:'CRF',qsv:'ICQ',radeon:'QP',nvenc:'CQ'}
const qualityName=p=>qualityLabels[p?.encoder]||'RF'
const isGPU=k=>['qsv','radeon','nvenc'].includes(k)
const formatName=p=>p.height+'p '+(p.encoder==='x264'?'H.264':'HEVC')
const presetName=k=>({x264:'Slow · H.264 High · 8-bit',x265:'Slow · HEVC Main 10',radeon:'Quality · VA-API',qsv:'Very slow · Intel Quick Sync',nvenc:'High quality · P6'})[k]
function compatible(k){
 return !isGPU(k)||hardware[k]?.available||state.pool?.workers.some(w=>w.enabled&&w.online&&w.codecs.includes(k))
}
function encoderChoices(p){
 return Object.entries(encoderNames).map(([k,v])=>{
  const blocked=!compatible(k)
  return `<option value="${k}" ${p.encoder===k?'selected':''} ${blocked?'disabled':''}>${v}${blocked?' · Unavailable':isGPU(k)&&!hardware[k]?.available?' · Worker':''}</option>`
 }).join('')
}
function encoderFields(change=false){
 const f=dialog.querySelector('form'),k=f.elements.encoder.value,hw=isGPU(k)
 const h=f.elements.height,r=f.elements.rf
 if(change){
  const p=state.profiles[f.dataset.id]
  r.value=k===p.encoder?p.rf:({x264:22,x265:26,qsv:36,radeon:30,nvenc:28})[k]
  h.value=p.height
 }
 if(hw)h.value='720'
 h.disabled=hw
 r.step=hw?1:.5
 r.max=hw?46:34
 $('#qualityName').textContent='Starting '+qualityLabels[k]
 $('#encoderNote').textContent=presetName(k)+(hw?' · HEVC Main 10 · 720p maximum':'')+' · '+(state.tune?'Automatic sampling':'Fixed quality')
 f.querySelector('button.primary').disabled=!compatible(k)
}
function devicePanel(){
 return `<section class="card block devicepanel"><div class="row"><h2>Hardware encoders</h2>${state.active?'':button('detect','Detect hardware','scan')}</div>
 <p>FFmpeg tests a short 720p HEVC Main 10 encode on the encoder server. Choose an encoder in each profile.</p>
 <div class="devices">${['qsv','radeon','nvenc'].map(k=>{
  const gpu=hardware[k]||{}
  return `<div><strong>${encoderNames[k]}</strong><small class="${gpu.available?'ready':''}">${gpu.available?'Available · Main 10 verified':compatible(k)?'Available on worker':'Unavailable'}</small>
  <small>${escapeText(gpu.node||(!compatible(k)?gpu.detail:'')||'')}</small></div>`
 }).join('')}</div></section>`
}
let mediaSource='',pendingSource=''
function filePath(m){return (m.root||state.localFolder)+'/'+m.path}
function scannedFolders(){
 const paths=new Set(state.recent)
 for(const m of Object.values(catalog)){
  if(m.available)paths.add(m.root||state.localFolder)
 }
 return [...paths]
}
function folderOptions(paths){
 return paths.map(path=>`<option value="${escapeText(path)}" ${mediaSource===path?'selected':''}>${escapeText(path)}</option>`).join('')
}
const scanKinds={auto:'Automatic',TV:'TV Shows',Movie:'Movies'}
const scanModes={quick:'Quick scan',artwork:'Refresh artwork',fresh:'Fresh scan'}
const modeHints={
 quick:'Recheck titles and TV detection. Reuse video details and artwork for unchanged files.',
 artwork:'Run a quick scan, then fetch new artwork as titles come into view.',
 fresh:'Reread every video, then refresh artwork as titles come into view. Large folders can take much longer.'
}
const scanHints={
 auto:'Detect TV shows by season or specials folders and filenames like S01E02, 3x08, Episode 13 or Ep.37. Other files count as movies.',
 TV:'Treat videos as episodes. Group them by show folder or series name.',
 Movie:'Treat each video as a movie, even if its name includes an episode number.'
}
function scanStatus(){
 const s=scanInfo
 if(!s?.message)return ''
 if(!s.running){
  const path=s.folder!==mediaSource?' · '+escapeText(s.folder):''
  const mode=s.scanMode&&s.scanMode!=='quick'?' · '+scanModes[s.scanMode]:''
  return `<div class="scan-progress" role="status">${escapeText(s.message)}${s.held?' · '+s.held+' files need review in Excluded':''}${path} · ${scanKinds[s.mediaType]||scanKinds.auto}${mode} · ${s.found.toLocaleString()} ready · ${s.errors.toLocaleString()} unreadable</div>`
 }
 return `<section class="card scan-hero" aria-label="Folder scan">
 <div class="scan-art"></div>
 <div class="row scan-heading"><div class="eyebrow" role="status"></div>
 <div class="row scan-buttons"></div></div>
 <h2></h2><p></p>
 <div class="scan-numbers"></div>
 <div class="discovery-track" role="progressbar" aria-label="Counting video files"></div>
 <progress aria-label="Files checked" hidden></progress>
 <div class="scan-facts"></div></section>`
}
function scanDetails(){
 const s=scanInfo
 const counting=s.phase==='counting'
 const count=counting?s.discovered:s.checked
 const label=counting?'files found':`of ${s.total.toLocaleString()} files checked`
 const percent=s.total?Math.min(count<s.total?99.9:100,100*count/s.total):null
 const speed=s.rate==null?'Measuring…':s.rate.toLocaleString()+' files/s'
 const folders=(s.folders||0).toLocaleString()+(s.folders===1?' folder':' folders')
 const eta=s.paused?'Paused':counting?'Counting files…':s.remaining==null?'Estimating…':
  s.remaining===0?'Finishing…':s.remaining<60?'Under a minute left':'~'+Math.ceil(s.remaining/60)+' min left'
 return {
  heading:(s.paused?'Paused':counting?'Counting':'Scanning')+' · '+s.folder.split('/').pop(),
  title:s.latest?.title||(counting?'Finding videos':'Checking videos'),
  subtitle:s.latest?(counting?'Just found · ':'Last checked · ')+s.latest.subtitle:s.folder,
  numbers:`<span><strong>${count.toLocaleString()}</strong> ${label}</span>${percent==null?'':`<strong>${percent.toFixed(1)}%</strong>`}`,
  facts:[counting?['folder',folders]:['pulse',s.paused?'Speed on hold':speed],['clock',clock(s.elapsed)+' elapsed'],
         ...(counting?[]:[['check',s.errors.toLocaleString()+' unreadable']]),['speed',eta]]
         .map(([symbol,text])=>`<span>${icon(symbol,16)}${text}</span>`).join('')
 }
}
function scanMediaTab(s){
 if(!s.running)return ''
 if(s.mediaType==='TV'||s.mediaType==='Movie')return s.mediaType
 const folder=s.folder.split('/').pop().toLowerCase()
 if(['shows','tv','tv shows'].includes(folder))return 'TV'
 if(['movies','films'].includes(folder))return 'Movie'
 return s.latest?.type||'All'
}
function refreshScan(){
 const s=scanInfo,hero=$('.scan-hero')
 if(!s.running||!hero)return
 const info=scanDetails()
 const set=(selector,value)=>{
  const el=hero.querySelector(selector)
  if(el.textContent!==value)el.textContent=value
 }
 set('.eyebrow',info.heading)
 set('h2',info.title)
 set('p',info.subtitle)
 hero.querySelector('h2').title=info.title
 hero.querySelector('p').title=info.subtitle
 hero.classList.toggle('paused',s.paused)
 const live=scanMediaTab(s)
 document.querySelectorAll('.library-tabs [data-id]').forEach(tab=>{
  const marker=tab.querySelector('.scan-marker')
  marker.textContent=tab.dataset.id===live?(s.paused?'PAUSED':'LIVE'):''
  marker.classList.toggle('paused',s.paused)
 })
 const controls=hero.querySelector('.scan-buttons')
 if(controls.dataset.paused!==String(s.paused)){
  controls.dataset.paused=s.paused
  controls.innerHTML=(s.paused?button('resumeScan','Resume','play'):button('pauseScan','Pause','pause'))+
    tool('cancelScan','Cancel scan','close')
 }
 hero.querySelector('.scan-numbers').innerHTML=info.numbers
 const bar=hero.querySelector('progress')
 bar.hidden=!s.total
 hero.querySelector('.discovery-track').hidden=!!s.total
 if(s.total){bar.max=s.total;bar.value=s.checked}
 hero.querySelector('.scan-facts').innerHTML=info.facts
 const artBox=hero.querySelector('.scan-art')
 const src=artwork&&s.latest?thumbUrl(s.latest):''
 if(src!==artBox.dataset.src&&!document.hidden){
  artBox.dataset.src=src
  artBox.replaceChildren()
  if(src){
   const img=new Image()
   img.alt=''
   img.src=src
   artBox.append(img)
  }
 }
 const details=$('#scanDetails')
 if(details)details.textContent=s.found.toLocaleString()+' ready · '+s.errors.toLocaleString()+' unreadable · '+clock(s.elapsed)+' elapsed'
}
function viewScan(){
 modal('Scan details',`<p>${escapeText(scanInfo.folder)}</p><p>${scanKinds[scanInfo.mediaType]} · ${scanModes[scanInfo.scanMode]||scanModes.quick}</p>
 <p id="scanDetails"></p><p>Browse the previous results while scanning. Cancelling keeps the previous index.</p>
 <div class="buttons">${button('close','Close')}${button('cancelScan','Cancel scan','close','danger')}</div>`)
 refreshScan()
}
function pickFolder(storage=false){
 if(!storage&&scanInfo.running){
  if(page()==='Library')return viewScan()
  location.hash='library'
  render()
  return
 }
 const key=storage&&$('#destinationMode').value==='replace'?'archive':'output'
 const start=storage?$('#deliveryPath').value:mediaSource||state.recent[0]||state.defaultFolder
 modal(storage?'Choose '+key+' folder':'Browse &amp; scan',`<label>Directory on the server
 <div class="folder-path"><input name="folder" id="folderPath" required autocomplete="off" spellcheck="false" placeholder="/path/to/media">
 ${button('goFolder','Go')}</div></label>
 <div class="folder-tools">${button('browseLocations','Browse','folder')}
 <input type="search" id="findFolder" placeholder="Filter subfolders" aria-label="Filter subfolders"></div>
 <div id="folderList" data-destination="${storage?key:''}" aria-live="polite"></div>
 ${storage?'':`<div class="scan-type"><label>Media type<select name="mediaType" aria-describedby="typeHint">
 ${Object.entries(scanKinds).map(([value,name])=>`<option value="${value}">${name}</option>`).join('')}
 </select></label><p id="typeHint">${scanHints.auto}</p></div>
 <div class="scan-type"><label>Scan mode<select name="scanMode" aria-describedby="modeHint">
 ${Object.entries(scanModes).map(([value,name])=>`<option value="${value}">${name}</option>`).join('')}
 </select></label><p id="modeHint" aria-live="polite">${modeHints.quick}</p></div>`}
 <p>${storage?'Select a writable directory. Save the destination in Queue to apply your choice. In Docker, use the path inside the container.':'Includes subfolders. Scanning leaves media files unchanged.'}</p>`,storage?'pickStorage':'scanFolder',storage?'Use this folder':'Scan this folder')
 openFolder(start||'/')
}
let folderTicket=0
function folderRow(name,path,symbol='folder'){
 return button('openFolder','<span>'+escapeText(name)+'</span>'+icon('chevron',15),symbol,'folder-row',escapeText(path))
}
function locationRows(current){
 const key=$('#folderList').dataset.destination
 const paths=new Set([state.defaultFolder,'/',...(key?[state.destinationDefaults[key],state.destination[key]]:[]),...state.recent,state.localFolder])
 paths.delete(current)
 return '<p class="locations-title">Browse other locations</p>'+[...paths].map(path=>folderRow(path==='/'?'Filesystem /':path,path)).join('')
}
function browseLocations(){
 folderTicket++
 const list=$('#folderList'),filter=$('#findFolder')
 const current=$('#folderPath').value
 filter.value=''
 filter.disabled=true
 $('dialog .primary').disabled=true
 list.innerHTML=(current?folderRow('Return to '+current,current,'top'):'')+locationRows(current)
 list.scrollTop=0
}
function folderRows(data,limit=200){
 const list=$('#folderList')
 const term=$('#findFolder').value.toLowerCase()
 const children=data.folders.filter(name=>name.toLowerCase().includes(term))
 list.innerHTML=(data.parent?folderRow('Up one level',data.parent,'top'):'')+
   (children.length?children.slice(0,limit).map(name=>folderRow(name,(data.path==='/'?'':data.path)+'/'+name)).join(''):
   `<p>${term?'No matching folders':'No subfolders'}</p>`)
 if(!data.parent&&!data.folders.length&&!term){
  list.insertAdjacentHTML('beforeend',locationRows(data.path))
  $('#findFolder').disabled=true
 }
 if(children.length>limit){
  const more=document.createElement('button')
  more.type='button'
  more.textContent='Show more · '+(children.length-limit)+' remaining'
  more.onclick=()=>folderRows(data,limit+200)
  list.append(more)
 }
 if(limit===200)list.scrollTop=0
}
async function openFolder(path){
 const input=$('#folderPath'),list=$('#folderList'),filter=$('#findFolder'),submit=$('dialog .primary')
 const ticket=++folderTicket
 input.value=path
 input.scrollLeft=input.scrollWidth
 filter.value=''
 filter.disabled=submit.disabled=true
 list.textContent='Opening folder…'
 try{
  const response=await fetch('/api/folders?path='+encodeURIComponent(path)+(input.form.dataset.task==='pickStorage'?'&storage=1':''))
  const data=await readJSON(response)
  if(ticket!==folderTicket||!list.isConnected)return
  input.value=data.path
  input.scrollLeft=input.scrollWidth
  const type=input.form.elements.mediaType
  if(type&&!type.dataset.edited){
   type.value=data.mediaType||'auto'
   $('#typeHint').textContent=scanHints[type.value]
  }
  submit.disabled=data.path==='/'
  filter.disabled=false
  filter.oninput=()=>folderRows(data)
  folderRows(data)
 }catch(e){
  if(ticket===folderTicket)list.textContent=e.message
 }
}

const audioModes={auto:'Automatic',copy:'Preserve supported tracks',stereo:'AAC stereo',surround:'AAC up to 5.1'}
let artwork=localStorage.getItem('lab.art')!=='off'
const thumbUrl=m=>'/art/'+m.scope+'?v='+(jellyfin.version||'local')+'-'+(jellyfin.sources||[]).join('-')+'-'+Number(!!jellyfin.tmdbConfigured)+(m.type==='Movie'?'-m2':'')+(m.artRevision?'-'+m.artRevision:'')
function savings(m){
 if(!state.tune)return null
 const p=plan(m.id)
 return p.audioMode==='copy'?null:m.size-outputSize(m.id,p)
}
function savingText(m){
 const diff=savings(m)
 if(diff==null)return '—'
 return (diff<0?'−':'')+size(Math.abs(diff))
}
function timing(a,m,queue=true){
 const elapsed=a.elapsed||0
 const media=m.min*60
 const fraction=a.pct/100
 const running=elapsed-(a.encodeStart??elapsed)
 const rate=a.average&&m.fps?m.fps/a.average:fraction>0.005&&running>0?running/(fraction*media):null
 if(a.preview||a.paused||a.stage!=='Encoding'||!rate)return {}
 const left=a.remaining??Math.max(0,media*(1-fraction)*rate)
 const end=new Date(Date.now()+left*1000)
 const finish=end.toLocaleTimeString([],{hour:'numeric',minute:'2-digit'})
 if(!queue)return {left,finish}
 const pending=state.queue.reduce((n,id)=>n+catalog[id].min*60*rate,0)
 return {left,finish,batch:state.auto?left+pending:null}
}
function detailRows(a,queue=true){
 const m=catalog[a.id],p=a.profile
 const time=timing(a,m,queue)
 const measured=a.rounds?.at(-1)
 const estimate=a.tune&&p.audioMode!=='copy'?((p.min+p.max)/2+(highProfile(p)?(a.audioBudget??p.audio):0))*m.min*60/8e6:null
 const rows=[
  ['Elapsed',clock(a.elapsed||0)],
  ['Source',size(m.size)],
  ['Current '+qualityName(p),a.rf??p.rf],
  ['Measured',measured?measured.kbps+' kbps':'—'],
  ['Average FPS',a.average?.toFixed(1)||'—'],
  ['Written',a.bytes?size(a.bytes/1e9):'—'],
  ['Est. full size',estimate?size(estimate):'—'],
  ['Est. reduction',estimate?Math.round(100*(1-estimate/m.size))+'%':'—'],
  ['File ETA',time.left!=null?clock(time.left):'—'],
  ['Finish',time.finish||'—']
 ]
 if(queue)rows.push(['Queue ETA',time.batch!=null?clock(time.batch):'—'])
 return rows
}
function detailGrid(a){return measurements(detailRows(a))}
function measurements(rows){
 return rows.map(([k,v])=>`<div><small>${k}</small><strong>${v}</strong></div>`).join('')
}
function tuningRows(h){
 if(h.sharedRF!=null)return `<span>Reused series setting · ${qualityName(h.profile)} ${h.sharedRF}</span>`
 return (h.rounds||[]).map((r,i)=>`<span>Round ${i+1} · ${qualityName(h.profile)} ${r.rf} → ${r.kbps} kbps</span>`).join('')
}
function previewButton(id,label='Preview'){
 if(state.active||!catalog[id].available)return ''
 return button('preview',label,'film','',id)
}
function comparisonCard(){
 const h=state.preview
 if(!h)return ''
 const m=catalog[h.id]
 return `<section class="card block comparison"><div class="row">${media(m)}<span class="badge b0">Preview ready</span></div>
 <p>${qualityName(h.profile)} ${h.rf} · ${h.profile.name} · ${formatName(h.profile)}</p>
 <div class="rounds">${tuningRows(h)}</div>
 <p>Queue paused for review. Compare to approve this encode, or discard the preview to return to the queue.</p>
 <div class="buttons">${button('discard','Discard')}${button('edit','Adjust','edit','',m.id)}${button('compare','Compare','film','primary')}</div></section>`
}
function requestPreview(id){
 const m=catalog[id],p=plan(id)
 modal('Preview quality',`${media(m)}
 <label>Scene position<select name="position"><option value="10">Near the start · 10%</option><option value="40" selected>Middle · 40%</option><option value="75">Later · 75%</option></select></label>
 <p>Compare up to 12 seconds of video with ${p.name} at ${p.height}p. ${state.tune?'Automatic sampling may take several minutes the first time.':'Using fixed quality '+p.rf+'.'} The queue stays idle for review.</p>
 ${state.preview?'<p>This replaces the previous comparison.</p>':''}`,'preview','Generate preview',id)
}
function compare(){
 const h=state.preview,m=catalog[h.id]
 const p=plan(m.id)
 const valid=m.available&&!state.keep.includes(m.id)&&state.tune===h.tune&&
   Object.keys(p).every(k=>p[k]===h.profile[k])
 modal('Compare quality',`<div class="row">${media(m)}<span class="badge b1">${qualityName(h.profile)} ${h.rf}</span></div>
 <div class="compare-labels"><strong>Source</strong><strong>${formatName(h.profile)}</strong></div>
 <video muted playsinline loop hidden src="/comparison/${h.job}"></video>
 <canvas width="2560" height="720" aria-label="Synchronized source and encoded video"></canvas>
 <div class="row controls">${tool('playClip','Play or pause','play')}<input aria-label="Seek" id="seek" type="range" min="0" max="1000" value="0"><output id="cliptime">0.0 s</output>
 ${button('split','Wipe view')}</div>
 <label id="divider" hidden>Comparison divider<input aria-label="Comparison divider" id="wipe" type="range" min="0" max="100" value="50"></label>
 <p id="caption">Synchronized, silent browser copies at 720p. Check the finished MKV for full detail, audio and subtitles.</p>
 <div class="buttons">${button('discard','Discard')}${button('adjust','Adjust settings','edit','',h.id)}
 ${valid?button('approve','Approve & encode','play','primary'):previewButton(h.id,'Preview again')}</div>
 <p>${valid?'Approval starts this title first. '+(state.auto?'The rest of the queue follows.':'The queue waits after this job.'):'The title or settings changed. Generate a fresh comparison before approval.'}</p>`)
 const video=dialog.querySelector('video'),canvas=dialog.querySelector('canvas'),ctx=canvas.getContext('2d')
 const control=dialog.querySelector('[data-action=playClip]'),split=dialog.querySelector('[data-action=split]')
 const seek=$('#seek'),wipe=$('#wipe')
 let side=true
 const draw=()=>{
  if(video.readyState<2)return
  if(side)ctx.drawImage(video,0,0)
  else{
   const x=Math.round(1280*wipe.value/100)
   ctx.drawImage(video,1280,0,1280,720,0,0,1280,720)
   if(x)ctx.drawImage(video,0,0,x,720,0,0,x,720)
   ctx.fillStyle='#fff';ctx.fillRect(x-1,0,2,720)
  }
  seek.value=video.duration?video.currentTime/video.duration*1000:0
  $('#cliptime').textContent=video.currentTime.toFixed(1)+' s'
 }
 const loop=()=>{if(!dialog.open||!video.isConnected)return;draw();if(!video.paused)requestAnimationFrame(loop)}
 video.onplay=()=>{control.innerHTML=icon('pause');loop()}
 video.onpause=()=>control.innerHTML=icon('play')
 video.onloadeddata=video.onseeked=draw
 video.onerror=()=>{if($('#caption'))$('#caption').textContent='Could not load the clip. Generate the preview again.'}
 control.onclick=()=>video.paused?video.play():video.pause()
 split.onclick=()=>{
  side=!side
  canvas.width=side?2560:1280
  split.textContent=side?'Wipe view':'Side by side'
  $('#divider').hidden=side
  draw()
 }
 wipe.oninput=draw
 seek.oninput=()=>{if(video.duration)video.currentTime=video.duration*seek.value/1000}
 dialog.addEventListener('close',()=>{video.pause();video.onerror=video.onseeked=video.onloadeddata=null;video.removeAttribute('src');video.load()},{once:true})
}
function jobTotals(jobs){
 const t={count:jobs.length,source:0,output:0,seconds:0,fpsSum:0,fpsCount:0}
 for(const h of jobs){
  t.source+=catalog[h.id].size
  t.output+=h.out||0
  t.seconds+=h.duration||0
  if(h.average){t.fpsSum+=h.average;t.fpsCount++}
 }
 return t
}
function overallTotals(){
 return state.overall||jobTotals(state.history.filter(h=>h.status==='Completed'))
}
function storageSize(n){return n>=1000?(n/1000).toFixed(2)+' TB':size(n)}
function historyStats(){
 const recent=state.history.find(h=>h.status==='Completed')
 const run=state.lastRun
 const latest=run||(recent&&jobTotals([recent]))
 function panel(t,title,caption,overall=false){
  const delta=t.source-t.output
  const percent=t.source?100*delta/t.source:0
  const items=[['film','Completed',t.count.toLocaleString()],['clock','Encode time',clock(t.seconds)],
   ['speed','Average FPS',t.fpsCount?(t.fpsSum/t.fpsCount).toFixed(1):'—']]
  return `<section class="card history-summary ${overall?'overall':'latest'}">
   <h2>${icon(overall?'disk':'history',19)}${title}</h2>
   <small>${caption}</small>
   <div class="storage-result">
    <div><strong>${t.count?storageSize(Math.abs(delta)):'—'}</strong> ${delta<0?'larger':'smaller'}
    <div class="size-pair">${storageSize(t.source)} ${icon('arrow',16)} ${storageSize(t.output)}</div></div>
    <div class="reduction" style="--fill:${Math.max(0,Math.min(100,percent))}%"><div>
     <b>${t.source?Math.abs(percent).toFixed(1)+'%':'—'}</b>${delta<0?'Increase':'Reduction'}</div></div>
   </div>
   <div class="summary-metrics">${items.map(([sym,name,value])=>`<div><div>${icon(sym,15)}${name}</div><strong>${value}</strong></div>`).join('')}</div>
  </section>`
 }
 const date=ms=>new Date(ms).toLocaleString(undefined,{month:'short',day:'numeric',year:'numeric',hour:'numeric',minute:'2-digit'})
 const caption=run?date(run.finished)+' · '+clock((run.finished-run.started)/1000)+' elapsed':
  recent?date(recent.at)+' · Finish a queue run to see its totals here.':''
 return `<div class="history-summaries">${panel(overallTotals(),'Overall','All recorded encodes, including cleared jobs',true)}
 ${latest?panel(latest,run?'Last completed run':'Latest completed job',caption):
  '<section class="card history-summary latest"><h2>'+icon('history')+'Last completed run</h2><p>Run statistics will appear when your first queue finishes.</p></section>'}</div>`
}

function art(m){
 return `<div class="thumb monogram tone${parseInt(m.scope[0],16)%4}">${artwork?`<img loading="lazy" alt="" src="${thumbUrl(m)}">`:''}${icon(m.type==='TV'?'pc':'film',21)}</div>`
}
function size(n){return n>0&&n<0.0005?Math.max(1,Math.round(1e6*n))+' KB':n>=1?n.toFixed(2)+' GB':(1000*n).toFixed(0)+' MB'}
function available(){return Object.values(catalog).filter(m=>m.available)}
function resourceSummary(){
 const workers=state.pool?.workers||[]
 const nodes=[state.metrics,...workers.filter(w=>w.online)]
 function average(key){
  const values=nodes.map(n=>n[key]).filter(v=>Number.isFinite(v)&&v>=0&&v<=100)
  return values.length?Math.round(values.reduce((sum,v)=>sum+v,0)/values.length):null
 }
 return {total:1+workers.length,online:nodes.length,cpu:average('cpu'),ram:average('ram')}
}
function refreshResources(){
 const card=$('.system')
 if(!card)return
 const usage=resourceSummary(),cluster=usage.total>1
 const name=cluster?'Cluster Resources':state.metrics.machine||'Encoder'
 const detail=cluster?'Average across online nodes · View individual CPU and memory in Encoder workers':
   (state.metrics.scope||'Host')+' · '+(state.metrics.cores||'?')+' cores'
 card.title=detail
 card.classList.toggle('partial',usage.online<usage.total)
 if(cluster)card.href='#settings/workers'
 else card.removeAttribute('href')
 const heading=card.firstElementChild
 const count=cluster?`<small><i></i>${usage.online} of ${usage.total} online ${icon('chevron',14)}</small>`:''
 const html=`${icon(cluster?'cluster':'pc',18)}<span>${escapeText(name)}</span>${cluster?count:'<i></i>'}`
 if(heading.dataset.previous!==html){
  heading.innerHTML=html
  heading.dataset.previous=html
 }
 for(const key of ['cpu','ram']){
  const value=usage[key],label=$('#'+key)
  label.textContent=value==null?'—':value+'%'
  label.parentElement.nextElementSibling.firstElementChild.style.width=(value??0)+'%'
 }
}
function sidebar(){
 const failed=new Set(state.retryable)
 const warnings=state.history.filter(h=>!h.cleared&&(hasWarning(h)||failed.has(h.job))).length
 const link=p=>`<a href="#${p.toLowerCase().replace(' ','-')}" title="${p}" aria-label="${p}" ${page()===p?'aria-current="page"':''}>${icon(p.toLowerCase(),20)}<span>${p}</span>${p==='Queue'?`<b>${state.queue.length}</b>`:p==='History'&&warnings?`<b class="warning-count" title="Playback warnings and failed jobs">${warnings}</b>`:''}</a>`
 $('#sidebar').innerHTML=`<div class="brand"><img src="assets/shrinkarr.svg" alt="Shrinkarr"><img class="symbol" src="assets/mark.svg" alt="Shrinkarr"></div>
 <nav>${pages.slice(0,6).map(link).join('')}<hr>${pages.slice(6,-1).map(link).join('')}<hr>${link('Settings')}</nav>
 <a class="system"><div></div>
 <small>CPU<strong id="cpu"></strong></small><div class="meter"><div></div></div>
 <small>Memory<strong id="ram"></strong></small><div class="meter"><div></div></div></a>
 <footer><span>${state.pool?.software?'Version '+escapeText(state.pool.software):'Shrinkarr'}</span>${tool('collapse',state.collapsed?'Expand sidebar':'Collapse sidebar','panel')}</footer>`
 refreshResources()
 document.body.classList.toggle('compact',state.collapsed)
}
function header(){
 $('header').innerHTML=`${tool('mobile','Open navigation','menu','','mobile')}<h1>${page()}</h1>
 ${['Dashboard','Library','Queue'].includes(page())?button('scan',scanInfo.running?(page()==='Library'?'Scan details':'View scan'):'Browse &amp; scan','scan','primary'):''}`
 document.title=page()+' · Shrinkarr'
}
function stats(){
 const complete=overallTotals()
 const source=complete.source,saved=source-complete.output
 const cards=[
 ['Size reduction','disk',source?storageSize(Math.abs(saved)):'—','#40dfb7'],
 ['Files transcoded','film',complete.count,'#57c8ff'],
 ['In queue','queue',state.queue.length,'#af8aff'],
 ['Library files','library',available().length,'#ffb66b']
 ]
 if(saved<0) cards[0][0]='Size increase'
 return '<div class="stats">'+cards.map(([name,sym,val,color])=>
  `<div class="stat card" style="--accent:${color}"><div>${icon(sym,19)}${name}</div><strong>${val}</strong></div>`).join('')+'</div>'
}
function queueNotice(){
 if(state.preview||state.active?.preview)return ''
 const jobs=state.active?[state.active,...(state.others||[])]:[]
 const paused=jobs.some(a=>a.paused)
 if(!state.queue.length||(!paused&&(state.running||(!jobs.length&&!state.queuePause))))return ''
 const hint=paused?'Resume the paused encode first.':jobs.some(a=>a.cancelled)?'Waiting for the stopped encode to close.':
  scanInfo.running?'Wait for the library scan to finish.':!state.auto?'Wait for me is on. Start the next title manually.':''
 const resume=jobs.length&&!hint&&!state.running
 return `<section class="queue-alert" role="alert">${icon('alert',22)}
  <div><strong>New assignments paused.</strong>
  ${state.queuePause?`<p>${escapeText(state.queuePause)}</p>`:''}
  <p>${hint||(jobs.length?'Active encodes can finish. Resume to assign waiting titles.':'Start the queue when you’re ready.')}</p>
  ${state.retryable?.length?'<a href="#history">Review failed jobs in History</a>':''}</div>
  ${resume?button('resumeQueue','Resume queue','play','primary'):''}</section>`
}
function active(){
 return queueNotice()+(state.preview?comparisonCard():clusterRun()?clusterCards():encoderCard())
}
function readyLabel(){
 return state.queue.length&&state.starting?.length===0?'Waiting for compatible encoder':'Encoder ready'
}
function encoderCard(){
 const a=state.active
 if(!a){
  const next=state.queue.length?catalog[state.queue[0]]:null
  return `<section class="card active labhero"><div class="eyebrow">${icon('wave',21)}<span id="encoderReady">${readyLabel()}</span></div>
   <div class="signals" aria-hidden="true">${Array.from({length:65},(_,i)=>{
    const h=10+Math.pow(Math.sin(i*.128),2)*45+Math.sin(i*.6)*12+Math.cos(i*3.45)*7
    return `<i style="height:${Math.max(7,h)}%"></i>`
   }).join('')}</div>
   <h2>${next?escapeText(next.title):'Media library'}</h2>
   <div class="format">${next?escapeText(next.subtitle)+' · '+formatName(plan(next.id)):available().length+' files · '+size(available().reduce((sum,m)=>sum+m.size,0))}</div>
   <div class="row">${next?button('start','Start queue','play','primary')+previewButton(next.id):button('add','Select titles','library','primary')}
   ${next?button('add','Add titles','plus'):''}</div></section>`
 }
 const m=catalog[a.id]
 return `<section class="card active labhero ${a.paused?'paused':''}">
 ${artwork?`<img class="backdrop" alt="" src="${thumbUrl(m)}">`:''}
 <div class="transport">${tool('pause',a.paused?'Resume encode':'Pause encode',a.paused?'play':'pause')}${tool('stop','Stop encode','stop')}</div>
 <div class="eyebrow">${icon('wave',21)}<span id="stage"></span></div>
 <h2>${escapeText(m.title)} <span>${escapeText(m.subtitle)}</span></h2>
 <div class="format">${m.width}×${m.height} ${escapeText(m.codec)} ${m.hdr?'<b>HDR</b>':''} ${icon('arrow',17)} ${formatName(a.profile)} <b>${encoderNames[a.profile.encoder]}</b></div>
 <div class="configline">${escapeText(a.machine||state.metrics.machine||'')} · ${a.preview?'Preview · ':''}${a.profile.name} · ${a.tune?a.profile.min+'–'+a.profile.max+' kbps'+(highProfile(a.profile)?' video':' overall'):'Fixed quality '+a.profile.rf}</div>
 <div class="progressrow"><strong id="pct"></strong><span>${icon('speed',17)}<span id="fps"></span></span><span>${icon('clock',16)}<span id="eta"></span></span>
 ${button('log','View log','log','plain')}</div>
 <div class="meter" role="progressbar" aria-label="Current phase progress" aria-valuemin="0" aria-valuemax="100"><div id="bar"></div></div></section>
 <section class="card readouts"><div class="measurements" id="jobMetrics" title="Queue ETA uses the current processing speed and excludes future sampling."></div>
 <div class="rounds" id="rounds"></div><div id="activeWarning" role="status"></div></section>`
}
function progress(){
 refreshCluster()
 loadEvents()
 loadLog()
 const a=state.active
 if(!a)return
 if(!$('#pct'))return
 $('#stage').textContent=a.cancelled?'Stopping':a.paused?'Paused':a.stage+(a.sample?' / 4':'')
 $('.transport').hidden=!!a.publication
 $('#pct').textContent=a.pct.toFixed(1)+'%'
 $('#bar').style.width=a.pct+'%'
 $('#bar').parentElement.setAttribute('aria-valuenow',a.pct.toFixed(1))
 $('#eta').textContent=a.paused?'Paused':a.sample?'Sample '+a.sample+'/'+a.samples+' · '+Math.round(a.samplePct||0)+'%':a.eta||'Estimating…'
 refreshWarning($('#activeWarning'),a)
 $('#jobMetrics').innerHTML=detailGrid(a)
 $('#rounds').innerHTML=tuningRows(a)
 $('#fps').textContent=a.paused?'—':a.fps||'—'
}
function media(m){
 return `<div class="media" title="${escapeText(filePath(m))}">${art(m)}<div><strong>${escapeText(m.title)}</strong><small>${escapeText(m.subtitle)}</small></div></div>`
}
function badge(i){
 return `<span class="badge b${state.profiles[i].base??i}">${state.profiles[i].name}</span>`
}
function replacing(){return state.destination?.mode==='replace'}
function destinationSummary(){
 const dest=state.destination
 if(!dest)return 'Restart the worker to configure output.'
 return replacing()?'Replace verified files in place. Originals go to '+escapeText(dest.archive):
  'Keep originals in place. Verified MKV copies go to '+escapeText(dest.output)
}
function destinationPanel(){
 const dest=state.destination
 if(!dest)return ''
 const locked=state.active||scanInfo.running
 return `<section class="card block delivery">
 <div class="row"><h2>Queue destination</h2><span class="badge ${replacing()?'b2':'b0'}">${replacing()?'Archive &amp; replace':'Separate copies'}</span></div>
 ${locked?`<p>${destinationSummary()}</p><small>Change the destination when the queue and scanner are idle.</small>`:`
 <form data-task="destination">
 <label>After encoding<select id="destinationMode" name="mode">
 <option value="copy">Save a separate copy</option>
 <option value="replace" ${replacing()?'selected':''}>Archive &amp; replace original</option></select></label>
 <label><span id="deliveryLabel">${replacing()?'Archive':'Output'} folder</span>
 <input id="deliveryPath" name="folder" required autocomplete="off" spellcheck="false" value="${escapeText(replacing()?dest.archive:dest.output)}"></label>
 ${button('browseDestination','Browse','folder')}
 <button class="primary">Save destination</button>
 </form>
 <p id="deliveryHelp">${deliveryHelp(replacing())}</p>`}</section>`
}
function deliveryHelp(replace){
 return replace?'Only smaller, verified MKVs replace sources. The archive keeps the library folder structure. Originals stay there until you delete them. Other extensions change to .mkv.':
  'Originals stay in place. Choose an existing writable folder for the verified MKV copies.'
}
function beginEncode(action){
 const form=$('form[data-task=destination]')
 const dest=state.destination
 if(form&&(form.elements.mode.value!==dest.mode||form.elements.folder.value!==dest[replacing()?'archive':'output'])){
  toast('Save the queue destination before starting.')
  return
 }
 const resume=action==='resumeQueue'
 if(!replacing())return command(action,resume?'Queue resumed':'Starting FFmpeg…')
 const id=action==='approve'?state.preview.id:state.queue[0]
 const count=state.auto?new Set([id,...state.queue]).size:1
 modal(resume?'Resume queue and replace?':'Archive and replace?',`<p>${count===1?'This job will replace the source':'This run will replace up to '+count+' source files'} after verification. The queue starts with</p>
 <strong>${escapeText(filePath(catalog[id]))}</strong><p>Originals will be kept for manual deletion in</p>
 <strong>${escapeText(dest.archive)}</strong>
 <p>Non-MKV files change to .mkv. Jellyfin may treat these as new items. Replacement requires write access to the media folder.</p>`,
 'confirmReplacement','Archive & replace',action,true)
 dialog.querySelector('form').dataset.rev=rev
}
function queue(full=false){
 queuePage=Math.max(0,Math.min(queuePage,Math.ceil(state.queue.length/PAGE)-1))
 const list=full?state.queue.slice(queuePage*PAGE,(queuePage+1)*PAGE):state.queue.slice(0,5)
 return `<section class="card tablecard"><div class="sectionhead"><h2>${full?'Waiting':'Up next'}</h2><span class="count">${state.queue.length}</span>
 ${full?`<div class="actions queue-actions">
 ${state.queue.length?button('clearQueue','Clear queue','trash','plain'):''}
 ${button('add','Add titles','plus','plain')}</div>`:'<a href="#queue">View queue '+icon('arrow',16)+'</a>'}</div>
 ${!list.length?'<div class="empty">Queue empty. <a href="#library">Browse library</a></div>':`
 <table class="waiting"><thead><tr><th>Title</th><th>Source</th><th>Size</th><th>Profile</th><th>Output</th><th></th></tr></thead>
 <tbody>${list.map(id=>{
 const m=catalog[id], p=plan(id)
 return `<tr data-row="${id}" draggable="true">
 <td><div class="row"><span class="grip">${icon('grip',18)}</span>${media(m)}</div></td>
 <td>${m.width}×${m.height} <small>${escapeText(m.codec)}${m.hdr?' HDR':''}</small></td>
 <td>${size(m.size)}<small>${savings(m)==null?'':savingText(m)+' est. saved'}</small></td>
 <td><button class="bare" data-action="edit" data-id="${id}">${badge(profileId(id))}</button></td>
 <td>${formatName(p)}${full?`<small>${p.min}–${p.max} kbps</small>`:''}</td>
 <td>${tool('more','Actions for '+m.title,'more',id,'plain')}</td></tr>`
 }).join('')}</tbody></table>`}
 ${full?pager('waiting','queued files',state.queue.length,queuePage,PAGE):''}
 </section>`
}
function compareFiles(a,b){
 const result=sorts[order](a,b)
 return (direction==='descending'?-result:result)||byTitle(a,b)
}
function nextDirection(column){
 if(column===order)return direction==='ascending'?'descending':'ascending'
 return ['Size','Bitrate','Source','Savings'].includes(column)?'descending':'ascending'
}
function sortHeaders(allChecked,partial){
 return columns.map(column=>{
  const current=column===order
  const selectAll=column==='Title'?`<input type="checkbox" id="all" aria-label="Select all matching files on this page" title="Select all matching files on this page" ${allChecked?'checked':partial?'data-partial':''}>`:''
  const arrow=current?(direction==='ascending'?'↑':'↓'):'↕'
  return `<th scope="col" ${current?'aria-sort="'+direction+'"':''}><div class="column-head">${selectAll}<button type="button" data-action="sort" data-column="${column}" title="Sort ${nextDirection(column)}">${column==='Savings'?'Est. savings':column} <span aria-hidden="true">${arrow}</span></button></div></th>`
 }).join('')
}
function sortOptions(){
 return columns.map(column=>directions.map(dir=>
  `<option value="${column}:${dir}" ${order===column&&direction===dir?'selected':''}>${column} ${dir==='ascending'?'↑':'↓'}</option>`
 ).join('')).join('')
}
function sortBy(column,dir){
 order=column
 direction=dir
 localStorage.setItem('lab.sort',order+':'+direction)
 if($('#sort'))$('#sort').value=order+':'+direction
 groupPage=0;episodePage.clear();updateLibrary()
}
const PAGE=50, EPISODES=50
let groupPage=0,queuePage=0,model
const expanded=new Map(), episodePage=new Map()
const resolutions=[
 ['','All resolutions'],['1080+','1080p and up'],['720+','720p and up'],
 ['sd','Below 720p'],['720','720p'],['1080','1080p'],['1440','1440p'],['2160','4K and up']
]
const hasDimensions=m=>m.width>0&&m.height>0
function resolutionClass(m){
 if(hasDimensions(m)){
  // Either edge can retain the source size after cropping. Allow small border trims.
  const height=Math.max(m.width*9/16,m.height)
  return [2160,1440,1080,720].find(tier=>height>=tier*.98)||0
 }
 // A parent folder may describe a different release. Use only the basename.
 const name=(m.path||'').split('/').pop()
 const tag=name.match(/(?:^|[^a-z0-9])(480[pi]|576[pi]|720[pi]|1080[pi]|1440p|2160p|4k|uhd)(?=$|[^a-z0-9])/i)
 if(!tag)return null
 if(/^(4k|uhd)$/i.test(tag[1]))return 2160
 const tier=parseInt(tag[1],10)
 return tier<720?0:tier
}
function sourceCell(m,mixed=false){
 const tier=resolutionClass(m)
 const label=tier==null?'Unknown':tier===0?'Below 720p':tier===2160?'4K':tier+'p'
 const codec=escapeText(m.codec)+(m.hdr?' HDR':'')
 if(!hasDimensions(m))return `<td>${label}<small>${tier==null?'':"Filename · "}${codec}</small></td>`
 return `<td>${m.width}×${m.height}<small>${mixed?'Mixed sources':label+' · '+codec}</small></td>`
}
function matchesSource(m){
 if(state.codecFilter&&m.codec!==state.codecFilter)return false
 const res=state.resolutionFilter
 if(!res)return true
 const height=resolutionClass(m)
 if(height==null)return false
 return res.endsWith('+')?height>=parseInt(res,10):height===(res==='sd'?0:Number(res))
}
function matchingFiles(){
 const excluded=new Set(state.keep), queued=new Set(state.queue), term=query.trim().toLowerCase()
 const candidates=available().filter(m=>(!mediaSource||page()!=='Library'||filePath(m).startsWith(mediaSource+'/'))&&m.id!==state.active?.id&&!state.others?.some(a=>a.id===m.id)&&!queued.has(m.id)&&
  (filter==='Excluded'?excluded.has(m.id):!excluded.has(m.id)&&(filter==='All'||filter===m.type||filter==='HDR'&&m.hdr))&&
  matchesSource(m)&&(!term||(m.title+' '+m.subtitle).toLowerCase().includes(term)))
 const matches=candidates.filter(m=>m.kbps>=state.threshold||filter==='Excluded'&&m.reviewSource)
 return {matches,below:candidates.length-matches.length}
}
function visible(){return matchingFiles().matches.sort(compareFiles)}
function groups(){
 const key=JSON.stringify([rev,mediaSource,filter,query,state.threshold,state.codecFilter,state.resolutionFilter,order,direction,page()])
 if(model?.key===key&&model.state===state)return model
 const map=new Map()
 const {matches,below}=matchingFiles()
 for(const m of matches){
  const id=m.type==='TV'?m.scope:'movie-'+m.id
  if(!map.has(id))map.set(id,{id,tv:m.type==='TV',files:[],peak:m,source:m,size:0,saved:0,profile:profileId(m.id)})
  const g=map.get(id)
  g.files.push(m)
  g.size+=m.size
  const diff=savings(m)
  g.saved=g.saved==null||diff==null?null:g.saved+diff
  if(m.kbps>g.peak.kbps)g.peak=m
  if(sorts.Source(m,g.source)>0)g.source=m
  if(sorts.Source(m,g.files[0]))g.mixed=true
  if(profileId(m.id)!==g.profile)g.profile=null
 }
 const list=Array.from(map.values())
 const profile=g=>g.profile==null?'Mixed':state.profiles[g.profile].name
 const compare={
  Title:(a,b)=>collator.compare(a.files[0].title,b.files[0].title),
  Bitrate:(a,b)=>a.peak.kbps-b.peak.kbps,
  Source:(a,b)=>sorts.Source(a.source,b.source),
  Size:(a,b)=>a.size-b.size,
  Savings:(a,b)=>(a.saved??-Infinity)-(b.saved??-Infinity),
  Profile:(a,b)=>collator.compare(profile(a),profile(b))
 }
 list.sort((a,b)=>(direction==='descending'?-1:1)*compare[order](a,b)||byTitle(a.files[0],b.files[0]))
 const shown=page()==='Dashboard'?list.slice(0,5):list
 model={key,state,list,shown,map,below,files:shown.flatMap(g=>g.files)}
 return model
}
function sortedEpisodes(g){
 if(!g.sorted){g.files.sort(compareFiles);g.sorted=true}
 return g.files
}
function currentGroups(){
 const {shown}=groups()
 groupPage=Math.max(0,Math.min(groupPage,Math.ceil(shown.length/PAGE)-1))
 return shown.slice(groupPage*PAGE,(groupPage+1)*PAGE)
}
function pager(action,title,count,index,step,id=''){
 if(count<=step)return ''
 const btn=(dest,label)=>`<button type="button" data-action="${action}" data-page="${dest}" data-id="${id}" ${dest<0||dest*step>=count?'disabled':''}>${label}</button>`
 return `<div class="pager">${btn(index-1,'Previous')}<span>${index*step+1}–${Math.min((index+1)*step,count)} of ${count} ${title}</span>${btn(index+1,'Next')}</div>`
}
function toggleGroup(id){
 const g=groups().map.get(id)
 if(!g)return
 expanded.set(id,!isOpen(g))
 updateLibrary()
 $('.series-toggle[data-id="'+id+'"]')?.focus({preventScroll:true})
}
function isOpen(g){
 return expanded.get(g.id)??(!!query.trim()&&!g.files[0].title.toLowerCase().includes(query.trim().toLowerCase()))
}
function bitrateCell(kbps,peak=false){
 const title=(peak?'Highest matching episode · ':'')+(kbps/1000).toFixed(3)+' Mbps overall'
 return `<td title="${title}">${(kbps/1000).toFixed(1)} Mbps${peak?'<small>Peak</small>':''}</td>`
}
function episodeRow(m,child){
 const label=child?`<span class="episode-name">${escapeText(m.subtitle)}</span>`:media(m)
 return `<tr class="${child?'episode':'movie'}"><td><div class="row"><input type="checkbox" aria-label="Select ${escapeText(m.title+' '+m.subtitle)}" data-select="${m.id}" ${selected.has(m.id)?'checked':''}>${label}${audioBadge(m.audioIssue)}${m.reviewSource?'<span class="badge b2">Check source</span>':''}</div></td>
 ${sourceCell(m)}<td>${size(m.size)}</td>${bitrateCell(m.kbps)}
 <td>${savingText(m)}</td><td>${badge(profileId(m.id))}</td>
 <td>${tool('edit','Title settings for '+m.title+' '+m.subtitle,'edit',m.id,'plain')}</td></tr>`
}
function groupRow(g){
 if(!g.tv)return episodeRow(g.files[0],false)
 const m=g.files[0],s=g.source,open=isOpen(g)
 const count=g.files.length,n=g.files.reduce((v,f)=>v+selected.has(f.id),0)
 const idx=Math.min(episodePage.get(g.id)||0,Math.ceil(count/EPISODES)-1)
 const sub=count+(count===1?' episode':' episodes')+(g.files.some(f=>f.audioIssue)?' · Review audio':'')+(g.files.some(f=>f.reviewSource)?' · Check source':'')+(n?' · '+n+' selected':'')
 const header=`<tr class="series-row" data-group="${g.id}"><td><div class="row">
 <input type="checkbox" data-series="${g.id}" aria-label="Select ${count} matching episodes of ${escapeText(m.title)}" ${n===count?'checked':n?'data-partial':''}>
 <button type="button" class="bare series-toggle" data-action="expand" data-id="${g.id}" aria-expanded="${open}" aria-label="${open?'Collapse':'Expand'} ${escapeText(m.title)}">
 ${icon('chevron',17)}${media({...m,subtitle:sub})}</button></div></td>
 ${sourceCell(s,g.mixed)}
 <td>${size(g.size)}</td>${bitrateCell(g.peak.kbps,count>1)}
 <td>${g.saved==null?'—':(g.saved<0?'−':'')+size(Math.abs(g.saved))}</td>
 <td>${g.profile==null?'<span class="badge">Mixed</span>':badge(g.profile)}</td>
 <td>${tool('seriesProfile','Set profile for '+m.title+' matching episodes','profiles',g.id,'plain')}</td></tr>`
 if(!open)return header
 const rows=sortedEpisodes(g).slice(idx*EPISODES,(idx+1)*EPISODES).map(m=>episodeRow(m,true)).join('')
 const pages=pager('episodes','episodes',count,idx,EPISODES,g.id)
 return header+rows+(pages?`<tr class="child-pages"><td colspan="7">${pages}</td></tr>`:'')
}
function filterChip(action,text,label){
 return `<button type="button" class="filter-chip" data-action="${action}" title="${label}" aria-label="${label}">${escapeText(text)} ${icon('close',14)}</button>`
}
function activeFilters(below){
 if(page()!=='Library')return ''
 const {codecFilter:codec,resolutionFilter:res,threshold}=state
 const chips=[]
 if(codec)chips.push(filterChip('clearCodec',codec,'Clear video codec filter'))
 if(res)chips.push(filterChip('clearResolution',resolutions.find(([key])=>key===res)[1],'Clear resolution filter'))
 if(below)chips.push(filterChip('clearBitrate',below.toLocaleString()+' below '+threshold/1000+' Mbps','Clear minimum bitrate'))
 return chips.join('')
}
function libraryRows(){
 const {list,files,below}=groups(),shown=currentGroups()
 const onPage=shown.flatMap(g=>g.files)
 const ids=files.filter(m=>selected.has(m.id))
 const checked=onPage.filter(m=>selected.has(m.id)).length
 const estimate=page()==='Library'&&!ids.length&&list.length&&list.every(g=>g.saved!=null)
   ?list.reduce((sum,g)=>sum+g.saved,0):null
 const fileCount=files.length.toLocaleString()+(files.length===1?' file':' files')
 const dashboard=page()==='Dashboard'
 const count=dashboard?(list.length>shown.length?shown.length+' of '+list.length:list.length):fileCount
 return `<div class="sectionhead"><h2>${dashboard?'Ready to encode':filter==='Excluded'?'Excluded':'Candidates'}</h2><span class="count">${count}</span>
 ${dashboard?`<small class="file-count">${fileCount}</small>`:''}
 ${activeFilters(below)}
 ${estimate>0?`<span class="library-estimate">Est. savings ${size(estimate)}</span>`:''}
 <div class="actions">${page()==='Dashboard'&&!ids.length?'<a href="#library">View library '+icon('arrow',16)+'</a>':''}${ids.length&&filter!=='Excluded'?tool('bulk','Set profile for selected files','profiles','','plain'):''}${ids.length?button('keep',filter==='Excluded'?'Include again':'Exclude','','plain'):''}
 ${filter!=='Excluded'&&ids.length?button('enqueue','Queue '+ids.length,'plus','primary'):''}</div></div>
 ${!shown.length?'<div class="empty">No matches. Try a different filter or lower the minimum bitrate.</div>':`<table class="library"><thead><tr>
 ${sortHeaders(checked===onPage.length,checked>0)}<th></th></tr></thead>
 <tbody>${shown.map(groupRow).join('')}</tbody></table>${pager('groups','titles',groups().shown.length,groupPage,PAGE)}`}`
}
function syncChecks(){
 document.querySelectorAll?.('#results [data-partial]').forEach(el=>el.indeterminate=true)
}
function updateLibrary(){
 $('#results').innerHTML=libraryRows()
 syncChecks()
}
function selectedIds(){
 return groups().shown.flatMap(g=>g.files.some(m=>selected.has(m.id))?
   sortedEpisodes(g).filter(m=>selected.has(m.id)).map(m=>m.id):[])
}
function candidateFilters(){
 const codecs=new Set(available().map(m=>m.codec))
 if(state.codecFilter)codecs.add(state.codecFilter)
 const option=([value,label],current)=>`<option value="${escapeText(value)}" ${current===value?'selected':''}>${escapeText(label)}</option>`
 return `<form class="candidate-filters" data-task="candidates">
 <select name="codecFilter" aria-label="Video codec">
 <option value="">All codecs</option>${[...codecs].sort().map(c=>option([c,c],state.codecFilter)).join('')}</select>
 <label title="Overall bitrate per file. Set to 0 to show all bitrates.">Min bitrate
 <input id="minBitrate" name="mbps" type="number" inputmode="decimal" min="0" max="1000" step="0.1" value="${(state.threshold/1000).toFixed(1)}" required> Mbps</label>
 <button>Apply</button></form>`
}
const libraryTabs={All:'All',Movie:'Movies',TV:'Shows',HDR:'HDR',Excluded:'Excluded'}
function library(){
 const folders=scannedFolders()
 if(mediaSource&&!folders.includes(mediaSource))mediaSource=''
 const tabs=Object.entries(libraryTabs).map(([value,label])=>
  `<button type="button" data-action="libraryTab" data-id="${value}" aria-pressed="${value===filter}">${value==='TV'?icon('pc',16):value==='Movie'?icon('film',16):''}${label}<span class="scan-marker"></span></button>`).join('')
 return `<div id="scanStatus">${scanStatus()}</div>
 <section class="library-tools" aria-label="Browse candidates">
 <div class="library-scope">
 <div class="library-tabs" role="group" aria-label="Media filter">${tabs}</div>
 <div class="source-picker"><label for="source">${icon('folder',17)} Previously scanned folders</label>
 <select id="source"><option value="">All scanned folders</option>${folderOptions(folders)}</select></div></div>
 <div class="filters"><label class="search">${icon('search')}<input id="query" placeholder="Search titles or episodes" aria-label="Search titles"></label>
 <select name="resolutionFilter" aria-label="Source resolution" title="Source resolution from video dimensions or filename. Choose 1080p and up to skip 720p and smaller files.">
 ${resolutions.map(([value,label])=>`<option value="${value}" ${value===state.resolutionFilter?'selected':''}>${label}</option>`).join('')}</select>
 <button type="button" class="filter-toggle" aria-controls="candidateOptions" aria-expanded="false" data-action="toggleFilters" title="Filter by bitrate and codec">${icon('profiles')}${state.threshold?(state.threshold/1000).toFixed(1)+'+ Mbps':'Filters'}</button>
 <select aria-label="Sort" id="sort">${sortOptions()}</select></div>
 <div id="candidateOptions" hidden>${candidateFilters()}</div></section>
 ${(!mediaSource||mediaSource===state.localFolder)&&state.errors?`<p class="note">test-media · ${state.errors} unreadable.</p>`:''}
 <section class="card tablecard" id="results">${libraryRows()}</section>`
}
const mediaKinds={TV:'shows',Movie:'movies'}
function profileDefaults(index){
 const labels=Object.keys(mediaKinds).filter(k=>state.defaults[k]===index).map(k=>mediaKinds[k])
 return labels.length?`<div class="standard-for">${icon('check',16)} Standard for ${labels.join(' and ')}</div>`:''
}
function standardFields(index){
 return `<fieldset class="standard-fields"><legend>Library defaults</legend>
 ${Object.entries(mediaKinds).map(([kind,label])=>{
  const current=state.defaults[kind]===index
  return `<label><input type="checkbox" name="default${kind}" ${current?'checked disabled':''}>${current?'Standard':'Make standard'} for ${label}</label>`
 }).join('')}
 <p>Applies to existing and new candidates. Manual choices and queued titles keep their profiles.</p></fieldset>`
}
function profiles(){
 return devicePanel()+`<p class="note">Use + to copy a profile or the pencil to edit it and set library defaults.</p><div class="grid">${state.profiles.map((p,i)=>`<section class="card block"><div class="row">${badge(i)}<div class="row">${tool('clone','New profile based on '+p.name,'plus',i,'plain')}${tool('profile','Edit '+p.name,'edit',i,'plain')}</div></div>
 <h2>${p.min}–${p.max} kbps</h2><p>${highProfile(p)?'Video target plus audio':'Overall bitrate target'}</p>
 <hr><div class="row">${formatName(p)} <span>${qualityName(p)} ${p.rf}</span></div>
 <p>${encoderNames[p.encoder]}${!compatible(p.encoder)?' · Unavailable':''}</p><p>${audioModes[p.audioMode]} · AAC ${p.audio} kbps</p>${profileDefaults(i)}</section>`).join('')}</div>`
}
let chosenLog='',logFilter='all'
function logJobs(){
 return [state.active,...(state.others||[]),state.preview,...state.history.filter((h,i)=>!h.cleared&&(i<20||hasWarning(h)))].filter(Boolean)
}
let eventLevel='all',eventSource='all',eventData,eventLoading=false
function logSection(name){
 const saved=localStorage.getItem('lab.logs.'+name)
 const open=saved===null?name!=='hardware':saved==='open'
 return `data-log-section="${name}" ${open?'open':''}`
}
document.addEventListener('toggle',e=>{
 const el=e.target,name=el.dataset?.logSection
 if(!name||!el.isConnected)return
 if(el.open&&name==='application')loadEvents()
 if(el.open&&name==='transcode')loadLog()
},true)
function logTools(filtered,restore=false){
 const verb=restore?'Restore':'Clear'
 return `<div class="log-tools">
 <label><input type="checkbox" data-pick-all> Select shown</label>
 <button type="button" class="plain" data-action="clearPicked" disabled>${verb} selected</button>
 ${button('clearShown',verb+(filtered?' all shown':' all'),restore?'':'trash','plain')}</div>`
}
function updateLogSelection(el){
 const list=el.closest('[data-log-list]'),all=list.querySelector('[data-pick-all]')
 const picks=[...list.querySelectorAll('[data-log-pick]:enabled')]
 if(el===all)picks.forEach(p=>p.checked=all.checked)
 const count=picks.filter(p=>p.checked).length
 all.checked=count===picks.length
 all.indeterminate=count>0&&!all.checked
 const btn=list.querySelector('[data-action="clearPicked"]')
 btn.disabled=!count
 btn.textContent=(list.dataset.logList==='restoreHistory'?'Restore':'Clear')+' selected'+(count?' ('+count+')':'')
}
function confirmLogChange(el){
 const list=el.closest('[data-log-list]'),action=list.dataset.logList
 const events=action==='clearEvents',restore=action==='restoreHistory'
 const ids=[...list.querySelectorAll('[data-log-pick]:enabled')].filter(p=>p.checked||el.dataset.action==='clearShown').map(p=>p.value)
 if(!ids.length)return
 const verb=restore?'Restore':'Clear'
 const noun=events?'application log '+(ids.length===1?'entry':'entries'):'history '+(ids.length===1?'job':'jobs')
 const info=events?'These entries will be permanently removed from the application log and its download. History is unchanged.':
  restore?'These jobs will return to Recent jobs along with any playback warnings.':
  'These jobs and their warnings will move to Cleared. Restore them while they remain in the last 100 jobs. Totals, media and safety copies stay unchanged.'
 modal(verb+' '+ids.length+' '+noun+'?',`<p>${info}</p>`,'changeLogs',verb,action,!restore)
 const form=dialog.querySelector('form')
 form.dataset.payload=JSON.stringify(events?{version:eventData.version,indices:ids.map(Number)}:{jobs:ids})
}
function eventsPanel(){
 return `<details class="card block app-events" data-log-list="clearEvents" ${logSection('application')}>
 <summary>Application logs</summary>
 <div class="event-controls">
 <select id="eventLevel" aria-label="Application log level">${[['all','All levels'],['issues','Warnings and errors'],['Error','Errors only']].map(([k,v])=>`<option value="${k}" ${eventLevel===k?'selected':''}>${v}</option>`).join('')}</select>
 <select id="eventSource" aria-label="Application log source"><option value="all">All sources</option>${options(['App','Jellyfin','Artwork','Library','Queue','Workers'],eventSource)}</select>
 <small id="eventStatus" role="status"></small>
 ${state.eventsVersion?`<a href="/api/events?download=1" download>${icon('down',16)} Download log</a>`:''}</div>
 <div id="eventTools"></div><div id="eventList" tabindex="0" aria-label="Application events">Loading application events…</div>
 </details>`
}
function drawEvents(){
 const list=$('#eventList')
 if(!list||!eventData)return
 const events=eventData.events.map((e,i)=>({...e,i})).filter(e=>(eventSource==='all'||eventSource===e.source)&&
  (eventLevel==='all'||(eventLevel==='issues'?e.level!=='Info':e.level===eventLevel)))
 const fmt=new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit',second:'2-digit'})
 $('#eventTools').innerHTML=events.length?logTools(eventSource!=='all'||eventLevel!=='all'):''
 list.innerHTML=events.map(e=>`<div class="event-line">
  <time><input type="checkbox" data-log-pick value="${e.i}" aria-label="Select event ${e.i+1}"> ${escapeText(fmt.format(new Date(e.at)))}</time>
  <b class="${e.level==='Error'?'error':e.level==='Warning'?'warn':'info'}">${escapeText(e.level)}</b>
  <strong>${escapeText(e.source)}</strong><span>${escapeText(e.message)}</span></div>`).join('')||
  '<p>No events match these filters.</p>'
 $('#eventStatus').textContent=eventData.saved?'Newest first · Last '+eventData.limit+' events':'Storage unavailable · In memory only'
}
async function loadEvents(){
 const list=$('.app-events[open] #eventList')
 if(!list)return
 if(eventData&&!list.dataset.ready)drawEvents()
 list.dataset.ready='1'
 if(eventLoading||(eventData&&eventData.version===state.eventsVersion))return
 if(!state.eventsVersion){
  list.textContent='Application logging will be available after the worker restarts.'
  return
 }
 eventLoading=true
 try{
  const response=await fetch('/api/events')
  eventData=await readJSON(response)
  drawEvents()
 }catch{
  if($('#eventStatus'))$('#eventStatus').textContent='Could not load events. Retrying…'
 }finally{eventLoading=false}
}

function logsPage(){
 const jobs=logJobs()
 const current=jobs.find(h=>h.job===chosenLog)||jobs[0]
 const menu=jobs.map(h=>{
  const m=catalog[h.id]
  return `<option value="${h.job}" ${h===current?'selected':''}>${h.replacement?escapeText(replacementState(h.replacement)[2])+' · ':hasWarning(h)?'⚠ Review playback · ':''}${escapeText(h.status||'Running')} · ${escapeText(m.title)} · ${escapeText(m.subtitle)} · ${new Date(h.at).toLocaleString()}</option>`
 }).join('')
 const devices=['qsv','radeon','nvenc'].map(k=>{
  const gpu=hardware[k]||{}
  return [encoderNames[k]+' · '+(gpu.detail||'Not tested')+(gpu.node?' · '+gpu.node:''),...(gpu.diagnostics||[])].join('\n')
 }).join('\n\n')
 return `${eventsPanel()}<details class="card block log-panel" ${logSection('transcode')}>
 <summary>Transcode logs<span>20 recent logs + older warning summaries</span></summary>
 ${!current?'<p>Start a preview or encode to see its log here.</p>':`
 <select id="logJob" aria-label="Choose a job">${menu}</select>
 <p class="log-summary">${escapeText(current.profile.name)} · ${encoderNames[current.profile.encoder]||'x265'} · ${formatName(current.profile)}${current.replacement?'':' · '+escapeText(current.detail||current.stage)}</p>
 ${logViewer(current)}`}
 </details>
 <details class="card block hardware-log" ${logSection('hardware')}><summary>Hardware detection</summary>
 <p>Latest Main 10 tests on the encoder server. Run Detect hardware in Profiles to refresh.</p>
 <pre>${escapeText(devices)}</pre></details>`
}
let warningsOnly=false,clearedOnly=false
const audioLabels={only:'Descriptive audio only',preferred:'English audio is descriptive only',possible:'Possible descriptive audio',missing:'No audio track',unknown:'Audio type unconfirmed',standard:'Standard English audio detected'}
const audioSeverity=s=>['only','missing'].includes(s)?'errors':s==='standard'?'clean':'partial'
const audioReason={only:'All audio tracks are marked as descriptive.',preferred:'English narration is present. No standard English track was identified.',possible:'The filename suggests audio description. Listen to confirm.',missing:'No audio stream was found.'}
const audioBadge=s=>s&&audioLabels[s]?`<span class="audio-flag ${audioSeverity(s)}">${icon('alert',15)} ${audioLabels[s]}</span>`:''
const hasWarning=h=>!!(h?.audioIssue||h?.playback?.windows?.length)
function warningTime(seconds){
 const ms=Math.round(seconds*1000)
 return clock(ms/1000)+(ms%1000?'.'+String(ms%1000).padStart(3,'0'):'')
}
async function reviewClips(key){
 const [job,report,n,time]=key.split('/')
 const start=Math.max(0,Number(time)-7)
 const panel=document.createElement('dialog')
 panel.className='clip-review'
 const imported=state.history?.find(h=>h.job===job)?.replacement?.result
 const copies=['original',imported?'replacement':'encoded']
 panel.innerHTML=`<div class="row"><h2>Review playback · ≈ ${warningTime(time)}</h2><button type="button">Close</button></div>
 <p>Both clips start at ${warningTime(start)}. ${report==='audioIssue'?'Listen for narration on the first audio track.':'Check playback '+(time-start<1?'in the first second':'about '+Math.round(time-start)+' seconds in')+'. Browser previews may mask decoding errors.'}</p>
 <div class="clip-pair">${copies.map((copy,i)=>`<section><strong>${i?(imported?'Imported replacement':'Encoded version'):'Archived original'}</strong>
 <p role="status">${i?'Waiting for original…':'Preparing clip…'}</p><video hidden playsinline controls></video></section>`).join('')}</div>`
 document.body.append(panel)
 const videos=[...panel.querySelectorAll('video')]
 const controller=new AbortController()
 panel.querySelector('button').onclick=()=>panel.close()
 panel.onclose=()=>{
  controller.abort()
  for(const video of videos){
   video.pause()
   if(video.src)URL.revokeObjectURL(video.src)
  }
  panel.remove()
 }
 panel.showModal()
 for(const [index,video] of videos.entries()){
  if(!panel.open)return
  const status=video.previousElementSibling
  status.textContent='Preparing clip…'
  video.onplay=()=>videos[1-index].pause()
  video.onerror=()=>{
   video.hidden=true
   status.hidden=false
   status.textContent='Could not play this preview. Check the file and browser support.'
  }
  try{
   const response=await fetch('/api/review',{method:'POST',signal:controller.signal,
    headers:{'Content-Type':'application/json'},body:JSON.stringify({job,report,index:Number(n),copy:copies[index]})})
   if(response.status===401)return location.reload()
   if(!response.ok)throw Error()
   const blob=await response.blob()
   if(!panel.open)return
   video.src=URL.createObjectURL(blob)
   status.hidden=true
   video.hidden=false
  }catch{
   status.textContent='Clip unavailable. The file may have moved or changed, or the coordinator may be busy.'
  }
 }
}
function playbackTimes(report,limit,job,source='playback'){
 const labels={audio:'Audio decode',video:'Video decode',timing:'Timing',media:'Media damage','short video':'Short video','no audio':'No audio'}
 const windows=report.windows
 const chips=windows.slice(0,limit).map((w,i)=>{
  const range=w.start==null?'Time unavailable':'≈ '+clock(w.start)+(w.end>w.start?'–'+clock(Math.ceil(w.end)):'')
  if(job&&Number.isFinite(w.start))return button('reviewClips',labels[w.kind]+' · '+range+' · Compare','play','',job+'/'+source+'/'+i+'/'+w.start)
  return `<span>${labels[w.kind]} · ${range}</span>`
 })
 if(report.truncated||windows.length>limit)chips.push('<span>Additional warnings omitted</span>')
 return `<div class="review-times">${chips.join('')}</div>`
}
function replacementState(r){
 const v=r.result
 if(r.status==='Verifying')return ['checking','pulse',v?'Rechecking the imported replacement':'Verifying the imported replacement']
 if(!v){
  if(['Requested','Waiting for import'].includes(r.status))return ['waiting','clock','Waiting for '+r.service+' to import the file']
  return ['partial','alert',r.status]
 }
 if(v.windows.some(w=>w.kinds.length))return ['errors','alert','Playback errors detected']
 if(v.audioStatus&&v.audioStatus!=='standard')return [audioSeverity(v.audioStatus),'alert',audioLabels[v.audioStatus]]
 if(v.incomplete||(!v.audioStatus&&!v.windows.length)||v.windows.some(w=>!w.covered))return ['partial','alert','Playback check incomplete']
 if(v.identical)return ['partial','alert','Identical audio · review playback']
 if(v.audioStatus==='standard')return ['clean','check',audioLabels.standard]
 return ['clean','check','No errors detected at the checked '+(v.windows.length===1?'time':'times')]
}
function partialCheckHint(h){
 const r=h.replacement,v=r.result
 if(!v)return 'Check the connection and download status in '+r.service+' before retrying.'
 if(r.status==='Recheck failed')return 'Could not verify the same file. The previous results are shown. Check that the import is still available and unchanged.'
 if(v.audioStatus&&v.audioStatus!=='standard')return 'Check the English audio in the imported file. Track labels may be missing or ambiguous.'
 if(!v.incomplete&&(v.windows.length||v.audioStatus)&&v.windows.every(w=>w.covered))return 'The audio matches the original. Listen for the same glitch before deleting backups.'
 if(h.playback.truncated||h.originalCheck?.truncated)return 'The warning list was truncated. Some locations could not be checked.'
 if(h.originalCheck?.failed)return 'The archived original could not be checked. Retry Check original under Files and safety copies.'
 if(!v.windows.length&&!h.originalCheck?.windows?.some(w=>Number.isFinite(w.start)))return 'No warning timestamp was available for a spot check. Review the original to locate the glitch.'
 if(v.windows.some(w=>!w.covered))return 'At least one interval could not be decoded through the warning time. Recheck the imported file or compare the clips.'
 const located=h.playback.windows.some(w=>w.start==null&&h.originalCheck?.windows?.some(t=>t.kind===w.kind&&Number.isFinite(t.start)))
 if(located)return 'The encoder missed a timestamp that the archived original check located. Recheck the imported file at the recorded times.'
 return 'Some warnings could not be fully checked. Recheck the imported file without downloading another release.'
}
function replacementStatus(h,full,index){
 const r=h.replacement,v=r.result
 const [mode,symbol,label]=replacementState(r)
 const heading=icon(symbol,full?22:17)+escapeText(label)
 if(!full)return `<div class="review import-summary ${mode}"><strong>${heading}</strong>
 ${index!=null?button('details','Review details','chevron','plain',index):''}</div>`
 const archive=h.detail.split(' · Original archived at ').pop()
 const filename=v?.file||r.importedFile
 const ranges=w=>w.start==null?'Time unavailable':warningTime(w.start)+(w.end>w.start?'–'+warningTime(w.end):'')
 const original=h.originalCheck?.windows?.length?h.originalCheck:h.playback
 const warnings=audioBadge(h.audioIssue)+original.windows.map(w=>`<span>${escapeText(w.kind)} warning · ${ranges(w)}</span>`).join('')
 const checks=mode==='checking'?'<span>Verifying…</span>':v?.windows.map(w=>{
  const text=w.kinds.length?escapeText(w.kinds.join(', '))+' warning':!w.covered?'Unverified':v.incomplete?'No errors here':'Passed'
  return `<span class="${w.kinds.length?'errors':w.covered&&!v.incomplete?'clean':'partial'}">${text} · ${ranges(w)}</span>`
 }).join('')
 const audioCheck=mode!=='checking'&&v?.audioStatus?`<span class="${audioSeverity(v.audioStatus)}">${audioLabels[v.audioStatus]}</span>`:''
 const hash=!v?(mode==='checking'?'Comparing audio tracks…':'Waiting for file'):
  !v.originalHash||!v.importedHash?'Fingerprint unavailable':v.identical?'Identical compressed audio':'Audio bytes differ'
 const hints={
  waiting:'Checking for an import every minute for up to 24 hours. See '+r.service+' Activity for download progress.',
  checking:h.audioIssue?'Checking imported audio tracks and any flagged playback intervals.':v?'Checking the flagged intervals again using the same imported file.':'Checking the flagged intervals and comparing the full audio tracks.',
  errors:'Try another source and review playback. Keep the safety copies until you verify the new file.',
  clean:h.audioIssue?'The import has an English track without descriptive or commentary labels. Listen before deleting the safety copy.':'Only the flagged intervals were checked. Listen to both clips before deleting backups.',
  partial:mode==='partial'?partialCheckHint(h):''
 }
 const compare=[]
 const seen=new Set()
 if(v)for(const source of ['originalCheck','playback']){
  h[source]?.windows?.forEach((w,i)=>{
   if(!Number.isFinite(w.start)||seen.has(w.start))return
   seen.add(w.start)
   compare.push(button('reviewClips','Compare at '+warningTime(w.start),'play',mode!=='errors'&&compare.length===0?'primary':'',h.job+'/'+source+'/'+i+'/'+w.start))
  })
 }
 if(h.audioIssue&&v&&!compare.length&&h.audioIssue!=='missing'&&v.audioStatus!=='missing'){
  const at=Math.min(37,catalog[h.id].min*30)
  compare.push(button('reviewClips','Compare audio','play',mode==='clean'?'primary':'',h.job+'/audioIssue/0/'+at))
 }
 const recheck=v?.incomplete&&mode!=='checking'&&state.checkingPlayback!==h.job?button('recheckImport','Recheck replacement','scan','',h.job):''
 const retry=mode==='checking'?'':v?button('replacement','Try another release','search',mode==='errors'||!compare.length?'primary':'',h.job):
  button('verifyImport','Check import now','scan','',h.job)
 return `<section class="import-review ${mode}">
 <div class="import-flag"><span>${icon(symbol,22)}</span><div><b>Replacement check · ${escapeText(r.service)}</b><h3>${escapeText(label)}</h3></div></div>
 <div class="import-line"><div>${h.healthReview?'Original file':'Archived original'}<code>${escapeText(archive.split('/').pop())}</code></div><div class="import-times">${warnings}</div></div>
 <div class="import-line"><div>${filename?'Imported replacement':'Requested release'}<code>${escapeText(filename||r.title)}</code></div>
 <div class="import-times">${(audioCheck+(checks||''))||`<span>${v?'Time unavailable':mode==='waiting'?'Import pending':'Check required'}</span>`}</div></div>
 <div class="import-line"><span>Audio fingerprint</span>${v?`<details><summary>${hash}</summary>First audio track · SHA-256
 <code>Original · ${escapeText(v.originalHash||'Unavailable')}</code><code>Replacement · ${escapeText(v.importedHash||'Unavailable')}</code></details>`:`<span>${hash}</span>`}</div>
 <p>${escapeText(hints[mode])}</p>
 <div class="review-action">${mode==='errors'?retry+compare.join('')+recheck:compare.join('')+recheck+retry}</div>
 </section>
 <details class="review-fold"><summary>Files and safety copies</summary>
 <p>Archived original · ${escapeText(archive)}</p>
 ${[...(h.priorReplacements||[]),r].map(x=>`<p>${escapeText(x.service)} · ${escapeText(x.title)}</p><p>Safety copy · ${escapeText(x.backup)}</p>`).join('')}
 ${h.healthReview?'':h.originalCheck?.windows?.length?'Encoder warnings'+playbackTimes(h.playback,32):state.checkingPlayback===h.job?'Checking original…':button('checkPlayback','Check original','scan','',h.job)}
 </details>`
}
function playbackWarning(h,view='compact',index){
 if(!hasWarning(h))return ''
 const original=h.originalCheck,confirmed=original?.windows?.length
 const archived=h.status==='Completed'&&h.detail?.includes(' · Original archived at ')
 const full=view==='full'
 if(h.replacement)return replacementStatus(h,full,index)
 if(h.audioIssue){
  return `<section class="review"><strong>${audioBadge(h.audioIssue)}</strong>
   ${h.playback.windows.length?playbackTimes(h.playback,full?32:2):''}
   ${full?button('replacement','Find replacement','search','',h.job):view==='history'?button('details','Review details','chevron','plain',index):''}</section>`
 }
 const heading=confirmed?'Review playback · Errors in original':'Review playback'
 const top=`<strong>${icon('alert',17)}${heading}</strong>`
 const reviewJob=full&&archived?h.job:null
 const times=playbackTimes(confirmed?original:h.playback,full?32:2,reviewJob,'originalCheck')
 if(!full)return `<div class="review">${top}${times}${view==='history'?button('details','Review details','chevron','plain',index):''}</div>`
 const checking=state.checkingPlayback===h.job
 const note=checking?'Checking the archived original…':
  original?.failed?'Could not check the original. Check the archive path and file access.':
  confirmed?'The archived original also triggered playback warnings. Both copies may have glitches.':
  original?'The check did not reproduce the warning. Review the encode anyway.':''
 return `<div class="review review-full">${top}
 <div>Audio or video may skip, freeze or fall out of sync. Check playback a few seconds before each approximate time.${archived?' Keep the original until you’ve reviewed both copies.':''}</div>
 <div>${h.healthReview?'Health warnings':'Encoder warnings'}${playbackTimes(h.playback,32,reviewJob)}</div>
 ${note?`<div>${note}</div>`:''}
 ${confirmed?`<div>Archived original${times}</div>`:''}
 ${archived?
 `<div class="review-action">${button('replacement','Request replacement','search','',h.job)}<span>Choose a release before downloading.</span></div>`:''}
 ${archived&&!checking&&!confirmed?`<div class="review-action">${button('checkPlayback','Check original','scan','',h.job)}<span>Reads the archived file on the coordinator. No files are changed.</span></div>`:''}
 </div>`
}
function refreshWarning(el,h,mode){
 if(!el)return
 const key=JSON.stringify([h.playback,h.originalCheck,h.status,h.replacement,state.checkingPlayback])
 if(el.warningKey===key)return
 el.warningKey=key
 el.innerHTML=playbackWarning(h,mode)
}
function playbackSummary(){
 const jobs=state.history.filter(h=>!h.cleared&&hasWarning(h))
 if(!jobs.length)return ''
 const m=catalog[jobs[0].id]
 return `<section class="review summary-review"><strong>${icon('alert')}Review playback · ${jobs.length} ${jobs.length===1?'job':'jobs'}</strong>
 <span>${escapeText(m.title)} · ${escapeText(m.subtitle)}${jobs.length>1?' and '+(jobs.length-1)+' more':''}</span>
 ${button('reviewHistory','View warnings','chevron','plain')}</section>`
}
function logViewer(h,info=''){
 const output=`
 <div class="row">
 <select aria-label="Filter log" class="log-filter">
 ${[['all','All output'],['issues','Warnings and errors'],['tracks','Audio and subtitles'],['video','Video and hardware']].map(([k,name])=>`<option value="${k}" ${logFilter===k?'selected':''}>${name}</option>`).join('')}
 </select>
 <a href="/api/log?job=${h.job}&amp;download=1" download hidden>${icon('down',16)} Download log</a>
 </div>
 <pre tabindex="0" aria-label="Encoder output">Loading log…</pre>
 <small class="log-caption"></small>`
 return `<div class="log-view" data-job="${h.job}">
 <div class="log-warning" role="status">${playbackWarning(h,'full')}</div>
 ${h.replacement?`${info}<details class="review-fold"><summary>Encoder log</summary>${output}</details>`:output}</div>`
}
function drawLog(view){
 const data=view.logData
 if(!data)return
 const pre=view.querySelector('pre'),filter=view.querySelector('select').value
 const pattern={
  issues:/(?<!log-level=)error|warn|invalid|fail|fatal|reject|unsupported|cannot|unable|could not|denied|mismatch|not found|interrupted/i,
  tracks:/audio|subtit|caption|\b(aac|srt|pgs|ac3|dts|ass)\b/i,
  video:/video|codec|ffmpeg|vaapi|nvenc|cuda|qsv|radeon|device|hevc|h264|x26[45]|encoder|hwupload|hdr/i
 }[filter]
 const follow=pre.scrollTop+pre.clientHeight>=pre.scrollHeight-12
 const lines=pattern?data.text.split('\n').filter(line=>pattern.test(line)).join('\n'):data.text
 pre.textContent=lines||(pattern?'No matching lines in this view.':'Waiting for encoder output…')
 if(follow)pre.scrollTop=pre.scrollHeight
 view.querySelector('a').hidden=!!data.summary
 view.querySelector('.log-caption').textContent=data.summary?'Saved summary · Detailed log unavailable':
  (data.partial?'Showing the last 128 KiB · Download for all retained lines':'Log files can include media paths. Check before sharing.')
}
async function loadLog(){
 const view=$('dialog[open] .log-view, .log-panel[open] .log-view')
 if(!view||view.loading)return
 const job=view.dataset.job
 const h=logJobs().find(h=>h.job===job)||state.history.find(h=>h.job===job)
 if(!h)return
 refreshWarning(view.querySelector('.log-warning'),h,'full')
 if(view.done)return
 view.loading=true
 try{
  const res=await fetch('/api/log?job='+job+'&version='+(view.logData?.version||''))
  if(res.status===401)return location.reload()
  let data=null
  try{data=await res.json()}catch{}
  if(!res.ok||!data){
   view.logData={summary:true,text:[...(h.log||[]),h.detail].filter(Boolean).join('\n')}
  }else if(data.text!==undefined)view.logData=data
  if(!res.ok||data?.text!==undefined)drawLog(view)
  view.done=!!h.status
 }catch{
  view.querySelector('.log-caption').textContent='Unable to load log. Retrying…'
 }finally{view.loading=false}
}

function retryFailed(){
 const jobs=state.retryable
 if(!jobs?.length)return
 const replace=state.running&&state.auto&&replacing()
 const selectedJobs=new Set(jobs)
 const titles=state.history.filter(h=>selectedJobs.has(h.job)).map(h=>media(catalog[h.id])).join('')
 modal('Retry failed jobs?',`<p>Add ${jobs.length===1?'one file':jobs.length+' files'} to the end of the queue using current profiles.
  ${state.running&&state.auto?'Idle encoders can start immediately.':'This won’t start the queue.'}</p>
  <div class="retry-list">${titles}</div>
  ${replace?`<p>Verified, smaller encodes will replace these files. Non-MKV files change to .mkv. Originals will be archived in</p><strong>${escapeText(state.destination.archive)}</strong>`:''}`,
  'retryFailed',replace?'Retry & replace':'Add to queue','',replace)
 const form=dialog.querySelector('form')
 form.dataset.rev=rev
 form.dataset.payload=JSON.stringify({jobs,confirmReplacement:!!replace})
}
function historyPage(){
 const visible=state.history.filter(h=>!h.cleared),cleared=state.history.length-visible.length
 const count=visible.filter(hasWarning).length
 if(!count)warningsOnly=false
 if(!cleared)clearedOnly=false
 const shown=h=>!!h.cleared===clearedOnly&&(!warningsOnly||hasWarning(h))
 const pending=h=>state.checkingPlayback===h.job||['Requested','Waiting for import','Verifying','Retrying import check'].includes(h.replacement?.status)
 const rows=state.history.filter(shown),locked=rows.filter(pending).length
 return historyStats()+`<section class="card tablecard" data-log-list="${clearedOnly?'restoreHistory':'clearHistory'}">
 <div class="sectionhead history-heading"><h2>${clearedOnly?'Cleared jobs':'Recent jobs'}</h2>
 ${!clearedOnly&&!warningsOnly&&state.retryable?.length?button('retryFailed','Retry failed jobs · '+state.retryable.length,'play'):''}
 ${count&&!clearedOnly?button('filterWarnings',warningsOnly?'Show all jobs':'Playback warnings · '+count,'alert','plain'):''}
 ${cleared?button('showCleared',clearedOnly?'Recent jobs':'Cleared · '+cleared,'','plain'):''}</div>
 ${rows.length>locked?logTools(warningsOnly||locked>0,clearedOnly):''}
 ${locked?'<small class="pending-log">Jobs awaiting import or verification stay visible until the check finishes.</small>':''}
 ${rows.length?'':'<div class="empty">No recent jobs to show.</div>'}
 ${state.history.map((h,i)=>{
 if(!shown(h))return ''
 const m=catalog[h.id]
 return `<div class="jobrow"><div class="job-pick"><input type="checkbox" data-log-pick value="${escapeText(h.job)}" aria-label="Select ${escapeText(m.title+' '+m.subtitle)}" ${pending(h)?'disabled':''}>${media(m)}</div><div>${new Date(h.at).toLocaleString()}<small>${h.machine?escapeText(h.machine)+' · ':''}${size(m.size)} ${h.out&&!h.healthReview?'→ '+size(h.out)+' · '+Math.abs(Math.round(100*(1-h.out/m.size)))+'% '+(h.out<m.size?'smaller':'larger'):''}</small></div>
 <span class="badge ${h.status==='Completed'?'b0':h.status==='Failed'?'failed-job':'b2'}">${h.status}</span>
 ${tool('details','Job details','log',i,'plain')}${playbackWarning(h,'history',i)}<p>${escapeText(h.detail)}</p></div>`
 }).join('')}</section>`
}
const artProviders=[['tmdb','TMDB'],['jellyfin','Jellyfin'],['frame','Video frame']]
function artSourceStatus(id){
 if(id==='frame')return 'Extract from video'
 const ready=id==='tmdb'?jellyfin.tmdbConfigured:jellyfin.configured
 return ready?'Configured':'Not configured'
}
function managerForm(service){
 const saved=connections[service]
 return `<form data-task="manager" data-service="${service}">
 <div class="row"><strong>${service} · ${service==='Sonarr'?'Episodes':'Movies'}</strong>
 <span class="badge ${saved?'b0':'b1'}">${saved?'Key saved':'Optional'}</span></div>
 <label>Server URL<input name="url" type="url" required value="${escapeText(saved||'')}" placeholder="http://server:${service==='Sonarr'?8989:7878}" spellcheck="false"></label>
 <label>API key<input name="key" type="password" autocomplete="new-password" placeholder="${saved?'Leave blank to use the saved key':'Enter API key'}"></label>
 <div class="row"><button value="save" class="primary">Save connection</button><button value="test">Test connection</button>
 ${saved?'<button value="disconnect" formnovalidate>Disconnect</button>':''}</div>
 <output role="status"></output></form>`
}
function managerSettings(){
 return `<section class="card block integration"><h2>Media integrations</h2>
 <p>Find replacement releases from playback warnings in History or Logs. A download requires your confirmation.</p>
 <p>Use the address reachable from the coordinator. Keys stay on the coordinator and grant full API access. Use HTTPS where available.</p>
 <div class="art-connections">${managerForm('Sonarr')}${managerForm('Radarr')}</div></section>`
}
async function managerRequest(body){
 const response=await fetch('/api/replacements',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
 return readJSON(response)
}
async function manageConnection(form,action,fields){
 const service=form.dataset.service
 form.querySelector('output').textContent='Contacting '+service+'…'
 for(const b of form.querySelectorAll('button'))b.disabled=true
 try{
  const result=await managerRequest({service,action,url:fields.url,key:fields.key})
  if(result.connections){
   connections=result.connections
   form.outerHTML=managerForm(service)
   form=$(`form[data-service="${service}"]`)
  }
  form.querySelector('output').textContent=result.message
 }catch(e){form.querySelector('output').textContent=e.message}
 finally{for(const b of form.querySelectorAll('button'))b.disabled=false}
}
function replacementNotice(state,heading,detail){
 const symbol=state==='busy'?'':icon(state==='sent'?'check':'alert',22)
 return `<span class="request-notice ${state}">
  <span aria-hidden="true">${symbol}</span>
  <span><strong>${escapeText(heading)}</strong>${escapeText(detail)}</span>
 </span>`
}

async function findReplacement(job){
 const panel=document.createElement('dialog')
 panel.className='replacement'
 panel.innerHTML=`<div class="row"><h2>Request replacement</h2><button type="button">Close</button></div>
 <p role="status" aria-atomic="true">${replacementNotice('busy','Searching for replacements','Matching the current file and looking for alternative releases…')}</p><div class="offers"></div>`
 document.body.append(panel)
 panel.onclose=()=>panel.remove()
 const close=panel.querySelector('button'),status=panel.querySelector('p'),offers=panel.querySelector('.offers')
 close.onclick=()=>panel.close()
 panel.showModal()
 try{
  const result=await managerRequest({action:'search',job})
  if(!panel.open)return
  const {service,title,choices,backup,size:bytes}=result
  status.textContent=service+' · '+title+' · Current source: '+result.source
  if(!choices.length){
   offers.textContent='No eligible alternatives found. Check interactive search in '+service+'. No download was requested.'
   return
  }
  offers.innerHTML=`<p>${choices.some(c=>c.diverse)?'Different sources are listed first. '+(result.source==='HDTV'?'Prefer WEB-DL over another HDTV capture.':''):'No clearly different source found.'} Source labels are estimates. Audio can be reused across releases.</p><fieldset><legend>Choose one release</legend>${choices.map((c,i)=>`
   <label><input type="radio" name="release" value="${i}" ${i===0?'checked':''}>
   <span>${c.descriptive?audioBadge('possible')+' ':''}${c.diverse?'<b class="badge b0">Different source · '+escapeText(c.source)+'</b> ':''}${escapeText(c.title)}<small>${escapeText(c.quality)} · ${size(c.size/1e9)}${c.equivalent?' · Overrides existing-file rejection':''}</small></span></label>`).join('')}</fieldset>
   <p>Shrinkarr will save a verified copy of the current file (${size(bytes/1e9)}) at <strong>${escapeText(backup)}</strong>. Keep it until you verify the import, then remove it manually.</p>
   <p>${service} handles downloading and importing. Earlier releases can appear under different names. Check your selection before confirming.</p>
   <button class="primary" type="button">Request download from ${service}</button>`
  offers.querySelector('button').onclick=async()=>{
   const choice=choices[offers.querySelector(':checked').value]
   offers.replaceChildren()
   status.innerHTML=replacementNotice('busy','Preparing request',`Saving and checking the safety copy before sending the request to ${service}…`)
   try{
    const sent=await managerRequest({action:'grab',job,token:choice.token,confirm:true})
    status.innerHTML=replacementNotice('sent',`Request sent to ${service}`,`Check Activity in ${service} for download and import progress.`)
    if(!panel.open)toast(sent.message)
   }catch(e){
    status.innerHTML=replacementNotice('error','Request not confirmed',e.message)
    if(!panel.open)toast(e.message)
   }
   poll()
  }
 }catch(e){status.innerHTML=replacementNotice('error','Search failed',e.message)}
}

function artworkSettings(){
 const saved=jellyfin.configured,tmdb=jellyfin.tmdbConfigured,managed=jellyfin.tmdbManaged
 const enabled=jellyfin.sources||artProviders.map(([id])=>id)
 return `<section class="card block integration" id="artworkSettings">
 <div class="row"><h2>Artwork &amp; metadata</h2>${button('art',artwork?'Hide thumbnails':'Show thumbnails','film','plain')}</div>
 <p>Choose one or more sources. Shrinkarr tries them in order and skips any that aren’t configured. ${artwork?'':'Thumbnails are hidden in this browser.'}</p>
 <form data-task="artPreferences">
 <fieldset class="art-sources"><legend>Artwork sources</legend>
 ${artProviders.map(([id,label],i)=>`<label><input type="checkbox" name="sources" value="${id}" ${enabled.includes(id)?'checked':''}>
 <span><strong>${i+1} · ${label}</strong><small data-provider="${id}">${artSourceStatus(id)}</small></span></label>`).join('')}
 ${button('allArt','Use all sources','','plain')}</fieldset>
 <div class="cache-panel">
 <div class="row"><strong>Artwork cache</strong>${button('clearArt','Clear cache','trash','plain')}</div>
 <progress id="artMeter" aria-label="Artwork cache used"></progress>
 <div class="row"><span id="artUsage"></span><small id="artCount"></small></div>
 </div>
 <div class="row art-apply">
 <label>Cache limit (MB)<input type="number" name="limitMB" min="1" max="1000" step="1" required value="${jellyfin.limitMB||100}"></label>
 <small>Up to 1 GB. Oldest images are removed first.</small>
 <button class="primary">Save preferences</button>
 </div><output role="status" id="artStatus"></output>
 </form>
 <hr>
 <div class="art-connections">
 <form data-task="tmdb" method="post" autocomplete="off">
 <div class="row"><strong>The Movie Database</strong><span class="badge ${tmdb?'b0':'b1'}">${managed?'Server managed':tmdb?'Key saved':'Optional'}</span></div>
 ${managed?'<small>Credentials supplied by JT_TMDB_TOKEN.</small>':`<label>TMDB API key or read token<input type="password" name="token" autocomplete="new-password" maxlength="2048" placeholder="${tmdb?'Leave blank to use saved credentials':'Enter a TMDB credential'}" spellcheck="false"></label>`}
 <small>TMDB is free for non-commercial use with attribution. A key or read token is required. <a href="https://www.themoviedb.org/settings/api" target="_blank" rel="noopener noreferrer">Request a free API key ↗</a></small>
 <small>TMDB receives the title and year for movie and series searches.</small>
 <div class="row">${managed?'':'<button class="primary" value="tmdbConnect">Save TMDB</button>'}<button value="tmdbTest">Test TMDB</button>
 ${tmdb&&!managed?'<button value="tmdbDisconnect">Disconnect TMDB</button>':''}</div>
 <output id="tmdbStatus" role="status"></output>
 </form>
 <form data-task="jellyfin" method="post" autocomplete="off">
 <div class="row"><strong>Jellyfin</strong><span class="badge ${saved?'b0':'b1'}">${saved?'Key saved':'Optional'}</span></div>
 <div class="fields">
 <label>Server URL<input type="url" name="url" value="${escapeText(jellyfin.url||'')}" required spellcheck="false"></label>
 <label>API key<input type="password" name="key" autocomplete="new-password" maxlength="256" placeholder="${saved?'Leave blank to use saved key':'Paste Jellyfin API key'}" spellcheck="false"></label>
 </div>
 <small id="networkNote">Keys stay on the coordinator. Use HTTPS to protect credentials in transit.</small>
 <div class="row"><button class="primary" value="connect">Save connection</button><button value="test">Test connection</button>
 ${saved?'<button value="disconnect" formnovalidate>Disconnect</button>':''}</div>
 <output id="connectionStatus" role="status"></output>
 </form></div>
 <div class="row art-credits"><a href="https://www.themoviedb.org/" target="_blank" rel="noopener noreferrer"><img src="assets/tmdb.svg" width="88" alt="TMDB"></a>
 <small>Credits · This product uses the TMDB API but is not endorsed or certified by TMDB.</small></div>
 </section>`
}
function refreshArtUsage(){
 const meter=$('#artMeter')
 if(!meter)return
 const used=jellyfin.usedBytes||0,limit=jellyfin.limitMB||100,count=jellyfin.imageCount||0
 meter.max=limit*1e6
 meter.value=used
 const amount=used===0?'0 MB':used<1000?used+' B':used<1e6?(used/1000).toFixed(1)+' KB':(used/1e6).toFixed(2)+' MB'
 const pct=100*used/meter.max
 $('#artUsage').textContent=amount+' of '+(limit===1000?'1 GB':limit+' MB')+' used · '+(pct>0&&pct<0.1?'<0.1':+pct.toFixed(1))+'%'
 $('#artCount').textContent=count.toLocaleString()+(count===1?' image':' images')
}
async function connection(action){
 const panel=$('#artworkSettings')
 if(!panel||panel.dataset.sending)return
 const task=action.startsWith('tmdb')?'tmdb':['preferences','clear'].includes(action)?'artPreferences':'jellyfin'
 const form=panel.querySelector('form[data-task='+task+']')
 const status=form.querySelector('output'),values=new FormData(form)
 const payload={action}
 if(action==='preferences'){
  payload.sources=values.getAll('sources')
  payload.limitMB=Number(values.get('limitMB'))
  if(!payload.sources.length){
   status.textContent='Choose at least one artwork source.'
   return
  }
 }else if(['test','connect'].includes(action)){
  payload.url=values.get('url').trim()
  payload.key=values.get('key')
 }else if(['tmdbTest','tmdbConnect'].includes(action)){
  payload.token=values.get('token')||''
 }
 const updates={connect:'Connection verified and saved.',test:'Connection successful. Library access verified.',disconnect:'Jellyfin disconnected.',clear:'Artwork cache cleared.',
  tmdbTest:'TMDB connection successful.',tmdbConnect:'TMDB credentials verified and saved.',tmdbDisconnect:'TMDB disconnected.',preferences:'Artwork preferences saved.'}
 panel.dataset.sending='1'
 status.textContent='Updating…'
 const buttons=[...panel.querySelectorAll('button,input')]
 buttons.forEach(el=>el.disabled=true)
 try{
  const res=await fetch('/api/jellyfin',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)})
  const data=await readJSON(res)
  serial++
  jellyfin=data
  if(form.isConnected&&['connect','disconnect','tmdbConnect','tmdbDisconnect'].includes(action)){
   const template=document.createElement('template')
   template.innerHTML=artworkSettings()
   const updated=template.content.querySelector('form[data-task='+task+']')
   form.replaceWith(updated)
   panel.querySelector('[data-provider='+task+']').textContent=artSourceStatus(task)
   updated.querySelector('output').textContent=updates[action]
  }else status.textContent=updates[action]
  refreshArtUsage()
  toast(updates[action])
 }catch(e){
  status.textContent=e.message
  toast(e.message)
 }finally{
  delete panel.dataset.sending
  buttons.forEach(el=>el.disabled=false)
 }
}


function encoderNodes(){
 const pool=state.pool
 const local={id:'',name:state.metrics.machine,online:true,enabled:pool.local,cores:state.metrics.cores,
   software:pool.software,revision:pool.revision,version:pool.version,
   cpu:state.metrics.cpu,ram:state.metrics.ram,codecs:['x265','x264',...Object.keys(hardware).filter(k=>hardware[k].available)]}
 return [local,...pool.workers].map(w=>{
  const job=[state.active,...state.others].find(a=>a&&(a.worker||'')===w.id)
  const status=!w.online?w.status:job?(job.cancelled?'Stopping':job.paused?'Paused':'Working'):w.enabled?'Ready':'Disabled'
  return {...w,job,status}
 })
}
function nodeBadge(w){
 return `<span class="badge ${!w.online?'b4':w.job?'b1':w.enabled?'b0':'b2'}">${escapeText(w.status)}</span>`
}
function heartbeat(w){
 if(!w.id)return 'Coordinator'
 const s=w.lastSeenSeconds
 if(s==null)return 'No check-in yet'
 const age=s<60?s+'s':s<3600?Math.floor(s/60)+'m '+s%60+'s':Math.floor(s/3600)+'h '+Math.floor(s%3600/60)+'m'
 return 'Last seen '+age+' ago'
}
function queueNodeStatus(){
 const nodes=encoderNodes(),online=nodes.filter(w=>w.online).length
 const active=nodes.filter(w=>w.job&&w.online&&!w.job.cancelled&&!w.job.paused).length
 const forecast=!state.active&&!state.preview&&state.queue.length&&state.starting
 const count=state.starting?.length||0
 const summary=state.active?active+' working':forecast?count?count+' will start':'First title blocked':nodes.filter(w=>w.enabled&&w.online).length+' ready'
 const note=state.preview?'Review the preview before starting.':
   forecast&&!count?'No enabled node can take the first title. Check the encoder and shared media folder.':
   !state.auto?'Wait for me is on. One title runs at a time.':
   forecast&&state.tune&&state.queue.some(id=>catalog[id].type==='TV')?'One node samples each series and profile. Other nodes can start matching episodes as soon as the quality is set.':''
 return `<div class="node-summary"><strong>${online} of ${nodes.length} online</strong><span>·</span><strong>${summary}</strong></div>
 <div class="node-list">${nodes.map(w=>{
  const next=forecast&&state.starting.includes(w.id)
  const detail=w.job?encoderNames[w.job.profile.encoder]:(next?'Will start':!w.enabled?'Disabled':w.id?'Worker':'Local encoder')
  return `<div class="queue-node"><div class="worker-heading">${icon('pc',17)}<strong>${escapeText(w.name)}</strong>${nodeBadge(w)}</div>
   <small>${heartbeat(w)} · ${detail}</small></div>`
 }).join('')}</div>${note?'<p>'+note+'</p>':''}`
}
function queueNodes(){
 if(!state.pool||clusterRun())return ''
 return `<section class="card queue-nodes"><div class="row"><h2>Encoder nodes</h2><a href="#settings/workers">Manage nodes ${icon('arrow',15)}</a></div>
 <div id="queueNodes">${queueNodeStatus()}</div></section>`
}
function workerVersion(w){
 const pool=state.pool
 const label=w.software?'v'+escapeText(w.software):w.version==null?'Awaiting version':'Version not reported'
 const build=w.revision?`<small title="${escapeText(w.revision)}">Build ${escapeText(w.revision.slice(0,8))}</small>`:''
 let note=''
 if(w.id&&w.version!=null){
  if(w.version!==pool.version){
   const target=w.version<pool.version?'worker':'coordinator'
   note=`<small class="update-needed">Protocol ${w.version} · Update ${target}</small>`
  }else if(!w.software)note='<small>Update to report version</small>'
  else if(pool.software&&w.software!==pool.software){
   const older=w.software.localeCompare(pool.software,'en',{numeric:true})<0
   note='<small>'+(older?'Older':'Newer')+' release · Compatible</small>'
  }else if(pool.revision&&w.revision&&pool.revision!==w.revision)note='<small>Different build · Compatible</small>'
 }
 return `<div class="worker-version">${label}${build}${note}</div>`
}
function workerRows(){
 if(!state.pool)return ''
 return encoderNodes().map(w=>{
  const job=w.job
  const controls=w.id?button('workerToggle',w.enabled?'Disable':'Enable','','',w.id)+button('workerRemove','Remove','','plain',w.id):
    button('workerLocal',state.pool.local?'Use workers only':'Enable local encoding')
  return `<div class="worker-row" data-node="${w.id}"><div><div class="worker-heading"><strong>${escapeText(w.name)}</strong>
   ${nodeBadge(w)}</div>
   <small>${w.id&&w.address?escapeText(w.address)+' · ':''}${heartbeat(w)}${w.cores?' · '+w.cores+' cores':''}</small></div>
   ${workerVersion(w)}
   <div class="worker-codecs">${w.codecs.map(k=>'<span>'+escapeText(encoderNames[k].split(' · ')[0])+'</span>').join('')||'No verified encoders'}</div>
   <div class="worker-load">${w.online?'CPU '+(w.cpu??'—')+'% · RAM '+(w.ram??'—')+'%':'—'}
   ${job&&w.online?'<small>'+escapeText(job.stage)+' · '+job.pct.toFixed(1)+'%</small>':''}</div>
   <div class="actions">${controls}</div></div>`
 }).join('')
}
function workerPanel(){
 if(!state.pool)return ''
 return `<section class="card block worker-panel" id="settings/workers" tabindex="-1" aria-label="Encoder workers"><div class="row"><h2>Encoder workers</h2>${button('workerAdd','Add worker','plus','primary')}</div>
 <p>Idle workers check in every 3 seconds. After 7 seconds without contact, new assignments wait. After 15 seconds the worker appears offline.</p>
 <div id="workerRows">${workerRows()}</div>
 <small>Shared media root · ${escapeText(state.pool.root||'Set JT_MEDIA_ROOT before pairing')} · Protocol ${state.pool.version}</small></section>`
}
const cleanupTimes={0:'Off',1:'1 hour',24:'24 hours',168:'7 days'}
function diskSize(n){
 if(n<1024)return n+' B'
 const i=Math.min(4,Math.floor(Math.log2(n)/10))
 return (n/1024**i).toFixed(1)+' '+['B','KiB','MiB','GiB','TiB'][i]
}
function storageMachines(){
 return [{id:'',name:state.metrics.machine,storage:state.pool.storage},...state.pool.workers]
}
function storageRows(){
 return storageMachines().map(w=>{
  const s=w.storage
  const heading=`<div class="worker-heading">${icon('disk')}<strong>${escapeText(w.name)}</strong><small>${w.id?'Worker':'Coordinator'}</small></div>`
  if(!s||s.error)return `<article>${heading}<p>${w.id&&!w.online?escapeText(w.status):'Storage information unavailable'}</p></article>`
  const pct=Math.min(100,s.used*100/Math.max(1,s.total))
  const disabled=!s.count||w.cleaning||w.status==='Working'
  return `<article><div class="row">${heading}
    <button type="button" data-action="cleanStorage" data-id="${w.id}" ${disabled?'disabled':''}>${w.cleaning?'Cleaning…':'Clean now'}</button></div>
   <code>${escapeText(s.path)}</code>
   <div class="row disk-summary"><strong>${diskSize(s.free)} free</strong><small>of ${diskSize(s.total)}</small></div>
   <div class="meter"><div style="width:${pct}%"></div></div>
   <div class="disk-details"><span>In use <b>${diskSize(s.working)}</b></span><span>Job logs <b>${diskSize(s.logs)}</b></span>
   <span>Leftovers (${s.count}) <b>${diskSize(s.leftovers)}</b></span>${s.other?'<span>Other <b>'+diskSize(s.other)+'</b></span>':''}</div>
   ${s.last?'<small>Last cleanup · '+new Date(s.last.at*1000).toLocaleString()+' · '+diskSize(s.last.removed)+' removed</small>':''}</article>`
 }).join('')
}
function storagePanel(){
 if(!state.pool?.storage)return ''
 return `<section class="card block storage-panel"><div class="row"><h2>Temporary storage</h2>
 ${button('cleanupPolicy','Auto-clean · '+cleanupTimes[state.pool.cleanupHours],'clock')}</div>
 <div id="storageRows">${storageRows()}</div></section>`
}
function refreshStorage(){
 const rows=$('#storageRows')
 if(!rows)return
 const policy=$('[data-action=cleanupPolicy]')
 policy.lastChild.textContent='Auto-clean · '+cleanupTimes[state.pool.cleanupHours]
 const html=storageRows()
 if(rows.dataset.previous===html)return
 const focused=rows.contains(document.activeElement)?document.activeElement.dataset.id:null
 rows.innerHTML=html
 rows.dataset.previous=html
 if(focused!=null)rows.querySelector(`button[data-id="${focused}"]`)?.focus({preventScroll:true})
}
function editCleanup(){
 const choices=Object.entries(cleanupTimes).map(([hours,label])=>`<option value="${hours}" ${state.pool.cleanupHours==hours?'selected':''}>${label}</option>`)
 modal('Automatic cleanup',`<label>Remove leftover files after<select name="hours">${choices.join('')}</select></label>
 <p>This applies to the coordinator and connected workers. Workers clean up while idle. Active jobs, saved previews, logs, originals, archives and completed outputs are excluded.</p>
 <p>Normal cleanup still runs when jobs finish, stop or recover after a restart.</p><small role="status"></small>`,'cleanupPolicy','Save')
}
function confirmCleanup(id){
 const w=storageMachines().find(w=>w.id===id)
 if(!w?.storage?.count)return
 modal('Clean temporary files?',`<p>Remove all leftover files on <strong>${escapeText(w.name)}</strong> regardless of age? Currently ${diskSize(w.storage.leftovers)}.</p>
 <p>Active jobs, saved previews, logs and library files are protected.</p><small role="status"></small>`,'cleanStorage','Clean now',id,true)
}
function refreshWorkers(){
 refreshResources()
 refreshStorage()
 const label=$('#encoderReady')
 if(label)label.textContent=readyLabel()
 const panel=$('#queueNodes')
 if(panel)panel.innerHTML=queueNodeStatus()
 const rows=$('#workerRows')
 if(!rows)return
 // Keep the controls in place while refreshing heartbeat and encoder metrics.
 const fresh=document.createElement('div')
 fresh.innerHTML=workerRows()
 const existing=[...rows.children],updated=[...fresh.children]
 if(existing.length!==updated.length||updated.some((row,i)=>row.dataset.node!==existing[i].dataset.node)){
  rows.replaceChildren(...updated)
  return
 }
 updated.forEach((row,i)=>{
  for(const [n,cell] of [...row.children].entries()){
   const old=existing[i].children[n]
   if(cell.innerHTML!==old.innerHTML)old.replaceWith(cell)
  }
 })
}
async function configureWorker(action,id,extra={}){
 if(busy)return
 busy=true
 try{
  const res=await fetch('/api/workers',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,id,...extra})})
  const data=await readJSON(res)
  state.pool=data.pool
  refreshResources()
  if(dialog.open&&!data.token)dialog.close()
  if($('#workerRows')){
   $('#workerRows').innerHTML=workerRows()
  }
  refreshStorage()
  if(data.token){
   modal('Connect '+escapeText(extra.name),`<p>Save this token in <code>data/worker.token</code> on the worker. It is shown only once.</p>
    <label>Worker token<input readonly id="workerToken" value="${escapeText(data.token)}"></label>
    <p>Use <code>compose.worker.yaml</code> and set <code>JT_COORDINATOR</code> to ${/^(127\.|localhost$|\[::1\]$)/i.test(location.hostname)?
     'the coordinator’s private LAN URL. This browser uses a local address. A remote worker needs its own route to the coordinator.':
     '<strong>'+escapeText(location.origin)+'</strong> if the worker can reach it.'} Mount the same library root through <code>JT_MEDIA_PATH</code>.</p>
    <p>Keep the token private. Pair only on a trusted network.</p>
    <div class="buttons">${button('close','Done','','primary')}</div>`)
   const tokenField=$('#workerToken')
   tokenField.select()
   dialog.addEventListener('close',()=>{tokenField.value='';tokenField.removeAttribute('value')},{once:true})
  }else if(action==='clean')toast(id?'Cleanup requested on worker':'Cleanup complete')
  else toast(action==='cleanupPolicy'?'Cleanup schedule saved':'Worker settings saved')
 }catch(e){
  if(dialog.open){
   const el=dialog.querySelector('[role=status]')
   if(el)el.textContent=e.message
  }else toast(e.message)
 }finally{busy=false}
}
function clusterRun(){
 return state.pool?.workers.length&&state.active&&!state.active.preview
}
function encodingRate(w){
 const a=w.job
 return w.online&&a&&!a.preview&&!a.paused&&!a.cancelled&&!a.publication&&a.stage==='Encoding'&&a.average>0?a.average:0
}
function clusterEta(nodes){
 // Project each waiting title onto the first compatible node to finish.
 // An unknown rate or a held job makes a queue-wide estimate misleading.
 const lanes=[]
 for(const w of nodes.filter(n=>n.job)){
  const a=w.job,rate=encodingRate(w)
  if(!rate)return null
  const left=timing(a,catalog[a.id],false).left
  if(!Number.isFinite(left))return null
  lanes.push({w,rate,left})
 }
 if(!lanes.length)return null
 if(state.queue.length&&(!state.auto||!state.running))return null
 for(const id of state.queue){
  const m=catalog[id],kind=plan(id).encoder
  if(!m.fps)return null
  const shared=state.pool.root&&state.pool.root!=='/'&&filePath(m).startsWith(state.pool.root+'/')
  const lane=lanes.filter(l=>l.w.enabled&&(!l.w.id||shared)&&l.w.job.profile.encoder===kind)
   .sort((a,b)=>a.left-b.left)[0]
  if(!lane)return null
  lane.left+=m.min*60*m.fps/lane.rate
 }
 return Math.max(...lanes.map(l=>l.left))
}
function clusterReadouts(nodes){
 const assigned=nodes.filter(w=>w.job)
 const fps=assigned.reduce((sum,w)=>sum+encodingRate(w),0)
 const written=assigned.reduce((sum,w)=>sum+(w.job.bytes||0),0)
 const eta=clusterEta(nodes)
 const metrics=[
  ['cluster','Nodes online',nodes.filter(w=>w.online).length+' / '+nodes.length],
  ['speed','Combined FPS',fps.toFixed(1),'Sum of current full encodes using each job’s average FPS. Excludes offline nodes, sampling, paused jobs and transfers.'],
  ['disk','Written',size(written/1e9),'Output from currently assigned jobs, counted once per title.'],
  ['queue','Waiting',state.queue.length],
  ['clock','Queue ETA',eta==null?'—':clock(eta),'Estimated time left using parallel encoding rates. Excludes future sampling, transfers and verification.']
 ]
 const idle=nodes.filter(w=>!w.job)
 return `<div class="cluster-metrics">${metrics.map(([symbol,label,value,hint])=>
  `<div title="${hint||label}"><small>${icon(symbol,16)}${label}</small><strong>${value}</strong></div>`).join('')}</div>
  ${idle.length?`<div class="standby-nodes">${idle.map(w=>`<span>${escapeText(w.name)} ${nodeBadge(w)} ${heartbeat(w)}</span>`).join('')}</div>`:''}
  ${!state.running?'':!state.auto?'<p>Wait for me is on. One title runs at a time.</p>':
    state.samplingWait?`<p>${state.samplingWait===1?'1 episode is':state.samplingWait+' episodes are'} waiting for series sampling to finish.</p>`:''}`
}
function clusterCards(){
 const nodes=encoderNodes()
 return `<section class="card cluster-overview">
  <div class="row"><h2>Cluster overview</h2><span id="clusterWorking" class="badge b0"></span>
   <a href="#settings/workers">Manage nodes ${icon('arrow',15)}</a></div>
  <div id="clusterReadouts"></div></section>
  <section class="streams" aria-label="Assigned jobs">${nodes.filter(w=>w.job).map(streamCard).join('')}</section>`
}
function streamCard(w){
 const a=w.job,m=catalog[a.id],p=a.profile
 const control=name=>tool(name,name==='stop'?'Stop encode':a.paused?'Resume encode':'Pause encode',
  name==='pause'&&a.paused?'play':name,a.job)
 return `<article class="card stream" data-job="${a.job}" aria-label="Encode on ${escapeText(w.name)}">
 <div class="stream-art">
  ${artwork?`<img alt="" src="${thumbUrl(m)}">`:''}
  <div class="row stream-head">
   <div class="stream-machine"><strong>${icon('pc',16)}${escapeText(w.name)}</strong><small></small></div>
   <div class="actions">${control('pause')}${control('stop')}</div>
  </div>
  <h2 title="${escapeText(m.title)}">${escapeText(m.title)}</h2>
  <div class="stream-sub">${escapeText(m.subtitle)} · ${escapeText(p.name)}</div>
  <div class="format">${m.width}×${m.height} ${escapeText(m.codec)} ${icon('arrow',15)} ${formatName(p)} <b>${encoderNames[p.encoder]}</b></div>
 </div>
 <div class="stream-body">
  <div class="row stream-progress"><span class="eyebrow">${icon('wave',18)}<span></span></span><strong></strong></div>
  <div class="meter" role="progressbar" aria-label="Stage progress on ${escapeText(w.name)}" aria-valuemin="0" aria-valuemax="100"><div></div></div>
  <div class="stream-stats"></div>
  <div class="stream-warning" role="status"></div>
  <div class="stream-footer">
   ${button('workerLog','View log','log','plain',a.job)}
   <details ${$('.stream[data-job="'+a.job+'"] details[open]')?'open':''}><summary>${icon('chevron',15)}Encode details</summary>
    <p>${a.tune?p.min+'–'+p.max+' kbps'+(highProfile(p)?' video':' overall'):'Fixed quality '+p.rf}</p>
    <div class="stream-extra"></div><div class="rounds"></div>
   </details>
  </div>
 </div></article>`
}
function refreshCluster(){
 const panel=$('#clusterReadouts')
 if(!panel)return
 const nodes=encoderNodes()
 const working=nodes.filter(w=>w.status==='Working').length
 $('#clusterWorking').textContent=working+' working'
 $('#clusterWorking').classList.toggle('b4',!working)
 panel.innerHTML=clusterReadouts(nodes)
 for(const w of nodes){
  const a=w.job
  if(!a)continue
  const card=$('.stream[data-job="'+a.job+'"]')
  if(!card)continue
  const find=selector=>card.querySelector(selector)
  const stage=!w.online?w.status:a.cancelled?'Stopping':a.paused?'Paused':a.stage+(a.sample?' · Sample '+a.sample+' of '+a.samples:'')
  card.classList.toggle('held',!w.online||a.paused||a.cancelled)
  const sharing=a.sharedRF!=null?' · Shared '+qualityName(a.profile)+' '+a.sharedRF:
    a.seriesKey&&!a.tuningVersion?' · Sampling for cluster':''
  refreshWarning(find('.stream-warning'),a)
  find('.stream-machine small').textContent=heartbeat(w)+sharing
  find('.actions').hidden=!!(a.publication||a.cancelled)
  find('.eyebrow span').textContent=stage
  find('.stream-progress strong').textContent=a.pct.toFixed(1)+'%'
  find('.meter').setAttribute('aria-valuenow',a.pct.toFixed(1))
  find('.meter div').style.width=a.pct+'%'
  const rows=detailRows(a,false)
  const show=['Average FPS','File ETA','Elapsed','Written']
  if(!encodingRate(w)){
   for(const row of rows)if(['Average FPS','File ETA','Finish'].includes(row[0]))row[1]='—'
  }
  find('.stream-stats').innerHTML=measurements(show.map(label=>rows.find(r=>r[0]===label)))
  find('.stream-extra').innerHTML=measurements(rows.filter(([label])=>!show.includes(label)))
  find('.rounds').innerHTML=tuningRows(a)
 }
}

function settings(){
 return `${setupPanel()}<section class="card block"><h2>Encoder settings</h2><p>Settings apply to new jobs. Zero disables the corresponding threshold.</p>
 <form data-task="settings"><div class="fields">
 <label>Quality tuning<select name="tune">${options(['Automatic sampling','Use starting quality'],state.tune?'Automatic sampling':'Use starting quality')}</select></label>
 <label>After each job<select name="auto">${options(['Start next title','Wait for me'],state.auto?'Start next title':'Wait for me')}</select></label>
 ${num('Library minimum bitrate (kbps)','threshold',state.threshold,0,1000000,100)}
 ${num('Minimum savings (%)','minSavings',state.minSavings,0,100)}
 </div><p>Automatic sampling targets a bitrate range. Fixed quality ignores the bitrate targets. A nonzero savings threshold discards encodes that miss it.</p>
 <button class="primary">Save settings</button></form></section>
 ${workerPanel()}
 ${managerSettings()}
 ${artworkSettings()}
 <section class="card block"><h2>Project storage</h2><p><a href="#queue">Configure the destination in Queue</a><br>Job logs and cache · ${escapeText((state.pool?.storage?.path||'').replace(/\/jobs\/?$/,'')||'/app/data/.lab')}/</p></section>`
}
function render(){
 popup.hidden=true
 sidebar()
 header()
 const views={Dashboard:()=>stats()+playbackSummary()+active()+storagePanel()+(!state.active&&!state.queue.length&&groups().list.length?`<section class="card tablecard" id="results">${libraryRows()}</section>`:queue()),Library:library,Queue:()=>queueNodes()+active()+destinationPanel()+queue(true),Profiles:profiles,History:historyPage,Logs:logsPage,Settings:settings}
 if(views[page()])$('#page').innerHTML=views[page()]()
 else studioView(page())
 refreshArtUsage()
 if(!scanInfo.running&&$('#scanDetails')&&dialog.open)dialog.close()
 refreshScan()
 if(location.hash==='#settings/workers')focusWorkers()
 syncChecks()
 if($('#query'))$('#query').value=query
 progress()
}
function update(message,after){
 return command('save',message,after)
}
function modal(title,content,task='',submit='',id='',danger=false){
 dialog.innerHTML=`<div class="row"><h2>${title}</h2>${tool('close','Close','close','','plain')}</div>
 <form data-task="${task}" data-id="${id}">${content}
 ${submit?`<div class="buttons">${button('close','Cancel')}<button class="${danger?'danger':'primary'}">${submit}</button></div>`:''}</form>`
 if(!dialog.open)dialog.showModal()
}
function rangeFields(p){
 return num('Minimum kbps','min',p.min,100,99999)+num('Maximum kbps','max',p.max,100,99999)
}
function editTitle(id){
 const m=catalog[id],p=plan(id),saved=state.saved[m.scope]
 modal('Title settings',`${media(m)}<p>${m.width}×${m.height} · ${m.kbps} kbps · ${size(m.size)} · ${Math.round(m.min)} min</p>
 <label>Encoding profile<select name="index" id="choice">${options(state.profiles.map(p=>p.name),p.name)}</select></label>
 <div class="fields">${rangeFields(p)}</div>
 <label>Apply to<select name="scope">${options(['This file for one run',m.type==='TV'?'Entire series, including future episodes':'Remember for this movie'],saved&&!Object.hasOwn(state.choices,id)?(m.type==='TV'?'Entire series, including future episodes':'Remember for this movie'):'This file for one run')}</select></label>
 <p id="estimate"></p>${!state.active?`<p>Apply settings before previewing. ${previewButton(id,'Preview saved settings')}</p>`:''}${Object.hasOwn(state.choices,id)?button('clearChoice','Clear one-time settings','restore','plain',id):''}${saved?button('forget','Forget saved title settings','restore','plain',id):''}`,'edit','Apply settings',id)
 estimate()
}
function estimate(){
 const f=dialog.querySelector('form'),id=Number(f.dataset.id)
 const p={...state.profiles[$('#choice').selectedIndex],min:+f.elements.min.value,max:+f.elements.max.value}
 $('#estimate').textContent=!state.tune?'Fixed quality '+p.rf+' · Bitrate targets disabled':p.audioMode==='copy'?'Audio passthrough · size depends on the source tracks':'Estimated output '+outputSize(id,p).toFixed(2)+' GB · '+formatName(p)+' · '+encoderNames[p.encoder]+' · '+(highProfile(p)?'Audio added to target':'Overall target')
}
function menu(el,id){
 const i=state.queue.indexOf(id)
 popup.innerHTML=previewButton(id)+button('edit','Title settings','edit','',id)+(i?button('top','Move to top','top','',id):'')+
 (i<state.queue.length-1?button('down','Move down','down','',id):'')+button('remove','Remove from queue','trash','',id)
 popup.hidden=false
 const r=el.getBoundingClientRect()
 popup.style.right=(innerWidth-r.right)+'px'
 popup.style.top=(r.bottom+popup.offsetHeight>innerHeight?r.top-popup.offsetHeight:r.bottom)+'px'
}
function log(h=state.active){
 logFilter='all'
 if(!h)return
 const m=catalog[h.id],p=h.profile
 const info=`<p>${h.duration?clock(h.duration)+' · ':''}${h.rf?qualityName(p)+' '+h.rf+' · ':''}${m.kbps} kbps ${h.out?'→ '+Math.round(h.out*8e6/(m.min*60))+' kbps':''}</p>
 <div class="rounds">${tuningRows(h)}</div>`
 const summary=`${media(m)}<p>${p.name} · ${formatName(p)} · ${encoderNames[p.encoder]||'x265'} · ${p.min}–${p.max} kbps</p>`
 modal(h.replacement?'Encode completed':h.status||'Encoder log',summary+(h.replacement?
  logViewer(h,`<details class="review-fold"><summary>Encode and sampling details</summary>${info}</details>`):
  `<p>${escapeText(h.detail||m.path)}</p>${info}${logViewer(h)}`))
 loadLog()
}
function move(id,to){
 const from=state.queue.indexOf(id)
 if(from<0||to<0)return
 state.queue.splice(from,1)
 state.queue.splice(to,0,id)
 update()
}
document.addEventListener('click',e=>{
 // The native summary click flips open after dispatch. Save before a reload can skip the queued toggle event.
 const panel=e.target.closest('details[data-log-section] > summary')?.parentElement
 if(panel&&!e.defaultPrevented)localStorage.setItem('lab.logs.'+panel.dataset.logSection,panel.open?'closed':'open')
 const group=e.target.closest('tr[data-group]')
 if(group&&!busy&&!e.target.closest('input,button')){
  toggleGroup(group.dataset.group)
  return
 }
 const el=e.target.closest('[data-action]')
 if(!el||el.dataset.action!=='more')popup.hidden=true
 if(e.target.closest('a'))document.body.classList.remove('open')
 if(!el||busy)return
 const id=Number(el.dataset.id)
 let a=state.active
 if(['pause','stop','workerLog'].includes(el.dataset.action)){
  if(el.dataset.id)a=[a,...state.others].find(job=>job?.job===el.dataset.id)
  if(!a)return
 }
 switch(el.dataset.action){
 case 'allArt':
  document.querySelectorAll('.art-sources input').forEach(input=>input.checked=true)
  $('#artStatus').textContent='Save preferences to apply all sources.'
  break
 case 'clearArt':connection('clear');break
 case 'expand':toggleGroup(el.dataset.id);break
 case 'groups':groupPage=+el.dataset.page;updateLibrary();$('#results').scrollIntoView();break
 case 'waiting':queuePage=+el.dataset.page;render();$('.waiting').scrollIntoView();break
 case 'episodes':{
  const key=el.dataset.id
  episodePage.set(key,+el.dataset.page)
  updateLibrary()
  $('tr[data-group="'+key+'"]').scrollIntoView()
  break
 }
 case 'seriesProfile':{
  const g=groups().map.get(el.dataset.id)
  modal('Set series profile',media({...g.files[0],subtitle:g.files.length+' matching episodes'})+
   '<label>Encoding profile<select id="bulk-profile">'+options(state.profiles.map(p=>p.name),state.profiles[g.profile??state.defaults.TV].name)+'</select></label><p>Apply to all matching episodes for one run. This replaces one-time bitrate settings.</p>','seriesProfile','Apply profile',el.dataset.id)
  break
 }
 case 'clearBitrate':setCandidateFilters({threshold:0});break
 case 'clearCodec':setCandidateFilters({codecFilter:''});break
 case 'clearResolution':setCandidateFilters({resolutionFilter:''});break
 case 'sort':{
  const column=el.dataset.column
  sortBy(column,nextDirection(column))
  $('.library [data-column="'+column+'"]').focus({preventScroll:true})
  break
 }
 case 'mobile':document.body.classList.toggle('open');break
 case 'collapse':state.collapsed=!state.collapsed;localStorage.setItem('lab.sidebar',state.collapsed?'1':'0');sidebar();break
 case 'detect':toast('Testing hardware encoders…');command('detect','Encoder tests complete');break
 case 'scan':pickFolder();break
 case 'browseDestination':pickFolder(true);break
 case 'openFolder':openFolder(el.dataset.id);break
 case 'browseLocations':browseLocations();break
 case 'goFolder':openFolder($('#folderPath').value);break
 case 'pauseScan':case 'resumeScan':command(el.dataset.action);break
 case 'cancelScan':
  if(dialog.open)dialog.close()
  command('cancelScan','Cancelling scan…')
  break
 case 'libraryTab':
  filter=el.dataset.id
  document.querySelectorAll('.library-tabs button').forEach(tab=>tab.setAttribute('aria-pressed',tab===el))
  resetPages()
  updateLibrary()
  break
 case 'toggleFilters':{
  const panel=$('#candidateOptions')
  panel.hidden=!panel.hidden
  el.setAttribute('aria-expanded',!panel.hidden)
  break
 }
 case 'setup':openSetup();break
 case 'setupBack':{
  const f=el.closest('form')
  openSetup(f.stepNumber-1,f.draft)
  break
 }
 case 'setupSkip':dialog.close();if(!state.setupDone)command('skipSetup','Setup is available in Settings');break
 case 'password':passwordDialog();break
 case 'logout':account('logout');break
 case 'restore':$('#configFile').click();break
 case 'close':dialog.close();break
 case 'add':location.hash='library';break
 case 'art':artwork=!artwork;localStorage.setItem('lab.art',artwork?'on':'off');render();break
 case 'preview':dialog.close();requestPreview(id);break
 case 'compare':compare();break
 case 'approve':dialog.close();beginEncode('approve');break
 case 'adjust':dialog.close();editTitle(id);break
 case 'discard':dialog.close();command('discard','Preview discarded. Queue unchanged.');break
 case 'start':beginEncode('start');break
 case 'resumeQueue':beginEncode('resumeQueue');break
 case 'retryFailed':retryFailed();break
 case 'cleanupPolicy':editCleanup();break
 case 'cleanStorage':confirmCleanup(el.dataset.id);break
 case 'workerAdd':modal('Add worker','<label>Worker name<input name="name" required maxlength="40" placeholder="Encoder 2" autocomplete="off"></label><p>Generate a private token for one machine. Each worker connects to this coordinator and reports its verified encoders.</p><small role="status"></small>','addWorker','Generate token');break
 case 'workerRemove':modal('Remove worker?','<p>This revokes the connection token. Pair the worker again to reconnect.</p><small role="status"></small>','removeWorker','Remove worker',el.dataset.id,true);break
 case 'workerLocal':configureWorker('local',null,{enabled:!state.pool.local});break
 case 'workerToggle':configureWorker('enable',el.dataset.id,{enabled:!state.pool.workers.find(w=>w.id===el.dataset.id).enabled});break
 case 'workerLog':log(a);break
 case 'pause':command('pause','',null,{job:a.job});break
 case 'stop':modal('Stop encoding?',`<p>${a.preview?'The queue will remain unchanged.':escapeText(catalog[a.id].title)+' will return to the front of the queue.'} The partial output will be discarded.</p>`,'stop','Stop encode',a.job,true);break
 case 'clearPicked':case 'clearShown':confirmLogChange(el);break
 case 'showCleared':clearedOnly=!clearedOnly;warningsOnly=false;render();break
 case 'reviewHistory':clearedOnly=false;warningsOnly=true;location.hash='history';break
 case 'filterWarnings':warningsOnly=!warningsOnly;render();break
 case 'verifyImport':case 'recheckImport':
  managerRequest({action:el.dataset.action==='recheckImport'?'recheck':'verify',job:el.dataset.id}).then(r=>{toast(r.message);poll()}).catch(e=>toast(e.message))
  break
 case 'replacement':findReplacement(el.dataset.id);break
 case 'reviewClips':reviewClips(el.dataset.id);break
 case 'checkPlayback':command('checkPlayback','Checking the archived original…',null,{job:el.dataset.id});break
 case 'details':log(state.history[id]);break
 case 'log':log();break
 case 'more':menu(el,id);break
 case 'edit':editTitle(id);break
 case 'clearChoice':
  delete state.choices[id]
  delete state.ranges[id]
  dialog.close();update('One-time settings cleared');break
 case 'forget':delete state.saved[catalog[id].scope];dialog.close();update('Saved preference cleared');break
 case 'clone':
 case 'profile':{
  const p=state.profiles[id],clone=el.dataset.action==='clone'
  modal(clone?'New profile':'Edit '+p.name,`${clone?'<label>Profile name<input name="newName" maxlength="40" required placeholder="Choose a unique name"></label>':''}<p>${highProfile(p)?'The target covers video. Audio is added separately.':'The target covers video and audio.'}</p>
  <label>Video encoder<select name="encoder" id="encoder">${encoderChoices(p)}</select></label>
  <div class="fields">${rangeFields(p)}<label>Maximum height<select name="height">${options([480,720,1080],p.height)}</select></label>
  ${num('<span id="qualityName">Starting quality</span>','rf',p.rf,14,46,.5)}<label>Audio mode<select name="audioMode">${Object.entries(audioModes).map(([value,label])=>`<option value="${value}" ${value===p.audioMode?'selected':''}>${label}</option>`).join('')}</select></label>
  ${num('AAC bitrate (kbps)','audio',p.audio,64,512)}</div>
  <p id="encoderNote"></p>${standardFields(clone?null:id)}`,'profile',clone?'Create profile':'Save profile',id)
  encoderFields();break
 }
 case 'top':move(id,0);break
 case 'down':move(id,state.queue.indexOf(id)+1);break
 case 'remove':state.queue=state.queue.filter(x=>x!==id);update('Returned to the library');break
 case 'clearQueue':{
  const count=state.queue.length
  modal('Clear queue?',`<p>Remove ${count===1?'the only waiting file':'all '+count.toLocaleString()+' waiting files'}${count>PAGE?' across all pages':''} from the queue?</p>
   <p>Active encodes will continue. No media files will be deleted.</p>`,'clearQueue','Clear queue','',true)
  dialog.querySelector('form').dataset.rev=rev
  break
 }
 case 'bulk':modal('Set profile for '+selectedIds().length+' files',
  '<label>Encoding profile<select id="bulk-profile">'+options(state.profiles.map(p=>p.name),state.profiles[profileId(selectedIds()[0])].name)+'</select></label><p>Apply this profile to the selected matching files for one run. It replaces any one-time bitrate changes for these files.</p>','bulk','Apply profile');break
 case 'enqueue':{
  const ids=selectedIds()
  if(!ids.length)break
  if(state.running&&state.auto&&replacing()){
   modal('Add '+ids.length+(ids.length===1?' file':' files')+' to the running queue?',
    `<p>Idle encoders can start immediately. Each verified encode will replace its source. Originals will be archived in</p>
     <strong>${escapeText(state.destination.archive)}</strong>
     <p>Only the selected files are being approved. Non-MKV files will change to .mkv.</p>`,
    'appendConfirmed','Add & replace','',true)
   const form=dialog.querySelector('form')
   form.dataset.rev=rev
   form.dataset.ids=JSON.stringify(ids)
  }else{
   state.queue=state.queue.concat(ids)
   selected.clear()
   command('save','Added to the queue',()=>location.hash='queue')
  }
  break
 }
 case 'keep':{
  const ids=selectedIds(), removing=new Set(ids)
  state.keep=filter==='Excluded'?state.keep.filter(x=>!removing.has(x)):state.keep.concat(ids)
  selected.clear();update('Exclusions updated');break
 }
 }
})
function resetPages(){
 groupPage=0
 expanded.clear()
 episodePage.clear()
}
function setCandidateFilters(changes,after){
 if(busy||Object.keys(changes).every(key=>state[key]===changes[key]))return
 Object.assign(state,changes)
 resetPages()
 for(const id of selected){
  const m=catalog[id]
  if(!m||m.kbps<state.threshold||!matchesSource(m))selected.delete(id)
 }
 update('Candidate filters saved',after)
}
function clearFilters(){
 resetPages()
 selected.clear()
 filter='All';query=''
}
document.addEventListener('submit',e=>{
 e.preventDefault()
 const f=e.target, task=f.dataset.task,id=Number(f.dataset.id),data=Object.fromEntries(new FormData(f))
 let message='Changes saved'
 const range={min:+data.min,max:+data.max}
 if((task==='profile'||task==='edit')&&range.max-range.min<200){
  f.elements.max.setCustomValidity('Keep at least 200 kbps between minimum and maximum. Sampling can miss a narrower target.')
  f.elements.max.reportValidity()
  return
 }
 switch(task){
 case 'wizard':submitSetup(f,data);return
 case 'changePassword':account('change',data);return
 case 'restoreConfig':
  dialog.close()
  if(f.dataset.rev!==rev)return toast('Configuration changed. Select the backup again.')
  command('restoreConfig','Configuration restored',()=>location.reload(),{config:f.config})
  return
 case 'manager':manageConnection(f,e.submitter?.value||'save',data);return
 case 'cleanupPolicy':configureWorker('cleanupPolicy',null,{hours:+data.hours});return
 case 'cleanStorage':configureWorker('clean',f.dataset.id);return
 case 'addWorker':configureWorker('add',null,{name:data.name});return
 case 'removeWorker':configureWorker('remove',f.dataset.id);return
 case 'candidates':
  setCandidateFilters({threshold:Math.round(+data.mbps*10)*100,codecFilter:data.codecFilter})
  return
 case 'preview':
  dialog.close()
  command('preview','Preparing comparison…',()=>location.hash='dashboard',{id,position:+data.position})
  return
 case 'pickStorage':
  if($('dialog .primary').disabled)return
  dialog.close()
  if($('#deliveryPath')){
   $('#deliveryPath').value=data.folder
   $('#deliveryPath').focus()
  }
  return
 case 'destination':
  command('destination','Queue destination saved',null,{mode:data.mode,folder:data.folder})
  return
 case 'retryFailed':
  dialog.close()
  if(f.dataset.rev!==rev)return toast('Queue changed. Review the failed jobs again.')
  command(task,'Failed jobs added to the queue',()=>location.hash='queue',JSON.parse(f.dataset.payload))
  return
 case 'appendConfirmed':
  dialog.close()
  if(f.dataset.rev!==rev)return toast('Queue changed. Review the selection and try again.')
  command(task,'Added to the running queue',()=>{selected.clear();location.hash='queue'},
   {ids:JSON.parse(f.dataset.ids),confirmReplacement:true})
  return
 case 'confirmReplacement':
  dialog.close()
  if(f.dataset.rev!==rev)return toast('Queue changed. Review the destination and start again.')
  command(f.dataset.id,f.dataset.id==='resumeQueue'?'Queue resumed':'Starting FFmpeg…',null,{confirmReplacement:true})
  return
 case 'changeLogs':
  dialog.close()
  command(f.dataset.id,f.dataset.id==='restoreHistory'?'Jobs restored':'Entries cleared',null,JSON.parse(f.dataset.payload))
  return
 case 'clearQueue':
  dialog.close()
  if(f.dataset.rev!==rev)return toast('Queue changed. Review the waiting list and try again.')
  command('clearQueue','Waiting list cleared')
  return
 case 'scanFolder':
  if($('dialog .primary').disabled)return
  dialog.close()
  command('scanFolder','Scanning folder…',()=>{
   clearFilters()
   location.hash='library'
   render()
  },{folder:data.folder,mediaType:data.mediaType,scanMode:data.scanMode})
  return
 case 'artPreferences':connection('preferences');return
 case 'tmdb':connection(e.submitter?.value||'tmdbTest');return
 case 'jellyfin':connection(e.submitter?.value||'connect');return
 case 'seriesProfile':
 case 'bulk':
  for(const id of task==='bulk'?selectedIds():groups().map.get(f.dataset.id).files.map(m=>m.id)){
   state.choices[id]=$('#bulk-profile').selectedIndex
   if(state.ranges)delete state.ranges[id]
  }
  break
 case 'edit':{
  const index=$('#choice').selectedIndex, title=catalog[id].scope,p=state.profiles[index]
  const override=p.min===range.min&&p.max===range.max?{}:range
  if(f.elements.scope.selectedIndex===1){
   state.saved[title]={index,range:override}
   for(const m of available().filter(m=>m.scope===title)){
    delete state.choices[m.id]
    if(state.ranges) delete state.ranges[m.id]
   }
  }else{
   state.choices[id]=index
   state.ranges??={}
   state.ranges[id]=override
  }
  break
 }
 case 'profile':{
  const p={...state.profiles[id],...range,encoder:data.encoder,height:isGPU(data.encoder)?720:+data.height,audio:+data.audio,audioMode:data.audioMode,rf:+data.rf}
  if(data.newName!=null){
   const name=data.newName.trim()
   if(!/^[\p{L}\p{N}_][\p{L}\p{N}_ .()+-]{0,39}$/u.test(name)||state.profiles.some(v=>v.name.toLowerCase()===name.toLowerCase())){
    f.elements.newName.setCustomValidity('Use a unique name starting with a letter or number.')
    f.elements.newName.reportValidity()
    return
   }
   state.profiles.push({...p,name,base:p.base??id})
  }else state.profiles[id]=p
  const index=data.newName!=null?state.profiles.length-1:id
  for(const kind of Object.keys(mediaKinds)){
   if(data['default'+kind])state.defaults[kind]=index
  }
  break
 }
 case 'settings':
  state.tune=data.tune==='Automatic sampling'
  state.auto=data.auto==='Start next title'
  state.threshold=+data.threshold;state.minSavings=+data.minSavings
  break
 case 'stop':
  dialog.close()
  if([state.active,...state.others].some(a=>a?.job===f.dataset.id))command('stop','Stopping encoder…',null,{job:f.dataset.id})
  return
 default:return
 }
 dialog.close()
 update(message)
})
document.addEventListener('input',e=>{
 const el=e.target
 if(el.id==='folderPath'){
  folderTicket++
  $('dialog .primary').disabled=true
  $('#findFolder').disabled=true
  $('#folderList').textContent='Press Enter or Go to open this directory.'
 }
 if(el.name==='newName')el.setCustomValidity('')
 if(el.id==='query'){query=el.value;resetPages();updateLibrary()}
 if(el.closest('dialog')&&el.form?.elements.max){
  el.form.elements.max.setCustomValidity('')
  if($('#choice')&&el!==$('#choice'))estimate()
 }
})
document.addEventListener('change',e=>{
 const el=e.target
 if(el.id==='configFile')return reviewBackup(el)
 if(el.matches('[data-pick-all],[data-log-pick]'))return updateLogSelection(el)
 if(el.name==='scanMode'){
  $('#modeHint').textContent=modeHints[el.value]
  return
 }
 if(el.name==='mediaType'){
  el.dataset.edited='1'
  $('#typeHint').textContent=scanHints[el.value]
  return
 }
 if(el.id==='destinationMode'){
  const replace=el.value==='replace'
  $('#deliveryPath').value=state.destination[replace?'archive':'output']
  $('#deliveryLabel').textContent=replace?'Archive folder':'Output folder'
  $('#deliveryHelp').textContent=deliveryHelp(replace)
  return
 }
 if(el.id==='encoder'){encoderFields(true);return}
 if(el.id==='eventLevel'||el.id==='eventSource'){
  eventLevel=$('#eventLevel').value
  eventSource=$('#eventSource').value
  drawEvents()
  $('#eventList').scrollTop=0
  return
 }
 if(el.id==='logJob'){chosenLog=el.value;logFilter='all';render();return}
 if(el.classList.contains('log-filter')){logFilter=el.value;drawLog(el.closest('.log-view'));return}
 if(el.id==='source'){pendingSource='';mediaSource=el.value;resetPages();selected.clear();render();return}
 if(el.id==='choice'){
  const p=state.profiles[el.selectedIndex]
  el.form.elements.min.value=p.min
  el.form.elements.max.value=p.max
  estimate()
 }
 if(!el.closest('#results,.filters'))return
 if(el.name==='resolutionFilter'){
  // The independent picker must not submit or discard unfinished bitrate edits.
  const draft=$('#candidateOptions:not([hidden]) form')
  return setCandidateFilters({resolutionFilter:el.value},()=>{
   if(page()!=='Library')return
   if(draft){
    $('#candidateOptions').hidden=false
    $('.filter-toggle').setAttribute('aria-expanded','true')
    $('#minBitrate').value=draft.elements.mbps.value
    $('.candidate-filters select').value=draft.elements.codecFilter.value
   }
   $('[name=resolutionFilter]').focus({preventScroll:true})
  })
 }
 if(el.id==='sort')return sortBy(...el.value.split(':'))
 if(el.id==='all'||el.hasAttribute('data-select')||el.hasAttribute('data-series')){
  const ids=el.id==='all'?currentGroups().flatMap(g=>g.files.map(m=>m.id)):
   el.dataset.series?groups().map.get(el.dataset.series).files.map(m=>m.id):[+el.dataset.select]
  ids.forEach(id=>el.checked?selected.add(id):selected.delete(id))
 }
 updateLibrary()
})
document.addEventListener('dragstart',e=>{
 const row=e.target.closest('[data-row]')
 if(!row)return
 dragId=+row.dataset.row
 e.dataTransfer.setData('text/plain',dragId)
 row.classList.add('dragging')
})
document.addEventListener('dragover',e=>{
 if(dragId!=null&&e.target.closest('[data-row]'))e.preventDefault()
})
document.addEventListener('drop',e=>{
 const row=e.target.closest('[data-row]')
 if(dragId==null||!row)return
 e.preventDefault()
 move(dragId,state.queue.indexOf(+row.dataset.row))
})
document.addEventListener('dragend',()=>{dragId=null;$('.dragging')?.classList.remove('dragging')})
document.addEventListener('keydown',e=>{
 if(e.key==='Enter'&&['folderPath','findFolder'].includes(e.target.id)){
  e.preventDefault()
  if(e.target.id==='folderPath')openFolder(e.target.value)
  return
 }
 if(e.key==='Escape'){popup.hidden=true;document.body.classList.remove('open')}
})
window.addEventListener('scroll',()=>popup.hidden=true)
function focusWorkers(){
 const section=$('.worker-panel')
 if(!section)return
 section.focus({preventScroll:true})
 section.scrollIntoView({block:'start'})
}
window.addEventListener('hashchange',()=>{
 dialog.close()
 clearFilters()
 // Keep unsaved settings intact when jumping within the same page.
 if(page()==='Settings'&&$('.worker-panel')){
  if(location.hash==='#settings/workers')focusWorkers()
  else window.scrollTo(0,0)
  return
 }
 if(state)render()
 if(location.hash!=='#settings/workers')window.scrollTo(0,0)
})
document.addEventListener('error',e=>{if(e.target.tagName==='IMG'&&e.target.src.includes('/art/'))e.target.remove()},true)
poll()
setInterval(poll,1500)
