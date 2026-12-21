'use strict'

async function studioAPI(action,fields={}){
 const response=await fetch('/api/studio',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,...fields})})
 const data=await response.json()
 if(!response.ok)throw Error(data.error||'Request failed')
 return data
}

function studioView(name){
 const root=$('#page')
 if(root.firstElementChild?.dataset.studio===name&&name==='Automation')return
 root.innerHTML=`<div class="studio" data-studio="${name}"><p>Loading…</p></div>`
 const panel=root.firstElementChild
 const views={'Quality Lab':qualityLab,'Library Health':libraryHealth,Automation:automationView,Analytics:analyticsView}
 views[name](panel).catch(e=>panel.textContent=e.message)
}

const studioLabel=m=>m?m.title+' · '+m.subtitle:'Unavailable'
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
  const matches=files.filter(m=>(studioLabel(m)+' '+m.path).toLowerCase().includes(search.value.toLowerCase()))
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
   if(!panel.isConnected||seq!==generation)return
   const box=panel.querySelector('[data-tracks="'+row.id+'"]')
   try{box.innerHTML=trackTable(await getTracks(row))}
   catch{box.textContent='Could not read tracks. Select Review audio to retry.'}
  }
 }
 let offset=0,audioOnly=false
 async function refresh(action='health',full=false){
  const seq=++generation
  const d=await studioAPI(action,{offset,full,audioOnly})
  if(!panel.isConnected||seq!==generation)return
  findings=new Map(d.rows.map(r=>[String(r.id),r]))
  panel.innerHTML=studioHero(icon('pulse')+'  READ-ONLY SCAN',d.running?d.active.length?'Checking playback':'Waiting for idle encoders':'Library health',
   'Decode video and audio without changing your files. Normal queue jobs take priority. Unchanged files are skipped unless you run a full check.',
   studioStats([['Indexed',d.total],['Playback checked',d.checked],['Needs review',d.issues],['Remaining',d.remaining]]))+
   `<section class="card st-box"><div class="st-actions">${d.running?'<button data-stop>Stop checks</button>':'<button class="primary" data-check>Check new & changed</button><button data-all>Full check</button>'}
   <a href="#automation">Schedule checks →</a></div>
   ${d.active.map(r=>`<p>${escapeText(r.worker)} · ${studioLabel(catalog[r.id])}</p>`).join('')}
   <div class="st-audio-rule">
    <div><h3>Descriptive audio</h3><p>Flag missing audio or descriptive-only tracks and hold flagged files out of Automation. English is the preferred language.</p>
    ${d.audioGuard&&d.unprobed?`<p>Rescan the library to read audio tags for ${d.unprobed.toLocaleString()} older entries. Automation skips them until checked.</p>`:''}</div>
    <button data-guard aria-pressed="${d.audioGuard}">${d.audioGuard?'Enabled · Turn off':'Disabled · Turn on'}</button>
   </div>
   <div class="st-actions"><h2>Needs review</h2>
   ${d.audioGuard?`<button data-audio aria-pressed="${audioOnly}">${audioOnly?'Show all findings':'Audio flags · '+d.audioCount}</button>`:''}
   ${d.audioIgnored?`<button data-restore>Restore ignored audio flags (${d.audioIgnored})</button>`:''}</div>
   ${d.rows.map(r=>`<article class="st-issue ${r.audioIssue?audioSeverity(r.audioIssue):''}"><div><strong>${studioLabel(catalog[r.id])}</strong>
   ${r.audioIssue?`<div>${audioBadge(r.audioIssue)}</div><p>${audioReason[r.audioIssue]}</p><p>${escapeText(catalog[r.id].path.split('/').pop())}</p>`:''}
   ${r.at?`<p>${escapeText(r.worker)} · ${new Date(r.at).toLocaleString()}</p>`:''}</div>
   ${r.audioIssue?`<div class="st-tracks" data-tracks="${r.id}">${trackTable(r.audioIssue==='missing'?[]:r.tracks)}</div>`:''}
   <div class="st-actions">${r.error?escapeText(r.error):r.windows.map((v,i)=>`<button data-file="${r.id}" data-index="${i}">${icon('play',14)} ${escapeText(v.kind)} · ≈ ${clock(v.start||0)}</button>`).join('')}
   ${r.audioIssue&&r.audioIssue!=='missing'?`<button data-file="${r.id}" data-index="audio">${icon('play',14)} Review audio</button>`:''}
   ${r.audioIssue?`<button data-recheck="${r.id}">${icon('scan',15)} Recheck file</button>`:''}
   ${r.audioIssue?`<button data-ignore="${r.id}">Ignore audio flag</button>`:''}
   ${(r.audioIssue||r.windows.length)&&catalog[r.id]?.path.toLowerCase().endsWith('.mkv')?`<button data-request="${r.id}">Find replacement</button>`:''}</div></article>`).join('')||`<p>${audioOnly?'No audio flags to review.':d.checked?'No warnings in checked files.':'No files checked yet.'}</p>`}
   <div class="st-actions">${offset?'<button data-prev>Previous</button>':''}${offset+50<d.issues?'<button data-next>Next</button>':''}</div></section>`
  fillTracks(d.rows,seq)
  if(d.running)setTimeout(()=>{if(panel.isConnected&&seq===generation)refresh().catch(e=>toast(e.message))},2200)
 }
 let generation=0
 panel.onclick=async e=>{
  const btn=e.target.closest('button')
  if(!btn)return
  const d=btn.dataset
  try{
   if(d.recheck)return recheckAudio(d.recheck)
   if(d.file&&d.index==='audio'){
    const row=findings.get(d.file)
    reviewAudio(d.file,()=>getTracks(row))
   }else if(d.file){
    const res=await fetch('/api/review',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({health:d.file,index:+d.index})})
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
    await refresh('stop'in d?'cancel':'check'in d||'all'in d?'check':'health','all'in d)
   }
  }catch(e){toast(e.message)}
 }
 await refresh()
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
 <div class="st-options">${toggle('scan','Quick scan this folder')+toggle('health','Check new & changed files across the library')+toggle('enqueue','Queue matching files')+toggle('start','Start copies automatically')}</div>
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
