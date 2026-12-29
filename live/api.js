let connections={}
// The server owns all job and library state. Layout and sorting are browser preferences.
let hardware={},scanInfo={}
let state,catalog={},catalogRev='',jellyfin={},rev='',busy=false,serial=0
const escapeText=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;').replaceAll("'",'&#39;')
async function readJSON(response){
 if(response.status===401){location.reload();throw Error('Sign in to continue.')}
 const text=await response.text()
 let data=null
 try{data=text?JSON.parse(text):null}catch{}
 if(!response.ok)throw Error(data?.error||`Server returned HTTP ${response.status}`)
 if(data===null)throw Error('Invalid server response.')
 return data
}
function profileId(id){
 return state.choices[id] ?? state.saved[catalog[id].scope]?.index ?? state.defaults[catalog[id].type]
}
function plan(id){
 const index=profileId(id), profile=state.profiles[index],saved=state.saved[catalog[id].scope]
 return {...profile,...(saved?.index===index?saved.range:{}),...state.ranges[id]}
}
const highProfile=p=>p.base==null?p.name.startsWith('High'):p.base>=2
function outputSize(id,p){
 const audio=highProfile(p)?p.audio:0
 return ((p.min+p.max)/2+audio)*catalog[id].min*60/8e6
}
function accept(data){
 hardware=data.hardware||{}
 scanInfo=data.scanInfo||{}
 if(data.connections)connections=data.connections
 if(data.jellyfin)jellyfin=data.jellyfin
 if(data.items){
  catalogRev=data.catalogRev
  catalog=data.items
 }
 if(data.settings){
  state={...data.settings,setupDone:data.setupDone,destination:data.destination,destinationDefaults:data.destinationDefaults,localFolder:data.localFolder,defaultFolder:data.defaultFolder,recent:data.recent,preview:data.preview,history:data.history,overall:data.overall,lastRun:data.lastRun,scanned:data.scanned,errors:data.errors,
         retryable:data.retryable||[],collapsed:localStorage.getItem('lab.sidebar')==='1'}
 }
 // Switch to the requested folder only when its results enter the catalog.
 if(pendingSource&&!scanInfo.running){
  if(data.items&&scanInfo.folder===pendingSource&&state.recent[0]===pendingSource)mediaSource=pendingSource
  pendingSource=''
 }
 state.checkingPlayback=data.checkingPlayback
 state.pool=data.pool
 state.starting=data.starting
 state.samplingWait=data.samplingWait||0
 state.running=data.running
 state.queuePause=data.queuePause||''
 state.others=data.others||[]
 state.active=data.active
 state.metrics=data.metrics
 state.eventsVersion=data.eventsVersion
 rev=data.rev
}
async function command(action,message,after,extra={}){
 if(busy)return
 busy=true
 serial++
 document.body.classList.add('busy')
 try{
  const {queue,keep,choices,ranges,saved,profiles,defaults,auto,threshold,codecFilter,resolutionFilter,minSavings,tune}=state
  const settings={queue,keep,choices,ranges,saved,profiles,defaults,auto,threshold,codecFilter,resolutionFilter,minSavings,tune}
  const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({action,rev,catalogRev,...extra,settings:action==='save'?settings:undefined})})
  const data=await readJSON(response)
  if(action==='scanFolder')pendingSource=data.scanInfo.folder
  accept(data)
  if((action==='pauseScan'||action==='resumeScan')&&scanInfo.running)refreshScan()
  else render()
  if(message)toast(message)
  after?.()
 }catch(err){
  rev=''
  toast('Could not apply change. '+err.message)
 }finally{
  busy=false
  document.body.classList.remove('busy')
  if(!rev)poll()
 }
}
async function poll(){
 if(busy)return
 const ticket=++serial
 try{
  const response=await fetch('/api/state?rev='+rev+'&catalog='+catalogRev,{cache:'no-store'})
  const data=await readJSON(response)
  if(ticket!==serial||busy)return
  const modeChanged=state?.active&&!!state.pool?.workers.length!==!!data.pool?.workers.length
  const changed=modeChanged||data.rev!==rev||data.scanInfo.running!==scanInfo.running
  const finished=state?.active&&!data.active
  accept(data)
  refreshWorkers()
  refreshArtUsage()
  document.body.classList.remove('offline')
  if(changed){
   if(finished)toast(state.preview?'Comparison ready':(state.history[0]?.status||'Finished')+' · See History for details')
   if(page()!=='Settings'||!$('header h1'))render()
   if(state.setupDone===false&&!setupSeen&&!dialog.open)openSetup()
  }else{
   progress()
   refreshScan()
  }
 }catch(e){
  if(ticket!==serial)return
  document.body.classList.add('offline')
  if(!state)$('#page').textContent='Waiting for the encoder…'
  console.warn(e)
 }
}
