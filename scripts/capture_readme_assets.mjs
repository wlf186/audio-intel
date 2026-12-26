import {mkdir,readFile,writeFile} from 'node:fs/promises'
import {resolve} from 'node:path'
import {existsSync} from 'node:fs'
import {captureShowcase} from './capture_readme_showcase.mjs'
import {demoWav,webpFromPng} from './capture_readme_common.mjs'
import {chromium,expect} from '../frontend/node_modules/@playwright/test/index.mjs'

const baseUrl=process.env.AUDIO_INTEL_CAPTURE_BASE_URL||'http://127.0.0.1:20910'
const outputDir=resolve(process.argv[2]||'docs/assets/readme')
const settingsOutputDir=resolve(process.env.AUDIO_INTEL_CAPTURE_SETTINGS_DIR||'docs/assets/enhancement')
const localeStorageKey='audio-intel:ui-locale:v1'
const captureLocales=[
 {
  locale:'zh-CN',directory:'zh-CN',asrLanguage:'Chinese',asrFile:'meeting-zh.wav',
  speakers:['林珊','陈宇'],
  dialogue:['周六的自然观察课，我们从哪里出发？','早上八点在码头集合，先沿河岸观察水鸟。','我来带望远镜和图鉴，大家记得带上笔记本。','好，我们在日落前回到营地，整理今天的记录。'],
  ttsLanguage:'Chinese',ttsName:'本地语音工作站演示',
  ttsText:'清晨的河岸还笼着薄雾。第一缕阳光穿过芦苇，一只白鹭轻轻掠过水面。',
  resultsTab:'任务与结果',
 },
 {
  locale:'en-US',directory:'en-US',asrLanguage:'English',asrFile:'meeting-en.wav',
  speakers:['Maya','Sam'],
  dialogue:['Where do we meet for the field trip on Saturday?', 'At eight by the pier. We’ll look for birds along the river.', 'I’ll bring binoculars and a field guide. Can everyone bring a notebook?', 'Yes. We’ll be back at camp before sunset to compare our notes.'],
  ttsLanguage:'English',ttsName:'Local speech workstation demo',
  ttsText:'Mist still hung over the riverbank. As the first light reached the reeds, a white egret glided across the water.',
  resultsTab:'Tasks & results',
 },
]

async function submit(path,form){
 const response=await fetch(`${baseUrl}${path}`,{method:'POST',headers:{'Idempotency-Key':crypto.randomUUID()},body:form})
 if(!response.ok)throw new Error(`${path} returned ${response.status}: ${await response.text()}`)
 return response.json()
}

async function waitForJob(id){
 const deadline=Date.now()+30000
 while(Date.now()<deadline){
  const response=await fetch(`${baseUrl}/api/v1/jobs/${id}`)
  if(!response.ok)throw new Error(`job ${id} returned ${response.status}`)
  const job=await response.json()
  if(job.state==='succeeded')return job
  if(['failed','cancelled'].includes(job.state))throw new Error(`job ${id} ended in ${job.state}: ${job.error_message||''}`)
  await new Promise(resolveWait=>setTimeout(resolveWait,100))
 }
 throw new Error(`job ${id} did not finish before the capture deadline`)
}

async function seedDemoJobs(config){
 const asrForm=new FormData()
 asrForm.set('file',new Blob([demoWav(24)],{type:'audio/wav'}),config.asrFile)
 asrForm.set('display_name',config.asrFile)
 asrForm.set('language',config.asrLanguage)
 asrForm.set('speaker_count','auto')
 asrForm.set('model','qwen3-asr-0.6b')
 asrForm.set('diarize','true')
 asrForm.set('align','true')
 asrForm.set('use_voiceprint_library','true')
 asrForm.set('compute_device','cpu')
 asrForm.set('accelerate_single_task','true')
 const asr=await submit('/api/v1/asr/jobs',asrForm)

 const ttsForm=new FormData()
 ttsForm.set('text',config.ttsText)
 ttsForm.set('display_name',config.ttsName)
 ttsForm.set('language',config.ttsLanguage)
 ttsForm.set('voice_mode','preset')
 ttsForm.set('speaker','Vivian')
 ttsForm.set('model','qwen3-tts-0.6b')
 ttsForm.set('response_format','wav')
 ttsForm.set('compute_device','cpu')
 ttsForm.set('accelerate_single_task','true')
 const tts=await submit('/api/v1/tts/jobs',ttsForm)

 await Promise.all([waitForJob(asr.id),waitForJob(tts.id)])
 return new Set([asr.id,tts.id])
}

// Use a short fictional conversation for the two localized reading examples.
function illustrateMeeting(result,config){
 result.speakers.forEach((person,i)=>{
  person.name=person.label=config.speakers[i]
 })
 result.segments=config.dialogue.map((text,id)=>{
  const {id:speaker,label:speaker_label}=result.speakers[id%2]
  const start=id*6,end=start+6
  const tokens=config.locale==='en-US'?text.split(' '):[...text]
  const words=tokens.map((text,i)=>({text,speaker,start:start+6*i/tokens.length,end:start+6*(i+1)/tokens.length}))
  return {id,speaker,speaker_label,start,end,text,words}
 })
 result.text=config.dialogue.join(' ')
}

async function captureContext(browser,config,jobIds){
 const context=await browser.newContext({viewport:{width:1584,height:950},deviceScaleFactor:1,locale:config.locale})
 await context.addInitScript(({key,locale})=>{
  try{localStorage.setItem(key,locale)}catch{}
 },{key:localeStorageKey,locale:config.locale})
 if(!jobIds)return context
 await context.route('**/api/v1/**',async route=>{
  const request=route.request()
  const pathname=new URL(request.url()).pathname
  if(request.method()!=='GET')return route.continue()
  const match=pathname.match(/^\/api\/v1\/jobs\/([^/]+)(\/artifacts\/enhanced\.wav)?$/)
  if(match&&jobIds.has(match[1])&&match[2])return route.fulfill({contentType:'audio/wav',body:demoWav(24),headers:{'Content-Disposition':'attachment; filename=enhanced.wav'}})
  if(!['/api/v1/jobs','/api/v1/capabilities'].includes(pathname)&&!(match&&jobIds.has(match[1])))return route.continue()
  const response=await route.fetch()
  if(!response.ok())return route.fulfill({response})
  const payload=await response.json()
  if(pathname==='/api/v1/jobs'){
   payload.items=(payload.items||[]).filter(job=>jobIds.has(job.id))
   payload.count=payload.items.length
   payload.total=payload.items.length
   payload.offset=0
   payload.has_more=false
  }else if(match&&payload.kind==='asr'&&payload.result){
   illustrateMeeting(payload.result,config)
   // Mock inference intentionally bypasses enhancement. Illustrate its applied state
   // with synthetic audio only; this is UI documentation, not inference evidence.
   payload.result.audio_enhancement={...payload.result.audio_enhancement,
    status:'applied',reason:'quiet_speech',playback_url:`/api/v1/jobs/${match[1]}/artifacts/enhanced.wav`,
    waveform:payload.result.waveform,
    speech_enhancement:{enabled:true,status:'applied',reason:'quiet_speech',strength:1},
    background_denoise:{enabled:true,status:'bypassed',reason:'clean_audio',strength:.5}}
  }else{
   payload.events={...(payload.events||{}),sse:false}
  }
  return route.fulfill({response,json:payload})
 })
 return context
}

async function captureReady(page){
 await page.evaluate(()=>document.fonts.ready)
 // A mounted waveform is not proof that its canvas has painted.
 await page.waitForFunction(()=>[...document.querySelectorAll('canvas.waveform')].every(canvas=>{
  if(!canvas.width||!canvas.height)return false
  const pixels=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data
  return pixels.some((value,index)=>index%4===3&&value>0)
 }))
 await page.evaluate(()=>new Promise(resolveFrame=>requestAnimationFrame(()=>requestAnimationFrame(resolveFrame))))
}

async function captureProcessingOptions(browser,config,jobIds){
 for(const width of [1440,390]){
  const context=await captureContext(browser,config,jobIds)
  const page=await context.newPage()
  const errors=[]
  page.on('console',message=>{if(message.type()==='error')errors.push(message.text())})
  page.on('pageerror',error=>errors.push(error.message))
  try{
   await page.setViewportSize({width,height:950})
   await page.goto(`${baseUrl}/#asr`,{waitUntil:'networkidle'})
   if(width===390)await page.locator('.asr-settings-toggle').click()
   const group=page.locator('.asr-processing-options')
   await expect(group.getByRole('switch').first()).toBeChecked()
   await expect(group.getByRole('switch').last()).toBeChecked()
   const adjust=group.getByRole('button',{name:config.locale==='zh-CN'?'增强高级设置':'Advanced enhancement',exact:true})
   await expect(adjust).toBeEnabled()
   await adjust.click()
   await expect(page.getByRole('dialog')).toBeVisible()
   await page.getByRole('dialog').getByRole('button').last().click()
   await expect(page.getByRole('dialog')).toHaveCount(0)
   await page.evaluate(()=>document.activeElement?.blur())
   await group.scrollIntoViewIfNeeded()
   await captureReady(page)
   expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
   const png=await group.screenshot({type:'png'})
   await writeFile(resolve(settingsOutputDir,config.directory,`processing-${width}.webp`),await webpFromPng(browser,png))
   if(errors.length)throw new Error(`${config.locale} processing ${width} errors: ${errors.join(' | ')}`)
  }finally{await context.close()}
 }
}

async function capturePage(browser,context,config,hash,readySelector,name){
 const errors=[]
 const page=await context.newPage()
 page.on('console',message=>{if(message.type()==='error')errors.push(message.text())})
 page.on('pageerror',error=>errors.push(error.message))
 await page.goto(`${baseUrl}/#${hash}`,{waitUntil:'networkidle'})
 await page.locator('#main-content').waitFor({state:'visible'})
 if(hash==='asr'||hash==='tts')await page.getByRole('tab',{name:config.resultsTab,exact:true}).click()
 await page.locator(readySelector).first().waitFor({state:'visible'})
 if(hash==='asr'){
  await page.getByText(config.dialogue[0],{exact:false}).first().waitFor({state:'visible'})
  await page.getByRole('button',{name:config.locale==='zh-CN'?'音频选项':'Audio options',exact:true}).click()
  await expect(page.getByRole('link',{name:config.locale==='zh-CN'?'下载原音':'Download original',exact:true})).toBeVisible()
  await expect(page.getByRole('link',{name:config.locale==='zh-CN'?'下载增强音':'Download enhanced audio',exact:true})).toBeVisible()
  await page.mouse.click(1,1)
  await expect(page.locator('.asr-audio-downloads')).toBeHidden()
 }
 const documentLocale=await page.locator('html').getAttribute('lang')
 if(documentLocale!==config.locale)throw new Error(`${hash} resolved ${documentLocale} instead of ${config.locale}`)
 await captureReady(page)
 await page.evaluate(()=>{
  window.scrollTo({top:0,left:0,behavior:'instant'})
  document.documentElement.scrollLeft=0
  document.body.scrollLeft=0
  document.querySelector('#main-content')?.scrollTo({top:0,left:0,behavior:'instant'})
 })
 await captureReady(page)
 const png=await page.screenshot({type:'png',fullPage:false})
 const webp=await webpFromPng(browser,png)
 await writeFile(resolve(outputDir,config.directory,name),webp)
 await page.close()
 if(errors.length)throw new Error(`${config.locale} ${hash} emitted browser errors: ${errors.join(' | ')}`)
}

async function captureClone(browser,config){
 const context=await captureContext(browser,config,null)
 try{
  const page=await context.newPage()
  const errors=[]
  page.on('console',message=>{if(message.type()==='error')errors.push(message.text())})
  page.on('pageerror',error=>errors.push(error.message))
  await page.goto(`${baseUrl}/#tts`)
  await page.getByRole('tab',{name:config.locale==='zh-CN'?'声音克隆':'Voice clone',exact:true}).click()
  await page.locator('textarea').first().fill(config.ttsText)
  await page.locator('.reference-asr-options select').last().selectOption('cpu')
  const panel=page.locator('.clone-reference-panel')
  await panel.locator('input[type="file"]').setInputFiles({name:'reference.wav',mimeType:'audio/wav',buffer:demoWav()})
  await expect(panel.locator('textarea')).toHaveValue(/.+/,{timeout:15000})
  await panel.locator('.clone-analysis-result select').selectOption(config.asrLanguage)
  await panel.locator('textarea').fill(config.dialogue[0])
  await page.evaluate(()=>document.activeElement?.blur())
  await captureReady(page)
  await writeFile(resolve(outputDir,config.directory,'voice-clone.webp'),await webpFromPng(browser,await page.screenshot()))
  if(errors.length)throw new Error(errors.join(' | '))
 }finally{await context.close()}
}

async function captureApiDocs(browser,context){
 const errors=[]
 const page=await context.newPage()
 page.on('console',message=>{if(message.type()==='error')errors.push(message.text())})
 page.on('pageerror',error=>errors.push(error.message))
 await page.goto(`${baseUrl}/docs`,{waitUntil:'networkidle'})
 await page.locator('.swagger-ui .info .title').waitFor({state:'visible'})
 await page.locator('.swagger-ui .opblock-tag').first().waitFor({state:'visible'})
 await page.getByText('快速开始 / Quick start',{exact:true}).waitFor({state:'visible'})
 await captureReady(page)
 await page.getByText('快速开始 / Quick start',{exact:true}).evaluate(heading=>heading.scrollIntoView({block:'start'}))
 await captureReady(page)
 const png=await page.screenshot({type:'png',fullPage:false})
 const webp=await webpFromPng(browser,png)
 await writeFile(resolve(outputDir,'api-docs.webp'),webp)
 await page.close()
 if(errors.length)throw new Error(`API docs emitted browser errors: ${errors.join(' | ')}`)
}

async function captureLocale(browser,config){
 await mkdir(resolve(outputDir,config.directory),{recursive:true})
 await mkdir(resolve(settingsOutputDir,config.directory),{recursive:true})
 const jobIds=await seedDemoJobs(config)
 const context=await captureContext(browser,config,jobIds)
 try{
  await capturePage(browser,context,config,'asr','.segments article','asr-workspace.webp')
  await capturePage(browser,context,config,'tts','.audio-card','tts-workspace.webp')
  await capturePage(browser,context,config,'jobs','.jobs-table [role="rowheader"]','job-history.webp')
  if(config.locale==='en-US')await captureApiDocs(browser,context)
  await captureProcessingOptions(browser,config,jobIds)
  await captureClone(browser,config)
 }finally{
  await context.close()
 }
}

async function captureSocialPreview(browser,hero){
 const logo=await readFile(resolve('frontend/public/sandevistan-audio.svg'))
 const page=await browser.newPage({viewport:{width:1280,height:640},deviceScaleFactor:1})
 await page.setContent(`<!doctype html><html><head><style>
  *{box-sizing:border-box}html,body{margin:0;width:1280px;height:640px;overflow:hidden;background:#05090a;color:#edf3ef;font-family:Inter,Segoe UI,Arial,sans-serif}
  body{position:relative;background:radial-gradient(circle at 18% 15%,#112326 0,#070d0f 38%,#030506 100%)}
  body:before{content:"";position:absolute;inset:0;background-image:linear-gradient(rgba(0,231,238,.055) 1px,transparent 1px),linear-gradient(90deg,rgba(0,231,238,.055) 1px,transparent 1px);background-size:38px 38px;mask-image:linear-gradient(90deg,#000,transparent 73%)}
  .accent{position:absolute;left:0;top:0;width:12px;height:640px;background:#f4ed00}.copy{position:absolute;left:74px;top:76px;width:550px;z-index:2}
  .brand{display:flex;align-items:center;gap:24px}.brand img{width:108px}.eyebrow{color:#00e7ee;font-size:18px;letter-spacing:.18em;text-transform:uppercase}
  h1{margin:32px 0 20px;font-size:62px;line-height:1.03;letter-spacing:-.045em;color:#fff}.yellow{color:#f4ed00}
  p{margin:0;width:515px;font-size:27px;line-height:1.38;color:#c3d0cb}.tags{display:flex;gap:10px;margin-top:34px;flex-wrap:wrap}
  .tags span{border:1px solid #264247;background:#081214;padding:9px 13px;color:#9fb3ae;font:600 15px ui-monospace,SFMono-Regular,Consolas,monospace}
  .screen{position:absolute;left:650px;top:74px;width:760px;height:500px;border:1px solid #00e7ee;overflow:hidden;box-shadow:0 28px 80px rgba(0,0,0,.6);transform:perspective(1100px) rotateY(-7deg)}
  .screen img{height:100%;width:auto;transform:translateX(-115px);filter:saturate(1.08) contrast(1.03)}
  .screen:after{content:"";position:absolute;inset:0;box-shadow:inset 0 0 55px rgba(0,0,0,.35)}
 </style></head><body><div class="accent"></div><section class="copy"><div class="brand"><img src="data:image/svg+xml;base64,${logo.toString('base64')}"><span class="eyebrow">Sandevistan Audio</span></div><h1>Local speech AI.<br><span class="yellow">Web UI + API.</span></h1><p>Turn meetings into transcripts, lectures into illustrated notes and books into audio. Clone voices locally.</p><div class="tags"><span>QWEN3 ASR + TTS</span><span>LINUX + WINDOWS</span><span>CPU + NVIDIA GPU</span></div></section><div class="screen"><img src="data:image/webp;base64,${hero.toString('base64')}"></div></body></html>`)
 await page.screenshot({path:resolve(outputDir,'social-preview.png'),type:'png'})
 await page.close()
}

await mkdir(outputDir,{recursive:true})
const browser=await chromium.launch({headless:true,executablePath:existsSync('/usr/bin/chromium')?'/usr/bin/chromium':undefined,args:['--no-sandbox']})
try{
 for(const config of captureLocales)await captureLocale(browser,config)
 await captureShowcase(browser,outputDir)
 const hero=await readFile(resolve(outputDir,'en-US/video-reading.webp'))
 await captureSocialPreview(browser,hero)
}finally{
 await browser.close()
}

console.log(`Localized README assets written to ${outputDir}`)
