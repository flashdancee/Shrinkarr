'use strict'
let setupSeen=false
function setupPanel(){
 return `<section class="card block admin-panel">
 <div class="row"><h2>Administration</h2><a href="/license" target="_blank" rel="noopener">GPLv3</a></div>
 <div class="admin-grid">
 <div><h3>${icon('settings')} Setup & access</h3>
 <p>Review the library defaults or update the local administrator password.</p>
 <div class="row">${button('setup','Setup wizard','','primary')}${button('password','Change password')}${button('logout','Sign out','','plain')}</div></div>
 <div><h3>${icon('disk')} Configuration backup</h3>
 <p>Includes profiles, defaults, filters, encoding, artwork and cleanup preferences. Credentials, connections, paths, workers, jobs and media stay on this host.</p>
 <div class="row"><a class="backup-link" href="/api/backup" download>${icon('down',16)} Download backup</a>
 ${button('restore','Restore backup')}<input id="configFile" type="file" accept=".json,application/json" hidden></div></div>
 </div></section>`
}
function openSetup(step=1,draft={...state.defaults,threshold:state.threshold}){
 setupSeen=true
 const profiles=kind=>state.profiles.map((p,i)=>`<option value="${i}" ${draft[kind]===i?'selected':''} ${!compatible(p.encoder)&&i!==draft[kind]?'disabled':''}>${escapeText(p.name)} · ${encoderNames[p.encoder]}</option>`).join('')
 const pages=[
  `<h2>Choose where to start</h2><p>Check your encoders, choose profiles, then browse for a media folder. You can run this wizard again in Settings.</p>
  <div class="setup-info"><strong>${icon('pc')} Available encoders</strong><p>${Object.entries(encoderNames).filter(([k])=>compatible(k)).map(([,n])=>n).join(' · ')}</p></div>
  <div class="setup-info"><strong>${icon('folder')} ${state.destination.mode==='copy'?'Separate copies':'Archive & replace'}</strong><p>${escapeText(state.destination.mode==='copy'?state.destination.output:state.destination.archive)}</p></div>
  <p>Review the destination in Queue before encoding. Setup leaves it unchanged.</p>`,
  `<h2>Library defaults</h2><label>Movies<select name="Movie">${profiles('Movie')}</select></label>
  <label>Shows<select name="TV">${profiles('TV')}</select></label>
  ${num('Minimum library bitrate (kbps)','threshold',draft.threshold,0,1000000,100)}
  <p>Lower-bitrate titles stay hidden. Queued titles and manual profile choices keep their assignments. Adjust encoders and targets in Profiles.</p>`,
  `<h2>Ready to scan</h2><div class="setup-info"><p>Movies · ${escapeText(state.profiles[draft.Movie].name)}<br>Shows · ${escapeText(state.profiles[draft.TV].name)}<br>Minimum bitrate · ${draft.threshold/1000} Mbps</p></div>
  <p>Choose a folder on the coordinator. In Docker, look for the mounted folder, usually /media. You’ll confirm the folder before scanning.</p>
  <label class="setup-choice"><input type="checkbox" name="browse" ${scanInfo.running?'disabled':'checked'}> Open Browse & scan after saving</label>`
 ]
 modal('Shrinkarr setup',`<div class="setup-progress">Step ${step} of 3 <span style="--done:${step*100/3}%"></span></div>
 ${pages[step-1]}<div class="buttons">${step>1?button('setupBack','Back'):button('setupSkip','Skip setup','','plain')}
 <button class="primary">${step===3?'Save & finish':'Next'}</button></div>`,'wizard')
 const f=dialog.querySelector('form')
 f.stepNumber=step
 f.draft=draft
}
function submitSetup(f,data){
 if(f.stepNumber===2)f.draft={Movie:+data.Movie,TV:+data.TV,threshold:+data.threshold}
 if(f.stepNumber<3)return openSetup(f.stepNumber+1,f.draft)
 const {Movie,TV,threshold}=f.draft
 dialog.close()
 command('finishSetup','Setup saved',()=>{if(data.browse)pickFolder()},{defaults:{Movie,TV},threshold})
}
function passwordDialog(){
 modal('Change password',`<label>Current password<input type="password" autocomplete="current-password" name="password" required></label>
 <label>New password · 4 or more characters<input type="password" name="newPassword" autocomplete="new-password" required minlength="4" maxlength="256"></label>
 <label>Confirm password<input type="password" name="confirm" autocomplete="new-password" required></label>
 <p>Other browsers will be signed out. Workers stay connected.</p>
 <div class="error" role="alert"></div>`,'changePassword','Save password')
 dialog.querySelector('form').method='post'
}
async function account(action,data={}){
 const error=dialog.querySelector('[role=alert]')
 try{
  if(action==='change'&&data.newPassword!==data.confirm)throw Error('Passwords do not match.')
  const res=await fetch('/api/session',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,...data})})
  if(!res.ok){
   let msg=`Server returned HTTP ${res.status}`
   try{msg=(await res.json()).error||msg}catch{}
   throw Error(msg)
  }
  if(action==='logout')return location.reload()
  dialog.close()
  toast('Password changed')
 }catch(e){if(error&&dialog.open)error.textContent=e.message;else toast(e.message)}
}
async function reviewBackup(input){
 const file=input.files[0]
 if(!file)return
 input.value=''
 try{
  if(file.size>262144)throw Error()
  const config=JSON.parse(await file.text())
  const {settings:s,artwork:a}=config
  if(config.format!=='shrinkarr-config'||config.version!==1||!Array.isArray(s.profiles))throw Error()
  const name=k=>escapeText(s.profiles[s.defaults[k]].name)
  modal('Restore configuration?',`<p>${escapeText(file.name)} · ${s.profiles.length} profiles</p>
  <div class="setup-info"><p>Movies · ${name('Movie')}<br>Shows · ${name('TV')}<br>Minimum bitrate · ${Number(s.threshold)/1000} Mbps<br>Artwork · ${escapeText(a.sources.join(', '))} · ${Number(a.limitMB)} MB<br>Temporary file cleanup · ${Number(config.cleanupHours)?Number(config.cleanupHours)+' hours':'Off'}</p></div>
  <p>Replaces profiles, library filters, encoding, artwork and cleanup preferences. Smaller limits may remove cached images and old temporary files. Requires an empty, idle queue.</p>
  <a href="/api/backup" download>Download current settings first</a>`,'restoreConfig','Restore','',true)
  const f=dialog.querySelector('form')
  f.config=config
  f.dataset.rev=rev
 }catch{toast('Choose a Shrinkarr configuration JSON backup (version 1).')}
}
