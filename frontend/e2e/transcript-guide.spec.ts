import {test,expect} from './fixtures'
import {uxFixture} from './ux-fixtures'

for(const width of [1440,390])test('chronological guide and overview at '+width,async({page})=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 const guide={id:'1'.repeat(32),sections:[0,3].map(i=>({anchor:'scene-'+i,start:i*2,title:'议题'+i,summary:'议题小结'+i}))}
 await page.route('**/api/v1/jobs/*/transcript-guide',r=>r.fulfill({json:{state:'ready',guide}}))
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await expect(page.locator('.reading-content')).toContainText('议题小结0')
 await page.getByRole('button',{name:'只看标题与小结'}).click()
 await expect(page.locator('.guide-overview')).toContainText('议题小结3')
 await expect(page.locator('.reading-content img')).toHaveCount(0)
 await page.getByRole('button',{name:/议题3/}).click()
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
   return (bottom-top)/el.closest('.result-panel')!.getBoundingClientRect().height
  })
  expect(visible).toBeGreaterThanOrEqual(.60)
 }
 await page.screenshot({path:'/tmp/transcript-guide-'+width+'.png'})
 expect(errors).toEqual([])
})

test('generate a guide and return from the directory to an original passage',async({page})=>{
 const {errors}=await uxFixture(page)
 let generated=false
 const guide={id:'1'.repeat(32),sections:[{anchor:'scene-3',title:'培训安排',summary:'八月开展培训。',start:6}]}
 await page.route('**/api/v1/jobs/*/transcript-guide',r=>{
  if(r.request().method()==='POST'){
   expect(r.request().headers()['idempotency-key']).toBeTruthy()
   generated=true
   return r.fulfill({status:202,json:{enabled:true,state:'queued',guide:null}})
  }
  return r.fulfill({json:{enabled:true,state:generated?'ready':'idle',guide:generated?guide:null}})
 })
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByRole('button',{name:'提炼标题与小结',exact:true}).click()
 await expect(page.locator('.video-transcript')).toContainText('八月开展培训')
 await page.getByRole('button',{name:'导读目录',exact:true}).click()
 await page.getByRole('dialog').getByRole('button',{name:/培训安排/}).click()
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
