import {showVideoTimeline} from './timeline-fixture'
import {closeMediaTimeline} from './asr-helpers'
import {test,expect} from './fixtures'
import {readingFixture} from './reading-fixture'

for(const [width,height] of [[1280,720],[1440,900],[1920,1080],[390,844]])for(const video of [false,true])for(const locale of ['zh-CN','en-US'])test(`reading space and aligned controls ${width} ${video?'video':'audio'} ${locale}`,async({page},info)=>{
 await page.setViewportSize({width,height})
 await page.addInitScript(locale=>localStorage.setItem('audio-intel:ui-locale:v1',locale),locale)
 const {errors}=await readingFixture(page,!video)
 await page.goto('/#asr');await page.getByRole('tab',{name:locale==='zh-CN'?'任务与结果':'Tasks & results',exact:true}).click()
 const reading=page.locator(video?'.video-transcript':'.segments')
 await expect(reading).toContainText('第 1 段')
 await expect(page.locator('.media-loading')).toHaveCount(0)
 if(video){
  await showVideoTimeline(page)
  const toggle=page.locator('.timeline-toggle')
  if(await toggle.getAttribute('aria-expanded')==='false')await toggle.click()
  await expect(page.locator('.timeline-load-state')).toHaveCount(0)
  {await toggle.click();await expect(toggle).toHaveAttribute('aria-expanded','false')}
  await closeMediaTimeline(page)
 }
 if(width>=1280)expect((await reading.boundingBox())!.height).toBeGreaterThanOrEqual(220)
 await page.screenshot({path:info.outputPath('original.png')})
 await page.getByRole('button',{name:locale==='zh-CN'?'只看标题与小结':'Guide only',exact:true}).click()
 await expect(page.locator('.guide-overview')).toContainText('小结0')
 await page.getByRole('button',{name:locale==='zh-CN'?'导出转写':'Export transcript',exact:true}).click()
 const dialog=page.getByRole('dialog')
 await expect(dialog).toBeVisible()
 if(width>=1280)expect((await dialog.boundingBox())!.width).toBe(560)
 await expect(dialog.getByRole('button',{name:locale==='zh-CN'?'下载':'Download',exact:true})).toBeInViewport()
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 await page.screenshot({path:info.outputPath('export.png')})
 expect(errors).toEqual([])
})
