import {test,expect} from './fixtures'
import {uxFixture} from './ux-fixtures'

for(const width of [1440,390])test(`export preferences persist with safe fallbacks and successful close ${width}`,async({page},info)=>{
 await page.setViewportSize({width,height:900})
 const {state,errors}=await uxFixture(page)
 let available=true,fail=false
 const guide={id:'1'.repeat(32),sections:[{anchor:'scene-0',start:0,title:'标题',summary:'小结'}]}
 await page.addInitScript(()=>{if(!localStorage.getItem('export-test-seeded')){localStorage.setItem('audio-intel:transcript-export:v1',JSON.stringify({redact:false,rules:'Atlas=项目'}));localStorage.setItem('export-test-seeded','1')}})
 await page.route('**/api/v1/jobs/*/transcript-guide',route=>route.fulfill({json:{enabled:true,guide:available?guide:null,state:'ready'}}))
 await page.route('**/api/v1/jobs/*/transcript-export',async route=>{
  if(fail){await route.fulfill({status:503,json:{detail:'temporary'}});return}
  state.exports.push(route.request().postDataJSON());await route.fulfill({contentType:'application/octet-stream',body:'download'})
 })
 const open=async()=>{await page.getByRole('button',{name:'导出转写',exact:true}).click();await expect(page.getByRole('dialog')).toBeVisible()}
 const download=async()=>{const event=page.waitForEvent('download');await page.getByRole('dialog').getByRole('button',{name:'下载',exact:true}).click();await event;await expect(page.getByRole('dialog')).toHaveCount(0);await expect(page.getByRole('button',{name:'导出转写',exact:true})).toBeFocused()}
 await page.goto('/#asr');await page.getByRole('tab',{name:'任务与结果',exact:true}).click()
 await page.getByRole('button',{name:'只看标题与小结'}).click()
 await open();await expect(page.getByRole('checkbox',{name:'脱敏导出',exact:true})).not.toBeChecked()
 await expect(page.getByLabel('导出内容',{exact:true})).toHaveValue('overview')
 await page.locator('.export-format').selectOption('docx');await download()
 expect(state.exports.at(-1)).toMatchObject({guide_view:'overview',format:'docx',guide_id:guide.id})
 available=false;await page.reload();await open()
 await expect(page.getByLabel('导出内容',{exact:true})).toHaveCount(0)
 await expect(page.locator('.export-format')).toHaveValue('docx')
 fail=true;await page.getByRole('dialog').getByRole('button',{name:'下载',exact:true}).click();await expect(page.getByRole('dialog').getByRole('alert')).toBeVisible()
 await expect(page.getByRole('dialog')).toBeVisible();fail=false;await download()
 await open();expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 await page.screenshot({path:info.outputPath('export-preferences.png')})
 expect(errors.filter(e=>!e.includes('503'))).toEqual([])
})
