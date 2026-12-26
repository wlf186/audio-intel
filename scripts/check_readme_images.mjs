// Use a fresh Chromium context without GitHub credentials or service configuration.
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {createHash} from 'node:crypto'
import {existsSync} from 'node:fs'
import {readFile} from 'node:fs/promises'
import {fileURLToPath} from 'node:url'
import {chromium} from '../frontend/node_modules/@playwright/test/index.mjs'

const root=new URL('../',import.meta.url)
const gallery=new URL('docs/assets/readme/index.html',root)
const {commit,sha256}=JSON.parse(await readFile(new URL('images.json',gallery),'utf8'))
const repo='https://github.com/wlf186/audio-intel'
const cdn='https://gcore.jsdelivr.net/gh/wlf186/audio-intel@'+commit+'/'
const preview=process.argv.includes('--preview')
const browser=await chromium.launch({
 executablePath:['/usr/bin/chromium','/usr/bin/google-chrome'].find(path=>existsSync(path)),
})
const context=await browser.newContext()

async function checkDownload(url,path){
 const response=await context.request.get(url,{timeout:30000,maxRedirects:url.startsWith(cdn)?0:4})
 try{
  assert.equal(response.status(),200,url)
  assert.equal(response.headers()['content-type'].split(';')[0],path.endsWith('.webp')?'image/webp':'image/svg+xml',url)
  assert.equal(createHash('sha256').update(await response.body()).digest('hex'),sha256[path],url)
 }finally{await response.dispose()}
}

async function checkPage(page,selector){
 const area=page.locator(selector)
 await area.locator('details').evaluateAll(items=>items.forEach(item=>item.open=true))
 const images=area.locator('img')
 const broken=await images.evaluateAll(async items=>Promise.all(items.map(async item=>{
  item.loading='eager'
  try{
   await item.decode()
   if(item.naturalWidth>0&&item.naturalHeight>0)return null
  }catch{}
  return item.alt+' '+item.src
 })))
 assert.deepEqual(broken.filter(Boolean),[])
 for(const width of [1440,390]){
  await page.setViewportSize({width,height:900})
  const overflow=await area.evaluate(el=>{
   const box=el.getBoundingClientRect()
   return [...el.querySelectorAll('img')].filter(img=>{
    const r=img.getBoundingClientRect()
    return !r.width||r.left<Math.max(0,box.left)-1||r.right>Math.min(innerWidth,box.right)+1
   }).map(img=>img.alt)
  })
  assert.deepEqual(overflow,[],width+' px image overflow or hidden')
 }
}

async function checkReadme(name,locale){
 const page=await context.newPage()
 // Exercise the published screenshots even on networks that block GitHub Raw.
 // The separate HTTP check below still checks original bytes independently.
 const cdp=await context.newCDPSession(page)
 await cdp.send('Network.enable')
 await cdp.send('Network.setBlockedURLs',{urls:['*://raw.githubusercontent.com/*']})
 if(preview){
  const python=process.env.PYTHON||(process.platform==='win32'?'.runtime/api/Scripts/python.exe':'.runtime/api/bin/python')
  const html=execFileSync(python,['-c',
   'from markdown_it import MarkdownIt; import sys; sys.stdout.buffer.write(MarkdownIt().enable("table").render(sys.stdin.buffer.read().decode()).encode())',
  ],{cwd:fileURLToPath(root),input:await readFile(new URL(name,root)),encoding:'utf8'})
  // Badges rely on GitHub's image proxy. Check those only in live mode.
  await page.setContent('<style>img{max-width:100%}article{overflow-wrap:anywhere}</style><article class="markdown-body">'+
   html.replace(/<img [^>]*badge[^>]*>|<img [^>]*img\.shields\.io[^>]*>/g,'')+'</article>')
 }else{
  const url=locale==='en-US'?repo:repo+'/blob/main/'+name
  const response=await page.goto(url,{waitUntil:'domcontentloaded',timeout:45000})
  assert.equal(response.status(),200,url)
 }
 const selector='article.markdown-body'
 const area=page.locator(selector)
 await area.waitFor()
 const paths=Object.keys(sha256).filter(path=>!path.includes('-US/')&&!path.includes('-CN/')||path.includes('/'+locale+'/'))
 const actual=await area.locator('img').evaluateAll(items=>items.map(item=>({
  url:item.dataset.canonicalSrc||item.src,original:item.closest('a')?.getAttribute('href'),
 })))
 for(const path of paths){
  const image=actual.find(item=>item.url===cdn+path)
  assert.ok(image,name+' missing pinned asset '+path)
  if(path.endsWith('.webp')){
   const expected=preview?path:'/wlf186/audio-intel/blob/main/'+path
   assert.equal(image.original,expected,name+' original link for '+path)
  }
 }
 await checkPage(page,selector)
 console.log(name,preview?'local preview':'anonymous GitHub render',actual.length,'images decoded at desktop and mobile widths')
 await page.close()
}

try{
 const page=await context.newPage()
 const external=[]
 page.on('request',request=>{if(!request.url().startsWith('file:'))external.push(request.url())})
 await page.goto(gallery.href)
 await checkPage(page,'main')
 assert.equal(await page.locator('main img').count(),13)
 assert.deepEqual(external,[])
 await page.close()
 console.log('Offline gallery OK')
 // A preview can use artwork already published on a branch but not yet on main.
 for(const [path,digest] of Object.entries(sha256)){
  assert.equal(createHash('sha256').update(await readFile(new URL(path,root))).digest('hex'),digest,path)
 }
 for(const group of preview?[cdn]:[cdn,repo+'/raw/main/']){
  const paths=Object.keys(sha256)
  while(paths.length)await Promise.all(paths.splice(0,4).map(path=>checkDownload(group+path,path)))
  console.log('Verified MIME types and SHA-256 for',group)
 }
 await checkReadme('README.md','en-US')
 await checkReadme('README_CN.md','zh-CN')
}finally{await browser.close()}
