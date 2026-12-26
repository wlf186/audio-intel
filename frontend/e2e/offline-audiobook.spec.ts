import {test,expect} from '@playwright/test'
import {execFileSync} from 'node:child_process'
import {readFileSync} from 'node:fs'
import path from 'node:path'
import {pathToFileURL} from 'node:url'

const root=path.resolve('..')
const python=path.join(root,process.platform==='win32'?'.runtime/api/Scripts/python.exe':'.runtime/api/bin/python')
const fixture=`
import hashlib,json,sys
from pathlib import Path
import av
import numpy as np
from audio_intel.audiobook import Book
from audio_intel.document_images import ImageBundle
from PIL import Image
out=Path(sys.argv[1]); root=out.parent
(root/'input').mkdir(parents=True); (root/'reading').mkdir()
lines=['阅读时，声音跟随文字。','第二片段。','第三片段。']
variant=sys.argv[2] if len(sys.argv)>2 else ''
resume=variant.startswith('resume')
if resume:lines.extend('第%d段。'%i+'这是一段很长的试听内容。'*10 for i in range(3,18))
aux=['676','这是一条原书的脚注。','85','重复页眉','9 1','https://example.org/'+('a'*150),'来源文献','索引词条']
chapter=''.join(lines)+'\\n'+'\\n'.join(aux)
kinds=['note_reference','note_body','page_number','running_header_footer','toc_locator','url','bibliography','book_index']
annotations=[dict(start=chapter.index(t),end=chapter.index(t)+len(t),kind=kind) for t,kind in zip(aux,kinds)]
ids=['one','two']
if variant=='resume-single':ids=['one']
seconds=4
if variant in ('sequence','compact'):
    ids.extend(str(i) for i in range(3,22))
    seconds=.6
elif variant=='large' or resume:seconds=180
source=chapter*len(ids)
reference_start=len(source)
read_only=[]
if len(sys.argv)>2:
    reference='参考书目\\n\\n原书资料条目。'
    source+=reference
    read_only.append(dict(id='reference',start=reference_start,end=len(source),title='参考书目'))
    annotations.append(dict(start=reference_start,end=len(source),kind='bibliography'))
(root/'input/document.txt').write_text(source,encoding='utf-8')
(root/'input/document.json').write_text(json.dumps({'sections':[dict(id=id,start=i*len(chapter),end=(i+1)*len(chapter)) for i,id in enumerate(ids)],'plans':{id:[dict(text=t) for t in lines] for id in ids},'headings':[dict(offset=len(lines[0]),title=lines[1],level=2)],'annotations':annotations,'narration_options':{'skip_enabled':True},'read_only_sections':read_only}),encoding='utf-8')
with ImageBundle(root/'input/document-images.zip', 1024**2) as images:
    if variant=='cover':
        images.add(Image.new('RGB', (640, 960), 'teal'), 6)
        images.cover=images.images[-1]
    images.add(Image.new('RGB', (1400, 1000), 'lightblue'), len(lines[0]), '测试插图')
    images.finish(hashlib.sha256(source.encode()).hexdigest())
mp3=root/'001.mp3'
with av.open(str(mp3),'w') as container:
    stream=container.add_stream('libmp3lame',rate=24000)
    stream.layout='mono'
    stream.bit_rate=96000
    container.metadata['title']='音频 · 片段'
    tone=.1*np.sin(np.arange(int(seconds*24000))*np.pi/30)
    frame=av.AudioFrame.from_ndarray(tone.astype('float32')[None,:],format='fltp',layout='mono')
    frame.sample_rate=24000
    for packet in stream.encode(frame):container.mux(packet)
    for packet in stream.encode():container.mux(packet)
digest=hashlib.sha256(mp3.read_bytes()).hexdigest()
samples=[[i*240000,(i+1)*240000] for i in range(18)] if resume else [[0,24000],[30000,54000],[60000,96000]]
for id in ids:(root/'reading'/f'{id}.json').write_text(json.dumps({'version':1,'sha256':digest,'samples':samples}))
section=dict(id='one',title='第一章',artifact_name=mp3.name,duration=seconds,sample_rate=24000)
job=dict(id='book',request={'document':{'title':'离线听读','text_hash':hashlib.sha256(source.encode()).hexdigest()}},result={'artifacts':[{'name':mp3.name,'sha256':digest}],'document':{'sections':[section,dict(section,id='two',title='第二章')]+[dict(section,id=i,title='Track '+i) for i in ids[2:]]}})
if variant=='resume-single':job['result']['document']['sections'].pop()
book=Book(job,root,[(mp3.name,mp3)])
if variant=='cover':
    with out.open('wb') as handle:handle.writelines(book.html(book.sections))
    selected=Book(job,root,[(mp3.name,mp3)],sections=book.sections[-1:],include_read_only=False)
    with (root/'selected.html').open('wb') as handle:handle.writelines(selected.html(selected.sections,compact=True))
    sys.exit()
if variant=='legacy':book.sections[1].pop('duration')
if variant=='long':
    book.sections[0]['title']='A very long chapter title '*8
    book.sections[1]['duration']=360000
with out.open('wb') as handle:handle.writelines(book.html(book.sections,single=variant=='resume-single',online=variant=='resume-online',compact=variant not in ('sequence','large','resume','resume-single'),locale='en' if variant=='long' else 'zh-CN'))
if resume:sys.exit()
(root/'reading/two.json').unlink()
with (root/'single.html').open('wb') as handle:handle.writelines(book.html([book.sections[1]],single=True))
`
for(const width of [390,1440])test('book cover and independent selection resume at '+width,async({page,context},info)=>{
 const file=info.outputPath('with-cover.html')
 execFileSync(python,['-c',fixture,file,'cover'],{cwd:root})
 const errors:string[]=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
 page.on('request',r=>{if(/^https?:/.test(r.url()))errors.push(r.url())})
 await context.setOffline(true)
 await page.setViewportSize({width,height:width===390?844:720})
 await page.goto(pathToFileURL(file).href)
 await expect(page.locator('article img')).toHaveCount(1)
 await expect(page.locator('main > .cover:first-child + h1')).toHaveText('离线听读')
 await expect(page.locator('link[rel=icon]')).toHaveAttribute('href',/^data:image\/png;base64,/)
 expect(await page.evaluate(async()=>{
  const icon=new Image()
  icon.src=document.querySelector<HTMLLinkElement>('link[rel=icon]')!.href
  await icon.decode()
  return [icon.naturalWidth,icon.naturalHeight]
 })).toEqual([64,64])
 const cover=page.locator('#book-cover')
 await expect(cover).toHaveJSProperty('naturalHeight',960)
 await expect(cover).toBeInViewport({ratio:1})
 expect(await page.locator('h1').evaluate(h=>h.getBoundingClientRect().bottom<=document.querySelector('footer')!.getBoundingClientRect().top)).toBe(true)
 await page.getByRole('button',{name:'放大封面'}).click()
 await expect(page.locator('#image-dialog img')).toHaveJSProperty('naturalWidth',640)
 await page.keyboard.press('Escape')
 await page.locator('.chapter').first().click()
 await page.goto(pathToFileURL(info.outputPath('selected.html')).href)
 await expect(page.locator('main section')).toHaveCount(1)
 await expect(page.locator('main section')).toHaveAttribute('data-id','two')
 await expect(cover).toBeVisible()
 const key=await page.locator('body').getAttribute('data-book')
 expect(key).toMatch(/^book:selection:/)
 await page.locator('.chapter').click()
 await page.reload()
 await expect(page.locator('#play')).toContainText('继续')
 expect(await page.evaluate(k=>['book',k].map(id=>JSON.parse(localStorage.getItem('audio-intel:book:1:'+id)!).id),key)).toEqual(['one','two'])
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
 await page.emulateMedia({media:'print'})
 await expect(cover).toBeVisible()
 expect(errors).toEqual([])
})

for(const width of [390,1440])test('offline audiobook playback and resume at '+width,async({page,context},info)=>{
 const file=info.outputPath('book.html')
 execFileSync(python,['-c',fixture,file],{cwd:root})
 const errors:string[]=[]
 page.on('pageerror',error=>errors.push(error.message))
 page.on('console',message=>{if(message.type()==='error')errors.push(message.text())})
 await context.setOffline(true)
 await page.setViewportSize({width,height:844})
 await page.goto(pathToFileURL(file).href)
 await expect(page).toHaveTitle('离线听读')
 const chapter=page.locator('article').first()
 const note=chapter.locator('details.note').first()
 await expect(note).toHaveJSProperty('open',false)
 await note.locator('summary').focus()
 await page.keyboard.press('Enter')
 await expect(note).toHaveJSProperty('open',true)
 await expect(note).toContainText('这是一条原书的脚注。')
 for(const kind of ['note_reference','page_number','running_header_footer','toc_locator','url','bibliography','book_index'])
   await expect(chapter.locator('.book-'+kind)).toHaveCount(1)
 const reference=chapter.locator('sup.book-note_reference')
 expect(await reference.evaluate(node=>parseFloat(getComputedStyle(node).fontSize))).toBeLessThan(15)
 const touch=await note.locator('summary').boundingBox()
 expect(touch?.height).toBeGreaterThanOrEqual(44)
 const illustration=page.getByRole('img',{name:'测试插图'})
 await expect(illustration).toHaveCount(1)
 await expect.poll(()=>illustration.evaluate((node:HTMLImageElement)=>node.naturalWidth)).toBe(1400)
 expect(await illustration.evaluate(node=>node.getBoundingClientRect().width)).toBeLessThanOrEqual(width)
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 const before=await page.locator('article').first().evaluate(node=>parseFloat(getComputedStyle(node).fontSize))
 await page.getByLabel('缩小字号').click()
 expect(await page.locator('article').first().evaluate(node=>parseFloat(getComputedStyle(node).fontSize))).toBeLessThan(before)
 await page.reload()
 await expect(page.locator('#font-reset')).toHaveText('90%')
 await page.getByLabel('恢复默认字号').click()
 await page.getByRole('button',{name:'开始听'}).click()
 await expect(page.locator('article .active')).toHaveText('阅读时，声音跟随文字。')
 await page.getByLabel('放大字号').click()
 await expect(page.locator('#font-reset')).toHaveText('110%')
 await page.locator('#speed-toggle').click()
 await page.getByLabel('播放倍速').fill('0.8')
 await page.getByLabel('慢放时让声音更低沉').check()
 await expect(page.locator('audio')).toHaveJSProperty('preservesPitch',false)
 await page.getByLabel('播放倍速').fill('1.5')
 await expect(page.locator('audio')).toHaveJSProperty('preservesPitch',true)
 await page.keyboard.press('Escape')
 await page.locator('audio').evaluate((a:HTMLAudioElement)=>{a.currentTime=1.6})
 await page.getByRole('button',{name:'暂停'}).click()
 await page.reload()
 await expect(page.locator('#play')).toContainText('继续')
 await expect(page.locator('#speed')).toHaveValue('1.5')
 const directory=page.locator('#toc')
 for(const title of ['第二章','第二片段。','第二章','第一章']){
   if(width===390)await page.locator('#menu').click()
   await directory.getByRole('link',{name:title,exact:true}).click()
   await expect(directory.locator('[aria-current]')).toHaveText(title==='第二章'?title:'第一章')
 }
 if(width===390){
   await page.locator('#menu').click()
   await expect(directory.locator('[aria-current]')).toBeFocused()
   await page.keyboard.press('Escape')
 }
 await page.locator('#play').click()
 await expect.poll(()=>page.locator('audio').evaluate((a:HTMLAudioElement)=>a.currentTime)).toBeGreaterThanOrEqual(1.59)
 await page.locator('#more').click()
 const clock=()=>page.locator('audio').evaluate((a:HTMLAudioElement)=>a.currentTime)
 const seek=async(t:number)=>page.locator('audio').evaluate((a:HTMLAudioElement,v)=>{a.pause();a.currentTime=v},t)
 await seek(2.85)
 await page.locator('#prev').click()
 expect(await clock()).toBeGreaterThanOrEqual(1.24)
 expect(await clock()).toBeLessThan(2)
 await seek(2.4)
 await page.locator('#restart').click()
 expect(await clock()).toBeLessThan(2)
 await page.locator('#next').click()
 expect(await clock()).toBeGreaterThanOrEqual(2.49)
 await page.locator('#next').click()
 await expect(directory.locator('.listening')).toHaveText('第二章')
 await page.locator('#prev').click()
 await expect(directory.locator('.listening')).toHaveText('第一章')
 await expect.poll(clock).toBeGreaterThanOrEqual(2.49)
 await seek(0)
 await expect(page.locator('#prev')).toBeDisabled()
 await expect(page.getByText('位置码')).toHaveCount(0)
 await page.goto(pathToFileURL(path.join(path.dirname(file),'single.html')).href)
 await page.locator('#play').click()
 await page.locator('#more').click()
 await expect(page.getByRole('button',{name:'上一章'})).toBeDisabled()
 await expect(page.getByRole('button',{name:'下一章'})).toBeDisabled()
 await page.getByRole('button',{name:'重播本章'}).click()
 for(const button of await page.locator('#extras button').all()){
   const box=await button.boundingBox()
   expect(box!.width).toBeGreaterThanOrEqual(44)
   expect(box!.height).toBeGreaterThanOrEqual(44)
 }
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 expect(errors).toEqual([])
})

for(const width of [390,1280])test('read-only references stay searchable without a playback track at '+width,async({page,context},info)=>{
 const file=info.outputPath('book-with-references.html')
 execFileSync(python,['-c',fixture,file,'references'],{cwd:root})
 const errors:string[]=[]
 page.on('pageerror',error=>errors.push(error.message))
 page.on('console',message=>{if(message.type()==='error')errors.push(message.text())})
 await context.setOffline(true)
 await page.setViewportSize({width,height:844})
 await page.goto(pathToFileURL(file).href)
 const material=page.locator('main section:not([data-id])')
 await expect(material).toContainText('原书资料条目。')
 await expect(material.locator('.chapter,[data-at]')).toHaveCount(0)
 await expect(page.locator('main section[data-id]')).toHaveCount(2)
 if(width===390)await page.locator('#menu').click()
 await page.getByRole('link',{name:'参考书目 · 仅阅读'}).click()
 await expect(page.locator('#toc [aria-current]')).toHaveText('参考书目 · 仅阅读')
 await expect(page.locator('#toc .listening')).toHaveCount(0)
 await expect(page.locator('audio')).toHaveJSProperty('paused',true)
 await page.getByRole('button',{name:'全文搜索',exact:true}).click()
 await page.locator('#search-query').fill('原书资料条目')
 await expect(page.locator('#search-results li')).toHaveCount(1)
 await page.locator('#search-results button').click()
 await expect(page.locator('#toc [aria-current]')).toHaveText('参考书目 · 仅阅读')
 await expect(page.locator('audio')).toHaveJSProperty('paused',true)
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 await page.emulateMedia({media:'print'})
 await expect(material).toBeVisible()
 expect(errors).toEqual([])
})

test('offline directory starts the chosen track and completion can replay',async({page,context},info)=>{
 const file=info.outputPath('book.html')
 execFileSync(python,['-c',fixture,file],{cwd:root})
 await context.setOffline(true)
 await page.setViewportSize({width:390,height:844})
 const errors:string[]=[]
 page.on('pageerror',error=>errors.push(error.message))
 await page.goto(pathToFileURL(file).href)
 await expect(page.locator('article [data-at][tabindex="0"]')).toHaveCount(2)
 const menu=page.locator('#menu')
 await menu.click()
 await page.locator('#toc a').last().focus()
 await page.keyboard.press('Tab')
 await expect(page.locator('#close-toc')).toBeFocused()
 await page.getByRole('link',{name:'第二章',exact:true}).click()
 await expect(menu).toBeFocused()
 await page.locator('#play').click()
 await expect(page.locator('#toc .listening')).toHaveText('第二章')
 await expect.poll(()=>page.locator('audio').evaluate((audio:HTMLAudioElement)=>
  !audio.paused&&Number.isFinite(audio.duration)&&audio.duration>.05&&audio.currentTime>0
 )).toBe(true)
 await page.locator('audio').evaluate((audio:HTMLAudioElement)=>{audio.currentTime=audio.duration-.05})
 await expect(page.locator('#play')).toHaveText('重听')
 await page.reload()
 await page.locator('#play').click()
 await expect.poll(()=>page.locator('audio').evaluate((audio:HTMLAudioElement)=>audio.currentTime)).toBeLessThan(2)
 await page.locator('audio').evaluate((audio:HTMLAudioElement)=>audio.pause())
 await page.getByRole('button',{name:'全文搜索',exact:true}).click()
 await page.locator('#search-query').fill('第二片段')
 await expect(page.locator('#search-results li')).toHaveCount(2)
 await page.locator('#search-results button').first().click()
 const image=page.getByRole('button',{name:/放大插图.*测试插图/})
 await image.click()
 await expect(page.locator('#image-dialog')).toBeVisible()
 await page.keyboard.press('Escape')
 await expect(image).toBeFocused()
 await expect(page.locator('#toc .listening')).toHaveText('第二章')
 await page.emulateMedia({media:'print'})
 await expect(page.locator('footer')).toBeHidden()
 await expect(page.locator('img.book-image')).toBeVisible()
 expect(errors).toEqual([])
})

for(const width of [390,1440])test('whole book seeking and preference at '+width,async({page,context},info)=>{
 const file=info.outputPath('book.html')
 execFileSync(python,['-c',fixture,file,'references'],{cwd:root})
 await context.setOffline(true)
 await page.setViewportSize({width,height:width===390?844:720})
 const errors:string[]=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
 await page.goto(pathToFileURL(file).href)
 const mode=page.locator('#scope')
 await expect(mode).toHaveAccessibleName(/本章剩余.*0:04/)
 await expect(mode).toHaveAccessibleDescription('切换到全书进度')
 await mode.click()
 const seek=page.locator('#seek')
 await expect(seek).toHaveAttribute('max','8')
 await expect(mode).toHaveAccessibleName(/全书剩余.*0:08/)
 await seek.fill('5')
 await expect(page.locator('#toc .listening')).toHaveText('第二章')
 const audio=page.locator('audio')
 await expect.poll(()=>audio.evaluate((a:HTMLAudioElement)=>a.currentTime)).toBeCloseTo(1)
 await expect(audio).toHaveJSProperty('paused',true)
 await page.locator('#speed-toggle').click()
 await page.locator('#speed').fill('1.5')
 await page.keyboard.press('Escape')
 await expect(mode).toHaveAccessibleName(/全书剩余.*0:02/)
 await page.screenshot({path:info.outputPath('whole.png')})
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 const footer=page.locator('footer')
 expect(await seek.evaluate(n=>n.clientWidth===n.closest('footer')!.clientWidth)).toBe(true)
 expect(await footer.evaluate(n=>n.scrollWidth<=n.clientWidth)).toBe(true)
 if(width===1440){
  const visible=await page.locator('main').evaluate(n=>{
   let top=Math.max(n.getBoundingClientRect().top,document.querySelector('header')!.getBoundingClientRect().bottom)
   let bottom=Math.min(n.getBoundingClientRect().bottom,document.querySelector('footer')!.getBoundingClientRect().top,innerHeight)
   for(let a=n.parentElement;a;a=a.parentElement){
    if(/auto|scroll|hidden|clip/.test(getComputedStyle(a).overflowY)){
     const bounds=a.getBoundingClientRect()
     top=Math.max(top,bounds.top)
     bottom=Math.min(bottom,bounds.bottom)
    }
   }
   return bottom-top
  })
  expect(visible).toBeGreaterThanOrEqual(720*.6)
 }
 for(const button of await footer.locator('button:visible,#seek').all()){
  const box=await button.boundingBox()
  expect(box!.width).toBeGreaterThanOrEqual(44)
  expect(box!.height).toBeGreaterThanOrEqual(44)
 }
 await page.reload()
 await expect(mode).toHaveAccessibleName(/全书剩余/)
 await expect(seek).toHaveValue('5')
 await page.locator('#play').click()
 await seek.fill('1')
 await expect(page.locator('#toc .listening')).toHaveText('第一章')
 await expect(audio).toHaveJSProperty('paused',false)
 await mode.press('Enter')
 await expect(mode).toHaveAccessibleName(/本章剩余/)
 await expect(audio).toHaveJSProperty('paused',false)
 await page.goto(pathToFileURL(path.join(path.dirname(file),'single.html')).href)
 await expect(page.locator('#scope')).toBeHidden()
 expect(errors).toEqual([])
})

for(const variant of ['long','legacy'])test('book duration display '+variant,async({page,context},info)=>{
 const file=info.outputPath('book.html')
 execFileSync(python,['-c',fixture,file,variant],{cwd:root})
 await context.setOffline(true)
 await page.setViewportSize({width:390,height:844})
 await page.goto(pathToFileURL(file).href)
 if(variant==='legacy'){
  await expect(page.locator('#scope')).toBeHidden()
  await page.locator('.chapter').last().click()
  await expect(page.locator('#seek')).toBeEnabled()
  await expect(page.locator('time')).toContainText('剩余')
 }else{
  await page.locator('#scope').click()
  await page.locator('#play').click()
  await page.locator('audio').evaluate((a:HTMLAudioElement)=>a.pause())
  await page.mouse.move(120,310)
  await page.mouse.wheel(0,50)
  await expect(page.locator('#follow')).toBeVisible()

  await expect(page.locator('#scope')).toHaveAccessibleName(/Book.*100:00:0[34] left/)
  expect(await page.locator('footer').evaluate(n=>n.scrollWidth<=n.clientWidth)).toBe(true)
  expect(await page.locator('.buttons').evaluate(n=>n.clientHeight)).toBe(44)
  await page.locator('#follow').click()
  await expect(page.locator('#follow')).toBeHidden()
 }
})

for(const variant of ['sequence','compact'])test('offline continuous playback across 20 boundaries '+variant,async({page,context},info)=>{
 const file=info.outputPath('playlist.html')
 execFileSync(python,['-c',fixture,file,variant],{cwd:root})
 await context.setOffline(true)
 const errors:string[]=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
 page.on('request',r=>{if(/^https?:/.test(r.url()))errors.push(r.url())})
 await page.addInitScript(()=>{
  // Exclude slow page startup from the 21 x 0.6 second playback clock.
  const now=Date.now()
  Date.now=()=>now+Math.floor((document.querySelector('audio')?.currentTime||0)*1000)
  const stats={plays:0,loads:0,endedAtWrite:[] as boolean[],tracks:new Set<string>()}
  Object.assign(window,{stats})
  const set=Storage.prototype.setItem
  Storage.prototype.setItem=function(k,v){stats.endedAtWrite.push(JSON.parse(v).ended);set.call(this,k,v)}
  document.addEventListener('play',()=>stats.plays++,true)
  document.addEventListener('loadstart',()=>stats.loads++,true)
  document.addEventListener('timeupdate',()=>{
   const title=document.querySelector('.listening')?.textContent
   if(title)stats.tracks.add(title)
  },true)
 })
 await page.goto(pathToFileURL(file).href)
 await page.locator('#play').click()
 await expect(page.locator('#play')).toHaveText('重听',{timeout:22000})
 await expect(page.locator('#status')).toContainText('Track 21')
 await expect(page.locator('time')).toContainText('0:00')
 const stats=await page.evaluate(()=>{
  const s=(window as any).stats
  return {...s,tracks:s.tracks.size}
 })
 expect(stats.plays).toBe(1)
 expect(stats.loads).toBe(1)
 expect(stats.tracks).toBe(21)
 // Two periodic saves and one at completion, with no extra chapter writes.
 expect(stats.endedAtWrite).toEqual([false,false,true])
 expect(errors).toEqual([])
})

test('bounded buffer, distant seek and chapter-relative resume',async({page,context},info)=>{
 const file=info.outputPath('large.html')
 execFileSync(python,['-c',fixture,file,'large'],{cwd:root})
 await context.setOffline(true)
 await page.goto(pathToFileURL(file).href)
 const audio=page.locator('audio')
 const seek=page.locator('#seek')
 await seek.fill('1')
 const end=()=>audio.evaluate((a:HTMLAudioElement)=>a.buffered.length?a.buffered.end(a.buffered.length-1):0)
 await expect.poll(end).toBeGreaterThan(120)
 expect(await end()).toBeLessThan(128)
 await seek.fill('170')
 await expect.poll(end).toBeGreaterThan(110)
 await expect(seek).toHaveValue('170')
 await expect(audio).toHaveJSProperty('paused',true)
 await page.reload()
 await expect(seek).toHaveValue('170')
 await page.locator('#play').click()
 await expect.poll(async()=>Number.parseFloat(await seek.inputValue())).toBeGreaterThan(170)
 await seek.fill('179.8')
 await expect(page.locator('#toc .listening')).toHaveText('第二章')
 await expect(audio).toHaveJSProperty('paused',false)
})

for(const scenario of ['unsupported','broken'])test('fallback chapter change '+scenario,async({page,context},info)=>{
 const file=info.outputPath('compat.html')
 execFileSync(python,['-c',fixture,file],{cwd:root})
 await context.setOffline(true)
 await page.addInitScript(s=>{
  if(s==='unsupported')Object.defineProperty(window,'MediaSource',{value:undefined})
  else MediaSource.prototype.addSourceBuffer=()=>{throw new Error('no MPEG support')}
  const play=HTMLMediaElement.prototype.play
  let rejected=false
  HTMLMediaElement.prototype.play=function(){
   if(!rejected && document.querySelector('#toc .listening')?.textContent==='第二章'){
    rejected=true
    return Promise.reject(new DOMException('interrupted','AbortError'))
   }
   return play.call(this)
  }
 },scenario)
 await page.goto(pathToFileURL(file).href)
 await page.locator('#play').click()
 const audio=page.locator('audio')
 await expect.poll(()=>audio.evaluate((a:HTMLAudioElement)=>a.currentTime)).toBeGreaterThan(0)
 await audio.evaluate((a:HTMLAudioElement)=>{a.currentTime=a.duration-.1})
 await expect(page.locator('#toc .listening')).toHaveText('第二章')
 await expect.poll(()=>audio.evaluate((a:HTMLAudioElement)=>a.currentTime)).toBeGreaterThan(.1)
 await page.locator('#play').click()
 await expect(audio).toHaveJSProperty('paused',true)
})

test('resume writes use 5 second intervals and coalesce pause and page exit',async({page,context},info)=>{
 const file=info.outputPath('book.html')
 execFileSync(python,['-c',fixture,file,'large'],{cwd:root})
 await context.setOffline(true)
 await page.addInitScript(()=>{
  const now=Date.now()
  Object.assign(window,{elapsed:0,writes:0})
  Date.now=()=>now+(window as any).elapsed
  Storage.prototype.setItem=function(){(window as any).writes++}
 })
 await page.goto(pathToFileURL(file).href)
 const writes=()=>page.evaluate(()=>(window as any).writes)
 expect(await writes()).toBe(0)
 await page.locator('#play').click()
 await expect.poll(()=>page.locator('audio').evaluate((a:HTMLAudioElement)=>a.currentTime)).toBeGreaterThan(.1)
 const tick=(ms:number)=>page.evaluate(value=>{
  (window as any).elapsed=value
  document.querySelector('audio')!.dispatchEvent(new Event('timeupdate'))
 },ms)
 await tick(4999)
 expect(await writes()).toBe(0)
 await tick(5000)
 expect(await writes()).toBe(1)
 await tick(9999)
 expect(await writes()).toBe(1)
 await tick(10000)
 expect(await writes()).toBe(2)
 await page.locator('#play').click()
 await expect.poll(writes).toBe(3)
 await tick(15000)
 expect(await writes()).toBe(3)
 await page.evaluate(()=>window.dispatchEvent(new Event('pagehide')))
 expect(await writes()).toBe(3)
})

// Sample chapter positions on both sides of the former 60-second shortcut.
for(const [variant,width,delay,seconds] of [
 ['resume',390,0,40],['resume-lite',1440,100,100],['resume-single',390,1000,160],
 ['resume-online',1440,5000,90],['resume-fallback',390,100,130]
] as const)test('chapter-relative checkpoint on reload '+variant,async({page,context},info)=>{
 const file=info.outputPath('resume.html')
 execFileSync(python,['-c',fixture,file,variant],{cwd:root})
 const online=variant==='resume-online'
 const single=variant==='resume-single'
 if(variant==='resume-fallback')await page.addInitScript(()=>{
  Object.defineProperty(window,'MediaSource',{value:undefined})
 })
 const url=online?'http://reader.test/book':pathToFileURL(file).href
 if(online){
  await page.route(url,r=>r.fulfill({path:file,contentType:'text/html'}))
  const mp3=readFileSync(info.outputPath('001.mp3'))
  await page.route('http://reader.test/api/**',r=>{
   const range=r.request().headers().range?.match(/^bytes=(\d+)-(\d*)$/)
   const start=Number(range?.[1]||0)
   const end=Math.min(Number(range?.[2]||mp3.length-1),mp3.length-1)
   const headers:Record<string,string>={'Accept-Ranges':'bytes'}
   if(range)headers['Content-Range']='bytes '+start+'-'+end+'/'+mp3.length
   return r.fulfill({status:range?206:200,headers,body:mp3.subarray(start,end+1),contentType:'audio/mpeg'})
  })
 }else await context.setOffline(true)
 const errors:string[]=[]
 page.on('pageerror',e=>errors.push(e.message))
 page.on('console',m=>{if(m.type()==='error')errors.push(m.text())})
 await page.setViewportSize({width,height:width===390?844:720})
 await page.goto(url)
 const link=await page.locator('#toc a.subhead').first().getAttribute('href')
 await page.goto(url+link)
 await expect(page.locator('#play')).toHaveText('从这里听')
 const section=page.locator('section[data-id]').last()
 const audio=page.locator('audio')
 const seek=page.locator('#seek')
 const whole=variant==='resume-lite'
 const offset=whole?180:0
 if(whole)await page.locator('#scope').click()
 if(!delay){
  // Hold all buffered data until the next page. Both requested positions
  // must survive even though there is no media clock to sample.
  await page.evaluate(()=>{SourceBuffer.prototype.appendBuffer=()=>{}})
  await page.locator('section[data-id]').first().locator('[data-at="40.000000"]').press('Enter')
  await expect(audio).toHaveJSProperty('readyState',0)
 }
 const cue=section.locator('[data-at="'+seconds+'.000000"]').first()
 await cue.click()
 await section.locator('.chapter').click()
 const key='audio-intel:book:1:book'+(single?':one':'')
 const saved=()=>page.evaluate(k=>JSON.parse(localStorage.getItem(k)!),key)
 expect(await saved()).toMatchObject({id:single?'one':'two',time:seconds,whole})
 if(delay){
  await page.waitForFunction(()=>document.querySelector('audio')!.readyState>=2&&!document.querySelector('audio')!.seeking)
  await page.evaluate(ms=>new Promise(resolve=>setTimeout(resolve,ms)),delay)
 }else await expect(audio).toHaveJSProperty('readyState',0)
 const before=Number(await seek.inputValue())
 expect(Math.abs(before-offset-seconds-delay/1000)).toBeLessThan(1)
 await page.reload()
 await expect(audio).toHaveJSProperty('paused',true)
 await expect(page.locator('#play')).toContainText('继续')
 await expect(cue).toHaveClass(/active/)
 await expect(page.locator('#toc [aria-current]')).toContainText(single?'第一章':'第二章')
 expect(Math.abs(Number(await seek.inputValue())-before)).toBeLessThan(1)
 const position=(await saved()).time
 expect(Math.abs(position+offset-before)).toBeLessThan(1)
 await expect.poll(()=>cue.evaluate(node=>{
  const box=node.getBoundingClientRect()
  return box.bottom>document.querySelector('header')!.getBoundingClientRect().bottom&&
    box.top<document.querySelector('footer')!.getBoundingClientRect().top
 })).toBe(true)
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
 await page.locator('#play').click()
 const actual=await page.waitForFunction(()=>{
  const a=document.querySelector('audio')!
  return !a.paused&&!a.seeking&&a.readyState>=2&&a.currentTime
 })
 const streaming=variant==='resume'||variant==='resume-lite'
 const skip=streaming?Math.floor((position-1)/.024)*.024:0
 expect(Math.abs(Number(await actual.jsonValue())+skip-position)).toBeLessThan(1)
 await expect(cue).toHaveClass(/active/)
 expect(Math.abs(Number(await seek.inputValue())-before)).toBeLessThan(1)
 expect(errors).toEqual([])
})

test('pending jumps survive rapid changes, browsing never commits a jump',async({page,context},info)=>{
 const file=info.outputPath('jump.html')
 execFileSync(python,['-c',fixture,file,'resume'],{cwd:root})
 await context.setOffline(true)
 await page.goto(pathToFileURL(file).href)
 await page.evaluate(()=>{
  Object.assign(window,{writes:0})
  const set=Storage.prototype.setItem
  Storage.prototype.setItem=function(k,v){(window as any).writes++;set.call(this,k,v)}
  SourceBuffer.prototype.appendBuffer=()=>{}
 })
 const writes=()=>page.evaluate(()=>(window as any).writes)
 const saved=()=>page.evaluate(()=>JSON.parse(localStorage.getItem('audio-intel:book:1:book')!))
 await page.locator('#toc a[href="#s1"]').click()
 await page.locator('#find').click()
 await page.locator('#search-query').fill('第二片段')
 await page.locator('#search-results button').first().click()
 await page.mouse.wheel(0,180)
 expect(await writes()).toBe(0)
 await page.locator('#seek').fill('70')
 expect(await saved()).toMatchObject({id:'one',time:70})
 await page.locator('#more').click()
 await page.locator('#next').click()
 expect(await saved()).toMatchObject({id:'one',time:80})
 await page.locator('#prev').click()
 await page.locator('#restart').click()
 expect(await writes()).toBe(3)
 await page.locator('#s1 [data-at="110.000000"]').press('Enter')
 expect(await saved()).toMatchObject({id:'two',time:110})
 await page.locator('#undo').click()
 await page.evaluate(()=>{
  const media=document.querySelector('audio')!
  for(const name of ['timeupdate','seeked','pause','ended'])media.dispatchEvent(new Event(name))
  window.dispatchEvent(new Event('pagehide'))
 })
 expect(await saved()).toMatchObject({id:'one',time:70})
 expect(await writes()).toBe(5)
 await page.reload()
 await expect(page.locator('#seek')).toHaveValue('70')
})

test('storage failures warn without stopping the audiobook',async({page,context},info)=>{
 const file=info.outputPath('unavailable.html')
 execFileSync(python,['-c',fixture,file],{cwd:root})
 await context.setOffline(true)
 await page.setViewportSize({width:390,height:844})
 await page.addInitScript(()=>{
  Object.defineProperty(window,'localStorage',{get(){throw new DOMException('blocked','SecurityError')}})
 })
 await page.goto(pathToFileURL(file).href)
 await page.locator('.chapter').first().click()
 await expect(page.locator('#storage-warning')).toHaveText(/无法保存续听位置/)
 await expect.poll(()=>page.locator('audio').evaluate((a:HTMLAudioElement)=>a.currentTime)).toBeGreaterThan(0)
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
})
