import {test,expect} from './fixtures'
import {uxFixture} from './ux-fixtures'

for(const width of [1440,390])test(`settings omit the legacy cap and preserve token controls ${width}`,async({page},info)=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 let config={base_url:'http://localhost:11434/v1',model:'test',enabled:true,use_proxy:false,context_length:32768,max_output_tokens:4096,verified_at:'today',...(width===1440?{max_llm_calls:300}:{})}
 let saved:Record<string,unknown>|undefined
 await page.route('**/settings/external-models',async route=>{
  if(route.request().method()==='PUT'){
   saved=route.request().postDataJSON()
   config={...config,...saved}
  }
  await route.fulfill({json:config})
 })
 await page.goto('/#system')
 await page.getByText('外接模型服务设置',{exact:true}).click()
 const panel=page.locator('.optimization-settings')
 await expect(panel.getByLabel('总上下文预算（K tokens）')).toHaveValue('32')
 await expect(panel.getByLabel('单次最大输出（K tokens）')).toHaveValue('4')
 await expect(panel.getByText('每次优化最多调用 LLM 次数')).toHaveCount(0)
 await expect(panel.getByRole('button',{name:'保存并启用',exact:true})).toBeDisabled()
 await panel.getByRole('switch',{name:'启用外接模型服务'}).uncheck()
 await panel.getByRole('button',{name:'保存配置',exact:true}).click()
 await expect(panel).toContainText('配置已保存')
 expect(saved).toMatchObject({context_length:32768,max_output_tokens:4096,enabled:false})
 expect(saved).not.toHaveProperty('max_llm_calls')
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 await panel.getByLabel('单次最大输出（K tokens）').scrollIntoViewIfNeeded()
 await page.screenshot({path:info.outputPath('optimization-settings.png')})
 expect(errors).toEqual([])
})
