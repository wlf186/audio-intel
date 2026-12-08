import {test,expect} from './fixtures'
import {uxFixture} from './ux-fixtures'

for(const width of [1440,390])test('chronological guide and overview at '+width,async({page})=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 const guide={id:'1'.repeat(32),sections:[0,3].map(i=>({anchor:'scene-'+i,start:i*2,title:'议题'+i,summary:'议题小结'+i,children:i?[]:[{anchor:'scene-1',start:2,title:'议题内小节',summary:'小节有具体内容'}]}))}
 await page.route('**/api/v1/jobs/*/transcript-guide',r=>r.fulfill({json:{state:'ready',guide}}))
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(page.locator('.reading-content')).toContainText('议题小结0')
 await page.getByRole('button',{name:'只看标题与小结'}).click()
 await expect(page.locator('.guide-overview')).toContainText('议题小结3')
 await page.locator('.guide-overview summary').click()
 await expect(page.locator('.guide-overview')).toContainText('小节有具体内容')
 await expect(page.locator('.reading-content img')).toHaveCount(0)
 await page.locator('.guide-overview').getByRole('button',{name:/议题3/}).click()
 await expect(page.locator('.video-transcript')).toBeVisible()
 await expect(page.locator('.reading-content img').first()).toBeVisible()
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
 if(width>1000){
  const visible=await page.locator('.video-transcript').evaluate(el=>{
   const bounds=el.getBoundingClientRect()
   let top=Math.max(0,bounds.top),bottom=Math.min(innerHeight,bounds.bottom)
   for(let p=el.parentElement;p;p=p.parentElement)if(getComputedStyle(p).overflowY!=='visible'){
    const b=p.getBoundingClientRect();top=Math.max(top,b.top);bottom=Math.min(bottom,b.bottom)
   }
   return {height:bottom-top,ratio:(bottom-top)/el.closest('.result-panel')!.getBoundingClientRect().height}
  })
  expect(visible.ratio).toBeGreaterThanOrEqual(.60)
  expect(visible.height).toBeGreaterThanOrEqual(360)
 }
 await page.screenshot({path:'/tmp/transcript-guide-'+width+'.png'})
 expect(errors).toEqual([])
})

test('generate a guide and return from the directory to an original passage',async({page})=>{
 const {errors}=await uxFixture(page)
 const profiles=['qwen','kimi'].map((model,i)=>({model,name:model,profile_id:String(i+1).repeat(32),base_url:'http://'+model+'.invalid/v1',verified_at:'2026-01-01'}))
 await page.route('**/settings/external-models/profiles',r=>r.fulfill({json:{profiles,default_id:profiles[0].profile_id}}))
 let generated=false
 const guide={id:'1'.repeat(32),sections:[{anchor:'scene-3',title:'培训安排',summary:'八月开展培训。',start:6}]}
 await page.route('**/api/v1/jobs/*/transcript-guide',r=>{
  if(r.request().method()==='POST'){
   expect(r.request().headers()['idempotency-key']).toBeTruthy()
   expect(r.request().postDataJSON()).toEqual({profile_id:profiles[1].profile_id,expected_service:{model:'kimi',base_url:profiles[1].base_url}})
   generated=true
   return r.fulfill({status:202,json:{enabled:true,state:'queued',guide:null}})
  }
  return r.fulfill({json:{enabled:true,state:generated?'ready':'idle',guide:generated?guide:null}})
 })
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByRole('button',{name:'提炼标题与小结',exact:true}).click()
 const dialog=page.getByRole('dialog')
 await expect(dialog.getByRole('combobox')).toHaveValue(profiles[0].profile_id)
 await dialog.getByRole('button',{name:'取消'}).click()
 expect(generated).toBe(false)
 await page.getByRole('button',{name:'提炼标题与小结',exact:true}).click()
 await dialog.getByRole('combobox').selectOption(profiles[1].profile_id)
 expect(generated).toBe(false)
 await dialog.getByRole('button',{name:'开始提炼'}).click()
 await expect(page.locator('.video-transcript')).toContainText('八月开展培训')
 const directory=page.getByRole('button',{name:'导读目录',exact:true})
 if(await directory.isVisible())await directory.click()
 await page.getByRole('navigation',{name:'导读目录'}).getByRole('button',{name:/培训安排/}).click()
 await expect(page.getByRole('dialog')).toHaveCount(0)
 await expect(page.locator('[data-reader-id="scene-3"]')).toBeInViewport()
 expect(errors).toEqual([])
})

test('external model settings display the result of an image check',async({page})=>{
 const {errors}=await uxFixture(page)
 const root='**/api/v1/settings/external-models'
 const config={profile_id:'a'.repeat(32),name:'Vision',model:'vision',base_url:'http://localhost/v1',enabled:true,use_proxy:false,context_length:32768,max_output_tokens:4096,verified_at:'2026-12-01T00:00:00Z'}
 await page.route(root,r=>r.fulfill({json:config}))
 await page.route(root+'/profiles',r=>r.fulfill({json:{profiles:[config],default_id:config.profile_id}}))
 await page.route(root+'/profiles/*/modalities/image',r=>r.fulfill({json:{state:'verified',checked_at:new Date().toISOString()}}))
 await page.goto('/#system')
 await page.getByText('外接模型服务设置',{exact:true}).click()
 await page.getByText('多模态能力验证',{exact:true}).click()
 await page.getByRole('button',{name:'验证单图'}).click()
 await expect(page.locator('.model-probe').first()).toContainText('识别正确')
 await expect(page.locator('.model-probe').last()).toContainText('尚未验证')
 expect(errors).toEqual([])
})

for(const width of [1440,390])test('inspect a failed guide without moving the transcript at '+width,async({page})=>{
 await page.setViewportSize({width,height:width===390?844:900})
 const {errors}=await uxFixture(page)
 const id='a'.repeat(32)
 const profile={profile_id:id,name:'Office',model:'qwen',base_url:'http://qwen.invalid/v1',verified_at:'2026-01-01'}
 await page.route('**/settings/external-models/profiles',r=>r.fulfill({json:{profiles:[profile],default_id:id}}))
 let posts=0
 await page.route('**/api/v1/jobs/*/transcript-guide',r=>{
  if(r.request().method()==='POST')posts++
  return r.fulfill({json:{enabled:true,state:'failed',guide:null,error_code:'output',profile_id:id,model:'qwen'}})
 })
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 const trigger=page.getByRole('button',{name:'导读失败 · 查看'})
 await expect(trigger).toBeVisible()
 const reader=page.locator('.reading-content')
 await expect(page.locator('[data-reader-id="scene-0"]')).toBeVisible()
 await expect(page.locator('.media-loading')).toHaveCount(0)
 await page.evaluate(()=>document.fonts.ready)
 if(width===1440)await expect(page.locator('.timeline-waveform')).toHaveAttribute('data-track','original')
 const top=await reader.evaluate(el=>el.getBoundingClientRect().top)
 await trigger.click()
 const dialog=page.getByRole('dialog')
 await expect(dialog).toContainText('上次提炼失败 · qwen')
 await expect(dialog.getByRole('combobox')).toHaveValue(id)
 expect(await reader.evaluate(el=>el.getBoundingClientRect().top)).toBeCloseTo(top,0)
 expect(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBeTruthy()
 await page.screenshot({path:'/tmp/guide-recovery-'+width+'.png'})
 await page.keyboard.press('Escape')
 await expect(trigger).toBeFocused()
 expect(posts).toBe(0)
 expect(errors).toEqual([])
})

for(const width of [1440,390])test('retry a historical guide status at '+width,async({page})=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 let reads=0
 let release!:()=>void
 const pending=new Promise<void>(resolve=>{release=resolve})
 await page.route('**/api/v1/jobs/*/transcript-guide',async route=>{
  expect(route.request().method()).toBe('GET')
  if(++reads===1)return route.fulfill({status:503,json:{detail:'暂时无法读取导读'}})
  await pending
  return route.fulfill({json:{enabled:true,state:'idle',guide:null}})
 })
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(page.getByRole('alert').filter({hasText:'暂时无法读取导读'})).toBeVisible()
 await page.getByRole('button',{name:'状态读取失败 · 重新加载'}).click()
 await expect(page.getByRole('button',{name:'正在读取导读状态…'})).toBeDisabled()
 await expect(page.locator('.video-transcript')).toBeVisible()
 release()
 await expect(page.getByRole('button',{name:'提炼标题与小结',exact:true})).toBeVisible()
 expect(reads).toBe(2)
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 expect(errors).toEqual([])
})

for(const width of [1440,390])test('continue context failure with remaining calls at '+width,async({page})=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 const activity={run_id:'existing',phase:'extract',done:2,total:7,used:3,call_limit:10,estimate:8,repairs:1}
 let attempts=0
 await page.route('**/transcript-guide',r=>r.fulfill({json:{enabled:true,state:attempts?'queued':'failed',model:'qwen3.5:9b',error_code:'contextWindow',activity}}))
 await page.route('**/transcript-guide/resume',r=>{
  expect(r.request().postDataJSON()).toEqual({run_id:'existing',max_llm_calls:10})
  attempts++
  return r.fulfill({status:202,json:activity})
 })
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByRole('button',{name:'导读失败 · 查看'}).click()
 const dialog=page.getByRole('dialog')
 await expect(dialog).toContainText('剩余 7 次')
 await expect(dialog).toContainText('从第 3 批继续')
 expect(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBe(true)
 expect(attempts).toBe(0)
 await dialog.getByRole('button',{name:'继续上次提炼'}).click()
 await expect(dialog).toHaveCount(0)
 expect(attempts).toBe(1)
 expect(errors).toEqual([])
})

for(const width of [1440,390])test('inspect and retry one marked source excerpt at '+width,async({page})=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 const activity={run_id:'run',state:'ready',used:10,call_limit:10,total:1,done:1}
 const section={anchor:'scene-0',start:0,title:'培训安排',summary:'八月开班。',method:'source_excerpt'}
 const guide={id:'published',usage:activity,sections:[section]}
 let attempts=0
 await page.route('**/transcript-guide',r=>r.fulfill({json:{enabled:true,state:'ready',model:'qwen',activity,guide}}))
 await page.route('**/settings/external-models/profiles',r=>r.fulfill({json:{profiles:[]}}))
 await page.route('**/transcript-guide/resume',r=>{
  expect(r.request().postDataJSON()).toEqual({run_id:'run',max_llm_calls:11,section:{guide_id:'published',anchor:'scene-0',level:1}})
  attempts++
  return r.fulfill({status:202,json:activity})
 })
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(page.locator('.reading-content')).toContainText('原文摘录')
 await page.getByRole('button',{name:'导读详情'}).click()
 const dialog=page.getByRole('dialog')
 expect(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth)).toBe(true)
 await dialog.getByRole('button',{name:/仅重提此段.*11/}).click()
 await expect(dialog).toHaveCount(0)
 expect(attempts).toBe(1)
 expect(errors).toEqual([])
})
