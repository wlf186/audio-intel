import {showVideoTimeline} from './timeline-fixture'
import {closeMediaTimeline} from './asr-helpers'
import {test,expect} from './fixtures'
import {uxFixture} from './ux-fixtures'
import {readFileSync} from 'node:fs'
const fixture=JSON.parse(readFileSync(new URL('../../tests/fixtures/video_presentation.json',import.meta.url),'utf8'))
import {hasReadingContent,pictureNumbers} from '../src/lib/videoPresentation'

test('shared picture presentation contract',()=>{
 const scenes=fixture.scenes as Parameters<typeof hasReadingContent>[0][]&{id:string}[]
 const numbers=pictureNumbers(scenes as Parameters<typeof pictureNumbers>[0])
 expect(scenes.filter(hasReadingContent).map(scene=>[scene.id,numbers.get(scene.id)??null])).toEqual(fixture.expected)
})

for(const width of [1440,390])test(`independent prose, directory, empty blocks and click-only preview ${width}`,async({page},info)=>{
 await page.setViewportSize({width,height:width===390?844:900})
 const {state,errors}=await uxFixture(page)
 state.job.result!.audio_enhancement={mode:'auto',status:'applied',reason:'noise_and_gain',playback_url:'/api/v1/jobs/ux-video/artifacts/enhanced.wav'}
 const scenes=state.job.result!.video!.scenes
 scenes.splice(4)
 scenes[0].image=null;scenes[0].frame_time=null;scenes[0].paragraphs=[]
 scenes[1].image=null;scenes[1].frame_time=null
 scenes[1].paragraphs![0].text='独立话题：此处与前一张图无关。'
 let previews=0
 await page.route('**/video-preview?*',route=>{previews++;if(previews===1)return route.fulfill({status:503,json:{detail:'Frame temporarily unavailable'}});return route.fulfill({contentType:'image/svg+xml',body:'<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><rect width="640" height="360" fill="white"/></svg>'})})
 await page.addInitScript(()=>{const create=URL.createObjectURL.bind(URL),revoke=URL.revokeObjectURL.bind(URL);const counts={created:0,revoked:0};(window as unknown as {blobCounts:typeof counts}).blobCounts=counts;URL.createObjectURL=blob=>{counts.created++;return create(blob)};URL.revokeObjectURL=url=>{counts.revoked++;revoke(url)}})
 await page.goto('/#asr');await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await showVideoTimeline(page);await closeMediaTimeline(page)
 await expect(page.locator('.timeline-scene-picker option')).toHaveCount(3)
 await expect(page.locator('.timeline-scene-picker')).toContainText('画面目录（2）')
 await expect(page.locator('[data-reader-id="scene-0"]')).toHaveCount(0)
 const text=page.locator('[data-reader-id="scene-1"]')
 await expect(text).toContainText('独立话题')
 await expect(text.locator('h3,img,.video-no-frame')).toHaveCount(0)
 await expect(page.locator('[data-reader-id="scene-2"] h3')).toHaveText('画面 1')
 expect(previews).toBe(0)
 if(width===390){await expect(page.locator('.timeline-open')).toBeVisible();await text.scrollIntoViewIfNeeded();await expect(text).toBeInViewport()}
 await text.getByRole('button',{name:'查看画面',exact:true}).click()
 const modal=page.getByRole('dialog')
 await expect(modal).toContainText('不保存到截图目录或导出')
 await expect(modal.getByRole('alert')).toContainText('Frame temporarily unavailable')
 expect(previews).toBe(1)
 await modal.getByRole('button',{name:'重试',exact:true}).click()
 await expect(modal.locator('img')).toBeVisible()
 expect(previews).toBe(2)
 await page.keyboard.press('Escape');await expect(modal).toHaveCount(0)
 expect(await page.evaluate(()=>(window as unknown as {blobCounts:{created:number;revoked:number}}).blobCounts)).toEqual({created:1,revoked:1})
 await page.getByRole('button',{name:'画面检测',exact:true}).click()
 await expect(page.getByRole('dialog').locator('.scene-detection-grid figure')).toHaveCount(2)
 await page.getByRole('button',{name:'全部检测分段',exact:true}).click()
 await expect(page.getByRole('dialog').locator('.scene-detection-grid figure')).toHaveCount(4)
 await page.keyboard.press('Escape')
 await text.scrollIntoViewIfNeeded()
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 expect(await text.evaluate(node=>node.scrollWidth<=node.clientWidth)).toBe(true)
 expect(errors).toEqual([])
 await page.screenshot({path:info.outputPath('independent-reading.png')})
})

test('video speaker filter respects segment identity within one group',async({page})=>{
 const {state,errors}=await uxFixture(page)
 const result=state.job.result!
 result.segments![1].voiceprint_match={person_id:'video-id',name:'示例',score:.9}
 result.segments![1].speaker_label='示例'
 result.video!.scenes[1].paragraphs![0].speaker_label='示例'
 await page.goto('/#asr')
 await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByLabel('按说话人过滤').selectOption({label:'示例'})
 await expect(page.locator('.video-paragraph')).toHaveCount(1)
 await expect(page.locator('.video-speaker')).toHaveText('示例')
 await page.locator('.video-speaker').click()
 await expect(page.getByLabel('新名称')).toHaveValue('示例')
 await expect(page.getByRole('dialog')).toContainText('第 2 段')
 expect(errors).toEqual([])
})
