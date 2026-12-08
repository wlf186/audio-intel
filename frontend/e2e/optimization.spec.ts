import {test,expect,capabilitiesFor} from './fixtures'
import {uxFixture} from './ux-fixtures'
const settingsPath='/api/v1/settings/external-models'

for(const width of [1440,390])test(`optimization settings ${width}`,async({page},testInfo)=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 let config={base_url:'',model:'',use_proxy:false,enabled:false,verified_at:'',context_length:32768,model_context_length:262144}
 const actions:string[]=[]
 await page.route(url=>url.pathname===settingsPath+'/profiles',route=>route.fulfill({json:{default_id:null,profiles:[]}}))
 await page.route('**/api/v1/settings/external-models',async route=>{
  if(route.request().method()==='PUT'){
   actions.push('save')
   const body=route.request().postDataJSON()
   expect(body.verification_token).toBe('verified')
   config={...config,...body,verified_at:'2026-10-23'}
  }
  await route.fulfill({json:config})
 })
 await page.route('**/settings/external-models/discover',route=>route.fulfill({json:{models:[{name:'qwen3.5:9b'}]}}))
 await page.route('**/settings/external-models/verify',route=>{
  actions.push('verify')
  return route.fulfill({json:{...config,...route.request().postDataJSON(),verified_at:'2026-10-23',verification_token:'verified'}})
 })
 await page.goto('/#system')
 await page.getByText('外接模型服务设置',{exact:true}).click()
 const panel=page.locator('.optimization-settings')
 await panel.getByLabel('服务地址').fill('http://iollama:11434')
 await panel.getByRole('button',{name:'获取模型',exact:true}).click()
 await panel.getByLabel('模型名称',{exact:true}).fill('qwen3.5:9b')
 await panel.getByLabel('启用外接模型服务').check()
 await panel.getByRole('button',{name:'验证并保存',exact:true}).click()
 await expect(panel).toContainText('配置已保存')
 expect(config.enabled).toBeTruthy()
 expect(actions).toEqual(['verify','save'])
 await panel.scrollIntoViewIfNeeded()
 if(width===1440)for(const row of await panel.locator('.optimization-connection:has(button)').all()){
  const field=await row.locator('input,select').boundingBox(),button=await row.locator('button').boundingBox()
  expect(Math.abs(field!.y+field!.height-button!.y-button!.height)).toBeLessThanOrEqual(1)
 }
 if(width===390)for(const control of await panel.locator('button:visible,input[type="url"]:visible,input[type="number"]:visible,input[type="text"]:visible,input[type="password"]:visible,select:visible,.optimization-check:visible').all()){
  expect((await control.boundingBox())!.height).toBeGreaterThanOrEqual(44)
 }
 await page.screenshot({path:testInfo.outputPath('optimization-settings.png'),fullPage:true})
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 expect(errors).toEqual([])
})
for(const width of [1440,390])test(`optimization settings retry and obsolete verification at ${width}px`,{tag:'@timing'},async({page,responseGate})=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 const first=responseGate(),verify=responseGate();let reads=0,verificationDone=false
 const config={base_url:'http://first.invalid:11434',model:'',use_proxy:false,enabled:false}
 await page.route(url=>url.pathname===settingsPath+'/profiles',route=>route.fulfill({json:{default_id:null,profiles:[]}}))
 await page.route('**/api/v1/settings/external-models',async route=>{
  if(++reads===1){await first.hold();await route.fulfill({status:503,json:{detail:'Settings temporarily unavailable'}});return}
  await route.fulfill({json:config})
 })
 await page.route('**/external-models/discover',route=>route.fulfill({json:{models:[{name:'test-model'}]}}))
 await page.route('**/external-models/verify',async route=>{
  await verify.hold()
  try{await route.fulfill({json:{...config,model:'test-model',verified_at:'2026-10-25',verification_token:'old-profile',context_length:16384,model_context_length:32768}})}finally{verificationDone=true}
 })
 await page.goto('/#system')
 await page.getByText('外接模型服务设置',{exact:true}).click()
 const panel=page.locator('.optimization-settings')
 await first.arrived
 await expect(panel.getByRole('status')).toBeVisible()
 await expect(panel.getByLabel('服务地址')).toHaveCount(0)
 first.release()
 await expect(panel.getByRole('alert')).toContainText('Settings temporarily unavailable')
 await panel.getByRole('button',{name:'重试',exact:true}).click()
 await expect(panel.getByLabel('服务地址')).toHaveValue(config.base_url)
 await panel.getByRole('button',{name:'获取模型',exact:true}).click()
 await panel.getByLabel('模型名称',{exact:true}).fill('test-model')
 await panel.getByRole('button',{name:'重新验证',exact:true}).click()
 await verify.arrived
 await panel.getByLabel('服务地址').fill('http://second.invalid:11434')
 verify.release()
 await expect.poll(()=>verificationDone).toBe(true)
 await expect(panel.getByLabel('服务地址')).toHaveValue('http://second.invalid:11434')
 await expect(panel.getByLabel('启用外接模型服务')).not.toBeChecked()
 await expect(panel.getByLabel('模型名称',{exact:true})).toHaveValue('')
 await expect(panel.getByRole('button',{name:'验证并保存',exact:true})).toBeDisabled()
 expect(await page.evaluate(()=>document.documentElement.scrollWidth)).toBeLessThanOrEqual(width)
 expect(errors).toEqual([])
})
for(const width of [1440,1280,390])test(`optimization endpoint notice ${width}`,async({page})=>{
 await page.setViewportSize({width,height:900})
 const {errors}=await uxFixture(page)
 await page.route('**/api/v1/settings/external-models',route=>route.fulfill({json:{base_url:'http://iollama:11434',model:'',enabled:false,use_proxy:false}}))
 await page.goto('/#system')
 await page.getByText('外接模型服务设置',{exact:true}).click()
 const panel=page.locator('.optimization-settings'),field=panel.getByLabel('服务地址'),note=panel.getByRole('note')
 await expect(note).toContainText('原稿文字')
 for(const address of ['http://localhost:11434','http://LOCALHOST.:11434','http://127.0.0.1','http://127.0.0.2','http://[::1]:11434','','invalid']){
  await field.fill(address);await expect(note).toHaveCount(0)
 }
 for(const address of ['http://192.168.1.20:11434','http://iollama:11434','https://localhost.example.com']){
  await field.fill(address);await expect(note).toBeVisible()
 }
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBeTruthy()
 expect(errors).toEqual([])
})
