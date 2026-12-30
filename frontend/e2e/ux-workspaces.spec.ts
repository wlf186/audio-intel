import {expect,test} from './fixtures'
import {uxFixture} from './ux-fixtures'
import {assertReachable,openTranscriptExport} from './ux-helpers'

for(const width of [1440,390]){
 test(`exports stay reachable and rules validate before submitting at ${width}px`,async({page},info)=>{
  await page.setViewportSize({width,height:844})
  const {state,errors}=await uxFixture(page)
  await page.goto('/#asr');await page.getByRole('tab',{name:'任务与结果',exact:true}).click();await expect(page.locator('.video-section').first()).toBeVisible()
  await assertReachable(page,width)
  await page.locator('.transcript-tools input').fill('第 2 段')
  await openTranscriptExport(page)
  await expect(page.getByRole('dialog')).toContainText('筛选不会影响导出')
  await expect(page.getByRole('link',{name:'管理脱敏规则'})).toBeVisible()
  await expect(page.locator('.transcript-export-modal .modal-actions .primary')).toBeEnabled()
  await page.getByRole('checkbox',{name:'脱敏导出'}).uncheck()
  await expect(page.getByRole('dialog')).toContainText('按原文导出')
  expect(state.exports).toHaveLength(0)
  await assertReachable(page,width)
  await page.screenshot({path:info.outputPath('export.png')})
  expect(errors).toEqual([])
 })
 test(`reading survives scene refresh, view switches and reload at ${width}px @timing`,async({page,responseGate})=>{
  await page.setViewportSize({width,height:844})
  const {state,errors}=await uxFixture(page)
  await page.goto('/#asr');await page.getByRole('tab',{name:'任务与结果',exact:true}).click();await expect(page.locator('.video-section')).toHaveCount(20)
  const root=page.locator('.video-transcript')
  await root.evaluate(element=>element.scrollTop=element.scrollHeight);await expect(page.locator('.video-section')).toHaveCount(40)
  const target=page.locator('.video-section').nth(25);await target.scrollIntoViewIfNeeded()
  await page.getByRole('button',{name:'画面检测',exact:true}).click()
  await page.getByRole('dialog').getByRole('button',{name:'管理导出画面',exact:true}).click()
  await page.getByRole('checkbox',{name:'选择画面 1',exact:true}).check()
  const before=await target.boundingBox()
  const gate=responseGate();state.sceneHold=gate.hold
  try{
   await page.getByRole('dialog').getByRole('button',{name:'导出时隐藏',exact:true}).click();await gate.arrived
   await expect(page.getByRole('dialog').locator('.scene-detection-footer').getByRole('status')).toContainText('已保存');await page.keyboard.press('Escape')
   await expect(root.getByRole('status')).toContainText('正在读取图文分段');await expect(page.locator('.video-section')).toHaveCount(40)
   gate.release();await expect(root).toHaveAttribute('aria-busy','false')
   await expect.poll(async()=>Math.abs((await target.boundingBox())!.y-before!.y)).toBeLessThanOrEqual(2)
   await target.scrollIntoViewIfNeeded()
   const position=await root.evaluate(element=>element.scrollTop)
   await page.getByRole('button',{name:'文本阅读',exact:true}).click();await page.getByRole('button',{name:'图文阅读',exact:true}).click()
   await expect(root).toHaveJSProperty('scrollTop',position)
   await page.reload();await expect(root).toHaveJSProperty('scrollTop',position)
   expect(state.patches).toHaveLength(1);expect(errors).toEqual([])
  }finally{gate.release()}
 })
 test(`person detail restores filtered list and grouping at ${width}px`,async({page},info)=>{
  await page.setViewportSize({width,height:844})
  const {state,errors}=await uxFixture(page)
  await page.goto('/#library/voiceprints');await expect(page.locator('.person-row')).toHaveCount(45)
  await page.getByLabel('人员分组',{exact:true}).selectOption('film')
  await page.getByRole('button',{name:'新建人员',exact:true}).click();const dialog=page.getByRole('dialog')
  await expect(dialog.getByLabel('所属分组')).toHaveValue('film');await dialog.getByLabel('名字（必填）').fill('新同事');await dialog.getByRole('button',{name:'保存人员',exact:true}).click();await expect(dialog).toHaveCount(0)
  expect(state.created[0]).toMatchObject({group_id:'film',name:'新同事'})
  if(width===390){await expect(page.locator('.samples-panel h2')).toBeInViewport();await page.screenshot({path:info.outputPath('person-detail.png')});await page.getByRole('button',{name:'返回人员列表',exact:true}).click()}
  await expect(page.getByLabel('人员分组',{exact:true})).toHaveValue('film')
  await page.getByLabel('搜索姓名或备注').fill('曾');await expect(page.locator('.person-row')).toHaveCount(1);await page.locator('.person-row').click()
  await expect(page).toHaveURL(/#library\/voiceprints\/person-44$/)
  if(width===390){await expect(page.locator('.samples-panel h2')).toBeInViewport();await page.goBack();await expect(page.getByLabel('搜索姓名或备注')).toHaveValue('曾');await expect(page.locator('.person-row')).toHaveCount(1)}
  await assertReachable(page,width);await page.screenshot({path:info.outputPath('people.png')});expect(errors).toEqual([])
 })
 test(`paragraph enrollment preserves context without section edit controls at ${width}px`,async({page})=>{
  await page.setViewportSize({width,height:844})
  const {state,errors}=await uxFixture(page)
  await page.goto('/#asr');await page.getByRole('tab',{name:'任务与结果',exact:true}).click();await expect(page.locator('.video-section').first()).toBeVisible()
  await expect(page.getByRole('button',{name:'编辑分段',exact:true})).toHaveCount(0)
  await page.locator('.video-section').nth(4).getByRole('button',{name:'加入声纹库',exact:true}).click()
  await expect(page.getByRole('dialog').getByRole('checkbox',{name:'选择片段 5',exact:true})).toBeChecked()
  expect(state.imports).toHaveLength(0);expect(errors).toEqual([])
 })
}

for(const width of [1440,390])test(`segment filters and deep position survive refresh at ${width}px @timing`,async({page})=>{
 await page.setViewportSize({width,height:844})
 const {errors}=await uxFixture(page)
 await page.goto('/#asr');await page.getByRole('tab',{name:'任务与结果',exact:true}).click();await page.getByRole('button',{name:'文本阅读',exact:true}).click()
 const root=page.locator('.segments'),search=page.getByPlaceholder('搜索原文')
 await search.fill('阅读');await expect(root.locator('article')).toHaveCount(40)
 await root.evaluate(element=>element.scrollTop=element.scrollHeight);await expect(root.locator('article')).toHaveCount(60)
 await root.locator('article').nth(50).scrollIntoViewIfNeeded()
 await expect(root.locator('article').nth(50)).toBeInViewport()
 await page.getByRole('button',{name:'图文阅读',exact:true}).click()
 const bookmark=await page.evaluate(()=>JSON.parse(sessionStorage.getItem('audio-intel:workspace-session:v1')!).readers['ux-video:segments'])
 await page.getByRole('button',{name:'文本阅读',exact:true}).click()
 const anchor=root.locator(`[data-reader-id="${bookmark.anchorId}"]`)
 const offset=()=>anchor.evaluate(element=>element.getBoundingClientRect().top-element.closest('.segments')!.getBoundingClientRect().top)
 await expect.poll(async()=>Math.abs(await offset()-bookmark.offset)).toBeLessThanOrEqual(2)
 await page.reload();await expect(search).toHaveValue('阅读');await expect(root.locator('article')).toHaveCount(60)
 await expect.poll(async()=>Math.abs(await offset()-bookmark.offset)).toBeLessThanOrEqual(2)
 await search.fill('第 60 段');await expect(root.locator('article')).toHaveCount(1)
 await search.fill('');await expect(root.locator('article')).toHaveCount(40);await expect(root).toHaveJSProperty('scrollTop',0)
 expect(errors).toEqual([])
})

test('mobile person back restores a deep list and protects sample drafts @timing',async({page})=>{
 await page.setViewportSize({width:390,height:844})
 const {errors}=await uxFixture(page)
 await page.goto('/#library/voiceprints');await expect(page.locator('.person-row')).toHaveCount(45)
 await page.getByLabel('人员分组',{exact:true}).selectOption('work')
 await page.locator('.person-row').nth(35).scrollIntoViewIfNeeded()
 const root=page.locator('.people-list'),position=await root.evaluate(element=>element.scrollTop)
 await page.locator('.person-row').nth(35).click();await expect(page.locator('.samples-panel')).toBeVisible()
 await page.locator('.add-sample-toggle').click();const input=page.locator('.sample-input-panel input[type=file]')
 await input.setInputFiles({name:'draft.wav',mimeType:'audio/wav',buffer:Buffer.from('RIFF-draft')})
 await page.getByRole('button',{name:'返回人员列表',exact:true}).click();await expect(root).toHaveJSProperty('scrollTop',position)
 await page.locator('.person-row').nth(36).click();const guard=page.getByRole('dialog');await expect(guard).toBeVisible();await guard.locator('.modal-actions').getByRole('button',{name:'取消',exact:true}).click()
 await expect(page).toHaveURL(/#library\/voiceprints$/);await page.locator('.person-row').nth(35).click()
 await expect.poll(()=>input.evaluate((element:HTMLInputElement)=>element.files?.[0]?.name)).toBe('draft.wav')
 const returnedPosition=await page.evaluate(()=>JSON.parse(sessionStorage.getItem('audio-intel:workspace-session:v1')!).people.scrollTop)
 await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'语音合成',exact:true}).click();await expect(guard).toBeVisible();await expect(page).toHaveURL(/person-35$/)
 await guard.getByRole('button',{name:'放弃并继续',exact:true}).click();await expect(page).toHaveURL(/#tts$/)
 await page.goBack();await expect(page).toHaveURL(/person-35$/);await page.goBack();await expect(page).toHaveURL(/#library\/voiceprints$/);await expect(root).toHaveJSProperty('scrollTop',returnedPosition)
 await page.reload();await expect(page.getByLabel('人员分组',{exact:true})).toHaveValue('work');await expect(root).toHaveJSProperty('scrollTop',returnedPosition)
 expect(errors).toEqual([])
})

test('group errors block person saves and search resets mixed selection',async({page})=>{
 const {state,errors}=await uxFixture(page);state.groupError=true
 await page.goto('/#library/voiceprints');await expect(page.locator('.person-row')).toHaveCount(45)
 await page.getByRole('button',{name:'新建人员',exact:true}).click();const dialog=page.getByRole('dialog')
 await dialog.getByLabel('名字（必填）').fill('Grace');await expect(dialog.getByRole('button',{name:'保存人员'})).toBeDisabled();expect(state.created).toHaveLength(0)
 state.groupError=false;await dialog.getByRole('button',{name:'重试',exact:true}).click();await expect(dialog.getByRole('button',{name:'保存人员'})).toBeEnabled();await dialog.locator('.modal-actions').getByRole('button',{name:'取消',exact:true}).click()
 await page.getByRole('checkbox',{name:'勾选 Alice 00',exact:true}).check();await expect(page.getByRole('checkbox',{name:'全选当前列表',exact:true})).toHaveJSProperty('indeterminate',true)
 await page.getByLabel('搜索姓名或备注').fill('研发');await expect(page.locator('.person-row')).toHaveCount(1);await expect(page.getByRole('checkbox',{name:'全选当前列表',exact:true})).not.toBeChecked()
 await page.getByLabel('搜索姓名或备注').fill('aLiCe');await expect(page.locator('.person-row')).toHaveCount(44);await page.getByLabel('搜索姓名或备注').fill('missing');await expect(page.locator('.people-empty')).toContainText('没有匹配')
 expect(errors).toEqual([])
})

test('remembered historical result is lazy, reports loading and retries @timing',async({page,responseGate})=>{
 const {state,errors}=await uxFixture(page)
 await page.addInitScript(()=>{if(!sessionStorage.getItem('ux-seeded')){sessionStorage.setItem('audio-intel:workspace-session:v1',JSON.stringify({asr:{jobId:'ux-video',view:'results',videoReading:true}}));sessionStorage.setItem('ux-seeded','1')}})
 await page.route(url=>url.pathname==='/api/v1/jobs',route=>route.fulfill({json:{items:[],count:0,total:0,has_more:false}}))
 let calls=0;const gate=responseGate()
 await page.route('**/api/v1/jobs/ux-video',async route=>{calls++;if(calls===1){await gate.hold();return route.fulfill({status:503,json:{detail:'Result temporarily unavailable'}})}return route.fulfill({json:state.job})})
 await page.goto('/#library/voiceprints');await expect(page.locator('.person-row')).toHaveCount(45);expect(calls).toBe(0)
 await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'转写工作台',exact:true}).click();await gate.arrived;await expect(page.locator('.result-panel')).toContainText('正在加载转写结果');await expect(page.locator('.result-panel')).not.toContainText('已被删除或不可用')
 gate.release();await expect(page.locator('.result-panel [role=alert]')).toContainText('Result temporarily unavailable');await page.locator('.result-panel').getByRole('button',{name:'重试',exact:true}).click();await expect(page.locator('.video-section')).toHaveCount(20);expect(calls).toBe(2);expect(errors).toEqual([])
})

test('logout clears navigation but keeps independent export and layout preferences',async({page})=>{
 const {errors}=await uxFixture(page)
 await page.goto('/#library/voiceprints');await expect(page.locator('.person-row')).toHaveCount(45);await page.getByLabel('搜索姓名或备注').fill('曾')
 const stored=await page.evaluate(()=>{localStorage.setItem('audio-intel:workbench-layout:v1',JSON.stringify({asr:.42,tts:.55}));localStorage.setItem('audio-intel:transcript-export:v1',JSON.stringify({redact:false}));return{layout:localStorage.getItem('audio-intel:workbench-layout:v1'),exports:localStorage.getItem('audio-intel:transcript-export:v1')}})
 await expect.poll(()=>page.evaluate(()=>sessionStorage.getItem('audio-intel:workspace-session:v1'))).not.toBeNull()
 await page.getByRole('button',{name:'退出本地会话',exact:true}).click();await expect(page.getByRole('heading',{name:'访问验证'})).toBeVisible()
 expect(await page.evaluate(()=>sessionStorage.getItem('audio-intel:workspace-session:v1'))).toBeNull()
 expect(await page.evaluate(()=>({layout:localStorage.getItem('audio-intel:workbench-layout:v1'),exports:localStorage.getItem('audio-intel:transcript-export:v1')}))).toEqual(stored);expect(errors).toEqual([])
})

test('browser back waits for draft confirmation and cancellation restores the URL @timing',async({page})=>{
 await page.setViewportSize({width:390,height:844})
 const {errors}=await uxFixture(page)
 await page.goto('/#asr');await page.getByRole('navigation',{name:'主导航'}).getByRole('button',{name:'资料库',exact:true}).click();await page.locator('.person-row').first().click();await page.locator('.add-sample-toggle').click()
 await page.locator('.sample-input-panel input[type=file]').setInputFiles({name:'draft.wav',mimeType:'audio/wav',buffer:Buffer.from('RIFF-draft')})
 await page.goBack();await expect(page).toHaveURL(/#library\/voiceprints$/)
 await page.goBack();const dialog=page.getByRole('dialog');await expect(dialog).toBeVisible();await expect(page).toHaveURL(/#library\/voiceprints$/)
 await dialog.locator('.modal-actions').getByRole('button',{name:'取消',exact:true}).click();await expect(dialog).toHaveCount(0);await expect(page).toHaveURL(/#library\/voiceprints$/)
 await page.goBack();await expect(dialog).toBeVisible();await dialog.getByRole('button',{name:'放弃并继续',exact:true}).click();await expect(page).toHaveURL(/#asr$/);await expect(page.getByRole('main',{name:'转写工作台',exact:true})).toBeVisible();expect(errors).toEqual([])
})

for(const [personId,sampleId] of [['removed','missing'],['person-0','missing']]){
 test('never substitute a stale clone reference '+personId,async({page})=>{
  const {errors}=await uxFixture(page)
  await page.addInitScript(pref=>localStorage.setItem('audio-intel:tts-preferences:v2',JSON.stringify(pref)),{mode:'inline_clone',cloneSource:'voiceprint',personId,sampleId})
  await page.goto('/#tts')
  const sample=page.getByLabel('TTS 声纹样本')
  await expect(sample).toHaveValue('')
  await expect(page.getByRole('button',{name:'生成语音',exact:true})).toBeDisabled()
  if(personId==='person-0'){
   await sample.selectOption('sample-0')
   await expect(sample).toHaveValue('sample-0')
  }
  expect(errors).toEqual([])
 })
}
