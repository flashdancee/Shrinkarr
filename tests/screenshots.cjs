// Run with Playwright and Chromium installed. All requests stay in this fixture.
const {chromium} = require('playwright')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const root = path.join(__dirname, '..')
const software = fs.readFileSync(path.join(root, 'pool.py'), 'utf8').match(/^SOFTWARE=['"]([^'"]+)/m)[1]
const profiles = [
  ['Standard TV',800,1100,26,128], ['Standard Movie',1400,1800,24,192],
  ['High TV',1400,1800,24,320], ['High Movie',2800,3500,22,320], ['High HDR',3000,4000,21,320]
].map(([name,min,max,rf,audio])=>({name,min,max,rf,audio,height:720,audioMode:'auto',encoder:'x265'}))
profiles.push({...profiles[1],base:1,name:'Movie QSV',encoder:'qsv',rf:36})

const items = {}
function title(name, size, minutes, episode='', uhd=false) {
  const id = String(Object.keys(items).length + 1)
  const scope = Object.values(items).find(m=>m.title===name)?.scope || Number(id).toString(16)
  items[id] = {id, scope, title:name, subtitle:episode||'Movie', type:episode?'TV':'Movie',
    path:[name,episode].filter(Boolean).join(' ')+'.mkv', available:true, root:'/media',
    size, min:minutes, fps:24, kbps:Math.round(size*8e6/(60*minutes)),
    width:uhd?3840:1920, height:uhd?2160:1080, codec:uhd?'HEVC':'H.264'}
}
title('Amber Canyon',14.4,83,'',true)
title('After the Tide',7.8,82)
title('Ice & Stone',10.23,84)
title('Long Way Home',9.86,85)
title('North Wind',9.47,86,'',true)
title('Copper Harbour',3.2,49,'S01E01 · The Crossing')
items[6].audioIssue = 'only'
title('Driftwood',7.15,101)
title('Beyond the Valley',14.63,121,'',true)
title('Cloud Atlas Station',6.1,92)
title('Evening Light',4.77,87)
title('Glass Horizon',9.1,96)
title('Juniper Island',7.26,105)
title('River of Stars',16.5,112,'',true)
for(let i=1;i<=4;i++) title('Silent Ridge',2.5+i/10,43,'S02E0'+i)
function job(id, worker, pct, average, elapsed, mb) {
  return {id, worker, job:'job'+id, pct, average, elapsed, bytes:mb*1e6,
    profile:profiles[1], stage:'Encoding', tune:true}
}
const state = {
  setupDone:true, rev:'demo', catalogRev:'demo', scanInfo:{running:false}, items, history:[],
  overall:{source:421.38,output:54.31,count:86}, recent:['/media'], localFolder:'/media',
  settings:{profiles,defaults:{TV:0,Movie:1},choices:{},ranges:{},saved:{},tune:true,auto:true,
    threshold:3000,keep:[],queue:['3','4','5'],resolutionFilter:'',codecFilter:'',minSavings:0},
  destination:{mode:'copy',output:'/output'}, hardware:{qsv:{available:true,node:'/dev/dri/renderD128'},
    radeon:{detail:'No matching render device'},nvenc:{detail:'No matching render device'}},
  running:true,active:job('1','',68.4,127.1,636,642),others:[job('2','one',43.6,54.2,962,383)],
  metrics:{machine:'Studio',cpu:74,ram:32,cores:12},
  pool:{local:true,root:'/media',software,workers:[{id:'one',name:'Encoder 1',enabled:true,
    online:true,lastSeenSeconds:1,software,codecs:['x265','x264'],cpu:66,ram:38}]}
}
const plan = {depth:'sample',folder:'',days:0,skip:true}
const health = {
  active:[],total:17,checked:17,issues:2,audioGuard:true,audioCount:1,folders:['/media'],
  schedule:{enabled:true,at:'02:00',repeat:'daily',plan},nextRun:'02:00',zone:'UTC',
  recentRuns:[{plan,status:'Completed',done:17,total:17,flagged:2,failed:0,seconds:214,source:'Manual',at:1700000000000}],
  rows:[{id:'6',audioIssue:'only',tracks:[{language:'eng',codec:'AAC',channels:2,default:true,
    kind:'Descriptive',reason:'Audio description tag'}],windows:[]},
    {id:'7',windows:[{kind:'Video decode',start:1542},{kind:'Audio decode',start:2123}]}]
}

// Fictional landscape thumbnails, with no artwork provider or media mount.
function poster(scope) {
  const i = parseInt(scope,16)
  const colour = ['6ebfea','ff8552','3ecfc9','a396ff','f3789f','edb05b','6b98f7'][i%7]
  const x = i%2 ? 455 : 195
  return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360">
    <linearGradient id="sky" x2="0" y2="1"><stop stop-color="#101432"/><stop offset=".65" stop-color="#${colour}"/><stop offset="1" stop-color="#ffdba0"/></linearGradient>
    <path fill="url(#sky)" d="M0 0h640v360H0z"/>
    <circle fill="#ffedbd" cx="${x}" cy="156" r="69"/>
    <path fill="#251e42" opacity=".7" d="M0 225L106 144 248 218 355 135 506 244 640 148V360H0Z"/>
    <path fill="#151a38" d="M0 160L210 246 354 198 468 271 640 178V360H0Z"/>
    <path fill="#0e1024" d="M0 238L276 290 640 218V360H0Z"/></svg>`
}

async function serve(route) {
  const req = route.request()
  const url = new URL(req.url())
  if(url.origin!=='https://demo.invalid') return route.abort()
  const p = url.pathname
  if(p==='/api/state') return route.fulfill({json:state})
  if(p==='/api/studio') {
    const action = req.postDataJSON().action
    if(action==='health') return route.fulfill({json:health})
    if(action==='healthPlan') return route.fulfill({json:{count:0,skipped:17}})
  }
  if(/^\/art\/[0-9a-f]+$/.test(p)) return route.fulfill({contentType:'image/svg+xml',body:poster(p.slice(5))})
  if(p==='/') return route.fulfill({path:path.join(root,'live/index.html')})
  if(/^\/[\w.-]+\.(js|css)$/.test(p)) return route.fulfill({path:path.join(root,'live',p)})
  if(/^\/assets\/[\w.-]+\.(svg|ttf)$/.test(p)) return route.fulfill({path:path.join(root,'web',p)})
  return route.abort()
}

async function capture() {
  const browser = await chromium.launch()
  try {
    const page = await browser.newPage({viewport:{width:1440,height:1250},locale:'en-US',timezoneId:'UTC'})
    page.setDefaultTimeout(4000)
    const errors = []
    page.on('pageerror',e=>errors.push(e.message))
    page.on('console',msg=>{if(msg.type()==='warning'||msg.type()==='error') errors.push(msg.text())})
    await page.route('**/*', serve)
    await page.goto('https://demo.invalid/#dashboard')
    for(const tab of ['dashboard','library','profiles','queue','library-health']) {
      await page.setViewportSize({width:1440,height:1250})
      await page.locator('nav a[href="#'+tab+'"]').click()
      await page.locator('nav a[aria-current="page"][href="#'+tab+'"]').waitFor()
      if(tab==='library-health') await page.locator('[data-htab="review"]').click()
      await page.mouse.move(1,1)
      await page.evaluate(async()=>{
        await document.fonts.ready
        await Promise.all([...document.images].filter(img=>img.clientWidth).map(img=>img.decode()))
      })
      const height = await page.evaluate(()=>Math.max(1000,Math.ceil(document.querySelector('#page').getBoundingClientRect().bottom)+42))
      await page.setViewportSize({width:1440,height})
      assert.deepEqual(errors,[])
      const sidebar = await page.locator('nav a').evaluateAll(links=>links.map(link=>link.title))
      for(const name of ['Quality Lab','Library Health','Analytics','Automation']) assert.ok(sidebar.includes(name),name)
      assert.ok(await page.evaluate(()=>[...document.querySelectorAll('nav a span, aside footer')].every(el=>{
        const box = el.getBoundingClientRect()
        return box.width>0 && box.top>=0 && box.bottom<=innerHeight
      })), 'Sidebar clipped or hidden')
      const body = await page.locator('body').innerText()
      assert.doesNotMatch(body,/NaN|undefined|Waiting for the encoder|Connecting to the encoder/)
      assert.ok(body.includes('Version '+software))
      if(tab==='library-health') {
        assert.match(body,/Descriptive audio only/)
        assert.match(body,/Video decode/)
      }
      console.log(tab, height, sidebar.length, 'navigation links')
      await page.screenshot({path:path.join(root,'docs/images',tab+'.png'),animations:'disabled'})
    }
  } finally { await browser.close() }
}
capture().catch(e=>{console.error(e);process.exitCode=1})
