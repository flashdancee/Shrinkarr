'use strict'

async function studioAPI(action,fields={}){
 const response=await fetch('/api/studio',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,...fields})})
 return readJSON(response)
}

function studioView(name){
 const root=$('#page')
 if(root.firstElementChild?.dataset.studio===name&&['Library Health','Automation'].includes(name)){
  root.firstElementChild.refreshHealth?.()
  return
 }
 root.innerHTML=`<div class="studio" data-studio="${name}"><p>Loading…</p></div>`
 const panel=root.firstElementChild
 const views={'Quality Lab':qualityLab,'Library Health':libraryHealth,Automation:automationView,Analytics:analyticsView}
 views[name](panel).catch(e=>panel.textContent=e.message)
}

const studioLabel=m=>m?escapeText(m.title+' · '+m.subtitle):'Unavailable'
const studioSearchText=m=>m?m.title+' '+m.subtitle+' '+m.path:''
const studioSize=n=>(n<0?'−':'')+size(Math.abs(n))
const studioStats=values=>`<div class="st-stats">${values.map(([name,value])=>`<div><span>${name}</span><strong>${value}</strong></div>`).join('')}</div>`
const studioHero=(label,title,desc,body='')=>`<section class="card st-hero"><b>${label}</b><h2>${title}</h2><p>${desc}</p>${body}</section>`

async function qualityLab(panel){
 const files=available().filter(m=>!m.hdr&&m.min*60>=6).sort(byTitle)
 const data=await studioAPI('quality')
 if(!panel.isConnected)return
 panel.innerHTML=studioHero(icon('flask')+'  PROFILE COMPARISON','Compare video quality',
 'Measure VMAF against the same source frames at up to 1080p. Each test uses the starting quality from the profile, with bitrate tuning off.')+
 `<section class="card st-box">
 <div class="st-fields"><label>Search the library<input type="search" placeholder="Title or episode"></label>
 <label>Source · SDR only<select id="labMedia"></select></label>
 <label>Start time in seconds<input id="labAt" type="number" min="0" placeholder="Auto · up to 3 scenes"></label></div>
 <div class="st-options">${state.profiles.map((p,i)=>`<label><input type="checkbox" value="${i}" ${i===0||i===3?'checked':''}><span>${escapeText(p.name)}<small>${p.encoder} · ${p.height}p · ${qualityName(p)} ${p.rf}</small></span></label>`).join('')}</div>
 <div class="st-actions"><button class="primary" id="benchStart">${icon('play')} Compare profiles</button><p>Choose 2–4 profiles. Each scene lasts six seconds.</p></div>
 <p id="benchStatus" role="status"></p></section><div id="benchResults"></div>`
 const select=panel.querySelector('select'),search=panel.querySelector('[type=search]')
 search.oninput=()=>{
  const matches=files.filter(m=>studioSearchText(m).toLowerCase().includes(search.value.toLowerCase()))
  select.innerHTML=matches.slice(0,200).map(m=>`<option value="${m.id}">${studioLabel(m)} · ${m.width}×${m.height}</option>`).join('')||'<option value="">No matching sources</option>'
 }
 search.oninput()
 const start=$('#benchStart'),at=$('#labAt'),status=$('#benchStatus'),output=$('#benchResults')
 start.onclick=async()=>{
  start.disabled=true
  try{
   const profiles=Array.from(panel.querySelectorAll(':checked:is(input)'),el=>+el.value)
   show(await studioAPI('compare',{profiles,id:select.value,at:at.value===''?null:+at.value}))
  }catch(e){status.textContent=e.message;start.disabled=false}
 }
 function show(d){
  if(!panel.isConnected)return
  const busy=d.running
  start.disabled=!!busy||!d.vmaf||!files.length
  status.textContent=d.error||(!d.vmaf?'FFmpeg with libvmaf is required on the coordinator.':!files.length?'Scan an SDR title at least six seconds long in Library.':'')
  if(busy){
   output.innerHTML=`<section class="card st-box"><h2>${escapeText(busy.title)}</h2><progress max="${busy.total}" value="${busy.done}"></progress>${busy.done} of ${busy.total} scenes scored · ${busy.done===busy.total?'Preparing previews':'Encoding and comparing'}</section>`
   setTimeout(()=>{if(panel.isConnected)studioAPI('quality').then(show).catch(e=>status.textContent=e.message)},1600)
   return
  }
  output.innerHTML=d.runs.length?`<section class="card st-box"><div class="st-actions"><h2>Comparisons</h2><select aria-label="Past comparison">${d.runs.map((run,i)=>`<option value="${i}">${escapeText(run.title)} · ${new Date(run.at).toLocaleString()}</option>`).join('')}</select></div><div id="benchRun"></div></section>`:''
  if(!d.runs.length)return
  const picker=output.querySelector('select')
  picker.onchange=()=>showComparison(output.querySelector('#benchRun'),d.runs[picker.value],d.clips,()=>studioAPI('discard').then(show).catch(e=>toast(e.message)))
  picker.onchange()
 }
 show(data)
}

function showComparison(box,run,clips,discard){
 const playable=clips.includes(run.original)
 const rows=run.results
 let hidden=false,order=rows.map((_,i)=>i),pair=null
 const label=r=>escapeText(r.profile.name)
 function paint(){
  const choices=order.map((i,n)=>`<option value="${i}">${hidden?'Sample '+String.fromCharCode(65+n):label(rows[i])}</option>`).join('')+(hidden?'':'<option value="-1">Original</option>')
  box.innerHTML=`<p>Scenes at ${run.offsets.map(clock).join(' · ')}</p>`+
   (playable?`<div class="st-actions"><select aria-label="Left profile">${choices}</select><select aria-label="Right profile">${choices}</select>
   <button data-mode>Side by side</button><button data-blind>${hidden?'Reveal profiles':'Blind comparison'}</button><button data-drop>Discard clips</button></div>
   <div class="st-screen"><video muted playsinline loop></video><video muted playsinline loop></video></div>
   <div class="st-actions"><button data-play>Play</button><input aria-label="Playback position" type="range" min="0" value="0" max="${run.offsets.length*6}" step=".05">
   <label>Split<input aria-label="Comparison split" type="range" min="0" max="100" value="50"></label></div>
   <p>Silent 720p previews expire in one hour. Scores use the actual encodes.</p>`:'<p>Preview clips have expired. The scores are saved.</p>')+
   (hidden?'':`<div class="st-options">${rows.map(r=>{
    const idx=state.profiles.findIndex(p=>p.name===r.profile.name&&p.encoder===r.profile.encoder&&p.rf===r.profile.rf&&p.height===r.profile.height)
    return `<article><h2>${label(r)}</h2><small>${escapeText(r.worker)} · ${r.profile.encoder} · ${qualityName(r.profile)} ${r.profile.rf}</small>
    <strong>${r.score.toFixed(2)} <small>VMAF</small></strong>
    <div class="st-scores">${r.timeline.map((v,i)=>`<button title="${clock(run.offsets[Math.floor(i/6)]+i%6)} · ${v} VMAF" data-sec="${i}" style="height:${Math.max(5,Math.min(v,100))}%"></button>`).join('')}</div>
    <p>${r.kbps.toLocaleString()} kbps · ${r.seconds}s including transfer</p>${idx>=0?button('clone','Copy profile','plus','plain',idx):''}</article>`
   }).join('')}</div>`)
  if(!playable)return
  const [a,b]=box.querySelectorAll('video'),[left,right]=box.querySelectorAll('select'),[time,split]=box.querySelectorAll('input')
  right.selectedIndex=1
  if(pair){left.value=pair[0];right.value=pair[1]}
  const play=box.querySelector('[data-play]')
  function pause(){a.pause();b.pause();play.textContent='Play'}
  function load(){
   pause()
   a.src='/comparison/'+(rows[left.value]?.clip||run.original)
   b.src='/comparison/'+(rows[right.value]?.clip||run.original)
   time.value=0
  }
  left.onchange=right.onchange=load
  load()
  play.onclick=async()=>{
   if(!a.paused)return pause()
   try{b.currentTime=a.currentTime;await Promise.all([a.play(),b.play()]);play.textContent='Pause'}
   catch{pause();toast('Unable to play these clips. Run the comparison again.')}
  }
  a.ontimeupdate=()=>{time.value=a.currentTime;if(!a.paused&&Math.abs(a.currentTime-b.currentTime)>.1)b.currentTime=a.currentTime}
  time.oninput=()=>{a.currentTime=b.currentTime=+time.value}
  box.querySelectorAll('[data-sec]').forEach(el=>el.onclick=()=>{pause();time.value=el.dataset.sec;time.oninput()})
  split.oninput=()=>box.querySelector('.st-screen').style.setProperty('--split',split.value+'%')
  box.querySelector('[data-mode]').onclick=e=>{
   const side=box.querySelector('.st-screen').classList.toggle('st-side')
   split.disabled=side
   e.target.textContent=side?'Wipe view':'Side by side'
  }
  box.querySelector('[data-blind]').onclick=()=>{
   pause()
   hidden=!hidden
   pair=null
   if(hidden)for(let i=order.length-1;i>0;i--){
    const j=Math.floor(Math.random()*(i+1))
    ;[order[i],order[j]]=[order[j],order[i]]
   }
   else{
    pair=[+left.value,+right.value]
    toast('Left · '+rows[pair[0]].profile.name+'   Right · '+rows[pair[1]].profile.name)
   }
   paint()
  }
  box.querySelector('[data-drop]').onclick=discard
 }
 paint()
}

function trackInfo(t){
 const lang=t.language.toLowerCase()
 const language=({eng:'English',en:'English',fra:'French',fre:'French',fr:'French',spa:'Spanish',es:'Spanish',deu:'German',ger:'German',ita:'Italian',jpn:'Japanese',und:'Unknown'})[lang]||lang.toUpperCase()
 const channels=t.channels===2?'2.0 Stereo':t.channels===1?'1.0 Mono':t.layout||(t.channels?t.channels+' channels':'Unknown')
 return [language,t.codec.toUpperCase()||'Unknown',channels].map(escapeText)
}

function trackTable(tracks){
 if(!tracks)return '<p role="status">Reading audio tracks…</p>'
 if(!tracks.length)return '<p>No audio tracks</p>'
 return `<strong>${tracks.length} audio track${tracks.length===1?' only':'s'}</strong>
 <div class="st-track-scroll"><table aria-label="Audio tracks">
 <thead><tr><th>Track</th><th>Language</th><th>Codec</th><th>Channels</th><th>Type</th></tr></thead>
 <tbody>${tracks.map((t,i)=>`<tr><td>${i+1} ${t.default?'<span>Default</span>':''}</td>
 ${trackInfo(t).map(s=>`<td>${s}</td>`).join('')}
 <td><details><summary class="st-kind" data-kind="${escapeText(t.kind)}" title="${escapeText(t.reason)}">${escapeText(t.kind)}</summary>
 <p>${escapeText(t.reason)}</p></details></td></tr>`).join('')}</tbody></table></div>`
}

function reviewAudio(id,getTracks){
 const m=catalog[id],panel=document.createElement('dialog')
 const last=Math.max(0,Math.floor(m.min*60)-20)
 let start=Math.min(last,30,Math.floor(m.min*30)),track=0,request=null,url=null
 panel.className='st-review'
 panel.setAttribute('aria-labelledby','st-review-title')
 panel.innerHTML=`<div class="row"><h2 id="st-review-title">Review audio</h2><button data-close>Close</button></div>
 <p>${studioLabel(m)}</p>
 <div class="st-choice"></div>
 <div class="st-player"><video controls playsinline hidden></video><div role="status" class="st-loading">Reading audio tracks…</div></div>
 <div class="st-actions" hidden>${['Beginning','25%','50%','75%','Random'].map((label,i)=>`<button data-scene="${i}">${label}</button>`).join('')}
 <output></output></div>`
 const find=s=>panel.querySelector(s)
 const video=find('video'),status=find('[role=status]'),controls=find('.st-actions')
 function stop(){
  if(request){
   request.controller.abort()
   studioAPI('cancelReview',{preview:request.preview}).catch(()=>{})
   request=null
  }
  video.onerror=null
  video.hidden=true
  if(url){
   video.pause()
   video.removeAttribute('src')
   video.load()
   URL.revokeObjectURL(url)
   url=null
  }
 }
 function failed(message,retry){
  stop()
  status.hidden=false
  status.className='st-retry'
  status.textContent=message
  const button=document.createElement('button')
  button.textContent='Retry'
  button.onclick=retry
  status.append(button)
 }
 async function prepare(){
  stop()
  const current={controller:new AbortController(),preview:crypto.getRandomValues(new Uint32Array(4)).join('-')}
  request=current
  status.hidden=false
  status.className='st-loading'
  status.textContent=`Preparing ${Math.min(20,Math.ceil(m.min*60))}-second clip…`
  find('output').textContent=clock(start)+' – '+clock(Math.min(start+20,m.min*60))
  try{
   const res=await fetch('/api/review',{method:'POST',headers:{'Content-Type':'application/json'},signal:current.controller.signal,
    body:JSON.stringify({health:id,index:'audio',track,start,preview:current.preview})})
   if(res.status===401)return location.reload()
   if(!res.ok)throw Error()
   const blob=await res.blob()
   if(!panel.open||request!==current)return
   request=null
   url=URL.createObjectURL(blob)
   video.onerror=()=>failed('Unable to play this clip.',prepare)
   video.src=url
   status.hidden=true
   video.hidden=false
   video.play().catch(()=>{}) // Native controls remain available when autoplay is blocked.
  }catch{
   if(panel.open&&request===current){
    request=null
    failed('Clip unavailable. Check the source file or try again.',prepare)
   }
  }
 }
 async function load(){
  status.textContent='Reading audio tracks…'
  status.className='st-loading'
  try{
   const tracks=await getTracks()
   if(!panel.open)return
   if(!tracks.length){status.className='';status.textContent='No audio tracks found.';return}
   const english=t=>/^(en|eng|english)(-|$)/i.test(t.language)
   const described=t=>t.kind==='Descriptive'
   const first=tracks.find(t=>english(t)&&described(t))||tracks.find(described)||tracks.find(t=>t.default)||tracks[0]
   track=tracks.indexOf(first)
   const labels=tracks.map((t,i)=>[`Track ${i+1}`, ...trackInfo(t),escapeText(t.kind),t.default?'Default':''].filter(Boolean).join(' · '))
   find('.st-choice').innerHTML=tracks.length===1?labels[0]:
    `<label>Audio track<select>${labels.map((label,i)=>`<option value="${i}" ${i===track?'selected':''}>${label}</option>`).join('')}</select></label>`
   if(tracks.length>1)find('select').onchange=e=>{track=Number(e.target.value);prepare()}
   controls.hidden=false
   prepare()
  }catch{if(panel.open)failed('Unable to read tracks. Check the source file.',load)}
 }
 controls.onclick=e=>{
  const btn=e.target.closest('[data-scene]')
  if(!btn)return
  const scene=Number(btn.dataset.scene)
  start=scene===4?Math.floor(Math.random()*(last+1)):Math.min(last,Math.floor(m.min*60*scene/4))
  for(const b of controls.querySelectorAll('button'))b.setAttribute('aria-pressed',String(b===btn))
  prepare()
 }
 find('[data-close]').onclick=()=>panel.close()
 panel.onclose=()=>{stop();panel.remove()}
 document.body.append(panel)
 panel.showModal()
 load()
}

function audioRecheckResult(result){
 const {status,file}=result
 if(status==='standard')return replacementNotice('sent','Resolved · Standard English audio detected',file)
 if(status==='unknown')return replacementNotice('uncertain','Audio type unconfirmed',
  file+' · The previous flag was cleared. Listen to confirm the language and narration.')
 return replacementNotice(audioSeverity(status)==='errors'?'error':'uncertain',
  'Still flagged · '+audioLabels[status],file+' · '+audioReason[status])
}

async function recheckAudio(id){
 const panel=document.createElement('dialog')
 panel.className='replacement'
 panel.setAttribute('aria-label','Recheck file')
 panel.innerHTML=`<div class="row"><h2>Recheck file</h2><button type="button">Close</button></div>
  <p>${studioLabel(catalog[id])}</p><p role="status" aria-atomic="true">${replacementNotice('busy','Checking file','Looking for the current file and reading its audio tracks…')}</p>`
 panel.querySelector('button').onclick=()=>panel.close()
 panel.onclose=()=>panel.remove()
 document.body.append(panel)
 panel.showModal()
 const status=panel.querySelector('[role=status]')
 try{
  const result=await studioAPI('recheckAudio',{id})
  status.innerHTML=audioRecheckResult(result)
  if(!panel.open)toast(audioLabels[result.status]+' · '+result.file)
  await poll()
 }catch(e){
  status.innerHTML=replacementNotice('uncertain','Recheck incomplete',e.message)
  if(!panel.open)toast(e.message)
 }
}

const healthModes={
 metadata:['Metadata','profiles','Read track tags to flag missing or descriptive-only audio.'],
 sample:['Sample','scan','Check tags and decode six 10-second clips. Glitches between clips can slip through.'],
 deep:['Deep','wave','Check tags and decode the entire video and all audio tracks.']
}
const healthDays=[0,1,7,30,90]
const healthRange=n=>!n?'All time':n===1?'Last 24h':'Last '+n+' days'
const healthDuration=s=>s==null?'Waiting for timing data':s<60?Math.ceil(s)+' sec':s<3600?Math.ceil(s/60)+' min':s<86400?Math.floor(s/3600)+'h '+Math.floor(s%3600/60)+'m':Math.floor(s/86400)+'d '+Math.floor(s%86400/3600)+'h'
const healthCount=n=>n.toLocaleString()
function healthDates(p,plan){
 if(!plan.days)return ''
 const parts=[], s=p.dateSources
 if(s)parts.push(healthCount(p.count+p.skipped)+' matched',healthCount(s.discovered)+' first seen',
  healthCount(s.created)+' by creation date',healthCount(s.modified)+' by modification date')
 if(p.unknown)parts.push(healthCount(p.unknown)+' undated '+(plan.include?'included':'excluded'))
 return parts.join(' · ')
}
const healthLimit=p=>p.maxWorkers?'Up to '+p.maxWorkers+(p.maxWorkers===1?' worker':' workers'):''
const healthSummary=p=>[healthModes[p.depth][0],healthLimit(p),p.folder?escapeText(p.folder):'All folders',healthRange(p.days),p.include&&p.days?'Including undated':'',p.skip?'Skip checked':'Repeat all matches'].filter(Boolean).join(' · ')

function healthBanner(d){
 const r=d.run, active=d.active, n=d.allIssues??d.issues
 const pct=r&&r.total?100*r.done/r.total:0
 const participants=d.workers??active
 const running=!d.paused&&(active.length>0||r?.busy)
 const phase=d.paused?'Paused':running?'Running':'Waiting for idle workers'
 const wave=Array.from({length:28},(_,i)=>`<path d="M0 ${48+i*2} C115 ${130-i*2} 168 ${-46+i*4.3} 265 ${50+i*1.4} S386 ${110-i*4.3} 455 ${53-i*.7} S536 ${10+i*3.8} 600 ${50+i}"/>`).join('')
 const last=d.recentRuns?.[0]
 const progress=r?`<div class="st-actions"><b>${healthCount(r.done)} of ${healthCount(r.total)} files checked</b><strong>${pct.toFixed(1)}%</strong></div>
 <div class="meter" role="progressbar" aria-label="Health check" aria-valuenow="${pct.toFixed(1)}"><div style="width:${pct}%"></div></div>`:''
 const workers=participants.map((a,i)=>{
  const rates=a.speeds||[], max=Math.max(1,...rates)
  const points=rates.map((v,j)=>[100*j/(rates.length-1||1),22-20*v/max].join(',')).join(' ')
  return `<div style="--node:${['#61caff','#b8a1ff','#5ee3b8','#ff9877'][i%4]}"><b>${icon('pc',15)} ${escapeText(a.worker)}</b>
  <div class="row">${rates.length?rates.at(-1).toFixed(1)+(r?.plan.depth==='metadata'?' files/min':'×'):'Measuring…'}
  ${rates.length>1?`<svg aria-hidden="true" viewBox="0 0 100 24" preserveAspectRatio="none"><polyline points="${points}" stroke="currentColor" stroke-width="1.6" fill="none"/></svg>`:''}</div>
  <small>${d.paused?'Paused':a.id!=null?studioLabel(catalog[a.id]):r?.plan.depth==='metadata'?'Between files':'Between files · Last recorded speed'}</small></div>`
 }).join('')
 return `<div class="lh-hero">
 <svg class="lh-wave" viewBox="0 0 600 124" preserveAspectRatio="none" aria-hidden="true">${wave}</svg>
 <div class="st-actions"><span class="lh-kicker">${icon('pulse')} ${r?healthModes[r.plan.depth][0]+' check':'Read-only checks'} <span class="lh-status ${running?'on':''}">${r?phase:'Idle'}</span></span>
 ${r?`<div class="st-actions"><button data-hpause>${d.paused?icon('play',14)+' Resume':icon('pause',14)+' Pause'}</button><button data-stop>${icon('stop',14)} Stop</button></div>`:''}</div>
 <h2>${r?escapeText(r.plan.folder.split('/').pop()||'All folders'):last?'Last scan · '+escapeText(last.status):'Ready to check your library'}</h2>
 <p>${r?[healthRange(r.plan.days),r.source,healthLimit(r.plan)||participants.length+(participants.length===1?' worker':' workers'),r.plan.depth==='metadata'?'30s rolling speed':''].filter(Boolean).join(' · '):last?healthSummary(last.plan):'Choose a scan depth and folder below.'} · Transcodes take priority</p>
 ${progress}
 ${studioStats([...(r?[[icon('library',15)+' Remaining',healthCount(d.remaining)],[icon('speed',15)+' Files per hour',d.rate&&running?healthCount(Math.round(d.rate)):'—'],[icon('clock',15)+' Est. time left',d.rate&&running?healthDuration(d.remaining*3600/d.rate):'—']]:[['Indexed',healthCount(d.total)],['Health reports',healthCount(d.checked)],['Last scan',last?healthCount(last.done)+' files':'—']]),[icon('alert',15)+' Needs review',healthCount(n)]])}
 </div>${workers?`<div class="lh-workers">${workers}</div>`:''}
 ${d.upNext?`<div class="lh-next st-actions"><span>Up next · ${healthSummary(d.upNext)}</span><button data-remove>Remove</button></div>`:''}`
}

function healthPlanner(d){
 const folders=d.folders||[]
 return `<div class="card lh-top" data-hbanner>${healthBanner(d)}</div>
 <div class="lh-between st-actions">
 <div class="lh-tabs st-actions">${[['plan','scan','Next scan'],['review','alert','Needs review'],['history','history','Scan history']].map(([id,symbol,name])=>`<button data-htab="${id}" aria-pressed="${id==='plan'}">${icon(symbol,16)} ${name} ${id==='review'?'<b data-hcount>'+d.issues+'</b>':''}</button>`).join('')}</div>
 <button data-htab="schedule" aria-pressed="false">${icon('clock',16)} Schedule checks <b data-hstatus></b></button></div>
 <section class="card st-box lh-plan" data-hview="plan">
 <div data-recurrence hidden>
 <div class="lh-between st-actions"><div><h2>Schedule health checks</h2><p data-hdue></p></div>
 <button role="switch" aria-checked="false" data-switch></button></div>
 <div class="st-actions lh-when"><label>Repeat<select id="hRepeat"><option value="daily">Daily</option><option value="weekly">Every Sunday</option><option value="monthly">First of the month</option></select></label>
 <label>Start time<input id="hAt" type="time" required></label><small>Coordinator time · ${escapeText(d.zone||'')} · The date window moves with each run.</small></div>
 <p>Only indexed files are checked. Schedule a quick library scan in Automation to discover new files.</p></div>
 <div class="lh-modes" role="group" aria-label="Scan depth">${Object.entries(healthModes).map(([key,[name,symbol,body]])=>`<button data-depth="${key}"><span>${icon(symbol,17)} ${name}</span><small>${body}</small></button>`).join('')}</div>
 <div class="lh-fields">
 <label>${icon('folder',16)} Folder<input id="hFolder" list="hFolders" placeholder="All folders" autocomplete="off"><datalist id="hFolders">${folders.map(path=>`<option value="${escapeText(path)}"></option>`).join('')}</datalist></label>
 <div><span>${icon('clock',16)} Added to library</span><div class="lh-dates" role="group" aria-label="Added to library">
 ${[...healthDays,-1].map(n=>`<button data-days="${n}">${n<0?'Custom':n===0||n===1?healthRange(n):n+' days'}</button>`).join('')}
 </div><label id="hCustom" hidden>Within the last <input id="hDays" type="number" min="1" max="3650" value="14" required> days</label></div>
 </div>
 <div class="st-actions lh-limit"><label for="hWorkers">${icon('pc',16)} Max workers</label>
 <input id="hWorkers" type="number" min="1" max="33" step="1" placeholder="All available">
 <small>Includes the coordinator. Leave blank to use all available nodes.</small></div>
 <div class="st-actions"><label><input type="checkbox" id="hSkip">Skip unchanged files checked at this depth or deeper</label><label id="hUndated"><input type="checkbox" id="hInclude">Include files with no usable date</label></div>
 <small>Uses the date Shrinkarr first saw the file, then its creation or modification date if needed.</small>
 <small data-dates></small>
 <small data-compat></small>
 <div class="lh-foot lh-between st-actions"><div role="status"><strong data-estimate></strong><small data-reason></small></div><button class="primary" data-hsubmit></button></div>
 </section>
 <section class="card st-box" data-hview="history" hidden></section>`
}

function healthHistory(d){
 return '<h2>Recent health checks</h2>'+(d.recentRuns?.map(r=>`<div class="lh-history"><div><b>${new Date(r.at).toLocaleString()} · ${r.source} · ${r.status}</b><small>${healthSummary(r.plan)}</small></div>
 <span>${healthCount(r.done)} / ${healthCount(r.total)} files</span><span>${r.flagged} flagged · ${r.failed} incomplete</span><span>${healthDuration(r.seconds)}</span></div>`).join('')||'<p>Completed and stopped scans will appear here.</p>')
}
async function libraryHealth(panel){
 const pending=new Map()
 let findings=new Map()
 async function getTracks(row){
  if(row.tracks)return row.tracks
  const id=row.id
  if(!pending.has(id)){
   pending.set(id,studioAPI('audioTracks',{id}).then(d=>d.tracks).finally(()=>pending.delete(id)))
  }
  row.tracks=await pending.get(id)
  return row.tracks
 }
 // Resolve legacy entries one by one so opening Health doesn't flood a NAS.
 async function fillTracks(rows,seq){
  for(const row of rows){
   if(!row.audioIssue||row.tracks||row.audioIssue==='missing')continue
   if(!panel.isConnected||seq!==generation||view!=='review')return
   const box=panel.querySelector('[data-tracks="'+row.id+'"]')
   if(!box)continue
   try{
    const html=trackTable(await getTracks(row))
    if(box.isConnected&&seq===generation)box.innerHTML=html
   }catch{
    if(box.isConnected&&seq===generation)box.textContent='Could not read tracks. Select Review audio to retry.'
   }
  }
 }
 let offset=0,audioOnly=false,view='plan',info,seqPlan=0,previewTimer,timer,valid=false,fetching=false
 const find=q=>panel.querySelector(q)
 const once={depth:'sample',folder:'',days:7,skip:true,include:false}
 let draft,plan=once,day=7
 function syncSchedule(){
  const c=info.schedule,on=c.enabled
  const status=find('[data-hstatus]')
  status.textContent=info.legacy?'Automation':on?'On':'Off'
  status.classList.toggle('on',on)
  const toggle=find('[data-switch]')
  toggle.setAttribute('aria-checked',String(on))
  toggle.textContent=on?'On · Turn off':'Off · Turn on'
  find('[data-hdue]').textContent=info.legacy?'The existing Automation health rule will be replaced when you save.':
    on?'Next run · '+info.nextRun+' '+info.zone+' · Turning off leaves active checks running.':'Scheduling is off. Save your settings or turn on to save and enable.'
  find('[data-hsubmit]').textContent=view==='schedule'?'Save schedule':info.running?info.upNext?'Update next scan':'Queue next scan':'Start check'
 }
 function preview(){
  const ticket=++seqPlan
  clearTimeout(previewTimer)
  valid=false
  const action=find('[data-hsubmit]'), label=find('[data-estimate]'), reason=find('[data-reason]')
  action.disabled=true
  const custom=day===-1
  find('#hCustom').hidden=!custom
  find('#hUndated').hidden=day===0
  const workers=find('#hWorkers')
  plan.maxWorkers=Number(workers.value)
  plan.days=custom?Number(find('#hDays').value):day
  plan.folder=find('#hFolder').value
  plan.skip=find('#hSkip').checked
  plan.include=find('#hInclude').checked&&day!==0
  for(const b of panel.querySelectorAll('[data-depth]'))b.setAttribute('aria-pressed',String(b.dataset.depth===plan.depth))
  for(const b of panel.querySelectorAll('[data-days]'))b.setAttribute('aria-pressed',String(+b.dataset.days===day))
  find('[data-compat]').textContent=info.needsUpdate&&plan.depth!=='deep'?'Only updated nodes handle Metadata and Sample. '+info.needsUpdate+' older worker(s) can still run Deep checks.':''
  find('[data-dates]').textContent=''
  reason.textContent=''
  if(!workers.validity.valid){label.textContent='Enter 1 to 33 workers or leave blank for all.';return}
  if(custom&&!find('#hDays').validity.valid){label.textContent='Enter 1 to 3,650 whole days.';return}
  if(plan.folder&&!info.folders.includes(plan.folder)){label.textContent='Choose an indexed folder or clear for all folders.';return}
  label.textContent='Counting matching files…'
  previewTimer=setTimeout(async()=>{
   try{
    const p=await studioAPI('healthPlan',{plan})
    if(ticket!==seqPlan||!panel.isConnected)return
    valid=true
    action.disabled=fetching||(!p.count&&view!=='schedule')
    label.textContent=healthCount(p.count)+(p.count===1?' file':' files')+' to check'+(p.estimate?' · ~'+healthDuration(p.estimate):'')
    reason.textContent=(view==='schedule'?'If run now · ':'')+healthCount(p.skipped)+' already checked and skipped'+(p.estimate||!p.count?'':' · Estimate after first run')
    find('[data-dates]').textContent=healthDates(p,plan)
   }catch(e){if(ticket===seqPlan)label.textContent=e.message}
  },160)
 }
 function openView(name){
  if(view==='schedule'){
   draft.at=find('#hAt').value
   draft.repeat=find('#hRepeat').value
  }
  view=name
  for(const b of panel.querySelectorAll('[data-htab]'))b.setAttribute('aria-pressed',String(b.dataset.htab===view))
  for(const el of panel.querySelectorAll('[data-hview]'))el.hidden=el.dataset.hview!==(view==='schedule'?'plan':view)
  if(view==='review')return
  if(view==='history')return
  find('[data-recurrence]').hidden=view!=='schedule'
  if(view==='schedule'){
   draft??={...info.schedule,plan:{...info.schedule.plan}}
   find('#hAt').value=draft.at
   find('#hRepeat').value=draft.repeat
  }
  plan=view==='schedule'?draft.plan:once
  day=healthDays.includes(plan.days)?plan.days:-1
  find('#hFolder').value=plan.folder
  find('#hWorkers').value=plan.maxWorkers||''
  find('#hSkip').checked=plan.skip
  find('#hInclude').checked=plan.include
  if(day===-1)find('#hDays').value=plan.days
  syncSchedule()
  preview()
 }
 async function saveSchedule(toggle){
  const off=toggle&&info.schedule.enabled
  if(!off&&(!valid||!find('#hAt').reportValidity())){
   toast('Check the folder, date window and time first.')
   return
  }
  const schedule=off?{...info.schedule,enabled:false}:{enabled:toggle||info.schedule.enabled,repeat:find('#hRepeat').value,at:find('#hAt').value,plan}
  const data=await studioAPI('healthSchedule',{schedule})
  Object.assign(info,data)
  syncSchedule()
  toast(off?'Health schedule turned off':schedule.enabled?'Health schedule saved · On':'Health schedule saved · Off')
 }
 async function refresh(action='health',extra={}){
  clearTimeout(timer)
  const seq=++generation
  const revision=catalogRev
  const d=await studioAPI(action,{offset,audioOnly,folders:!info||info.rev!==revision,...extra})
  if(!panel.isConnected||seq!==generation)return
  const first=!info,changed=info&&info.running!==d.running,foldersUpdated=!!d.folders
  d.folders??=info?.folders||[]
  d.rev=revision
  info=d
  findings=new Map(d.rows.map(r=>[String(r.id),r]))
  const review=healthReview(d,offset,audioOnly)
  if(first){
   panel.innerHTML=healthPlanner(d)+'<section class="card st-box" data-hview="review" hidden>'+review+'</section>'
   find('.lh-plan').oninput=e=>{if(e.target.id!=='hRepeat'&&e.target.id!=='hAt')preview()}
   openView('plan')
  }else{
   if(foldersUpdated)find('#hFolders').innerHTML=d.folders.map(path=>`<option value="${escapeText(path)}"></option>`).join('')
   find('[data-hbanner]').innerHTML=healthBanner(d)
   find('[data-hcount]').textContent=d.allIssues??d.issues
   if(view==='review'||action!=='health'||changed){
    const reviewPanel=find('[data-hview="review"]')
    if(reviewPanel.lastReview!==review){
     reviewPanel.innerHTML=review
     reviewPanel.lastReview=review
    }
    if(view==='review')fillTracks(d.rows,seq)
   }
   syncSchedule()
   if(changed||foldersUpdated||action!=='health')preview()
  }
  find('[data-hview="history"]').innerHTML=healthHistory(d)
  timer=setTimeout(()=>{if(panel.isConnected&&seq===generation)refresh().catch(e=>toast(e.message))},d.running?2600:15000)
 }
 let generation=0
 panel.onclick=async e=>{
  const btn=e.target.closest('button')
  if(!btn)return
  const d=btn.dataset
  if(d.htab){
   openView(d.htab)
   if(view==='review')refresh().catch(err=>toast(err.message))
   return
  }
  if(d.depth){plan.depth=d.depth;preview();return}
  if(d.days){day=+d.days;preview();if(day===-1)find('#hDays').focus();return}
  if(fetching)return
  fetching=true
  try{
   if('switch'in d||('hsubmit'in d&&view==='schedule')){
    btn.disabled=true
    try{await saveSchedule('switch'in d)}finally{btn.disabled=false}
    return
   }
   if('hsubmit'in d){
    if(!valid)return
    btn.disabled=true
    await refresh(info.running?'queueHealth':'check',{plan})
    return
   }
   if('hpause'in d)return await refresh('pauseHealth',{paused:!info.paused})
   if('remove'in d)return await refresh('removeHealth')
   if(d.recheck){await recheckAudio(d.recheck);return await refresh()}
   if(d.file&&d.index==='audio'){
    const row=findings.get(d.file)
    if(row)reviewAudio(d.file,()=>getTracks(row))
   }else if(d.file){
    const res=await fetch('/api/review',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({health:d.file,index:+d.index})})
    if(res.status===401)return location.reload()
    if(!res.ok)throw Error('Clip unavailable. Check the source file.')
    const url=URL.createObjectURL(await res.blob())
    modal('Review playback',`<video src="${url}" controls autoplay style="width:100%"></video>`)
    dialog.addEventListener('close',()=>URL.revokeObjectURL(url),{once:true})
   }else if(d.request)findReplacement((await studioAPI('healthJob',{id:d.request})).job)
   else{
    if('audio'in d)audioOnly=!audioOnly
    if('guard'in d){
     audioOnly=false
     await studioAPI('audioGuard',{enabled:btn.getAttribute('aria-pressed')!=='true'})
    }
    if('ignore'in d)await studioAPI('ignoreAudio',{id:d.ignore})
    if('restore'in d)await studioAPI('restoreAudio')
    offset='prev'in d?Math.max(0,offset-50):'next'in d?offset+50:0
    await refresh('stop'in d?'cancel':'health')
   }
  }catch(e){
   toast(e.message)
   if(panel.isConnected)refresh().catch(()=>{})
  }finally{
   fetching=false
  }
 }
 await refresh()
 panel.refreshHealth=()=>{if(!fetching)refresh().catch(e=>toast(e.message))}
}

function healthReview(d,offset=0,audioOnly=false){
 return `   <div class="st-audio-rule">
    <div><h3>Descriptive audio</h3><p>Flag missing audio or descriptive-only tracks and hold flagged files out of Automation. English is the preferred language.</p>
    ${d.audioGuard&&d.unprobed?`<p>Rescan the library to read audio tags for ${d.unprobed.toLocaleString()} older entries. Automation skips them until checked.</p>`:''}</div>
    <button data-guard aria-pressed="${d.audioGuard}">${d.audioGuard?'Enabled · Turn off':'Disabled · Turn on'}</button>
   </div>
   <div class="st-actions"><h2>Needs review</h2>
   ${d.audioGuard?`<button data-audio aria-pressed="${audioOnly}">${audioOnly?'Show all findings':'Audio flags · '+d.audioCount}</button>`:''}
   ${d.audioIgnored?`<button data-restore>Restore ignored audio flags (${d.audioIgnored})</button>`:''}</div>
   ${d.rows.map(r=>`<article class="st-issue ${r.audioIssue?audioSeverity(r.audioIssue):''}"><div><strong>${studioLabel(catalog[r.id])}</strong>
   ${r.audioIssue?`<div>${audioBadge(r.audioIssue)}</div><p>${audioReason[r.audioIssue]}</p><p>${escapeText(catalog[r.id]?.path.split('/').pop()||'')}</p>`:''}
   ${r.at?`<p>${escapeText(r.worker)} · ${new Date(r.at).toLocaleString()}</p>`:''}</div>
   ${r.audioIssue?`<div class="st-tracks" data-tracks="${r.id}">${trackTable(r.audioIssue==='missing'?[]:r.tracks)}</div>`:''}
   <div class="st-actions">${r.error?escapeText(r.error):r.windows.map((v,i)=>`<button data-file="${r.id}" data-index="${i}">${icon('play',14)} ${escapeText(v.kind)} · ≈ ${v.start==null?'Time unavailable':clock(v.start)}</button>`).join('')}
   ${r.audioIssue&&r.audioIssue!=='missing'?`<button data-file="${r.id}" data-index="audio">${icon('play',14)} Review audio</button>`:''}
   ${r.audioIssue?`<button data-recheck="${r.id}">${icon('scan',15)} Recheck file</button>`:''}
   ${r.audioIssue?`<button data-ignore="${r.id}">Ignore audio flag</button>`:''}
   ${(r.audioIssue||r.windows.length)&&catalog[r.id]?.path.toLowerCase().endsWith('.mkv')?`<button data-request="${r.id}">Find replacement</button>`:''}</div></article>`).join('')||`<p>${audioOnly?'No audio flags to review.':d.checked?'No warnings in checked files.':'No files checked yet.'}</p>`}
   <div class="st-actions">${offset?'<button data-prev>Previous</button>':''}${offset+50<d.issues?'<button data-next>Next</button>':''}</div>`
}

async function analyticsView(panel){
 const d=await studioAPI('analytics'),o=d.overall
 if(!panel.isConnected)return
 const saved=o.source-o.output
 panel.innerHTML=studioHero(icon('disk')+'  LIFETIME',studioSize(saved)+' smaller',
  `${o.count} completed encodes · ${size(o.source)} → ${size(o.output)} · ${o.source?(100*saved/o.source).toFixed(1):0}% reduction`,
  studioStats([['Estimated net savings',d.unknown?'Unknown':studioSize(d.net)],['Archived originals',size(d.archive)],['Safety copies',size(d.copies)],['Potential savings',size(d.projected)]]))+
  `<section class="card st-box"><div class="st-actions"><h2>Size reduction over time</h2><select aria-label="Period"><option>Cumulative</option><option>Daily</option><option>Weekly</option></select></div>
  <div class="st-chart"></div><p>Based on ${d.tracked} tracked jobs. Clearing History keeps these totals. Net savings subtract archived originals, safety copies and ${size(d.retained)} in originals assumed retained in copy mode. Estimates exclude hard links, filesystem overhead and untracked changes.</p>
  <p>Potential savings use the target bitrate for available files, excluding completed, queued, active and excluded titles.</p></section>
  <div class="grid">${Object.entries({worker:'By worker',encoder:'By encoder',kind:'By media type',title:'Top titles'}).map(([k,name])=>{
   const rows=d.groups[k],peak=Math.max(.001,...rows.map(([,r])=>r.gb))
   return `<section class="card st-box"><h2>${name}</h2>${rows.map(([title,r])=>`<div><div class="st-rank"><b>${escapeText(title)}</b><span>${studioSize(r.gb)}</span></div><progress max="${peak}" value="${Math.max(0,r.gb)}"></progress><small>${r.count} completed · ${clock(r.seconds)} encode time</small></div>`).join('')||'<p>No completed encodes yet.</p>'}</section>`
  }).join('')}</div>`
 const select=panel.querySelector('select')
 select.onchange=()=>{
  const series=new Map()
  let total=0
  for(const [date,value] of Object.entries(d.daily).sort()){
   const monday=new Date(date+'T00:00:00Z')
   monday.setUTCDate(monday.getUTCDate()-(monday.getUTCDay()+6)%7)
   const label=select.value==='Weekly'?monday.toISOString().slice(0,10):date
   total+=value
   series.set(label,select.value==='Cumulative'?total:(series.get(label)||0)+value)
  }
  const bars=Array.from(series).slice(-45),peak=Math.max(.00001,...bars.map(([,gb])=>Math.abs(gb)))
  panel.querySelector('.st-chart').innerHTML=bars.length?`<div class="st-bars">${bars.map(([date,n])=>`<span title="${date} · ${studioSize(n)}" style="height:${Math.max(1,Math.abs(n)*100/peak)}%;${n<0?'background:var(--brand)':''}"></span>`).join('')}</div><div class="st-rank"><small>${bars[0][0]}</small><small>${bars.at(-1)[0]} · ${studioSize(bars.at(-1)[1])}</small></div>`:'<p>Your first completed encode will appear here.</p>'
 }
 select.onchange()
}

async function automationView(panel){
 const {config:c,status}=await studioAPI('config')
 if(!panel.isConnected)return
 const folders=[...new Set([c.folder,...state.recent,state.localFolder].filter(Boolean))]
 const choice=(k,name,values)=>`<label>${name}<select name="${k}">${values.map(([v,label])=>`<option value="${escapeText(v)}" ${v===c[k]?'selected':''}>${escapeText(label)}</option>`).join('')}</select></label>`
 const toggle=(k,label)=>`<label><input name="${k}" type="checkbox" ${c[k]?'checked':''}>${label}</label>`
 const hours=Array.from({length:24},(_,i)=>[i,clock(i*3600).slice(0,5)])
 panel.innerHTML=studioHero(icon('clock')+'  DAILY SCHEDULE',c.enabled?'Automation is on':'Automation is off',
 'Run once per window in coordinator time. Overnight windows are supported. Jobs already encoding can finish after the window closes.',
 `<div class="st-actions">${toggle('enabled','Enable automation')}<p>${escapeText(status)}</p></div>`)+
 `<section class="card st-box"><h2>Window & actions</h2><div class="st-fields">${choice('folder','Scanned folder',folders.map(v=>[v,v]))}${choice('begin','From',hours)}${choice('end','Until',hours)}</div>
 <div class="st-options">${toggle('scan','Quick scan this folder')+(c.health?toggle('health','Legacy health checks across the library'):'<input hidden name="health" type="checkbox">')+toggle('enqueue','Queue matching files')+toggle('start','Start copies automatically')}</div>
 <p><a href="#library-health">Schedule checks in Library Health →</a></p>
 <p>Auto-start requires separate copies and an empty queue. Archive & replace and Sonarr or Radarr downloads always require your approval.</p></section>
 <section class="card st-box"><h2>Queue rules</h2><div class="st-fields">${choice('kind','Media type',[['All','All titles'],['TV','Shows'],['Movie','Movies']])}
 ${choice('height','Minimum source',[[0,'Any resolution'],[720,'720p'],[1080,'1080p'],[2160,'2160p']])}
 ${choice('profile','Encoding profile',[[-1,'Library defaults'],...state.profiles.map((p,i)=>[i,p.name])])}
 ${num('Minimum bitrate (kbps)','bitrate',c.bitrate,0,1000000)}
 ${num('Minimum age (hours)','age',c.age,0,87600)}
 ${num('Minimum estimated savings (%)','savings',c.savings,0,100)}</div>
 <p>Manual profile selections take priority. Preview uses the current index and never starts a scan or changes the queue.</p>
 <div class="st-actions"><button class="primary" data-save>Save schedule</button><button data-dry>Preview matches</button></div><div role="status" id="dryResults"></div></section>`
 panel.onclick=async e=>{
  const btn=e.target.closest('button')
  if(!btn)return
  const out=panel.querySelector('#dryResults')
  try{
   const config={}
   for(const el of panel.querySelectorAll('[name]')){
    if(!el.reportValidity())return
    config[el.name]=el.type==='checkbox'?el.checked:typeof c[el.name]==='number'?+el.value:el.value
   }
   if('save'in btn.dataset){
    await studioAPI('save',{config})
    toast('Schedule saved')
    await automationView(panel)
   }else{
    const r=await studioAPI('dry',{config})
    out.innerHTML=`<h2>${r.count} ${r.count===1?'match':'matches'} · ${size(r.gb)} estimated savings</h2>${r.rows.map(row=>`<p>${studioLabel(catalog[row.id])} · ${escapeText(state.profiles[row.index].name)} · ${size(row.gb)}</p>`).join('')}${r.count>100?'<p>Showing the first 100 matches.</p>':''}`
   }
  }catch(err){out.textContent=err.message}
 }
}
