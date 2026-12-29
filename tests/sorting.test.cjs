const {test}=require('node:test')
const assert=require('node:assert/strict')
const fs=require('node:fs')
const path=require('node:path')
const vm=require('node:vm')

function load(storage=new Map()){
 const element={focus(){}}
 const context=vm.createContext({
  location:{hash:'#library'},
  window:{addEventListener(){}},
  document:{querySelector:()=>element,addEventListener(){}},
  localStorage:{getItem:k=>storage.get(k),setItem:(k,v)=>storage.set(k,v)},
  setInterval(){}, fetch:()=>new Promise(()=>{})
 })
 const run=code=>vm.runInContext(code,context)
 for(const file of ['icons','api','app'])run(fs.readFileSync(path.join(__dirname,'../live/'+file+'.js'),'utf8'))
 run(`
  state={defaults:{TV:0,Movie:1},tune:true,ranges:{},profiles:[{name:'Standard TV',min:800,max:1100},{name:'High TV',min:1400,max:1800,audio:320}],choices:{2:1},saved:{},queue:[],keep:[],threshold:0}
  catalog=[
   ['Show','S01E10',800,1.3,1943],
   ['Show','S01E02',1080,.94,1901],
   ['Africa','S19E06',1080,33.5,39241]
  ].map(([title,subtitle,height,size,kbps],id)=>({id,title,subtitle,width:1920,height,size,kbps,
    min:id===0?120:30,path:String(id),available:true,type:'TV',scope:'1',codec:'HEVC',hdr:false}))
 `)
 return run
}

test('worker build differences are distinct from protocol update warnings',()=>{
 const run=load()
 run("state.pool={version:2,software:'0.6.10',revision:'a'.repeat(40)}")
 assert.match(run("workerVersion({id:'w'})"),/Awaiting version/)
 assert.match(run("workerVersion({id:'w',version:2})"),/Version not reported/)
 assert.match(run("workerVersion({id:'w',version:2,software:'0.6.9'})"),/Older release · Compatible/)
 assert.match(run("workerVersion({id:'w',version:2,software:'0.6.10',revision:'b'.repeat(40)})"),/Different build · Compatible/)
 assert.match(run("workerVersion({id:'w',version:1})"),/Update worker/)
 assert.match(run("workerVersion({id:'w',version:3})"),/Update coordinator/)
})
test('defaults refresh the library while one-time and remembered choices take precedence',()=>{
 const run=load()
 run("catalog[1].type='Movie';catalog[1].scope='movie';state.defaults={TV:1,Movie:0}")
 assert.equal(run("catalog.map(m=>profileId(m.id)).join()"),'1,0,1')
 assert.equal(run('plan(0).min'),1400)
 assert.match(run('profileDefaults(1)'),/Standard for shows/)
 run("state.saved['1']={index:0,range:{min:930}}")
 assert.equal(run('plan(0).min'),930)
 assert.equal(run('plan(2).min'),1400)
 assert.equal(run('plan(1).min'),800)
})
test('first click, reverse order and natural title ties',()=>{
 const run=load()
 for(const [column,first,reverse] of [
  ['Bitrate','201','102'],['Size','201','102'],['Savings','210','012'],['Source','210','021'],
  ['Profile','210','102'],['Title','210','012']
 ]){
  run(`sortBy('${column}',nextDirection('${column}'))`)
  assert.equal(run("visible().map(m=>m.id).join('')"),first,column)
  run(`sortBy('${column}',nextDirection('${column}'))`)
  assert.equal(run("visible().map(m=>m.id).join('')"),reverse,column)
 }
})
test('sorting keeps checked files and existing queue, and survives navigation and reload',()=>{
 const storage=new Map()
 const run=load(storage)
 run("selected.add(1);state.queue=[2];sortBy('Bitrate','descending')")
 assert.equal(run("selectedIds().join()"),'1')
 assert.equal(run("state.queue.join()"),'2')
 assert.equal(run("clearFilters();order+':'+direction"),'Bitrate:descending')
 assert.equal(load(storage)("order+':'+direction"),'Bitrate:descending')
})

test('20,000 episodes, peak bitrate, paging, filtered series selection and individual movies',()=>{
 const run=load()
 run(`
  catalog=Array.from({length:20000},(_,id)=>({
   ...catalog[0],id,scope:String(Math.floor(id/100)),title:'Series '+Math.floor(id/100),
   subtitle:'S01E'+(1+id%100),path:String(id),kbps:id+1,size:1
  }))
  catalog.push({...catalog[0],id:20000,type:'Movie',title:'Movie',subtitle:'Movie'})
  order='Bitrate';direction='descending'
 `)
 const t=performance.now()
 assert.equal(run("groups().list.length"),201)
 assert.equal(run("currentGroups()[0].peak.kbps"),20000)
 assert.equal(run("currentGroups()[0].size"),100)
 assert.equal(run("currentGroups().length"),50)
 assert.equal(run("libraryRows().includes('Candidates</h2><span class=\"count\">'+(20001).toLocaleString()+' files</span>')"),true)
 assert.equal(run("libraryRows().includes('file-count')"),false)
 assert.equal(run("libraryRows().split('data-group=').length-1"),50)
 assert.equal(run("libraryRows().includes('data-select=')"),false)
 console.log('20k files grouped and first page rendered to HTML in',Math.round(performance.now()-t),'ms')
 assert.equal(run("expanded.set('199',true);libraryRows().split('data-select=').length-1"),50)
 assert.equal(run("episodePage.set('199',1);libraryRows().includes('data-select=\"19900\"')"),true)
 assert.equal(run("groups().map.get('199').files.forEach(m=>selected.add(m.id));selectedIds().length"),100)
 assert.equal(run("query='S01E99';resetPages();selectedIds().length"),1)
 assert.equal(run("currentGroups()[0].files.length"),1)
 assert.equal(run("isOpen(currentGroups()[0])"),true)
 assert.equal(run("query='Movie';libraryRows().includes('data-select=\"20000\"')"),true)
 assert.match(run('libraryRows()'),/Candidates<\/h2><span class="count">1 file<\/span>/)
})

test('folder filter omits shortcuts and pending scans until a successful catalog update',()=>{
 const run=load()
 run(`Object.assign(state,{recent:[],defaultFolder:'/configured',localFolder:'/local'})
      catalog[2].root='/older'
      catalog[2].available=false`)
 assert.equal(run("scannedFolders().join()"),'/local')
 run("pendingSource='/configured';accept({scanInfo:{running:true,folder:pendingSource}})")
 assert.equal(run("scannedFolders().join()"),'/local')
 run("accept({scanInfo:{running:false,folder:pendingSource}})")
 assert.equal(run("mediaSource+pendingSource"),'')
 run(`pendingSource='/configured'
      state.recent=[pendingSource]
      catalog[2].available=true
      accept({items:catalog,scanInfo:{running:false,folder:pendingSource}})`)
 assert.equal(run('mediaSource'),'/configured')
 assert.equal(run('scannedFolders().join()'),'/configured,/local,/older')
})

test('dashboard formats worker byte counts in decimal MB and GB',()=>{
 const run=load()
 run('const progressSample={id:0,profile:state.profiles[0],elapsed:30,pct:25}')
 for(const [bytes,display] of [[871600000,'872 MB'],[1540000000,'1.54 GB']]){
  assert.ok(run(`detailGrid({...progressSample,bytes:${bytes}})`).includes('Written</small><strong>'+display+'</strong>'))
 }
})

test('minimum bitrate applies per file before grouping, totals and bulk selection',()=>{
 const run=load()
 run(`
  catalog[0].kbps=2999
  catalog[1].kbps=3000
  catalog[2].scope='second'
  catalog[2].kbps=2000
  catalog.push({...catalog[0],id:3,type:'Movie',kbps:3500})
  catalog.push({...catalog[0],id:4,type:'Movie',kbps:1300})
  state.queue=[4]
  selected.add(0);selected.add(1);selected.add(2)
  groupPage=7;episodePage.set('1',2)
  update=()=>{}
 `)
 assert.equal(run('groups().list.length'),3)
 run('setCandidateFilters({threshold:3000})')
 assert.equal(run('groups().list.length'),2)
 assert.equal(run('groups().below'),2)
 assert.equal(run('groups().map.get("1").size'),.94)
 assert.equal(run('selectedIds().join()'),'1')
 assert.equal(run('groupPage+episodePage.size'),0)
 assert.equal(run("filter='TV';groups().files.length"),1)
 assert.equal(run("query='S01E10';groups().below"),1)
 assert.equal(run('groups().files.length'),0)
 assert.equal(run('clearFilters();groups().below'),2)
 assert.equal(run('setCandidateFilters({threshold:0});groups().files.length'),4)
 assert.equal(run('state.queue.join()'),'4')
})

test('codec, source resolution and bitrate combine across episodes, selections and reloads',()=>{
 const run=load()
 run(`
  catalog=[
   [1920,800,'HEVC',3000],[1280,544,'HEVC',4000],[1920,1080,'H.264',3500],
   [3840,1600,'HEVC',6000],[1918,802,'HEVC',2999],[1440,1080,'HEVC',3200],
   [960,540,'HEVC',5000],[2560,1440,'HEVC',5000]
  ].map(([width,height,codec,kbps],id)=>({...catalog[0],id,width,height,codec,kbps,size:1}))
  update=()=>{}
  catalog.forEach(m=>selected.add(m.id))
  setCandidateFilters({threshold:3000,codecFilter:'HEVC',resolutionFilter:'1080'})
 `)
 assert.equal(run('groups().files.map(m=>m.id).join()'),'0,5')
 assert.equal(run('groups().below'),1)
 assert.equal(run('groups().list[0].size'),2)
 assert.equal(run('selectedIds().join()'),'0,5')
 assert.equal(run("setCandidateFilters({resolutionFilter:'1080+'});groups().files.length"),4)
 assert.equal(run("setCandidateFilters({resolutionFilter:'2160'});groups().files[0].id"),3)
 assert.equal(run("setCandidateFilters({resolutionFilter:'720'});groups().files[0].id"),1)
 assert.equal(run("setCandidateFilters({resolutionFilter:'sd'});groups().files[0].id"),6)
 assert.equal(run("setCandidateFilters({resolutionFilter:'720+',codecFilter:'H.264'});groups().files[0].id"),2)
 assert.equal(run("clearFilters();location.hash='#dashboard';groups().files.length"),1)
 assert.equal(run("setCandidateFilters({codecFilter:'',resolutionFilter:''});groups().files.length"),7)
})

test('cluster averages give each online node equal weight and skip unavailable samples',()=>{
 const run=load()
 const usage=()=>JSON.parse(run('JSON.stringify(resourceSummary())'))
 run("state.metrics={cpu:20,ram:6,cores:4};state.pool={workers:[]}")
 assert.deepEqual(usage(),{total:1,online:1,cpu:20,ram:6})
 run("state.pool.workers=[{online:true,cpu:63,ram:12,cores:8},{online:false,cpu:99,ram:99}]")
 assert.deepEqual(usage(),{total:3,online:2,cpu:42,ram:9})
 run("state.pool.workers[0].ram=null;state.metrics.cpu=null")
 assert.deepEqual(usage(),{total:3,online:2,cpu:63,ram:6})
 run("state.pool.workers[0].online=false")
 assert.deepEqual(usage(),{total:3,online:1,cpu:null,ram:6})
})

test('cluster throughput counts only full encodes on responsive nodes',()=>{
 const run=load()
 run(`
  const job={stage:'Encoding',average:118.13}
  const node={online:true,job}
 `)
 assert.equal(run('encodingRate(node)'),118.13)
 for(const change of ["stage:'Sampling round 1'","stage:'Receiving encode'","stage:'Verifying'","paused:true","cancelled:true","publication:{}","preview:true","average:undefined"]){
  assert.equal(run('encodingRate({...node,job:{...job,'+change+'}})'),0,change)
 }
 assert.equal(run('encodingRate({...node,online:false})'),0)
 assert.equal(run('encodingRate({online:true})'),0)
})
test('cluster estimates use the slowest finish after assigning waiting work to compatible nodes',()=>{
 const run=load()
 run(`
  Object.assign(state,{auto:true,running:true,localFolder:'/media',pool:{root:'/media'}})
  catalog.forEach(m=>{m.min=10;m.fps=24})
  state.profiles.forEach(p=>p.encoder='qsv')
  const lane=(id,pct,average)=>({id:id?'remote':'',enabled:true,online:true,job:{id,pct,stage:'Encoding',average,profile:{encoder:'qsv'}}})
  const nodes=[lane(0,50,120),lane(1,25,100)]
 `)
 assert.equal(run('clusterEta(nodes)'),108)
 assert.equal(run('state.queue=[2];clusterEta(nodes)'),180)
 assert.equal(run('nodes[0].enabled=false;clusterEta(nodes)'),252)
 assert.equal(run("catalog[2].root='/elsewhere';clusterEta(nodes)"),null)
 assert.equal(run("nodes[0].enabled=true;state.profiles[1].encoder='nvenc';clusterEta(nodes)"),null)
 assert.equal(run('state.queue=[];nodes[1].job.paused=true;clusterEta(nodes)'),null)
})

test('scan banner waits for a total and keeps discovery, errors and elapsed time distinct',()=>{
 const run=load()
 run("scanInfo={running:true,message:'Scanning',folder:'/media/shows',phase:'counting',discovered:123,elapsed:14,errors:0}")
 assert.match(run('scanDetails().numbers'),/123.*files found/)
 assert.doesNotMatch(run('scanDetails().numbers'),/%/)
 assert.doesNotMatch(run('scanDetails().facts'),/min left|files\/s/)
 assert.equal(run("filter='Movie';scanMediaTab(scanInfo)"),'TV')
 assert.equal(run("scanMediaTab({...scanInfo,mediaType:'Movie'})"),'Movie')
 assert.equal(run("scanMediaTab({...scanInfo,running:false})"),'')
 assert.equal(run("scanInfo.latest={title:'Test',subtitle:'S01E02',type:'TV'};scanDetails().subtitle"),'Just found · S01E02')
 assert.equal(run("scanMediaTab({...scanInfo,folder:'/media/mixed'})"),'TV')
 run("Object.assign(scanInfo,{phase:'checking',checked:5903,total:12480,rate:14.2,remaining:467,errors:2,latest:{title:'Blue Ridge',subtitle:'S19E06'}})")
 assert.equal(run('scanDetails().title'),'Blue Ridge')
 assert.match(run('scanDetails().numbers'),/47.3%/)
 assert.match(run('scanDetails().facts'),/14.2 files\/s.*2 unreadable.*~8 min left/)
 assert.doesNotMatch(run('scanInfo.paused=true;scanDetails().facts'),/min left|files\/s/)
})

test('source confirmation keeps playback warnings visible and separate from completion',()=>{
 const run=load()
 run(`state.history=[{job:'a',id:0,status:'Completed',detail:'x · Original archived at y',
   playback:{windows:[{kind:'audio',start:null,end:null}]}}]`)
 assert.match(run("playbackWarning(state.history[0],'full')"),/Check original/)
 assert.match(run("playbackWarning(state.history[0])"),/Time unavailable/)
 run("state.history[0].originalCheck={windows:[{kind:'audio',start:2476.64,end:2488.832}]}")
 assert.match(run("playbackWarning(state.history[0])"),/Audio decode · ≈ 00:41:16–00:41:29/)
 assert.match(run("playbackWarning(state.history[0],'full')"),/Errors in original/)
 assert.match(run('playbackSummary()'),/Show · S01E10/)
 assert.equal(run("playbackWarning({status:'Completed',playback:{}})"),'')
})

test('resolution uses measured dimensions first and falls back to the filename only',()=>{
 const run=load()
 run(`
  catalog=[
   [1280,536,'Film.1080p.mkv'],[1920,800,'Film.720p.mkv'],[0,0,'Show.S01E02_720P.mkv'],
   [null,null,'Show.S01E03.1080i.mkv'],[0,0,'Film.[4K].mkv'],[0,0,'720p/Unknown.mkv'],
   [0,0,'Film.576p.mkv'],[0,0,'Film.1720p.mkv'],[0,0,'Film.UHD.mkv']
  ].map(([width,height,path],id)=>({...catalog[0],id,width,height,path,kbps:7000}))
  update=()=>{}
  catalog.forEach(m=>selected.add(m.id))
 `)
 assert.equal(run("JSON.stringify(catalog.map(resolutionClass))"),'[720,1080,720,1080,2160,null,0,null,2160]')
 assert.match(run('sourceCell(catalog[0])'),/1280×536.*720p/)
 assert.match(run('sourceCell(catalog[2])'),/720p.*Filename/)
 assert.match(run('sourceCell(catalog[5])'),/Unknown/)
 assert.equal(run("setCandidateFilters({threshold:6000,resolutionFilter:'1080+'});groups().files.map(m=>m.id).join()"),'1,3,4,8')
 assert.equal(run("selectedIds().sort().join()"),'1,3,4,8')
 assert.equal(run("setCandidateFilters({resolutionFilter:'sd'});groups().files.map(m=>m.id).join()"),'6')
 assert.equal(run("setCandidateFilters({resolutionFilter:''});groups().files.length"),9)
})

test('replacement states show the real filenames, separate the old warning and prioritize the next action',()=>{
 const run=load()
 run(`state.history=[{id:0,job:'abc',detail:'output · Original archived at /archive/Original <TV>.mkv',status:'Completed',
  playback:{windows:[{kind:'audio',start:1575,end:1575}]},replacement:{service:'Sonarr',status:'Requested',title:'Release A',backup:'backup'}}]
  const item=state.history[0],req=item.replacement`)
 const view=()=>run("playbackWarning(item,'full')")
 assert.match(view(),/Waiting for Sonarr/)
 assert.match(view(),/Requested release/)
 assert.doesNotMatch(view(),/data-action="replacement"/)
 run("req.status='Verifying';req.importedFile='New.mkv'")
 assert.match(view(),/Verifying the imported replacement/)
 assert.match(view(),/New.mkv/)
 run("req.result={file:'A & B.mkv',windows:[{start:1575,end:1575,kinds:[],covered:true}]};req.status='No errors detected at checked times'")
 assert.match(view(),/import-review clean/)
 assert.match(view(),/Original &lt;TV&gt;.mkv/)
 assert.match(view(),/A &amp; B.mkv/)
 assert.match(view(),/Compare at 00:26:15/)
 assert.match(run("logViewer(item)"),/summary>Encoder log/)
 run("req.result.incomplete=true")
 assert.match(view(),/import-review partial/)
 run("req.result.windows[0].kinds=['audio']")
 assert.match(view(),/import-review errors/)
 assert.ok(view().indexOf('Try another release')<view().indexOf('Compare at'))
 run("req.result.incomplete=false;req.result.windows[0].kinds=[];req.result.identical=true")
 assert.match(view(),/Identical audio · review playback/)
})

test('replacement dialog only confirms a successful grab and escapes errors',async()=>{
 for(const service of ['Sonarr','Radarr']){
  const run=load()
  await run(`
   const status={},close={},submit={},offers={
    querySelector:s=>s==='button'?submit:{value:0},replaceChildren(){}
   }
   document.body={append(){}}
   document.createElement=()=>({showModal(){this.open=true},querySelector:s=>s==='button'?close:s==='p'?status:offers})
   poll=()=>{}
   let resolveGrab,rejectGrab
   managerRequest=({action})=>action==='search'?
    {service:'${service}',title:'Test',choices:[{title:'New',quality:'HD',token:'a',size:1000}],backup:'copy.mkv',size:1000}:
    new Promise((resolve,reject)=>{resolveGrab=resolve;rejectGrab=reject})
   findReplacement('test')
  `)
  const done=run('submit.onclick()')
  assert.match(run('status.innerHTML'),/request-notice busy/)
  assert.doesNotMatch(run('status.innerHTML'),/Request sent/)
  if(service==='Sonarr'){
   run("resolveGrab({message:'Sent'})")
   await done
   assert.match(run('status.innerHTML'),/request-notice sent[\s\S]*Request sent to Sonarr/)
  }else{
   run("rejectGrab(Error('Check <Activity>'))")
   await done
   assert.match(run('status.innerHTML'),/request-notice error[\s\S]*Check &lt;Activity&gt;/)
   assert.doesNotMatch(run('status.innerHTML'),/Request sent/)
  }
  assert.doesNotMatch(run('status.innerHTML'),/request-notice busy/)
 }
})

test('replacement review uses archive times and allows incomplete checks to be retried',()=>{
 const run=load()
 run(`const item={job:'abc',status:'Completed',detail:'output · Original archived at /archive/test.mkv',
  playback:{windows:[{kind:'video',start:null,end:null}]},originalCheck:{windows:[{kind:'video',start:.751,end:.959}]},
  replacement:{service:'Sonarr',status:'Check incomplete',result:{file:'new.mkv',incomplete:true,
   windows:[{start:.751,end:.959,kinds:[],covered:true}]}}}`)
 const view=()=>run("playbackWarning(item,'full')")
 assert.match(view(),/video warning · 00:00:00\.751–00:00:00\.959/)
 assert.match(view(),/Compare at 00:00:00\.751/)
 assert.match(view(),/Recheck replacement/)
 assert.match(view(),/encoder missed a timestamp/)
 assert.doesNotMatch(view().split('</section>')[0],/Time unavailable|Passed|00:00:00–00:00:00/)
 run("item.replacement.status='Verifying'")
 assert.match(view(),/Rechecking the imported replacement/)
 assert.doesNotMatch(view(),/Try another release|Recheck replacement/)
 run("item.replacement.status='No errors detected at checked times';item.replacement.result.incomplete=false")
 assert.match(view(),/import-review clean/)
 assert.match(view(),/Passed · 00:00:00\.751–00:00:00\.959/)
 assert.doesNotMatch(view(),/Recheck replacement/)
})

test('filtered History hides cleared warnings, keeps job indices and totals, and offers restore',()=>{
 const run=load()
 run(`
  state.history=catalog.map(m=>({job:'job'+m.id,id:m.id,status:'Completed',out:.2,at:123,
   cleared:m.id===0,playback:{windows:m.id===1?[]:[{start:42}]}}))
  warningsOnly=true
 `)
 const html=run('historyPage()')
 assert.match(html,/Clear all shown/)
 assert.match(html,/Playback|Review playback/)
 assert.match(html,/data-action="details" data-id="2"/)
 assert.match(html,/Completed<\/div><strong>3/)
 assert.deepEqual([...run('logJobs().map(h=>h.job)')],['job1','job2'])
 assert.equal((html.match(/data-log-pick/g)||[]).length,1)
 assert.match(run('clearedOnly=true; warningsOnly=false; historyPage()'),/Restore all/)
})

test('overall and last run use independent totals after history is cleared',()=>{
 const run=load()
 const html=run(`
 state.history=[]
 state.overall={count:250,source:1200,output:120,seconds:2500,fpsSum:50,fpsCount:2}
 state.lastRun={count:8,source:10,output:2,seconds:120,fpsSum:0,fpsCount:0,started:1000,finished:61000}
 historyStats()`)
 assert.match(html,/Overall.*1.08 TB.*90.0%.*Last completed run.*00:01:00 elapsed.*8.00 GB.*80.0%.*00:02:00/s)
})

test('descriptive audio review needs no synthetic error timestamp',()=>{
 const run=load()
 run(`const r={status:'Checked',service:'Sonarr',title:'Test',result:{audioStatus:'only',file:'new.mkv',windows:[]}}
 const h={job:'job',id:0,healthReview:true,audioIssue:'only',playback:{windows:[]},detail:'old.mkv',replacement:r}`)
 const view=()=>run("playbackWarning(h,'full')")
 assert.match(view(),/import-review errors/)
 assert.match(view(),/Descriptive audio only/)
 assert.doesNotMatch(view(),/Time unavailable|00:00:00/)
 run("r.result.audioStatus='unknown'; r.result.incomplete=true")
 assert.match(view(),/Audio type unconfirmed/)
 run("r.result.audioStatus='standard'; r.result.incomplete=false")
 assert.match(view(),/import-review clean/)
 assert.match(view(),/Standard English audio detected/)
 assert.match(view(),/Compare audio/)
})

test('library health surfaces metadata findings before a playback scan',async()=>{
 const run=load()
 run(fs.readFileSync(path.join(__dirname,'../live/studio.js'),'utf8'))
 await run(`catalog[0].path='Episode <Test>.mkv'
 const healthData=({active:[],total:1,checked:0,issues:1,remaining:0,audioGuard:true,audioCount:1,
  rows:[{id:'0',audioIssue:'only',windows:[],tracks:[{language:'eng',codec:'aac',channels:2,default:true,kind:'Descriptive',reason:'Title <Descriptive>'}]}]})
 const reviewHtml=healthReview(healthData)`)
 const html=run('reviewHtml')
 assert.match(html,/Descriptive audio only/)
 assert.match(html,/Episode &lt;Test&gt;.mkv/)
 assert.match(html,/Find replacement/)
 assert.match(html,/Review audio/)
 assert.match(html,/data-recheck="0".*Recheck file/)
 assert.match(run("audioRecheckResult({status:'standard',file:'A.mkv'})"),/request-notice sent[\s\S]*Resolved/)
 assert.match(run("audioRecheckResult({status:'only',file:'A.mkv'})"),/request-notice error[\s\S]*Still flagged/)
 assert.match(run("audioRecheckResult({status:'unknown',file:'<new>.mkv'})"),/request-notice uncertain[\s\S]*&lt;new&gt;\.mkv/)
 assert.match(html,/1 audio track only/)
 assert.match(html,/English.*AAC.*2.0 Stereo/)
 assert.match(html,/Default/)
 assert.match(html,/Title &lt;Descriptive&gt;/)
 assert.doesNotMatch(html,/<Descriptive>/)
 assert.match(html,/Ignore audio flag/)
 assert.doesNotMatch(html,/Invalid Date|undefined|00:00:00/)
})

test('health planner offers scheduling, date windows and safe folder names',()=>{
 const run=load()
 run(fs.readFileSync(path.join(__dirname,'../live/studio.js'),'utf8'))
 const html=run("healthPlanner({active:[],total:10,checked:1,issues:0,folders:['<Library>']})")
 assert.match(html,/Schedule checks/)
 assert.match(html,/Max workers/)
 assert.match(html,/id="hWorkers" type="number" min="1" max="33"/)
 assert.match(run("healthSummary({depth:'metadata',days:7,maxWorkers:2})"),/Up to 2 workers/)
 assert.match(html,/role="switch" aria-checked="false"/)
 assert.match(html,/&lt;Library&gt;/)
 for(const days of [0,1,7,30,90,-1])assert.ok(html.includes('data-days="'+days+'"'))
 for(const depth of ['metadata','sample','deep'])assert.ok(html.includes('data-depth="'+depth+'"'))
 assert.equal(run('healthDuration(716400)'),'8d 7h')
})

test('health preview shows date matches before skips only for timed checks',()=>{
 const run=load()
 run(fs.readFileSync(path.join(__dirname,'../live/studio.js'),'utf8'))
 run('const preview={count:8,skipped:2,unknown:3,dateSources:{discovered:2,created:1,modified:7}}')
 assert.equal(run('healthDates(preview,{days:7})'),'10 matched · 2 first seen · 1 by creation date · 7 by modification date · 3 undated excluded')
 assert.equal(run('healthDates(preview,{days:0})'),'')
})

test('health graph stays visible between files and during pause',()=>{
 const run=load()
 run(fs.readFileSync(path.join(__dirname,'../live/studio.js'),'utf8'))
 run(`const data={run:{plan:{depth:'metadata',days:0,folder:''},done:2,total:12,busy:true,source:'Manual'},
  rate:3600,remaining:10,issues:0,active:[],workers:[{worker:'node',speeds:[191,197],id:null}]}`)
 const gap=run('healthBanner(data)')
 assert.match(gap,/Running/)
 assert.match(gap,/197.0 files\/min/)
 assert.match(gap,/<polyline/)
 assert.match(gap,/Between files/)
 assert.match(gap,/30s rolling speed/)
 assert.match(gap,/10 sec/)
 const paused=run('healthBanner({...data,paused:true})')
 assert.match(paused,/Paused/)
 assert.match(paused,/<polyline/)
 assert.doesNotMatch(paused,/10 sec/)
 const next=run('data.workers[0].id=0; healthBanner({...data,active:data.workers})')
 assert.match(next,/S01E10/)
 assert.match(next,/<polyline/)
})

test('queue explains pauses, escapes file names and only resumes eligible runs',()=>{
 const run=load()
 run("Object.assign(state,{active:{},others:[],running:false,auto:true,queue:[1],queuePause:'<File> on worker',retryable:['bad']})")
 assert.match(run('queueNotice()'),/Resume queue/)
 assert.match(run('queueNotice()'),/&lt;File&gt; on worker/)
 assert.match(run('queueNotice()'),/Review failed jobs in History/)
 assert.doesNotMatch(run('state.others=[{paused:true}];queueNotice()'),/data-action="resumeQueue"/)
 assert.match(run('queueNotice()'),/Resume the paused encode first/)
 assert.equal(run("state.others=[];state.running=true;queueNotice()"),'')
 assert.doesNotMatch(run('state.running=false;state.auto=false;queueNotice()'),/data-action="resumeQueue"/)
 assert.doesNotMatch(run('state.auto=true;state.active=null;queueNotice()'),/data-action="resumeQueue"/)
})

test('History shows the retry action only for eligible failures in recent jobs',()=>{
 const run=load()
 run("state.history=[{id:0,status:'Failed',job:'a',at:123},{id:1,status:'Failed',job:'b',cleared:true,at:456}];state.retryable=['a']")
 assert.match(run('historyPage()'),/Retry failed jobs · 1/)
 assert.doesNotMatch(run('clearedOnly=true;historyPage()'),/Retry failed jobs/)
 assert.doesNotMatch(run('clearedOnly=false;state.retryable=[];historyPage()'),/Retry failed jobs/)
})

test('titles with quotes, ampersands and angle brackets remain searchable and escape cleanly without double-escaping',()=>{
 const run=load()
 run(`
  accept({items:{
   10:{id:10,title:"Bob's & <Burgers>",subtitle:"S01E01 · Tom & Jerry",width:1920,height:1080,size:2,kbps:5000,min:22,path:"10.mkv",available:true,type:"TV",scope:"a",codec:"H.264",hdr:false}
  },catalogRev:'r1',scanInfo:{running:false},rev:'v1'})
  query="Bob's &"
 `)
 assert.equal(run('groups().files.length'),1)
 const html=run('libraryRows()')
 assert.match(html,/Bob&#39;s &amp; &lt;Burgers&gt;/)
 assert.doesNotMatch(html,/&amp;amp;|&amp;#39;/)
 run("state.history=[{id:10,status:'Completed',job:'j1',at:123,detail:'ok'}]")
 const hist=run('historyPage()')
 assert.match(hist,/aria-label="Select Bob&#39;s &amp; &lt;Burgers&gt; S01E01 · Tom &amp; Jerry"/)
 assert.doesNotMatch(hist,/&amp;amp;|&amp;#39;/)
})
