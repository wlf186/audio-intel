import {test,expect} from '@playwright/test'

for(const width of [1280,390])for(const emptyBoundaries of [false,true])test(`narration controls and retained annotations at ${width}px, empty boundaries ${emptyBoundaries}`,async({page})=>{
 await page.setViewportSize({width,height:width===1280?720:844})
 const errors:string[]=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
 const text='🙂我认为，最\n85\n\n聪明的人能讲清楚。市场趋\n势。[11]\n\n脚注正文[22]仍然可见。\n\n下一段。'
 const offset=(s:string)=>Array.from(text.slice(0,text.indexOf(s))).length
 const length=Array.from(text).length
 const kinds=['page_number','note_reference','note_body']
 const annotations=[{start:offset('85'),end:offset('85')+2,kind:'page_number',reason:'footer'},
 {start:offset('[11]'),end:offset('[11]')+4,kind:'note_reference',reason:'citation'},
 {start:offset('脚注'),end:offset('下一段')-2,kind:'note_body',reason:'note'},
 {start:offset('[22]'),end:offset('[22]')+4,kind:'note_reference',reason:'nested citation'}]
 let revision='analysis1',reanalyzed=0
 const defaults={skip_enabled:true,skip_kinds:kinds,natural_pauses:true}
 await page.route('**/api/v1/tts/document-imports/**',async route=>{
  const url=new URL(route.request().url()),action=url.pathname.split('/')[6]
  if(action==='preview'){
   const body=route.request().postDataJSON(),options=body.narration_options||defaults
   return route.fulfill({json:{preview_revision:JSON.stringify(options)+revision,analysis_revision:revision,analysis_stale:revision==='analysis1',narration_options:options,title:'朗读测试',warnings:[],segmentation_mode:'auto',target_section_chars:10000,total_chars:length*2,sections:[0,1].map(i=>({id:(revision==='analysis1'?'s':'new')+(i+1),index:i+1,title:'朗读测试 '+(i+1),start:i*length,end:(i+1)*length,char_count:length,basis:'heading',content_hash:i===0?'unchanged':revision,speakable:true}))}})
  }
  if(action==='text'){
   const start=Number(url.searchParams.get('start'))
   return route.fulfill({json:{text,start,total_chars:length*2,analysis_revision:revision,source_format:'pdf',pdf_joins:[start+offset('势')-1],annotations:annotations.map(a=>({...a,start:a.start+start,end:a.end+start})),boundaries:emptyBoundaries?[]:[{offset:start+offset('下一段'),kind:'paragraph'}]}})
  }
  if(action==='reanalyze'){reanalyzed++;revision='analysis2'}
  return route.fulfill({status:action==='reanalyze'?202:200,json:{id:'narration',name:'朗读测试.pdf',state:'ready',size_bytes:100,storage_bytes:100,created_at:new Date().toISOString(),updated_at:new Date().toISOString(),metadata:{narration_version:1}}})
 })
 await page.addInitScript(()=>sessionStorage.setItem('audio-intel:document-draft',JSON.stringify({version:3,importId:'narration'})))
 await page.goto('/#tts')
 await page.getByRole('tab',{name:'文档合成',exact:true}).click()
 await expect(page.locator('.document-sections li')).toHaveCount(2)
 await expect(page.getByRole('button',{name:/重新分析/})).toHaveCount(0)
 await page.getByRole('button',{name:/^朗读处理 ·/}).click()
 await expect(page.getByRole('button',{name:/重新分析/})).toHaveCount(1)
 await expect(page.getByLabel('跳过辅助文本',{exact:true})).toBeChecked()
 await expect(page.getByLabel('自然段落与章节停顿',{exact:true})).toBeChecked()
 const urlOption=page.getByRole('checkbox',{name:'网址',exact:true})
 await urlOption.check()
 await expect(urlOption).toBeChecked()
 await urlOption.uncheck()
 const skip=page.getByRole('switch',{name:'跳过辅助文本'})
 const pageNumber=page.getByRole('checkbox',{name:'页码',exact:true})
 await expect(pageNumber).toHaveCSS('width','20px')
 const row=pageNumber.locator('..')
 expect((await row.boundingBox())!.height).toBeGreaterThanOrEqual(44)
 const lines=await row.locator('span').evaluate(node=>{
  const range=document.createRange();range.selectNodeContents(node);return range.getClientRects().length
 })
 expect(lines).toBe(1)
 await skip.uncheck()
 await expect(pageNumber).toBeDisabled()
 await expect(pageNumber).toBeChecked()
 await expect(page.getByRole('switch',{name:'自然段落与章节停顿'})).toBeEnabled()
 await skip.check()
 await page.getByLabel('脚注正文',{exact:true}).uncheck()
 await expect.poll(()=>page.evaluate(()=>JSON.parse(sessionStorage.getItem('audio-intel:document-draft')!).narration_options.skip_kinds.sort())).toEqual(['note_reference','page_number'])
 await page.keyboard.press('Escape')
 const opener=page.getByRole('button',{name:'预览正文',exact:true}).first()
 await opener.click()
 await expect(page.locator('.document-reader-body pre')).toHaveText(text)
 await expect(page.locator('.document-annotation-note_body').filter({hasText:/^脚注正文$/})).not.toHaveClass(/is-skipped/)
 await expect(page.locator('.document-annotation').filter({hasText:/^\[22\]$/})).toHaveClass(/is-skipped/)
 await expect(page.locator('.document-annotation-page_number')).toHaveClass(/is-skipped/)
 await page.getByRole('tab',{name:'连续阅读',exact:true}).click()
 await expect(page.locator('.document-flow-paragraph')).toHaveCount(emptyBoundaries?1:2)
 await expect(page.locator('.document-flow-paragraph p').first()).toContainText('最聪明的人')
 await expect(page.locator('.document-flow-paragraph p').first()).toContainText('市场趋势。')
 await expect(page.locator('.document-reader-notes')).toContainText('85')
 await expect(page.locator('.document-reader-notes')).toContainText('脚注正文')
 await expect(page.locator('.document-reader-notes .document-annotation').filter({hasText:/^\[22\]$/})).toHaveClass(/is-skipped/)
 const geometry=await page.locator('.document-reader-body').evaluate(el=>{
  let top=0,bottom=innerHeight,node:HTMLElement|null=el as HTMLElement
  while(node){const r=node.getBoundingClientRect();if(node===el||/(auto|scroll|hidden|clip)/.test(getComputedStyle(node).overflowY)){top=Math.max(top,r.top);bottom=Math.min(bottom,r.bottom)}node=node.parentElement}
  return {visible:Math.max(0,bottom-top),panel:el.closest('.document-text-preview')!.getBoundingClientRect().height,overflow:document.documentElement.scrollWidth>innerWidth}
 })
 expect(geometry.overflow).toBe(false)
 if(width===1280){expect(geometry.visible).toBeGreaterThanOrEqual(360);expect(geometry.visible/geometry.panel).toBeGreaterThanOrEqual(.6)}
 await page.screenshot({path:`../logs/narration-reader-${width}.png`})
 await expect(page.getByRole('dialog').getByRole('button',{name:'朗读处理'})).toHaveCount(0)
 await page.getByRole('button',{name:'下一分段'}).click()
 await expect(page.getByRole('dialog',{name:'朗读测试 2'})).toBeVisible()
 await expect(page.locator('.document-reader-notes .document-annotation').filter({hasText:/^脚注正文$/})).not.toHaveClass(/is-skipped/)
 await expect(page.locator('.document-reader-notes .document-annotation').filter({hasText:/^\[22\]$/})).toHaveClass(/is-skipped/)
 await page.keyboard.press('Escape')
 await expect(opener).toBeFocused()
 await page.getByRole('button',{name:/^朗读处理 ·/}).click()
 await expect(page.getByText('这些设置适用于本次合成的所有已选片段。')).toBeVisible()
 await page.getByRole('button',{name:'重新分析文档',exact:true}).click()
 await expect.poll(()=>reanalyzed).toBe(1)
 await expect(page.locator('.document-sections li')).toHaveCount(2)
 await expect(page.locator('.document-sections input').first()).toBeChecked()
 await expect(page.locator('.document-sections input').last()).toBeChecked()
 await expect(page.getByRole('button',{name:/生成语音|开始合成/})).toBeEnabled()
 await expect(page.locator('.document-selection-review')).toHaveCount(0)
 const captured=page.waitForRequest(r=>r.url().endsWith('/tts/document-jobs')&&r.method()==='POST')
 const now=new Date().toISOString()
 const job={id:'test-document',kind:'tts',purpose:'tts_document',display_name:'朗读测试',state:'queued',stage:'queued',progress:0,created_at:now,updated_at:now,request:{}}
 await page.route('**/api/v1/jobs/test-document',route=>route.fulfill({json:job}))
 await page.route('**/tts/document-jobs',route=>route.fulfill({status:202,json:job}))
 await page.getByRole('button',{name:/生成语音|开始合成/}).click()
 const req=await captured
 const form=await new Response(new Uint8Array(req.postDataBuffer()!),{headers:{'content-type':req.headers()['content-type']}}).formData()
 expect(form.getAll('section_ids')).toEqual(['new1','new2'])
 expect(JSON.parse(String(form.get('narration_options'))).skip_kinds.sort()).toEqual(['note_reference','page_number'])
 expect(errors).toEqual([])
})

for(const [width,height,minRows] of [[1440,900,4],[1280,720,2]])test(`document settings preserve visible selection space at ${width}px`,async({page})=>{
 await page.setViewportSize({width,height})
 let failNext=true
 const sections=Array.from({length:24},(_,i)=>({id:String(i),index:i+1,title:`第 ${i+1} 章`,start:300*i,end:300*(i+1),char_count:300,spoken_chars:280,basis:'heading',speakable:true}))
 const defaults={skip_enabled:true,skip_kinds:['page_number','note_reference','note_body'],natural_pauses:true}
 await page.route('**/api/v1/tts/document-imports/layout**',route=>{
  if(!route.request().url().endsWith('/preview'))return route.fulfill({json:{id:'layout',name:'排版走查.pdf',state:'ready',metadata:{narration_version:1}}})
  const options=route.request().postDataJSON().narration_options||defaults
  if(!options.natural_pauses&&failNext){failNext=false;return route.fulfill({status:503,json:{detail:'Preview temporarily unavailable'}})}
  return route.fulfill({json:{preview_revision:JSON.stringify(options),analysis_revision:'a',narration_options:options,annotation_counts:{page_number:12},segmentation_mode:'auto',target_section_chars:10000,title:'排版走查',total_chars:7200,warnings:[],sections}})
 })
 await page.addInitScript(()=>sessionStorage.setItem('audio-intel:document-draft',JSON.stringify({version:3,importId:'layout'})))
 await page.goto('/#tts')
 await page.getByRole('tab',{name:'文档合成',exact:true}).click()
 const list=page.locator('.document-sections')
 await expect(list.locator('li')).toHaveCount(20)
 const rows=await list.evaluate(el=>{
  let top=0,bottom=innerHeight
  for(let node:HTMLElement|null=el;node;node=node.parentElement){
   if(node===el||/(auto|scroll|hidden|clip)/.test(getComputedStyle(node).overflowY)){
    const box=node.getBoundingClientRect();top=Math.max(top,box.top);bottom=Math.min(bottom,box.bottom)
   }
  }
  return [...el.children].filter(row=>{const box=row.getBoundingClientRect();return box.top>=top&&box.bottom<=bottom}).length
 })
 expect(rows).toBeGreaterThanOrEqual(minRows)
 await list.locator('input').first().uncheck()
 const box=await list.boundingBox()
 const scroll=await list.evaluate(el=>{el.scrollTop=120;return el.scrollTop})
 const settings=page.getByRole('button',{name:/^朗读处理 ·/})
 await settings.click()
 const dialog=page.getByRole('dialog',{name:'朗读处理'})
 await expect(dialog).toContainText('12 处')
 await dialog.getByLabel('自然段落与章节停顿').uncheck()
 await expect(dialog.getByRole('alert')).toContainText('temporarily unavailable')
 await dialog.getByRole('button',{name:'重试'}).click()
 await expect(dialog.getByRole('alert')).toHaveCount(0)
 await page.keyboard.press('Escape')
 await expect(settings).toBeFocused()
 expect(await list.boundingBox()).toEqual(box)
 expect(await list.evaluate(el=>el.scrollTop)).toBe(scroll)
 await expect(list.locator('input').first()).not.toBeChecked()
 await expect(page.locator('.document-selection-bar')).toContainText('6,440')
})

for(const width of [1440,390])test('partial reanalysis keeps only unique matches and never expands an empty draft at '+width,async({page})=>{
 await page.setViewportSize({width,height:900})
 const errors:string[]=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
 let revision=0
 const options={skip_enabled:true,skip_kinds:['page_number'],natural_pauses:true}
 await page.route('**/api/v1/tts/document-imports/select/*',async route=>{
  const item={id:'select',name:'sample.epub',state:'ready',metadata:{}}
  if(route.request().url().endsWith('/reanalyze')){
   revision++
   return route.fulfill({status:202,json:item})
  }
  const hashes=revision===1?['b','a','c']:revision===2?['a','b','b']:['x','y','z']
  const sections=(revision?hashes:['a','b','c']).map((content_hash,i)=>({
   id:revision+'-'+i,index:i+1,title:'章节 '+i,start:i*10,end:10+i*10,char_count:10,basis:'heading',content_hash,speakable:revision!==5
  }))
  return route.fulfill({json:{preview_revision:'v'+revision,segmentation_mode:'auto',target_section_chars:10000,sections,total_chars:30,title:item.name,warnings:[],narration_options:options}})
 })
 await page.route('**/api/v1/tts/document-imports/select',r=>r.fulfill({json:{id:'select',name:'sample.epub',state:'ready',metadata:{}}}))
 await page.addInitScript(()=>{
  if(!sessionStorage.getItem('audio-intel:document-draft'))sessionStorage.setItem('audio-intel:document-draft',JSON.stringify({importId:'select'}))
 })
 const open=async()=>{
  await page.goto('/#tts')
  await page.getByRole('tab',{name:'文档合成',exact:true}).click()
  await expect(page.locator('.document-sections li')).toHaveCount(3)
 }
 await open()
 const checks=page.locator('.document-sections input')
 const submit=page.locator('.primary.synth')
 const update=async()=>{
  const nextRevision=revision+1
  await page.getByRole('button',{name:/^朗读处理 ·/}).click()
  await page.getByRole('button',{name:'重新分析文档',exact:true}).click()
  await expect.poll(()=>page.evaluate(()=>JSON.parse(sessionStorage.getItem('audio-intel:document-draft')!).preview_revision)).toBe('v'+nextRevision)
 }
 await checks.last().uncheck()
 await update()
 await expect(submit).toBeEnabled()
 await expect(page.locator('.document-sections input:checked')).toHaveCount(2)
 await update()
 await expect(submit).toBeDisabled()
 await expect(page.locator('.document-sections input:checked')).toHaveCount(1)
 await expect(page.locator('#tts-submit-reason')).toContainText('核对')
 await page.reload()
 await page.getByRole('tab',{name:'文档合成',exact:true}).click()
 await page.getByRole('button',{name:'前往核对选段'}).click()
 const confirm=page.getByRole('button',{name:'确认选段',exact:true})
 await expect(confirm).toBeFocused()
 await confirm.click()
 await expect(submit).toBeEnabled()
 await update()
 await expect(page.locator('.document-sections input:checked')).toHaveCount(0)
 await expect(page.locator('#tts-submit-reason')).toContainText('请选择需要生成的分段')
 await checks.first().check()
 await expect(submit).toBeEnabled()
 await checks.first().uncheck()
 await update()
 await expect(page.locator('.document-sections input:checked')).toHaveCount(0)
 await update()
 await expect(page.locator('#tts-submit-reason')).toContainText('没有可朗读内容')
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 expect(errors).toEqual([])
})

test('whole book survives a reload during reanalysis and a failed repeat',async({page})=>{
 let phase:'old'|'running'|'updated'|'failed'='old'
 await page.addInitScript(()=>{
  if(!sessionStorage.getItem('audio-intel:document-draft'))sessionStorage.setItem('audio-intel:document-draft',JSON.stringify({importId:'book'}))
 })
 await page.route('**/tts/document-imports/book**',route=>{
  const url=route.request().url()
  if(url.endsWith('/reanalyze'))phase=phase==='old'?'running':'failed'
  if(url.endsWith('/preview')){
   const version=phase==='old'?8:9
   const sections=Array.from({length:version===8?24:12},(_,i)=>({
    id:version+'-'+i,title:'Chapter '+i,index:i+1,start:i*10,end:i*10+10,char_count:10,
    basis:'heading',content_hash:version+'-'+i,speakable:version===8||i<11
   }))
   return route.fulfill({json:{preview_revision:'v'+version,extraction_version:version,sections,
    total_chars:sections.length*10,segmentation_mode:'auto',target_section_chars:10000,
    warnings:[],narration_options:{skip_enabled:true,skip_kinds:['bibliography'],natural_pauses:true}}})
  }
  return route.fulfill({status:url.endsWith('/reanalyze')?202:200,json:{id:'book',name:'book.pdf',
   state:phase==='running'?'running':'ready',metadata:{reanalysis_error:phase==='failed'?'Failed to parse again':null}}})
 })
 await page.goto('/#tts')
 const tab=page.getByRole('tab',{name:'文档合成',exact:true})
 await tab.click()
 const reanalyze=async()=>{
  await page.getByRole('button',{name:/^朗读处理 ·/}).click()
  await page.getByRole('button',{name:'重新分析文档',exact:true}).click()
 }
 await page.locator('.document-pagination button').last().click()
 await expect(page.locator('.document-sections li')).toHaveCount(4)
 await reanalyze()
 await expect(page.locator('#tts-submit-reason')).toContainText('正在重新分析')
 await page.reload()
 await tab.click()
 await expect(page.locator('.primary.synth')).toBeDisabled()
 await expect(page.locator('#tts-submit-reason')).toContainText('正在重新分析')
 phase='updated'
 await expect(page.locator('.document-sections input:checked')).toHaveCount(11)
 await expect(page.locator('.document-sections input').last()).toBeDisabled()
 await expect(page.locator('.primary.synth')).toBeEnabled()
 await page.locator('.document-sections input').first().uncheck()
 await reanalyze()
 await expect(page.getByText('Failed to parse again')).toBeVisible()
 await expect(page.locator('.document-sections input:checked')).toHaveCount(10)
 await expect(page.locator('.primary.synth')).toBeEnabled()
})

for(const width of [1280,390])test(`EPUB hints follow selected sections at ${width}px`,async({page})=>{
 await page.setViewportSize({width,height:width===390?844:720})
 const errors:string[]=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
 const sections=['a','b'].map((id,i)=>({id,index:i+1,title:id,start:i*600,end:i*600+600,char_count:600,speakable:true,basis:'toc'}))
 const note_risks=sections.flatMap(s=>[
  {section_id:s.id,kind:'note_reference',count:s.id==='a'?4:1,chars:4,offset:s.start+12},
  {section_id:s.id,kind:'note_body',count:1,chars:250,offset:s.start+50}
 ])
 await page.route('**/api/v1/tts/document-imports/hints**',route=>{
  const url=new URL(route.request().url())
  if(url.pathname.endsWith('/preview'))return route.fulfill({json:{sections,note_risks,warnings:[],preview_revision:'v',title:'示例',total_chars:1200,segmentation_mode:'auto',target_section_chars:10000}})
  if(url.pathname.endsWith('/text'))return route.fulfill({json:{text:'引用示例',start:Number(url.searchParams.get('start')),total_chars:1200}})
  return route.fulfill({json:{id:'hints',name:'示例.epub',state:'ready',metadata:{}}})
 })
 await page.addInitScript(()=>sessionStorage.setItem('audio-intel:document-draft',JSON.stringify({version:3,importId:'hints'})))
 await page.goto('/#tts')
 await page.getByRole('tab',{name:'文档合成',exact:true}).click()
 const details=page.locator('.document-warnings')
 await expect(details).toHaveJSProperty('open',false)
 await expect(page.getByRole('button',{name:/生成语音|开始合成/})).toBeEnabled()
 const last=page.locator('.document-sections input').last()
 await last.uncheck()
 await expect(details).toHaveCount(0)
 await last.check()
 await details.locator('summary').click()
 const examples=details.getByRole('button',{name:'查看示例'})
 await expect(examples).toHaveCount(2)
 expect((await examples.first().boundingBox())!.height).toBeGreaterThanOrEqual(44)
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
 const request=page.waitForRequest(r=>r.url().includes('/hints/text?'))
 await examples.first().click()
 expect(new URL((await request).url()).searchParams.get('start')).toBe('12')
 await expect(page.locator('.document-reader-body')).toContainText('引用示例')
 expect(errors).toEqual([])
})

for(const width of [1280,390])test(`printed EPUB links keep the original and return to the citation at ${width}px`,async({page})=>{
 await page.setViewportSize({width,height:width===390?844:720})
 const errors:string[]=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
 const first='🌊 海风。1 (endnotes.xhtml#ch01-en1) 继续。'
 const second='1 (ch01.xhtml#ch01en1) 参考资料'
 const source=Array.from(first+second)
 const ref=source.indexOf('1'),target=Array.from(first).length
 const end=source.indexOf(')',target)+1
 const sections=[{id:'a',index:1,title:'远航',start:0,end:target,speakable:true},
  {id:'b',index:2,title:'注释',start:target,end:source.length,speakable:false}].map(s=>({...s,char_count:s.end-s.start,basis:'toc'}))
 await page.route('**/api/v1/tts/document-imports/printed**',route=>{
  const url=new URL(route.request().url())
  if(url.pathname.endsWith('/preview'))return route.fulfill({json:{sections,warnings:[],preview_revision:'v',analysis_revision:'r',has_technical_ranges:true,
   narration_options:{skip_enabled:true,skip_kinds:['note_body','note_reference'],natural_pauses:true},
   title:'示例',total_chars:source.length,segmentation_mode:'auto',target_section_chars:10000}})
  if(url.pathname.endsWith('/text')){
   const start=Number(url.searchParams.get('start'))
   return route.fulfill({json:{start,text:start===target?second:first,total_chars:source.length,source_format:'epub',
    technical_ranges:start===target?[[target+1,end]]:[[ref+1,source.indexOf(')')+1]],
    annotations:start===target?[{start:target,end:source.length,kind:'note_body'}]:
     [{start:ref,end:ref+1,kind:'note_reference',target_start:target,target_end:source.length}]}})
  }
  return route.fulfill({json:{id:'printed',name:'示例.epub',state:'ready',metadata:{}}})
 })
 await page.addInitScript(()=>sessionStorage.setItem('audio-intel:document-draft',JSON.stringify({version:3,importId:'printed'})))
 await page.goto('/#tts')
 await page.getByRole('tab',{name:'文档合成',exact:true}).click()
 await page.getByRole('button',{name:'预览正文',exact:true}).first().click()
 const reader=page.locator('.document-reader-body')
 await expect(reader.locator('pre')).toHaveText(first)
 await expect(reader.locator('.document-annotation-technical')).toHaveClass(/is-skipped/)
 await page.getByRole('tab',{name:'连续阅读',exact:true}).click()
 await expect(reader).not.toContainText('xhtml')
 const link=reader.getByRole('button',{name:'查看注释 1'})
 if(width===390){
  const box=await link.boundingBox()
  expect(Math.min(box!.width,box!.height)).toBeGreaterThanOrEqual(44)
 }
 await link.click()
 await expect(reader).toContainText('参考资料')
 await expect(reader).not.toContainText('xhtml')
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
 await page.getByRole('button',{name:'返回引用'}).click()
 await expect(link).toBeFocused()
 await expect(reader).toContainText('继续。')
 await page.getByRole('tab',{name:'原文换行'}).click()
 await expect(reader.locator('pre')).toHaveText(first)
 await page.keyboard.press('Escape')
 await expect(page.locator('.document-sections input').first()).toBeChecked()
 await expect(page.locator('.document-sections input').last()).not.toBeChecked()
 expect(errors).toEqual([])
})
