import {closeOptimizationDetails,closeReadingOptions,showOptimizationDetails,showReadingOptions} from './reader-helpers'
import {test,expect,capabilitiesFor} from './fixtures'
import {uxFixture} from './ux-fixtures'
const settingsPath='/api/v1/settings/transcript-optimization'

for(const width of [1440,390])test(`optimization reading and comparison ${width}`,async({page},testInfo)=>{
 await page.setViewportSize({width,height:900})
 const {state,errors}=await uxFixture(page)
 const run={id:'opt1',job_id:state.job.id,state:'succeeded',published:true,model:'qwen3.5:9b',total_chars:100,completed_chars:100,completed_units:1,total_units:1,activity_chars:0,progress:1,revision:1,error:null,created_at:state.job.created_at,updated_at:state.job.updated_at}
 await page.route('**/api/v1/jobs/*/transcript-optimization',route=>route.fulfill({json:{enabled:true,published:run,candidate:null}}))
 const paragraphs=[{id:'p1',ordinal:0,speaker:'s0',speaker_label:'Alice',start:0,end:2,original_text:'那个我们我们周五先测试，预算15万元，不是50万元。',text:'我们周五先测试，预算15万元，不是50万元。',segment_ids:[0]}]
 await page.route('**/transcript-optimization/result?*',route=>route.fulfill({json:{run_id:'opt1',complete:true,model:run.model,paragraphs,scenes:[]}}))
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByRole('button',{name:'优化稿',exact:true}).click()
 await expect(page.locator('.optimization-reader')).toContainText('我们周五先测试，预算15万元，不是50万元。')
 await page.locator('.optimization-modes').getByRole('button',{name:'对照',exact:true}).click()
 await expect(page.locator('.optimization-reader')).toContainText('那个我们我们')
 await expect(page.locator('.optimization-reader')).toContainText('不是50万元')
 await page.screenshot({path:testInfo.outputPath('optimization-comparison.png'),fullPage:true})
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 await showReadingOptions(page)
 await expect(page.getByLabel('显示改动',{exact:true})).toBeChecked()
 await closeReadingOptions(page)
 await showReadingOptions(page)
 await page.getByLabel('显示改动',{exact:true}).uncheck()
 await closeReadingOptions(page)
 await expect(page.locator('.optimization-reader del')).toHaveCount(0)
 await showReadingOptions(page)
 await page.getByLabel('显示改动',{exact:true}).check()
 await closeReadingOptions(page)
 await expect(page.locator('.optimization-reader del')).not.toHaveCount(0)
 await page.getByRole('button',{name:'原文',exact:true}).click()
 await expect(page.locator('.video-section').first()).toBeVisible()
 expect(errors).toEqual([])
})
for(const width of [1440,390])test(`optimization settings ${width}`,async({page},testInfo)=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 let config={base_url:'',model:'',use_proxy:false,enabled:false,verified_at:'',context_length:32768,model_context_length:262144}
 const actions:string[]=[]
 await page.route(url=>url.pathname===settingsPath+'/profiles',route=>route.fulfill({json:{default_id:null,profiles:[]}}))
 await page.route('**/api/v1/settings/transcript-optimization',async route=>{
  if(route.request().method()==='PUT'){
   actions.push('save')
   const body=route.request().postDataJSON()
   expect(body.verification_token).toBe('verified')
   config={...config,...body,verified_at:'2026-10-23'}
  }
  await route.fulfill({json:config})
 })
 await page.route('**/settings/transcript-optimization/discover',route=>route.fulfill({json:{models:[{name:'qwen3.5:9b'}]}}))
 await page.route('**/settings/transcript-optimization/verify',route=>{
  actions.push('verify')
  return route.fulfill({json:{...config,...route.request().postDataJSON(),verified_at:'2026-10-23',verification_token:'verified'}})
 })
 await page.goto('/#system')
 await page.getByText('表达优化服务设置',{exact:true}).click()
 const panel=page.locator('.optimization-settings')
 await panel.getByLabel('服务地址').fill('http://iollama:11434')
 await panel.getByRole('button',{name:'获取模型',exact:true}).click()
 await panel.getByLabel('优化模型',{exact:true}).fill('qwen3.5:9b')
 await panel.getByLabel('启用表达优化').check()
 await panel.getByRole('button',{name:'验证并保存',exact:true}).click()
 await expect(panel).toContainText('配置已保存')
 expect(config.enabled).toBeTruthy()
 expect(actions).toEqual(['verify','save'])
 await panel.scrollIntoViewIfNeeded()
 if(width===1440)for(const row of await panel.locator('.optimization-connection:has(button)').all()){
  const field=await row.locator('input,select').boundingBox(),button=await row.locator('button').boundingBox()
  expect(Math.abs(field!.y+field!.height-button!.y-button!.height)).toBeLessThanOrEqual(1)
 }
 if(width===390)for(const control of await panel.locator('button:visible,input[type="url"]:visible,input[type="number"]:visible,input[type="text"]:visible,input[type="password"]:visible,select:visible,.optimization-check:visible').all()){
  expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44)
 }
 await page.screenshot({path:testInfo.outputPath('optimization-settings.png'),fullPage:true})
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 expect(errors).toEqual([])
})
test('optimization create pause resume and delete',async({page})=>{
 const {state,errors}=await uxFixture(page)
 let candidate:Record<string,unknown>|null=null
 const paths:string[]=[]
 const jobPath=`/api/v1/jobs/${state.job.id}/transcript-optimization`
 const primary={profile_id:'a'.repeat(32),name:'Primary',model:'qwen3.5:9b',enabled:true,base_url:'http://localhost:11434/v1',verified_at:'2026-12-01'}
 const alternative={...primary,profile_id:'b'.repeat(32),name:'Alternative'}
 const estimates:string[]=[]
 await page.route(url=>url.pathname===settingsPath,route=>route.fulfill({json:primary}))
 await page.route(url=>url.pathname===settingsPath+'/profiles',route=>route.fulfill({json:{default_id:primary.profile_id,profiles:[primary,alternative]}}))
 await page.route(url=>url.pathname===jobPath+'/estimate',route=>{
  const {profile_id}=route.request().postDataJSON() as {profile_id:string}
  expect([primary.profile_id,alternative.profile_id]).toContain(profile_id)
  estimates.push(profile_id)
  return route.fulfill({json:{estimated_calls:1,used_calls:0,minimum_limit:1,recommended_limit:3,max_llm_calls:3,hard_limit:3,can_start:true,sufficient:true,fingerprint:profile_id.repeat(2),breakdown:{generation:1}}})
 })
 await page.route(url=>[jobPath,jobPath+'/pause',jobPath+'/resume'].includes(url.pathname),async route=>{
  const request=route.request(),path=new URL(request.url()).pathname
  if(request.method()==='POST'){
   paths.push(path)
   if(path.endsWith('/pause'))candidate={...candidate,state:'paused'}
   else if(path.endsWith('/resume'))candidate={...candidate,state:'running'}
   else{
    expect(request.headers()['idempotency-key']).toBeTruthy()
    expect(request.postDataJSON()).toMatchObject({profile_id:alternative.profile_id,estimate_fingerprint:alternative.profile_id.repeat(2)})
    candidate={id:'candidate',job_id:state.job.id,state:'running',published:false,model:'qwen3.5:9b',total_chars:100,completed_chars:0,completed_units:0,total_units:2,activity_chars:0,progress:0,revision:1,error:null}
   }
  }
  if(request.method()==='DELETE'){candidate=null;await route.fulfill({status:204});return}
  await route.fulfill({json:{enabled:true,published:null,candidate}})
 })
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByRole('button',{name:'表达优化',exact:true}).click()
 const setup=page.getByRole('dialog')
 await setup.getByRole('combobox',{name:'优化模型',exact:true}).selectOption(alternative.profile_id)
 await expect.poll(()=>estimates.at(-1)).toBe(alternative.profile_id)
 await setup.getByRole('button',{name:'开始优化',exact:true}).click()
 await showOptimizationDetails(page)
 await expect(page.locator('.optimization-workflow')).toContainText('正在优化')
 await page.locator('.optimization-workflow').getByRole('button',{name:'暂停',exact:true}).click()
 await expect(page.locator('.optimization-workflow')).toContainText('已暂停')
 await page.getByRole('button',{name:'继续优化',exact:true}).click()
 await showOptimizationDetails(page)
 await expect(page.locator('.optimization-workflow')).toContainText('正在优化')
 await closeOptimizationDetails(page)
 await page.getByRole('button',{name:'表达优化',exact:true}).click();await page.locator('.optimization-management summary').click()
 await page.getByRole('button',{name:'删除优化数据',exact:true}).click()
 await page.getByRole('dialog').getByRole('button',{name:'删除优化数据',exact:true}).click()
 await expect(page.locator('.optimization-workflow')).toHaveCount(0)
 expect(paths).toHaveLength(3)
 expect(errors).toEqual([])
})

for(const width of [1440,390])for(const action of ['pause','delete'] as const)test(`optimization ${action} survives an older status response at ${width}px`,{tag:'@timing'},async({page,responseGate},testInfo)=>{
 await page.setViewportSize({width,height:900})
 await page.clock.install()
 await page.clock.pauseAt(new Date())
 const {state,errors}=await uxFixture(page)
 const running={id:'candidate',job_id:state.job.id,state:'running',published:false,model:'test-model',total_chars:100,completed_chars:10,completed_units:1,total_units:10,activity_chars:0,progress:.1,revision:1,error:null,created_at:state.job.created_at,updated_at:state.job.updated_at}
 let candidate:Record<string,unknown>|null=running
 let reads=0,oldDelivered=false
 const old=responseGate(),fresh=responseGate()
 await page.route('**/transcript-optimization**',async route=>{
  const request=route.request()
  if(new URL(request.url()).pathname.endsWith('/usage'))return route.fallback()
  if(request.method()==='POST'){candidate={...running,state:'paused',revision:2};await route.fulfill({json:{enabled:true,published:null,candidate}});return}
  if(request.method()==='DELETE'){candidate=null;await route.fulfill({status:204});return}
  reads++
  if(reads===2){await old.hold();try{await route.fulfill({json:{enabled:true,published:null,candidate:running}})}finally{oldDelivered=true};return}
  if(reads>2)await fresh.hold()
  await route.fulfill({json:{enabled:true,published:null,candidate}})
 })
 await page.goto('/#asr')
 await expect(page).toHaveTitle(/Sandevistan-Audio/)
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await showOptimizationDetails(page)
 await expect(page.locator('.optimization-workflow')).toContainText('正在优化')
 await page.clock.runFor(2000)
 await old.arrived
 if(action==='pause')await showOptimizationDetails(page)
 if(action==='pause')await page.locator('.optimization-workflow').getByRole('button',{name:'暂停',exact:true}).click()
 else{
  await closeOptimizationDetails(page)
 await page.getByRole('button',{name:'表达优化',exact:true}).click();await page.locator('.optimization-management summary').click()
  await page.getByRole('button',{name:'删除优化数据',exact:true}).click()
  await page.getByRole('dialog').getByRole('button',{name:'删除优化数据',exact:true}).click()
 }
 await fresh.arrived
 if(action==='pause')await expect(page.locator('.optimization-workflow')).toContainText('已暂停')
 else await expect(page.locator('.optimization-workflow')).toHaveCount(0)
 old.release()
 await expect.poll(()=>oldDelivered).toBe(true)
 if(action==='pause')await expect(page.getByRole('button',{name:'继续优化',exact:true})).toBeVisible()
 else await expect(page.getByRole('button',{name:'表达优化',exact:true})).toBeVisible()
 const response=page.waitForResponse(r=>new URL(r.url()).pathname.endsWith('/transcript-optimization')&&r.request().method()==='GET')
 fresh.release()
 expect(await (await response).finished()).toBeNull()
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 await page.screenshot({path:testInfo.outputPath('optimization-status-after-action.png')})
 expect(errors).toEqual([])
})

for(const width of [1440,390])test(`optimization result loading error and retry at ${width}px`,{tag:'@timing'},async({page,responseGate})=>{
 await page.setViewportSize({width,height:900})
 const {state,errors}=await uxFixture(page)
 const run={id:'published',job_id:state.job.id,state:'succeeded',published:true,model:'test-model',total_chars:10,completed_chars:10,completed_units:1,total_units:1,activity_chars:0,progress:1,revision:1,error:null,created_at:state.job.created_at,updated_at:state.job.updated_at}
 const gate=responseGate();let reads=0
 await page.route('**/api/v1/jobs/*/transcript-optimization',route=>route.fulfill({json:{enabled:true,published:run,candidate:null}}))
 await page.route('**/transcript-optimization/result?*',async route=>{
  if(++reads===1){await gate.hold();await route.fulfill({status:503,json:{detail:'Temporary optimization read failure'}});return}
  await route.fulfill({json:{run_id:run.id,complete:true,model:run.model,paragraphs:[{id:'p1',ordinal:0,speaker:'s0',speaker_label:'Alice',start:0,end:2,original_text:'预算15万元，不是50万元。',text:'预算15万元，不是50万元。',segment_ids:[0]}],scenes:[]}})
 })
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByRole('button',{name:'优化稿',exact:true}).click()
 await gate.arrived
 const reader=page.locator('.optimization-reader')
 await expect(reader).toHaveAttribute('aria-busy','true')
 await expect(reader.locator('.optimization-paragraph')).toHaveCount(0)
 gate.release()
 await expect(reader.getByRole('alert')).toContainText('Temporary optimization read failure')
 await reader.getByRole('button',{name:'重试',exact:true}).click()
 await expect(reader).toContainText('预算15万元，不是50万元。')
 await expect(reader).toHaveAttribute('aria-busy','false')
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 expect(reads).toBe(2)
 expect(errors).toEqual([])
})

for(const width of [1440,390])test(`optimization settings retry and obsolete verification at ${width}px`,{tag:'@timing'},async({page,responseGate})=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 const first=responseGate(),verify=responseGate();let reads=0,verificationDone=false
 const config={base_url:'http://first.invalid:11434',model:'',use_proxy:false,enabled:false}
 await page.route(url=>url.pathname===settingsPath+'/profiles',route=>route.fulfill({json:{default_id:null,profiles:[]}}))
 await page.route('**/api/v1/settings/transcript-optimization',async route=>{
  if(++reads===1){await first.hold();await route.fulfill({status:503,json:{detail:'Settings temporarily unavailable'}});return}
  await route.fulfill({json:config})
 })
 await page.route('**/transcript-optimization/discover',route=>route.fulfill({json:{models:[{name:'test-model'}]}}))
 await page.route('**/transcript-optimization/verify',async route=>{
  await verify.hold()
  try{await route.fulfill({json:{...config,model:'test-model',verified_at:'2026-10-25',verification_token:'old-profile',context_length:16384,model_context_length:32768}})}finally{verificationDone=true}
 })
 await page.goto('/#system')
 await page.getByText('表达优化服务设置',{exact:true}).click()
 const panel=page.locator('.optimization-settings')
 await first.arrived
 await expect(panel.getByRole('status')).toBeVisible()
 await expect(panel.getByLabel('服务地址')).toHaveCount(0)
 first.release()
 await expect(panel.getByRole('alert')).toContainText('Settings temporarily unavailable')
 await panel.getByRole('button',{name:'重试',exact:true}).click()
 await expect(panel.getByLabel('服务地址')).toHaveValue(config.base_url)
 await panel.getByRole('button',{name:'获取模型',exact:true}).click()
 await panel.getByLabel('优化模型',{exact:true}).fill('test-model')
 await panel.getByRole('button',{name:'重新验证',exact:true}).click()
 await verify.arrived
 await panel.getByLabel('服务地址').fill('http://second.invalid:11434')
 verify.release()
 await expect.poll(()=>verificationDone).toBe(true)
 await expect(panel.getByLabel('服务地址')).toHaveValue('http://second.invalid:11434')
 await expect(panel.getByLabel('启用表达优化')).not.toBeChecked()
 await expect(panel.getByLabel('优化模型',{exact:true})).toHaveValue('')
 await expect(panel.getByRole('button',{name:'验证并保存',exact:true})).toBeDisabled()
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 expect(errors).toEqual([])
})

for(const width of [1440,390])test(`optimization task switch rejects an older draft at ${width}px`,{tag:'@timing'},async({page,responseGate},testInfo)=>{
 await page.setViewportSize({width,height:900})
 const {state,errors}=await uxFixture(page)
 const other=structuredClone(state.job)
 other.id='optimization-other';other.display_name='第二任务.wav';delete other.result!.video
 const summary=(job:typeof other)=>{const {request:_,result:__,...value}=job;return value}
 await page.route(url=>url.pathname==='/api/v1/jobs',route=>route.fulfill({json:{items:[summary(state.job),summary(other)],count:2,total:2,has_more:false}}))
 await page.route('**/api/v1/jobs/optimization-other',route=>route.fulfill({json:other}))
 const old=responseGate();let oldDone=false
 await page.route('**/api/v1/jobs/*/transcript-optimization',route=>{
  const second=route.request().url().includes(other.id)
  const run={id:second?'second':'first',job_id:second?other.id:state.job.id,state:'succeeded',published:true,model:'test-model',total_chars:10,completed_chars:10,completed_units:1,total_units:1,activity_chars:0,progress:1,revision:1,error:null,created_at:state.job.created_at,updated_at:state.job.updated_at}
  return route.fulfill({json:{enabled:true,published:run,candidate:null}})
 })
 await page.route('**/transcript-optimization/result?*',async route=>{
  const second=route.request().url().includes(other.id)
  if(!second)await old.hold()
  try{await route.fulfill({json:{run_id:second?'second':'first',complete:true,model:'test-model',paragraphs:[{id:'p1',ordinal:0,speaker:'s0',speaker_label:'Alice',start:0,end:2,original_text:'原文',text:second?'第二任务专属优化正文':'第一任务过时正文',segment_ids:[0]}],scenes:[]}})}finally{if(!second)oldDone=true}
 })
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByRole('button',{name:'优化稿',exact:true}).click()
 await old.arrived
 if(width===390)await page.locator('.asr-task-picker select').selectOption(other.id)
 else await page.locator('.asr-recent-jobs .job-mini').filter({hasText:other.display_name}).click()
 await expect(page.getByRole('button',{name:'优化稿',exact:true})).toBeEnabled()
 await page.getByRole('button',{name:'优化稿',exact:true}).click()
 await expect(page.locator('.optimization-reader')).toContainText('第二任务专属优化正文')
 old.release()
 await expect.poll(()=>oldDone).toBe(true)
 await expect(page.locator('.optimization-reader')).not.toContainText('第一任务过时正文')
 await expect(page.locator('.optimization-reader')).toContainText('第二任务专属优化正文')
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 await page.screenshot({path:testInfo.outputPath('optimization-task-switch.png')})
 expect(errors).toEqual([])
})

for(const width of [1440,390])for(const declared of [false,true])test(`unsupported optimization does not request resources at ${width}px declared=${declared}`,{tag:'@timing'},async({page})=>{
 await page.setViewportSize({width,height:900})
 await page.clock.install()
 await page.clock.pauseAt(new Date())
 const {errors}=await uxFixture(page)
 const caps=await capabilitiesFor(page)
 caps.events.sse=false
 if(!declared)delete caps.asr.transcript_optimization
 await page.route('**/api/v1/capabilities',route=>route.fulfill({json:caps}))
 let reads=0
 page.on('request',request=>{if(request.url().includes('/transcript-optimization'))reads++})
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(page.locator('.video-section').first()).toBeVisible()
 await expect(page.getByRole('button',{name:'优化稿',exact:true})).toBeDisabled()
 await expect(page.getByRole('button',{name:'表达优化',exact:true})).toHaveCount(0)
 await page.clock.runFor(4000)
 expect(reads).toBe(0)
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 expect(errors).toEqual([])
})

for(const width of [1440,390])test(`inline changes omissions shared filters and matching export at ${width}px`,async({page},testInfo)=>{
 await page.setViewportSize({width,height:900})
 const {state,errors}=await uxFixture(page)
 const run={id:'draft',job_id:state.job.id,state:'succeeded',published:true,model:'test',total_chars:40,completed_chars:40,completed_units:3,total_units:3,activity_chars:0,progress:1,revision:1,error:null}
 await page.route('**/api/v1/jobs/*/transcript-optimization',route=>route.fulfill({json:{enabled:true,published:run,candidate:null}}))
 const paragraphs=[
  {id:'p1',original_text:'那个预算是15万元，不是50万元。',text:'预算是15万元，不是50万元。',omitted:false},
  {id:'p2',original_text:'呃呃。',text:'',omitted:true},
  {id:'p3',original_text:'周五见。',text:'周五见。',omitted:false},
 ].map((p,i)=>({...p,ordinal:i,speaker:'s0',speaker_label:'Alice',start:i*2,end:i*2+2,segment_ids:[i]}))
 await page.route('**/transcript-optimization/result?*',route=>route.fulfill({json:{run_id:run.id,complete:true,model:run.model,paragraphs,scenes:[]}}))
 await page.goto('/#asr');await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 const modes=page.locator('.optimization-modes'),reader=page.locator('.optimization-reader')
 await modes.getByRole('button',{name:'优化稿',exact:true}).click()
 await expect(reader.locator('article')).toHaveCount(2)
 await expect(reader).not.toContainText('呃呃')
 await page.getByRole('button',{name:'导出转写',exact:true}).click()
 await expect(page.getByLabel('导出内容',{exact:true})).toHaveValue('optimized')
 await page.locator('.transcript-export-modal .modal-actions .primary').click()
 await expect.poll(()=>state.exports.at(-1)).toMatchObject({text_version:'optimized',optimization_id:'draft'})
 await expect(page.locator('.transcript-export-modal')).toHaveCount(0)
 await modes.getByRole('button',{name:'对照',exact:true}).click()
 await expect(reader.locator('article')).toHaveCount(3)
 await expect(reader).toContainText('已省略纯占位语')
 await showReadingOptions(page)
 await page.getByLabel('段落筛选',{exact:true}).selectOption('changed')
 await closeReadingOptions(page)
 await expect(reader.locator('article')).toHaveCount(2)
 await expect(reader).not.toContainText('周五见')
 const search=page.locator('.transcript-tools input')
 await search.fill('预算')
 await expect(reader.locator('article')).toHaveCount(1)
 await modes.getByRole('button',{name:'优化稿',exact:true}).click()
 await expect(search).toHaveValue('预算');await expect(reader.locator('article')).toHaveCount(1)
 await modes.getByRole('button',{name:'对照',exact:true}).click()
 await page.getByRole('button',{name:'导出转写',exact:true}).click()
 await page.getByLabel('导出内容',{exact:true}).selectOption('comparison')
 await expect(page.getByLabel('导出内容',{exact:true})).toHaveValue('comparison')
 await page.locator('.transcript-export-modal .modal-actions .primary').click()
 await expect.poll(()=>state.exports.at(-1)).toMatchObject({text_version:'comparison',optimization_id:'draft'})
 await expect(page.locator('.transcript-export-modal')).toHaveCount(0)
 await search.fill('')
 await page.reload()
 await expect(modes.getByRole('button',{name:'对照',exact:true})).toHaveAttribute('aria-pressed','true')
 await expect(reader.locator('article')).toHaveCount(3)
 await page.screenshot({path:testInfo.outputPath('inline-comparison.png')})
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 expect(errors).toEqual([])
})

for(const width of [1440,390])test(`omitted-only video retains its picture at ${width}px`,async({page})=>{
 await page.setViewportSize({width,height:900})
 const {state,errors}=await uxFixture(page)
 const run={id:'omitted',job_id:state.job.id,state:'succeeded',published:true,model:'test',total_chars:2,completed_chars:2,completed_units:1,total_units:1,activity_chars:0,progress:1,revision:1,error:null}
 const paragraph={id:'p1',ordinal:0,speaker:'s0',speaker_label:'Alice',start:0,end:2,original_text:'呃。',text:'',omitted:true,segment_ids:[0]}
 await page.route('**/api/v1/jobs/*/transcript-optimization',route=>route.fulfill({json:{enabled:true,published:run,candidate:null}}))
 await page.route('**/transcript-optimization/result?*',route=>route.fulfill({json:{run_id:run.id,complete:true,model:run.model,paragraphs:[paragraph],scenes:[{...state.job.result!.video!.scenes[0],paragraphs:[paragraph]}]}}))
 await page.goto('/#asr');await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.locator('.optimization-modes').getByRole('button',{name:'优化稿',exact:true}).click()
 await expect(page.locator('.optimization-reader img')).toHaveCount(1)
 await expect(page.locator('.optimization-reader [role=note]')).toHaveText(/纯占位语已省略/)
 await expect(page.locator('.optimization-reader')).not.toContainText('没有匹配的转写片段')
 await expect(page.locator('.optimization-reader article')).toHaveCount(0)
 await page.getByRole('button',{name:'查看省略内容的原文',exact:true}).click()
 await expect(page.locator('.optimization-modes').getByRole('button',{name:'对照',exact:true})).toHaveAttribute('aria-pressed','true')
 await expect(page.locator('.optimization-reader article')).toContainText('呃。')
 await expect(page.locator('.optimization-reader article')).toContainText('已省略纯占位语')
 expect(errors).toEqual([])
})

for(const width of [1440,390])test(`retained paragraphs remain usable and review filter is reachable ${width}`,async({page},testInfo)=>{
 await page.setViewportSize({width,height:900})
 const {state,errors}=await uxFixture(page)
 const run={id:'retained',job_id:state.job.id,state:'succeeded',published:true,model:'test',total_chars:40,completed_chars:40,completed_units:3,total_units:3,needs_review_units:1,activity_chars:0,progress:1,revision:1,error:null}
 const paragraphs=[
  {id:'p1',original_text:'那个预算15万元。',text:'预算15万元。',review_status:'accepted',review_reason:null},
  {id:'p2',original_text:'如果通过，再考虑上线。',text:'如果通过，再考虑上线。',review_outcome:'fact',review_status:'needs_review',review_reason:'review_failed'},
  {id:'p3',original_text:'周五见。',text:'周五见。',review_status:'accepted',review_reason:null},
 ].map((p,i)=>({...p,ordinal:i,speaker:'s0',speaker_label:'Alice',start:i*2,end:i*2+2,segment_ids:[i]}))
 await page.route('**/api/v1/jobs/*/transcript-optimization',route=>route.fulfill({json:{enabled:true,published:run,candidate:null}}))
 await page.route('**/transcript-optimization/result?*',route=>route.fulfill({json:{run_id:run.id,complete:true,model:run.model,needs_review_units:1,paragraphs,scenes:[]}}))
 await page.goto('/#asr');await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(page).toHaveTitle(/Sandevistan-Audio/)
 await page.getByRole('button',{name:'优化稿',exact:true}).click()
 const reader=page.locator('.optimization-reader')
 await expect(reader.locator('article')).toHaveCount(3)
 await showOptimizationDetails(page)
 await expect(page.locator('.optimization-status-summary')).toContainText('优化完成')
 await closeOptimizationDetails(page)
 await page.getByRole('button',{name:'对照',exact:true}).click()
 await showReadingOptions(page)
 await page.getByLabel('段落筛选',{exact:true}).selectOption('review')
 await closeReadingOptions(page)
 await showReadingOptions(page)
 await expect(page.getByLabel('段落筛选',{exact:true})).toHaveValue('review')
 await closeReadingOptions(page)
 await expect(reader.locator('article')).toHaveCount(1)
 await expect(reader.locator('.optimization-review-badge')).toHaveText('事实疑点')
 await expect(reader).toContainText('如果通过，再考虑上线。')
 await reader.locator('.optimization-time').first().click()
 await showReadingOptions(page)
 await page.getByLabel('段落筛选',{exact:true}).selectOption('changed')
 await closeReadingOptions(page)
 await expect(reader.locator('article')).toHaveCount(1)
 await expect(reader).toContainText('预算15万元')
 await showReadingOptions(page)
 await page.getByLabel('段落筛选',{exact:true}).selectOption('review')
 await closeReadingOptions(page)
 await page.getByRole('button',{name:'导出转写',exact:true}).click()
 await page.getByLabel('导出内容',{exact:true}).selectOption('comparison')
 await expect(page.getByLabel('导出内容',{exact:true})).toHaveValue('comparison')
 await page.locator('.transcript-export-modal .modal-actions .primary').click()
 await expect.poll(()=>state.exports.at(-1)).toMatchObject({text_version:'comparison',optimization_id:'retained'})
 await expect(page.locator('.transcript-export-modal')).toHaveCount(0)
 await showReadingOptions(page)
 await page.getByLabel('段落筛选',{exact:true}).selectOption('all')
 await closeReadingOptions(page)
 await expect(reader.locator('article')).toHaveCount(3)
 if(width===390)for(const control of await page.locator('.optimization-summary select,.optimization-time').all())expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44)
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 await showReadingOptions(page)
 await page.getByLabel('段落筛选',{exact:true}).selectOption('review')
 await closeReadingOptions(page)
 await expect(reader.locator('article')).toHaveCount(1)
 await reader.locator('article').scrollIntoViewIfNeeded()
 await page.screenshot({path:testInfo.outputPath('retained-review.png')})
 expect(errors).toEqual([])
})

test('all retained paragraphs report completion without claiming a successful rewrite',async({page})=>{
 const {state,errors}=await uxFixture(page)
 const run={id:'all-retained',job_id:state.job.id,state:'succeeded',published:true,model:'test',total_chars:4,completed_chars:4,completed_units:1,total_units:1,needs_review_units:1,activity_chars:0,progress:1,revision:1,error:null}
 const paragraph={id:'p1',ordinal:0,speaker:'s0',speaker_label:'Alice',start:0,end:2,original_text:'这个这个',text:'这个这个',review_status:'needs_review',review_reason:'invalid_output',segment_ids:[0]}
 await page.route('**/api/v1/jobs/*/transcript-optimization',route=>route.fulfill({json:{enabled:true,published:run,candidate:null}}))
 await page.route('**/transcript-optimization/result?*',route=>route.fulfill({json:{run_id:run.id,complete:true,model:run.model,needs_review_units:1,paragraphs:[paragraph],scenes:[]}}))
 await page.goto('/#asr');await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByRole('button',{name:'优化稿',exact:true}).click()
 await showOptimizationDetails(page)
 await expect(page.locator('.optimization-status-summary')).toContainText('优化完成')
 await closeOptimizationDetails(page)
 await expect(page.locator('.optimization-reader')).toContainText('这个这个')
 await page.getByRole('button',{name:'导出转写',exact:true}).click()
 await expect(page.getByLabel('导出内容',{exact:true})).toHaveValue('optimized')
 await expect(page.locator('.transcript-export-modal .modal-actions .primary')).toBeEnabled()
 expect(errors).toEqual([])
})

for(const width of [1440,1280,390])test(`optimization endpoint notice ${width}`,async({page})=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 await page.route('**/api/v1/settings/transcript-optimization',route=>route.fulfill({json:{base_url:'http://iollama:11434',model:'',enabled:false,use_proxy:false}}))
 await page.goto('/#system')
 await page.getByText('表达优化服务设置',{exact:true}).click()
 const panel=page.locator('.optimization-settings'),field=panel.getByLabel('服务地址'),note=panel.getByRole('note')
 await expect(note).toContainText('热词')
 for(const address of ['http://localhost:11434','http://LOCALHOST.:11434','http://127.0.0.1','http://127.0.0.2','http://[::1]:11434','','invalid']){
  await field.fill(address);await expect(note).toHaveCount(0)
 }
 for(const address of ['http://192.168.1.20:11434','http://iollama:11434','https://localhost.example.com']){
  await field.fill(address);await expect(note).toBeVisible()
 }
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 expect(errors).toEqual([])
})

for(const width of [1920,1440,1280,390])test(`candidate text and independent reading layout ${width}`,async({page},info)=>{
 await page.setViewportSize({width,height:900})
 const {state,errors}=await uxFixture(page)
 const run={id:'candidate-draft',job_id:state.job.id,state:'succeeded',published:true,model:'qwen3.5:4b',rewrite_mode:'editorial',total_units:1,completed_units:1,needs_review_units:1,progress:1}
 const paragraph={id:'p1',ordinal:0,speaker:'s0',speaker_label:'Alice',start:0,end:2,scene_ids:['scene-0'],original_text:'这个这个是原文。',text:'这是保留的候选改写。',candidate_text:null,review_outcome:'fact',review_status:'needs_review',review_reason:'review_failed',review_details:{stage:'review',issues:[{source_quote:'原文',candidate_quote:'候选改写',reason:'测试复核提示'}]},segment_ids:[0]}
 await page.route('**/api/v1/jobs/*/transcript-optimization',route=>route.fulfill({json:{enabled:true,published:run,candidate:null}}))
 await page.route('**/transcript-optimization/result?*',route=>route.fulfill({json:{run_id:run.id,complete:true,model:run.model,needs_review_units:1,paragraphs:[paragraph],scenes:[{...state.job.result!.video!.scenes[0],paragraphs:[paragraph]}]}}))
 await page.goto('/#asr');await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByRole('button',{name:'文本阅读',exact:true}).click()
 const modes=page.locator('.optimization-modes')
 await modes.getByRole('button',{name:'原文',exact:true}).click()
 await expect(page.locator('.segments')).toBeVisible()
 for(const mode of ['优化稿','对照']){
  await modes.getByRole('button',{name:mode,exact:true}).click()
  await expect(page.locator('.optimization-reader')).toContainText('这是保留的候选改写。')
  await expect(page.locator('.optimization-reader .video-frame')).toHaveCount(0)
  await expect(page.locator('.optimization-review-badge')).toHaveText('事实疑点')
  await page.locator('.optimization-reader').getByText('检查提示',{exact:true}).click()
  await expect(page.locator('.optimization-review-details')).toContainText('测试复核提示')
  await expect(page.getByRole('button',{name:'图文阅读',exact:true})).toBeVisible()
  await expect(page.getByRole('button',{name:'画面检测',exact:true})).toBeVisible()
 }
 await showReadingOptions(page)
 await page.getByRole('combobox',{name:'段落筛选'}).selectOption('review')
 await closeReadingOptions(page)
 await modes.getByRole('button',{name:'优化稿',exact:true}).click()
 await modes.getByRole('button',{name:'对照',exact:true}).click()
 await showReadingOptions(page)
 await expect(page.getByRole('combobox',{name:'段落筛选'})).toHaveValue('review')
 await closeReadingOptions(page)
 await page.screenshot({path:info.outputPath('candidate-comparison.png')})
 await page.getByRole('button',{name:'图文阅读',exact:true}).click()
 await expect(page.locator('.optimization-reader .video-frame')).toBeVisible()
 await page.getByRole('button',{name:'文本阅读',exact:true}).click()
 await modes.getByRole('button',{name:'原文',exact:true}).click()
 await expect(page.locator('.segments')).toBeVisible()
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 await page.screenshot({path:info.outputPath('independent-layout.png')})
 expect(errors).toEqual([])
})
