import {test,expect} from './fixtures'
import {uxFixture} from './ux-fixtures'

for(const width of [1440,390])test(`chapter manuscript reading at ${width}px`,async({page})=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 const run={id:'chapters',reading_plan_version:3,phase:'complete',state:'succeeded',published:true,model:'qwen',rewrite_mode:'editorial',total_units:1,completed_units:1,progress:1,revision:1,review_state:'completed'}
 const rows=[0,1].map(i=>({id:String(i),ordinal:i,speaker:'s0',start:i*10,end:i*10+9,original_text:'章节原稿'+i,text:'整理后的问答'+i,segment_ids:[i],sources:[{segment_id:i,start:i*10,end:i*10+9,text:'章节原稿'+i,start_offset:0,end_offset:5}]}))
 const chapters=rows.map(r=>({id:r.id,title:'讨论问题'+r.id,start:r.start,end:r.end,scene_ids:[],paragraph_ids:[r.id]}))
 await page.route('**/api/v1/jobs/*/transcript-optimization',r=>r.fulfill({json:{enabled:true,published:run,candidate:null}}))
 await page.route('**/transcript-optimization/result?*',r=>r.fulfill({json:{reading_plan_version:3,run_id:run.id,complete:true,model:'qwen',chapters,paragraphs:rows,scenes:[]}}))
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByRole('button',{name:'对照',exact:true}).click()
 const chapter=page.locator('[data-chapter="0"]')
 await expect(chapter).toContainText('整理后的问答0')
 const entry=page.getByRole('button',{name:/讨论问题1/})
 if(!await entry.isVisible())await page.locator('.reading-workspace-tools > button').first().click()
 await entry.click()
 if(width===390){
  await expect(chapter.locator('.chapter-original')).toBeHidden()
  await chapter.getByText('看本章原话').click()
  await expect(chapter.locator('details[open]')).toContainText('章节原稿0')
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true)
 }else{
  await expect(chapter.locator('.chapter-original')).toBeVisible()
  const visible=await page.locator('.chapter-reader').evaluate(el=>{
   const bounds=el.getBoundingClientRect()
   let top=Math.max(bounds.top,0),bottom=Math.min(innerHeight,bounds.bottom)
   for(let p=el.parentElement;p;p=p.parentElement)if(getComputedStyle(p).overflowY!=='visible'){
    const r=p.getBoundingClientRect();top=Math.max(top,r.top);bottom=Math.min(bottom,r.bottom)
   }
   return bottom-top
  })
  expect(visible).toBeGreaterThanOrEqual(360)
  expect(visible).toBeGreaterThanOrEqual(.60*(await page.locator('.result-panel').boundingBox())!.height)
 }
 expect(errors).toEqual([])
})
