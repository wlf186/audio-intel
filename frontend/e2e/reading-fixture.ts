import type {Page} from './fixtures'
import {uxFixture} from './ux-fixtures'
export async function readingFixture(page:Page,audio=false){
 const data=await uxFixture(page)
 if(audio)delete data.state.job.result!.video
 const guide={id:'a'.repeat(32),sections:[0,2].map(i=>({anchor:audio?String(i):'scene-'+i,start:i*2,title:'议题'+i,summary:'小结'+i}))}
 await page.route('**/api/v1/jobs/*/transcript-guide',route=>route.fulfill({json:{guide,state:'ready',enabled:true}}))
 return {...data,guide}
}
