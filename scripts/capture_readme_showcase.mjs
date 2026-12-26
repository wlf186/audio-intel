// Illustrative data only. Use an isolated mock deployment, never a personal workspace.
import {execFileSync} from 'node:child_process'
import {mkdir,writeFile} from 'node:fs/promises'
import {resolve} from 'node:path'
import {expect} from '../frontend/node_modules/@playwright/test/index.mjs'
import {demoWav,webpFromPng} from './capture_readme_common.mjs'

const baseUrl=process.env.AUDIO_INTEL_CAPTURE_BASE_URL||'http://127.0.0.1:20910'
const python=resolve('.runtime/api',process.platform==='win32'?'Scripts/python.exe':'bin/python')
const copy={
 'en-US':{
  file:'Moonrise.mp4',results:'Tasks & results',language:'English',
  speakers:['Lena','Sam'],slides:['Moonrise','Moon phases','Crescent'],
  lines:[
   ['Look east, just above the ridge. Why does the rising Moon look so big?','Try holding up a finger at arm’s length. Cover the Moon now, then repeat the test when it’s high in the sky.'],
   ['The Moon changes shape from night to night. What makes that thin crescent grow?','As the Moon orbits Earth, we see different parts of its sunlit half.'],
   ['Where should we start the sketch?','Draw a circle first. Mark the sharp tips of the crescent before shading the dark side.'],
  ],
  title:'The Light Across the Lake',alt:'Moonrise above the pines',
  chapters:[
   ['1. Across the lake',['At dusk we tied the boat to a pine and waited for the first stars.','A path of gold ran straight across the lake. At the far end, among the trees, a window lit up. Someone had reached the cabin before us.','I counted two shadows. My brother counted three.']],
   ['2. The second boat',['A paddle knocked softly against the dock.']],
   ['3. An empty cabin',['The stove was cold. On the table lay a map.']],
   ['4. A trail of lanterns',['We followed the lights to the pass.']],
   ['5. First light',['By morning we could see both shores.']],
  ],
 },
 'zh-CN':{
  file:'山间观月课.mp4',results:'任务与结果',language:'Chinese',
  speakers:['小夏','林老师'],slides:['山间观月课','月相的变化','画一弯新月'],
  lines:[
   ['大家看东边，就在山脊上方。刚升起的月亮怎么这么大？','试着伸直手臂，用一根手指遮住月亮。等它升到头顶，再试试需要几根手指。'],
   ['每天看到的月亮都不太一样。一弯细细的新月是怎么慢慢变圆的呢？','月球围着地球运转，我们能看到的那部分被太阳照亮的月面也在变化。'],
   ['画一弯新月，该从哪里起笔？','先画一个圆，标出月牙的两个尖角，再把背光的那一面涂暗。'],
  ],
  title:'湖对岸的灯火',alt:'月亮从松林上方升起',
  chapters:[
   ['第一章　隔水相望',['傍晚，我们把船拴在一棵松树上，等着第一颗星星出现。','湖面上铺开一条金色的小路，一直通向对岸。就在小路尽头，树林里，有一扇窗亮了起来。有人比我们先到了木屋。','我数到了两个人影。哥哥说，他看见了三个。']],
   ['第二章　另一条船',['船桨轻轻敲着码头的木板。']],
   ['第三章　空荡的木屋',['炉火早就熄了，桌子上摊着一张地图。']],
   ['第四章　沿着灯火',['我们循着灯火，一路走到山口。']],
   ['第五章　天亮以后',['到天亮的时候，两边的湖岸都看得清清楚楚了。']],
  ],
 },
}

// Original slide artwork doubles as the illustration embedded in the book.
function illustration(title='',phase=0){
 const stars=Array.from({length:115},(_,i)=>`<circle cx="${i*347%1200}" cy="${i*i*37%395-70}" r="${i%4*.5+.5}"/>`).join('')
 const forest=Array.from({length:72},(_,i)=>{
  const s=.55+(i*i%17)*.06
  return `<path transform="translate(${i*19-30} 363) scale(${s})" d="M0 -58l-12 26h6l-12 22h7l-10 15h42l-10 -15h7l-12 -22h6Z"/>`
 }).join('')
 const reflection=Array.from({length:16},(_,i)=>`<ellipse cx="${810+10*Math.sin(3*i)}" cy="${368+8*i}" rx="${20+i*3}" ry="2" opacity="${1-i*.05}"/>`).join('')
 // Shadow offsets illustrate a crescent, a gibbous Moon and the full Moon.
 const shadows=phase===1?[-30,-91,0,91,30]:[phase===2?-34:0]
 return `<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="${title?675:480}" viewBox="0 ${title?-95:0} 1200 ${title?675:480}">
 <defs>
 <clipPath id="face"><circle r="96"/></clipPath>
 <linearGradient id="sky" x2="0" y2="0.81">
 <stop stop-color="#111935"/><stop offset=".42" stop-color="#28577d"/><stop offset=".72" stop-color="#ec936f"/>
 <stop offset=".76" stop-color="#48959e"/><stop offset="1" stop-color="#0a4355"/>
 </linearGradient>
 <radialGradient id="light"><stop stop-color="#fffedd" stop-opacity=".7"/><stop offset="1" stop-color="#ffbb8b" stop-opacity="0"/></radialGradient>
 </defs>
 <rect width="1200" y="-100" height="790" fill="url(#sky)"/>
 <g fill="#ffedd1">${stars}</g>
 ${shadows.map((offset,i)=>`<g transform="translate(${phase===1?500+i*154:810} 126) scale(${phase===1?0.56:1})">
 <circle r="255" fill="url(#light)"/><circle r="96" fill="#ffe9b1"/>
 ${offset?`<circle clip-path="url(#face)" cx="${offset}" r="96" fill="#20385a"/>`:''}
 </g>`).join('')}
 <path fill="#597997" d="M0 330V118L95 162 172 118 317 238 404 189 516 279 664 215 787 286 1002 162 1200 268V353Z"/>
 <path fill="#315875" d="M0 352V234L148 206 265 270 392 208 526 312 654 285 800 340 996 249 1160 182 1200 199V362Z"/>
 <path fill="#114053" d="M0 370V261L184 309 260 276 464 345 701 365 896 335 1046 294 1200 311V374Z"/>
 <g fill="#0a3142" transform="translate(0 215) scale(1 .45)">${forest}</g>
 <g fill="#ffca86">${reflection}</g>
 <path fill="#081e30" d="M0 337L128 359 254 399 493 430 573 458 339 482 740 500 992 454 1200 391V590H0Z"/>
 <g fill="#081e30" transform="translate(-782 -265) scale(1 1.9)">${forest}</g>
 <g fill="#081e30" transform="translate(1010 -128) scale(1 1.6)">${forest}</g>
 ${title?`<text x="66" y="78" fill="#ffda94" font-size="28" letter-spacing="6" font-family="sans-serif">0${phase+1}　/　03</text>
 <text x="62" y="155" fill="white" font-size="${phase===1?45:72}" font-weight="bold" font-family="sans-serif">${title}</text>`:''}
 </svg>`
}

async function captureVideo(page,config){
 const duration=60
 const playback=demoWav(duration)
 const scenes=config.lines.map((lines,i)=>({
  id:`scene-${i}`,start:i*20,end:i*20+20,frame_time:i*20+1,image:`${i}.jpg`,
  paragraphs:lines.map((text,j)=>({text,speaker:`s${j}`,speaker_label:config.speakers[j],start:i*20+j*10,end:i*20+j*10+10,segment_ids:[i*2+j]}))
 }))
 const segments=scenes.flatMap(scene=>scene.paragraphs).map(({segment_ids,...line})=>({...line,id:segment_ids[0],words:[]}))
 const summary={id:'stargazing',kind:'asr',purpose:'video_transcription',state:'succeeded',compute_device:'cpu',stage:'completed',progress:1,
  display_name:config.file,created_at:'2026-08-24T14:00:00Z',updated_at:'2026-08-24T14:04:00Z'}
 const waveform=Array.from({length:1024},(_,i)=>.02+.76*Math.abs(Math.sin(i*.069)*Math.sin(i*i*.1)*Math.cos(i*.008)))
 const result={duration,language:config.language,speakers:config.speakers.map((label,i)=>({id:`s${i}`,label})),segments,waveform,
  artifacts:[],playback_url:'/api/v1/jobs/stargazing/playback',video:{contract_version:1,revision:1,duration,scenes,original_scenes:scenes}}
 const job={...summary,request:{model:'qwen3-asr-0.6b',compute_device:'cpu'},result}
 await page.route('**/api/v1/capabilities',async route=>{
  const response=await route.fetch(),caps=await response.json()
  caps.events.sse=false
  await route.fulfill({json:caps})
 })
 await page.route(url=>url.pathname==='/api/v1/jobs',r=>r.fulfill({json:{items:[summary],count:1,total:1,has_more:false}}))
 const path='**/api/v1/jobs/stargazing'
 await page.route(path,r=>r.fulfill({json:job}))
 await page.route(path+'/video-scenes',r=>r.fulfill({json:{revision:1,scenes}}))
 await page.route(path+'/transcript-guide',r=>r.fulfill({json:{enabled:false,state:'idle',guide:null}}))
 await page.route(path+'/video-frames/*',r=>{
  const index=parseInt(new URL(r.request().url()).pathname.split('/').pop(),10)
  return r.fulfill({contentType:'image/svg+xml',body:illustration(config.slides[index],index)})
 })
 await page.route(path+'/waveform?*',r=>r.fulfill({json:{duration,start:0,end:duration,track:'original',waveform}}))
 await page.route(path+'/playback',r=>r.fulfill({contentType:'audio/wav',body:playback}))
 await page.goto(`${baseUrl}/#asr`)
 await page.getByRole('tab',{name:config.results,exact:true}).click()
 await expect(page.locator('.video-transcript')).toContainText(config.lines[0][1])
 await page.locator('.video-frame img').nth(1).waitFor()
 await expect(page.locator('.timeline-waveform')).toHaveAttribute('data-track','original')
 await page.locator('.video-frame img,.timeline-tiles img').evaluateAll(images=>Promise.all(images.map(img=>img.decode())))
}

async function captureBook(page,config,locale){
 await page.setContent(`<body style="margin:0">${illustration()}</body>`)
 const image=(await page.locator('svg').screenshot()).toString('base64')
 const html=execFileSync(python,['-B','-m','scripts.readme_audiobook'],{
  input:JSON.stringify({...config,locale:locale==='en-US'?'en':locale,image}),
  env:{...process.env,AUDIO_INTEL_LOAD_ENV:'0'},encoding:'utf8',
 })
 await page.setContent(html)
 await page.locator('.book-image').evaluate(img=>img.decode())
 await page.locator('#play').click()
 await expect(page.locator('article .active')).toHaveText(config.chapters[0][1][0])
 await page.locator('audio').evaluate(audio=>audio.pause())
 await page.locator('#seek').fill('6')
 await page.evaluate(()=>window.scrollTo(0,0))
}

export async function captureShowcase(browser,outputDir){
 for(const [locale,config] of Object.entries(copy)){
  await mkdir(resolve(outputDir,locale),{recursive:true})
  for(const [name,render,width] of [['video-reading',captureVideo,1480],['audiobook',captureBook,1280]]){
   const page=await browser.newPage({locale,viewport:{width,height:960}})
   const errors=[]
   page.on('console',message=>{if(message.type()==='error')errors.push(message.text())})
   page.on('pageerror',error=>errors.push(error.message))
   if(render===captureVideo)await page.addInitScript(value=>localStorage.setItem('audio-intel:ui-locale:v1',value),locale)
   await render(page,config,locale)
   await page.mouse.move(0,0)
   await page.evaluate(()=>document.fonts.ready)
   await page.evaluate(()=>document.activeElement?.blur())
   expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
   const bytes=await webpFromPng(browser,await page.screenshot({animations:'disabled'}))
   expect(errors).toEqual([])
   expect(bytes.length).toBeLessThan(500000)
   await writeFile(resolve(outputDir,locale,`${name}.webp`),bytes)
   await page.close()
  }
 }
}
