import {capabilitiesFor,expect,systemFor,test,type Page} from './fixtures'
import type {Job,JobSummary} from '../src/lib/types'

function wave(seconds=1){
 const data=Buffer.alloc(44+32000*seconds)
 data.write('RIFF');data.writeUInt32LE(data.length-8,4);data.write('WAVEfmt ',8);data.writeUInt32LE(16,16);data.writeUInt16LE(1,20);data.writeUInt16LE(1,22);data.writeUInt32LE(16000,24);data.writeUInt32LE(32000,28);data.writeUInt16LE(2,32);data.writeUInt16LE(16,34);data.write('data',36);data.writeUInt32LE(data.length-44,40)
 return data
}
async function fixture(page:Page){
 const errors:string[]=[]
 page.on('pageerror',error=>errors.push(error.message))
 page.on('console',message=>{if(message.type()==='error')errors.push(message.text())})
 const now=new Date().toISOString()
 const document:Job={id:'doc-result',kind:'tts',purpose:'tts_document',state:'succeeded',stage:'completed',progress:1,display_name:'文档任务',created_at:now,updated_at:now,request:{voice_mode:'preset'},result:{duration:2,model:'qwen3-tts-0.6b',speaker:'Vivian',document:{contract_version:1,title:'文档任务',downloads:{sections:'/api/v1/jobs/doc-result/document/download?mode=sections',complete:'/api/v1/jobs/doc-result/document/download?mode=complete'},sections:[0,1].map(i=>({id:`part-${i}`,index:i+1,title:`章节 ${i+1}`,sample_rate:16000,artifact_name:`part-${i}.mp3`,duration:1}))}}}
 const text:Job={...document,id:'text-result',purpose:undefined,display_name:'文本任务',created_at:'2026-01-01T00:00:00Z',result:{duration:1,speaker:'Vivian',format:'wav',artifacts:[{name:'speech.wav',path:'speech.wav',mime_type:'audio/wav',size_bytes:32044}]}}
 const state={jobs:[document,text],detailReads:[] as string[],submitted:undefined as Job|undefined,failDetail:false,waveformReads:[] as string[],failWaveform:false}
 const summary=(job:Job):JobSummary=>{const {request:_,result:__,...value}=job;return value}
 await page.route('**/api/v1/**',async route=>{
  const path=new URL(route.request().url()).pathname
  if(path==='/api/v1/capabilities'){
   const body=await capabilitiesFor(page);body.events={...body.events,sse:false};return route.fulfill({json:body})
  }
  if(path==='/api/v1/jobs')return route.fulfill({json:{items:state.jobs.map(summary),count:state.jobs.length,total:state.jobs.length,has_more:false}})
  if(path==='/api/v1/tts/jobs'&&route.request().method()==='POST'){
   const job:Job={...text,id:'new-job',created_at:new Date(Date.now()+10000).toISOString(),state:'queued',stage:'queued',progress:0,display_name:'本次文本任务',result:undefined}
   state.submitted=job;state.jobs.unshift(job)
   return route.fulfill({status:202,json:job})
  }
  if(path.endsWith('/document/estimate'))return route.fulfill({json:{original_bytes:32000,compact_bytes:15000,chapters_bytes:34000,mp3_original_bytes:24000,mp3_compact_bytes:8000,read_only_count:0,has_cover:false}})
  if(path.endsWith('/waveform')){state.waveformReads.push(path);return state.failWaveform?route.fulfill({status:503,json:{detail:'waveform temporarily unavailable'}}):route.fulfill({json:{artifact_name:'audio',duration:1,waveform:Array.from({length:240},(_,i)=>.1+(i%20)/25)}})}
  if(path.includes('/artifacts/')||path.endsWith('/audio')){
   const audio=wave(path.endsWith('/audio')?20:1)
   const range=route.request().headers()['range']?.match(/bytes=(\d+)-(\d*)/)
   const start=range?Number(range[1]):0
   const end=range&&range[2]?Math.min(Number(range[2]),audio.length-1):audio.length-1
   return route.fulfill({status:range?206:200,contentType:'audio/wav',headers:{'Accept-Ranges':'bytes',...(range?{'Content-Range':`bytes ${start}-${end}/${audio.length}`}:{})},body:audio.subarray(start,end+1)})
  }
  const job=state.jobs.find(item=>path===`/api/v1/jobs/${item.id}`)
  if(job){state.detailReads.push(job.id);return state.failDetail?route.fulfill({status:503,json:{detail:'详情暂时不可用'}}):route.fulfill({json:job})}
  return route.continue()
 })
 await page.goto('/#tts')
 await expect(page.getByRole('tab',{name:'文本合成',exact:true})).toHaveAttribute('aria-selected','true')
 return {state,errors}
}

const fullEstimate={original_bytes:81920,compact_bytes:40960,chapters_bytes:102400,mp3_original_bytes:61440,mp3_compact_bytes:20480,read_only_count:2,has_cover:true}
const customEstimate={original_bytes:32768,compact_bytes:17408,mp3_original_bytes:24576,mp3_compact_bytes:8192,read_only_count:2,has_cover:true}

for(const width of [1440,390])test(`whole book selection, search and streamed downloads at ${width}px`,async({page},info)=>{
 await page.setViewportSize({width,height:844})
 const {state,errors}=await fixture(page)
 const sections=state.jobs[0].result!.document!.sections
 sections.push(...Array.from({length:10},(_,i)=>({...sections[0],id:'s'+i,index:i+3,title:i?'章节 '+(i+3):'目录 '+'AnUnbrokenLongTitle'.repeat(5),duration:i+3})))
 const estimates:string[]=[]
 await page.route('**/document/estimate?*',route=>{
  if(route.request().method()==='GET')return route.fulfill({json:fullEstimate})
  estimates.push(route.request().postData()!)
  return route.fulfill({json:customEstimate})
 })
 const downloads:{mode:string|null;quality:string|null;ids:string[];refs:string|null}[]=[]
 await page.route('**/document/download?*',route=>{
  const request=route.request()
  expect(request.method()).toBe('POST')
  expect(request.headers()['content-type']).toContain('application/x-www-form-urlencoded')
  const params=new URL(request.url()).searchParams
  expect(params.has('section_ids')).toBe(false)
  const body=new URLSearchParams(request.postData()!)
  downloads.push({mode:params.get('mode'),quality:params.get('quality'),ids:body.getAll('section_ids'),refs:body.get('include_read_only')})
  return route.fulfill({headers:{'Content-Disposition':'attachment; filename=book.'+(params.get('mode')==='complete'?'mp3':'html')},body:'test'})
 })
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 const heading=page.locator('.book-export-heading')
 await expect(heading).toContainText('已选 12 / 12 段 · 00:01:17 · 含封面')
 const choose=heading.getByRole('button')
 const dialog=page.getByRole('dialog',{name:'选择下载分段'})
 await choose.click()
 await dialog.getByRole('button',{name:'清空'}).click()
 await expect(dialog.getByRole('button',{name:'应用选择'})).toBeDisabled()
 await expect(dialog.getByText('请至少选择一个有声分段')).toBeVisible()
 await page.keyboard.press('Escape')
 await expect(choose).toBeFocused()
 await choose.click()
 await expect(dialog.getByRole('checkbox',{checked:true})).toHaveCount(12)
 await dialog.getByRole('checkbox').first().uncheck()
 const search=dialog.getByRole('searchbox')
 await search.fill('目录')
 await expect(dialog.getByRole('checkbox')).toHaveCount(1)
 await dialog.getByRole('button',{name:'取消匹配项'}).click()
 await search.clear()
 await expect(dialog.getByRole('checkbox',{checked:true})).toHaveCount(10)
 await dialog.getByRole('switch').uncheck()
 expect(estimates).toEqual([])
 for(const element of await dialog.locator('button,label,input[type=search]').all()){
  const box=(await element.boundingBox())!
  expect(Math.min(box.width,box.height)).toBeGreaterThanOrEqual(44)
 }
 expect(await dialog.evaluate(d=>d.scrollWidth<=d.clientWidth)).toBe(true)
 await page.screenshot({path:info.outputPath('book-picker.png')})
 await dialog.getByRole('button',{name:'应用选择'}).click()
 await expect(heading).toContainText('已选 10 / 12 段 · 00:01:13 · 含封面')
 const ids=sections.filter((_,i)=>i!==0&&i!==2).map(section=>section.id)
 const table=page.locator('.book-exports')
 await expect(table.getByRole('button')).toHaveText(['↓ ≈ 8.0 KB','↓ ≈ 24.0 KB','↓ ≈ 17.0 KB','↓ ≈ 32.0 KB'])
 expect(estimates).toHaveLength(1)
 const body=new URLSearchParams(estimates[0])
 expect(body.getAll('section_ids')).toEqual(ids)
 expect(body.get('include_read_only')).toBe('false')
 for(const [i,button] of (await table.getByRole('button').all()).entries()){
  const downloaded=page.waitForEvent('download')
  await button.click()
  expect(await (await downloaded).failure()).toBeNull()
  expect(downloads[i]).toEqual({mode:i<2?'complete':'html_complete',quality:i%2?'original':'compact',ids,refs:i<2?null:'false'})
 }
 await expect(page).toHaveURL(/\/#tts$/)
 await expect(page.getByRole('link',{name:'打开有声书'})).toHaveAttribute('href',/mode=reader&locale=zh-CN$/)
 await expect(page.locator('.document-results select')).toHaveValue('0')
 await page.getByText('按分段下载',{exact:true}).click()
 await expect(page.locator('.book-extra a[href*="mode=html_sections"]')).toContainText('100.0 KB')
 await choose.click()
 await dialog.getByRole('button',{name:'全选',exact:true}).click()
 await dialog.getByRole('button',{name:'应用选择'}).click()
 await expect(table.getByRole('link')).toHaveCount(2)
 await expect(table.getByRole('link').first()).toHaveAttribute('href',/mode=complete&quality=compact/)
 await page.locator('.language-switcher select:visible').first().selectOption('en-US')
 await choose.click()
 const en=page.getByRole('dialog',{name:'Choose sections to download'})
 await en.getByRole('searchbox').fill('unbrokenlong')
 await expect(en.getByRole('checkbox')).toHaveCount(1)
 expect(await en.evaluate(d=>d.scrollWidth<=d.clientWidth)).toBe(true)
 await en.getByRole('button',{name:'Cancel'}).click()
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 expect(errors).toEqual([])
})

test('a failed selection estimate can retry while the download stays available',async({page,responseGate})=>{
 const {errors}=await fixture(page)
 const retry=responseGate()
 let custom=0
 await page.route('**/document/estimate?*',async route=>{
  if(route.request().method()==='GET')return route.fulfill({json:fullEstimate})
  if(!custom++)return route.abort()
  await retry.hold()
  return route.fulfill({json:customEstimate})
 })
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 const choose=page.locator('.book-export-heading button')
 await choose.click()
 const dialog=page.getByRole('dialog')
 await dialog.getByRole('checkbox').first().uncheck()
 await dialog.getByRole('button',{name:'应用选择'}).click()
 const alert=page.locator('.document-results .resource-state')
 await expect(alert).toContainText('仍可下载')
 await expect(page.locator('.book-exports button')).toHaveCount(4)
 await alert.getByRole('button',{name:'重试'}).click()
 await retry.arrived
 await expect(alert).toContainText('正在估算')
 await choose.click()
 await dialog.getByRole('button',{name:'全选',exact:true}).click()
 await dialog.getByRole('button',{name:'应用选择'}).click()
 retry.release()
 await expect(page.locator('.book-exports a').first()).toContainText('20.0 KB')
 await expect(alert).toHaveCount(0)
 expect(errors.filter(msg=>!msg.includes('net::ERR_FAILED'))).toEqual([])
})

test('long book selection submits large sets with a short URL and resets between jobs',async({page})=>{
 test.setTimeout(60000)
 const {state,errors}=await fixture(page)
 const sections=state.jobs[0].result!.document!.sections
 sections.push(...Array.from({length:1998},(_,i)=>({...sections[0],id:String(i).padStart(24,'0'),index:i+3,title:`Chapter ${i+3}`})))
 await page.route('**/document/download?*',route=>route.fulfill({
  status:429,contentType:'application/problem+json',json:{status:429,detail:'Download busy',retry_after_seconds:5}
 }))
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.locator('.book-export-heading button').click()
 const dialog=page.getByRole('dialog')
 await dialog.getByRole('searchbox').fill('Chapter 2000')
 await dialog.getByRole('checkbox').uncheck()
 await expect(dialog.getByRole('switch')).toHaveCount(0)
 const estimate=page.waitForRequest(r=>r.url().includes('/document/estimate')&&r.method()==='POST')
 await dialog.getByRole('button',{name:'应用选择'}).click()
 const params=new URLSearchParams((await estimate).postData()!)
 expect(params.getAll('section_ids')).toEqual(sections.slice(0,-1).map(section=>section.id))
 expect(params.get('include_read_only')).toBe('true')
 const download=page.waitForRequest(r=>r.url().includes('/document/download'))
 await page.locator('.book-exports button').last().click()
 const request=await download
 expect(request.url().length).toBeLessThan(200)
 expect(request.postData()).toBe(params.toString())
 await expect(page.locator('.document-results > [role=alert]')).toContainText('Download busy')
 const jobs=page.locator('.tts-recent-jobs')
 await jobs.getByRole('button').filter({hasText:'文本任务'}).click()
 await expect(page.locator('.document-results')).toHaveCount(0)
 await jobs.getByRole('button').filter({hasText:'文档任务'}).click()
 await expect(page.locator('.book-export-heading')).toContainText('2000 / 2000')
 await expect(page.locator('.book-exports a')).toHaveCount(4)
 expect(errors.filter(msg=>!msg.includes('429'))).toEqual([])
})

for(const width of [1440,1280,1024,720,390]){
 test(`fixed navigation and a single result surface at ${width}px`,async({page})=>{
  await page.setViewportSize({width,height:width===720?450:900})
  const {state,errors}=await fixture(page)
  await page.locator('.text-editor textarea').fill('切换后保留的文本草稿')
  const navigation=page.locator('.tts-workspace-tabs')
  await page.locator('.tts-workspace').evaluate(async element=>{await Promise.all(element.getAnimations().map(animation=>animation.finished))})
  const origin=await navigation.boundingBox()
  expect(state.detailReads).toEqual([])
  for(const name of ['文档合成','任务与结果','文本合成','任务与结果','文档合成','文本合成']){
   await page.getByRole('tab',{name,exact:true}).click()
   await page.locator('#main-content').evaluate(element=>element.scrollTo(0,0))
   const box=await navigation.boundingBox()
   expect(Math.abs(box!.x-origin!.x)).toBeLessThanOrEqual(1)
   expect(Math.abs(box!.y-origin!.y)).toBeLessThanOrEqual(1)
   expect(Math.abs(box!.width-origin!.width)).toBeLessThanOrEqual(1)
   if(name==='任务与结果')await expect(page.locator('.document-results')).toBeVisible()
   else await expect(page.locator('.tts-preview')).toBeHidden()
   expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  }
  await expect(page.locator('.text-editor textarea')).toHaveValue('切换后保留的文本草稿')
  if(width===1440||width===390)await page.screenshot({path:`/tmp/tts-unified-text-zh-${width}.png`})
  await expect(page.locator('.tts-settings')).toHaveCount(1)
  await expect(page.locator('.document-results')).toHaveCount(1)
  await page.getByRole('tab',{name:'文本合成',exact:true}).focus()
  await page.keyboard.press('ArrowRight')
  await expect(page.getByRole('tab',{name:'文档合成',exact:true})).toBeFocused()
  await page.keyboard.press('End')
  await expect(page.getByRole('tab',{name:'任务与结果',exact:true})).toHaveAttribute('aria-selected','true')
  await page.locator('.document-results select').selectOption('1')
  await page.getByRole('tab',{name:'文本合成',exact:true}).click()
  await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
  await expect(page.locator('.document-results select')).toHaveValue('1')
  if(width===1440||width===390)await page.screenshot({path:`/tmp/tts-unified-results-zh-${width}.png`})
  await page.locator('.language-switcher select:visible').first().selectOption('en-US')
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  for(const button of await navigation.getByRole('tab').all())expect((await button.boundingBox())!.height).toBeGreaterThanOrEqual(44)
  await expect(page).toHaveTitle(/Speech synthesis/)
  await expect(page.locator('vite-error-overlay')).toHaveCount(0)
  await page.screenshot({path:`/tmp/tts-unified-results-${width}.png`})
  await page.getByRole('tab',{name:'Text',exact:true}).click()
  await expect(page.getByRole('tab',{name:'Text',exact:true})).toHaveAttribute('aria-selected','true')
  await page.screenshot({path:`/tmp/tts-unified-text-${width}.png`})
  expect(errors).toEqual([])
 })
}

for(const width of [1440,390])test(`primary audio downloads retain readable contrast at ${width}px`,async({page},info)=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await fixture(page)
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 for(const kind of ['document','text']){
  if(kind==='text'){
   if(width<1024)await page.getByRole('combobox',{name:'选择任务',exact:true}).selectOption('text-result')
   else await page.locator('.tts-recent-jobs').getByRole('button').filter({hasText:'文本任务'}).click()
  }
  if(width===390&&kind==='text'){
   const play=page.locator('.audio-card .transport-row .round')
   await expect(play).toBeVisible()
   const bounds=(await play.boundingBox())!
   expect(Math.min(bounds.width,bounds.height)).toBeGreaterThanOrEqual(44)
  }
  const downloads=kind==='document'
   ? [page.getByRole('link',{name:'打开有声书',exact:true}),page.getByRole('link',{name:'整本下载 · 音频（MP3） · 轻量版',exact:true})]
   : [page.locator('.audio-card a.primary')]
  for(const download of downloads){
   await expect(download).toBeVisible()
   for(const hover of [false,true]){
    if(hover)await download.hover()
    await expect.poll(()=>download.evaluate(element=>{
     const style=getComputedStyle(element)
     const luminance=(color:string)=>{
      const channels=color.match(/[\d.]+/g)!.slice(0,3).map(value=>Number(value)/255).map(value=>value<=.04045?value/12.92:((value+.055)/1.055)**2.4)
      return channels[0]*.2126+channels[1]*.7152+channels[2]*.0722
     }
     const foreground=luminance(style.color),background=luminance(style.backgroundColor)
     return(Math.max(foreground,background)+.05)/(Math.min(foreground,background)+.05)
    })).toBeGreaterThanOrEqual(4.5)
   }
   await page.mouse.move(0,0)
  }
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  await page.screenshot({path:info.outputPath(`${kind}-download.png`)})
 }
 expect(errors).toEqual([])
})

test('submitted task is selected across queue updates without replacing a deliberate selection',async({page})=>{
 test.setTimeout(60000)
 const {state,errors}=await fixture(page)
 await page.locator('.text-editor textarea').fill('新任务')
 await page.getByRole('button',{name:'生成语音',exact:true}).click()
 await expect(page.getByRole('tab',{name:'文本合成',exact:true})).toHaveAttribute('aria-selected','true')
 await page.getByRole('button',{name:'查看本次任务',exact:true}).click()
 await expect(page.locator('.tts-task-status')).toContainText('本次文本任务')
 await expect(page.locator('.tts-succeeded-result')).toHaveCount(0)
 state.submitted!.state='running';state.submitted!.stage='synthesis';state.submitted!.progress=.4;state.submitted!.updated_at=new Date(Date.now()+1000).toISOString()
 await expect(page.locator('.tts-task-status')).toContainText('40%',{timeout:10000})
 await page.locator('.tts-recent-jobs').getByRole('button').filter({hasText:'文档任务'}).click()
 await expect(page.locator('.document-results')).toBeVisible()
 state.submitted!.state='failed';state.submitted!.stage='failed';state.submitted!.error_message='测试合成失败';state.submitted!.updated_at=new Date(Date.now()+2000).toISOString()
 await expect(page.locator('.tts-recent-jobs').getByRole('button').filter({hasText:'本次文本任务'})).toContainText('失败',{timeout:10000})
 await expect(page.locator('.document-results')).toBeVisible()
 await page.locator('.tts-recent-jobs').getByRole('button').filter({hasText:'本次文本任务'}).click()
 await expect(page.locator('.tts-task-status')).toContainText('测试合成失败')
 state.submitted!.state='cancelled';state.submitted!.stage='cancelled';state.submitted!.updated_at=new Date(Date.now()+3000).toISOString()
 await expect(page.locator('.tts-task-status')).toContainText('已取消',{timeout:10000})
 state.submitted!.state='succeeded';state.submitted!.stage='completed';state.submitted!.progress=1;state.submitted!.result={duration:1,format:'wav',artifacts:[{name:'speech.wav',path:'speech.wav',mime_type:'audio/wav',size_bytes:32044}]};state.submitted!.updated_at=new Date(Date.now()+4000).toISOString()
 await expect(page.locator('.tts-succeeded-result')).toContainText('本次文本任务',{timeout:10000})
 await expect(page.locator('.audio-card audio')).toHaveAttribute('src','/api/v1/jobs/new-job/artifacts/speech.wav')
 await page.getByRole('tab',{name:'文本合成',exact:true}).click()
 await expect(page.locator('.text-editor textarea')).toHaveValue('新任务')
 await page.getByRole('button',{name:'恢复默认配置'}).click()
 await expect(page.getByRole('tab',{name:'文本合成',exact:true})).toHaveAttribute('aria-selected','true')
 await expect(page.locator('.text-editor textarea')).toHaveValue('新任务')
 expect(errors).toEqual([])
})

test('result details expose failures and retry without replacing the selected task',async({page})=>{
 const {state}=await fixture(page)
 state.failDetail=true
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(page.locator('.tts-result-detail [role=alert]')).toContainText('详情暂时不可用')
 state.failDetail=false
 await page.locator('.tts-result-detail').getByRole('button',{name:'重新加载'}).click()
 await expect(page.locator('.document-results')).toBeVisible()
 await expect(page.locator('.tts-recent-jobs [aria-current=true]')).toContainText('文档任务')
})

test('task list distinguishes loading and failure and opens filtered task management',async({page})=>{
 const {state}=await fixture(page)
 let release:()=>void=()=>{}
 const gate=new Promise<void>(resolve=>{release=resolve})
 let count=0
 await page.route('**/api/v1/jobs',async route=>{
  count++
  if(count===1){await gate;return route.fulfill({status:503,json:{detail:'任务列表暂时不可用'}})}
  return route.fulfill({json:{items:state.jobs.map(({request:_,result:__,...job})=>job),total:2,count:2,has_more:false}})
 })
 await page.reload()
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(page.locator('.tts-task-list .resource-state.loading')).toBeVisible()
 await expect(page.locator('.tts-task-list').getByText('还没有合成结果')).not.toBeVisible()
 release()
 await expect(page.locator('.tts-task-list .resource-state.error')).toContainText('任务列表暂时不可用')
 await page.locator('.tts-task-list').getByRole('button',{name:'重试',exact:true}).click()
 await expect(page.locator('.document-results')).toBeVisible()
 await page.getByRole('button',{name:'全部合成任务与管理',exact:true}).click()
 await expect(page).toHaveURL(/#jobs$/)
 await expect(page.locator('.filter button[aria-pressed=true]')).toHaveText('TTS')
})

test('opening results pins the initial task while API submissions arrive',async({page})=>{
 const {state,errors}=await fixture(page)
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(page.locator('.document-results')).toBeVisible()
 state.jobs.unshift({...state.jobs[1],id:'api-submission',display_name:'API 新任务',created_at:new Date(Date.now()+10000).toISOString()})
 await expect(page.locator('.tts-recent-jobs')).toContainText('API 新任务',{timeout:10000})
 await expect(page.locator('.tts-recent-jobs [aria-current=true]')).toContainText('文档任务')
 await expect(page.locator('.document-results')).toBeVisible()
 expect(errors).toEqual([])
})


for(const width of [1440,390]){
 test(`document waveform paints, seeks and caches chapters at ${width}px`,async({page})=>{
  await page.setViewportSize({width,height:900})
  const {state,errors}=await fixture(page)
  expect(state.waveformReads).toEqual([])
  await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
  const canvas=page.locator('.document-results canvas')
  await expect(canvas).not.toHaveClass(/waveform-empty/)
  expect(state.waveformReads).toHaveLength(1)
  expect(await canvas.evaluate(element=>{
   const canvas=element as HTMLCanvasElement
   const data=canvas.getContext('2d')!.getImageData(0,0,canvas.width,canvas.height).data
   let colored=0
   for(let i=0;i<data.length;i+=4)if(data[i+1]>100&&data[i+3])colored++
   return colored
  })).toBeGreaterThan(500)
  await page.getByRole('button',{name:'播放',exact:true}).click()
  await expect(page.getByRole('button',{name:'暂停',exact:true})).toBeVisible()
  await page.getByRole('button',{name:'暂停',exact:true}).click()
  await canvas.focus()
  await page.keyboard.press('End')
  await expect(canvas).toHaveAttribute('aria-valuenow','1')
  await page.locator('.document-results select').selectOption('1')
  await expect(canvas).not.toHaveClass(/waveform-empty/)
  expect(state.waveformReads).toHaveLength(2)
  await expect(page.locator('.document-results audio')).toHaveAttribute('src',/part-1/)
  await page.getByText('按分段下载',{exact:true}).click()
  const parts=page.locator('.book-extra')
  const current=parts.getByRole('group',{name:'当前分段 · 第 2 段《章节 2》'})
  await expect(current.getByRole('link',{name:/下载音频/})).toHaveAttribute('href',/artifacts\/part-1\.mp3$/)
  await expect(current.getByRole('link',{name:/下载听读网页/})).toHaveAttribute('href',/mode=html_section&locale=zh-CN&section_id=part-1$/)
  const all=parts.getByRole('group',{name:'本次合成的全部 2 段'})
  await expect(all.getByRole('link',{name:/下载音频/})).toHaveAttribute('href',/mode=sections&locale=zh-CN$/)
  await expect(all.getByRole('link',{name:/下载听读网页/})).toHaveAttribute('href',/mode=html_sections&locale=zh-CN$/)
  for(const link of await parts.getByRole('link').all()){
   await expect(link).toBeVisible()
   expect((await link.boundingBox())!.height).toBeGreaterThanOrEqual(44)
  }
  await page.locator('.document-results select').selectOption('0')
  await expect(parts.getByRole('link',{name:/下载音频.*第 1 段/})).toHaveAttribute('href',/artifacts\/part-0\.mp3$/)
  await expect(parts.getByRole('link',{name:/下载听读网页.*第 1 段/})).toHaveAttribute('href',/section_id=part-0$/)
  await expect(canvas).not.toHaveClass(/waveform-empty/)
  expect(state.waveformReads).toHaveLength(2)
  await page.getByRole('tab',{name:'文本合成',exact:true}).click()
  await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
  await expect(canvas).not.toHaveClass(/waveform-empty/)
  expect(state.waveformReads).toHaveLength(2)
  expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
  await expect(page).toHaveTitle(/语音合成/)
  await expect(page.locator('vite-error-overlay')).toHaveCount(0)
  await page.screenshot({path:`/tmp/tts-waveform-${width}.png`})
  expect(errors).toEqual([])
 })
}

test('waveform failure allows playback and recovers with retry',async({page})=>{
 const {state,errors}=await fixture(page)
 state.failWaveform=true
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 const retry=page.getByRole('button',{name:'重试波形'})
 await expect(retry).toBeVisible()
 await page.getByRole('button',{name:'播放',exact:true}).click()
 await expect(page.getByRole('button',{name:'暂停',exact:true})).toBeVisible()
 state.failWaveform=false
 await retry.click()
 await expect(page.locator('.document-results canvas')).not.toHaveClass(/waveform-empty/)
 expect(state.waveformReads).toHaveLength(2)
 expect(errors.filter(error=>!error.includes('503'))).toEqual([])
})

test('ordered sequence waveforms load only for visible items',async({page})=>{
 const {state,errors}=await fixture(page)
 const job=state.jobs[0]
 job.result={duration:50,sequence:{contract_version:1,items:Array.from({length:50},(_,i)=>({id:`turn-${i}`,artifact_name:`item-${i}.wav`,duration:1,sample_rate:16000}))}}
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 const canvases=page.locator('.tts-sequence-results canvas')
 await expect(canvases.first()).not.toHaveClass(/waveform-empty/)
 expect(state.waveformReads.length).toBeLessThan(10)
 await canvases.last().scrollIntoViewIfNeeded()
 await expect(canvases.last()).not.toHaveClass(/waveform-empty/)
 expect(state.waveformReads.some(url=>url.includes('item-49.wav'))).toBeTruthy()
 expect(state.waveformReads.length).toBeLessThan(15)
 expect(errors).toEqual([])
})

test('changing chapter ignores a pending old waveform',async({page})=>{
 const {state,errors}=await fixture(page)
 let release!:()=>void
 const gate=new Promise<void>(resolve=>{release=resolve})
 let started!:()=>void
 const requested=new Promise<void>(resolve=>{started=resolve})
 await page.route('**/part-0.mp3/waveform',async route=>{
  started();await gate
  await route.fulfill({json:{artifact_name:'part-0.mp3',duration:1,waveform:Array(240).fill(.99)}}).catch(()=>{})
 })
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await requested
 await expect(page.locator('.document-results canvas')).toHaveClass(/waveform-empty/)
 await page.locator('.document-results select').selectOption('1')
 await expect(page.locator('.document-results canvas')).not.toHaveClass(/waveform-empty/)
 const image=await page.locator('.document-results canvas').evaluate(element=>(element as HTMLCanvasElement).toDataURL())
 release()
 await page.getByRole('tab',{name:'文本合成',exact:true}).click()
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(page.locator('.document-results select')).toHaveValue('1')
 await expect(page.locator('.document-results canvas')).not.toHaveClass(/waveform-empty/)
 // Cached peaks can arrive before ResizeObserver paints the remounted canvas.
 await expect.poll(()=>page.locator('.document-results canvas').evaluate(element=>(element as HTMLCanvasElement).toDataURL())).toBe(image)
 expect(state.waveformReads).toHaveLength(1)
 expect(errors).toEqual([])
})

test('single text uses its persisted waveform without another request',async({page})=>{
 const {state,errors}=await fixture(page)
 state.jobs[0].result={duration:1,format:'wav',waveform:Array(240).fill(.4),artifacts:[{name:'speech.wav',path:'speech.wav',mime_type:'audio/wav',size_bytes:32044}]}
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(page.locator('.audio-card canvas')).not.toHaveClass(/waveform-empty/)
 expect(state.waveformReads).toEqual([])
 expect(errors).toEqual([])
})

test('cancel and retry the selected task in place',async({page})=>{
 const {state,errors}=await fixture(page)
 const job=state.jobs[0]
 job.state='running'
 job.stage='synthesis'
 await page.route(url=>url.pathname===`/api/v1/jobs/${job.id}/document/section-summary`,route=>
  route.fulfill({json:{total:2,generating_position:null,completed:[],selected_audio:null,missing:[]}}))
 const calls:string[]=[]
 for(const action of ['cancel','retry']){
  await page.route(`**/jobs/${job.id}/${action}`,async route=>{
   calls.push(action)
   job.state=action==='cancel'?'cancelled':'queued'
   job.stage=job.state
   job.updated_at=new Date().toISOString()
   await route.fulfill({json:job})
  })
 }
 await page.reload()
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 const status=page.locator('.tts-task-status')
 await expect(status.getByText('分段生成后即可试听')).toBeVisible()
 await status.getByRole('button',{name:'取消任务',exact:true}).click()
 await page.keyboard.press('Escape')
 await expect(status.getByRole('button',{name:'取消任务',exact:true})).toBeFocused()
 await expect.poll(()=>calls).toEqual([])
 await status.getByRole('button',{name:'取消任务',exact:true}).click()
 await page.getByRole('dialog').getByRole('button',{name:'取消任务',exact:true}).click()
 await expect(status).toContainText('已取消')
 await status.getByRole('button',{name:'重试任务',exact:true}).click()
 await expect(status).toContainText('等待处理')
 expect(calls).toEqual(['cancel','retry'])
 expect(errors).toEqual([])
})

for(const [width,height] of [[1440,900],[390,844]])test(`in-progress document playback at ${width}px`,async({page},info)=>{
 await page.setViewportSize({width,height})
 test.setTimeout(45000)
 await page.emulateMedia({reducedMotion:'reduce'})
 const {state,errors}=await fixture(page)
 const job=state.jobs[0]
 job.display_name='产品使用指南'
 job.state='running'
 job.stage='document_synthesis'
 job.progress=.23
 state.jobs[1].display_name='访谈开场白'
 const sections=Array.from({length:29},(_,index)=>({id:`part-${index}`,position:index+1,title:index===0?'使用前须知':`操作指南 ${index+1}`}))
 let completed=sections.slice(0,5)
 let failed=false
 const system=await systemFor(page)
 await page.route('**/api/v1/system',route=>route.fulfill({json:{...system,bind:'127.0.0.1:20810',offline:true,services:['asr','tts']}}))
 await page.route(url=>url.pathname===`/api/v1/jobs/${job.id}/document/section-summary`,route=>{
  if(failed)return route.fulfill({status:503,json:{detail:'分段列表暂时不可用'}})
  const id=new URL(route.request().url()).searchParams.get('section_id')
  const item=completed.find(section=>section.id===id)||completed[0]
  const waveform=Array.from({length:155},(_,i)=>.12+.62*Math.pow(Math.abs(Math.sin(i*.165)*Math.sin(i*1.73)),1.4))
  return route.fulfill({json:{total:29,generating_position:6,completed,selected_audio:{id:item.id,duration:20,waveform},missing:[]}})
 })
 await page.reload()
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 const status=page.locator('.tts-task-status')
 const chooser=status.getByRole('combobox',{name:'选择试听分段'})
 await expect(status).toContainText('正在生成第 6 段')
 await expect(status).toContainText('已完成 5 段，共 29 段')
 await expect(chooser.locator('option')).toHaveCount(5)
 await expect(status.locator('canvas')).not.toHaveClass(/waveform-empty/)
 await page.evaluate(()=>document.fonts.ready)
 const snapshot=`tts-running-${width}.png`
 if(process.env.AUDIO_INTEL_VISUAL_BASELINE==='1'){
  await expect(page).toHaveScreenshot(snapshot,{animations:'disabled',maxDiffPixelRatio:.002})
 }else await page.screenshot({animations:'disabled',path:info.outputPath(snapshot)})
 await chooser.selectOption('part-1')
 const audio=status.locator('audio')
 await status.getByRole('button',{name:'播放',exact:true}).click()
 await expect.poll(()=>audio.evaluate((player:HTMLAudioElement)=>player.currentTime)).toBeGreaterThan(0)
 completed=[...completed,sections[20]]
 await expect(chooser.locator('option')).toHaveCount(6,{timeout:12000})
 await expect(chooser).toHaveValue('part-1')
 await expect.poll(()=>audio.evaluate((player:HTMLAudioElement)=>player.paused)).toBe(false)
 await expect(status.getByRole('link',{name:'下载此段 MP3'})).toHaveAttribute('href',/part-1\/audio$/)
 failed=true
 await expect(status.getByText('分段列表暂时不可用')).toBeVisible({timeout:12000})
 await expect(chooser).toHaveValue('part-1')
 failed=false
 await status.getByRole('button',{name:'重试',exact:true}).click()
 await expect(status.getByText('分段列表暂时不可用')).toHaveCount(0)
 await chooser.selectOption('part-20')
 const download=status.getByRole('link',{name:'下载此段 MP3'})
 await expect(download).toHaveAttribute('href',/part-20\/audio$/)
 const downloaded=page.waitForEvent('download')
 await download.click()
 expect((await downloaded).url()).toMatch(/part-20\/audio$/)
 for(const control of [chooser,status.getByRole('button',{name:'播放',exact:true}),status.getByRole('button',{name:'取消任务'}),status.getByRole('link',{name:'下载此段 MP3'})]){
  const box=await control.boundingBox()
  expect(Math.min(box!.width,box!.height)).toBeGreaterThanOrEqual(44)
 }
 await status.getByRole('button',{name:'播放',exact:true}).click()
 await expect(status.getByRole('button',{name:'暂停',exact:true})).toBeVisible()
 await page.getByRole('tab',{name:'文本合成',exact:true}).click()
 await expect.poll(()=>audio.evaluate((player:HTMLAudioElement)=>player.paused)).toBe(true)
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(chooser).toHaveValue('part-20')
 await page.locator('.language-switcher select:visible').first().selectOption('en-US')
 await expect(status.getByRole('combobox',{name:'Choose a section to play'})).toHaveValue('part-20')
 job.display_name='A long document title repeated across a narrow result detail '.repeat(4).trim()
 job.updated_at=new Date().toISOString()
 await expect(status.getByRole('heading',{name:job.display_name,exact:true})).toBeVisible({timeout:12000})
 await expect.poll(()=>page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 await expect.poll(()=>status.evaluate(panel=>panel.scrollWidth-panel.clientWidth)).toBeLessThanOrEqual(1)
 job.state='succeeded'
 job.stage='completed'
 job.progress=1
 job.updated_at=new Date().toISOString()
 job.result!.document!.sections=sections.map(section=>({id:section.id,index:section.position,title:section.title,sample_rate:16000,artifact_name:`${section.id}.mp3`,duration:20}))
 await expect(page.getByRole('link',{name:'Open audiobook',exact:true})).toBeVisible({timeout:12000})
 await expect(page.getByRole('combobox',{name:'Choose a section to play'})).toHaveValue('20')
 expect(errors.filter(error=>!error.includes('503'))).toEqual([])
})
