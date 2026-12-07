import {test,expect} from './fixtures'
import {uxFixture} from './ux-fixtures'

const settingsPath='/api/v1/settings/transcript-optimization'

for(const width of [1440,390])test(`requested context verification and persistence ${width}`,async({page},info)=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 const profileId='a'.repeat(32)
 let config={profile_id:profileId,name:'Context model',base_url:'http://iollama:11434',model:'qwen3.5:9b',use_proxy:false,enabled:false,context_length:16384,model_context_length:262144,observed_context_length:null as number|null,verified_at:''}
 const verified:number[]=[]
 await page.route(url=>url.pathname===settingsPath,async route=>{
  if(route.request().method()==='PUT'){
   expect(new URL(route.request().url()).searchParams.get('profile_id')).toBe(profileId)
   const body=route.request().postDataJSON()
   expect(body.verification_token??null).toBe(body.enabled?'context-bound-token':null)
   config={...config,...body,verified_at:body.verification_token?'2026-10-29T12:00:00Z':'',observed_context_length:body.verification_token?body.context_length:null}
  }
  await route.fulfill({json:config})
 })
 await page.route(url=>url.pathname===settingsPath+'/profiles',route=>route.fulfill({json:{default_id:profileId,profiles:[config]}}))
 await page.route(url=>url.pathname===settingsPath+'/verify',async route=>{
  expect(new URL(route.request().url()).searchParams.get('profile_id')).toBe(profileId)
  const body=route.request().postDataJSON();verified.push(body.context_length)
  await route.fulfill({json:{...config,...body,observed_context_length:body.context_length,verified_at:'2026-10-29T12:00:00Z',verification_token:'context-bound-token'}})
 })
 await page.goto('/#system')
 await expect(page).toHaveTitle(/Sandevistan-Audio/)
 await page.getByText('表达优化服务设置',{exact:true}).click()
 const panel=page.locator('.optimization-settings'),field=panel.getByLabel('总上下文预算（K tokens）',{exact:true})
 await expect(field).toHaveValue('16')
 await field.fill('8')
 await expect(field).toHaveAttribute('aria-invalid','true')
 await expect(panel.getByRole('button',{name:'重新验证',exact:true})).toBeDisabled()
 await expect(panel.getByRole('button',{name:'验证并保存',exact:true})).toBeDisabled()
 await field.fill('64')
 await panel.getByRole('button',{name:'重新验证',exact:true}).click()
 await expect(panel).toContainText('模型验证通过')
 await panel.getByText('连接已验证 · 技术详情',{exact:true}).click()
 await expect(panel).toContainText('不证明服务端实际窗口')
 await expect(panel).toContainText('Ollama 实际窗口请在服务端设置')
 await panel.getByLabel('启用表达优化').check()
 await panel.getByRole('button',{name:'保存并启用',exact:true}).click()
 await expect(panel).toContainText('配置已保存')
 expect(config.context_length).toBe(65536)
 expect(verified).toEqual([65536])
 await page.reload()
 await page.getByText('表达优化服务设置',{exact:true}).click()
 await expect(field).toHaveValue('64')
 await field.fill('16')
 await expect(panel.getByRole('button',{name:'验证并保存',exact:true})).toBeEnabled()
 await expect(panel.getByText('连接已验证 · 技术详情',{exact:true})).toHaveCount(0)
 await panel.getByLabel('启用表达优化').uncheck()
 await panel.getByRole('button',{name:'保存配置',exact:true}).click()
 await expect(panel).toContainText('配置已保存')
 expect(config.enabled).toBe(false)
 expect(config.observed_context_length).toBeNull()
 expect(verified).toEqual([65536])
 await panel.scrollIntoViewIfNeeded()
 if(width===390)expect((await field.boundingBox())!.height).toBeGreaterThanOrEqual(44)
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 await page.screenshot({path:info.outputPath('context-settings.png'),fullPage:true})
 expect(errors).toEqual([])
})

test('legacy allocation is not fabricated and late verification cannot overwrite a new window',{tag:'@timing'},async({page,responseGate})=>{
 const {errors}=await uxFixture(page)
 const gate=responseGate()
 const config={base_url:'http://iollama:11434',model:'qwen3.5:9b',use_proxy:false,enabled:true,context_length:32768,model_context_length:262144,verified_at:'2026-10-26'}
 let delivered=false
 await page.route('**/api/v1/settings/transcript-optimization/profiles',route=>route.fulfill({json:{default_id:null,profiles:[]}}))
 await page.route('**/api/v1/settings/transcript-optimization',route=>route.fulfill({json:config}))
 await page.route('**/settings/transcript-optimization/verify',async route=>{
  await gate.hold()
  try{await route.fulfill({json:{...config,observed_context_length:32768,verification_token:'old-window'}})}finally{delivered=true}
 })
 await page.goto('/#system')
 await page.getByText('表达优化服务设置',{exact:true}).click()
 const panel=page.locator('.optimization-settings'),field=panel.getByLabel('总上下文预算（K tokens）',{exact:true})
 await expect(field).toHaveValue('32')
 await panel.getByText('连接已验证 · 技术详情',{exact:true}).click()
 await expect(panel).toContainText('不证明服务端实际窗口')
 await panel.getByRole('button',{name:'重新验证',exact:true}).click()
 await gate.arrived
 await field.fill('64')
 gate.release()
 await expect.poll(()=>delivered).toBe(true)
 await expect(field).toHaveValue('64')
 await expect(panel.getByText('连接已验证 · 技术详情',{exact:true})).toHaveCount(0)
 await expect(panel.getByRole('button',{name:'验证并保存',exact:true})).toBeEnabled()
 expect(errors).toEqual([])
})
