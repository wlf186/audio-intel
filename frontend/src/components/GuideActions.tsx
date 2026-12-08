import {useEffect,useState} from 'react'
import {useTranslation} from 'react-i18next'
import {TriangleAlert} from 'lucide-react'
import {Modal} from './Modal'
import type {Catalog} from './OptimizationProfiles'
import {request,HttpError} from '../lib/api'
import {optimizationSettingsPath} from '../lib/optimization'
import type {useTranscriptGuide} from '../hooks/useTranscriptGuide'

export function GuideActions({guide}:{guide:ReturnType<typeof useTranscriptGuide>}){
 const {t}=useTranslation()
 const [open,setOpen]=useState(false)
 const [catalog,setCatalog]=useState<Catalog>()
 const [selected,setSelected]=useState('')
 const [loadError,setLoadError]=useState(false)
 const [submitError,setSubmitError]=useState('')
 const [reload,setReload]=useState(0)
 const [plan,setPlan]=useState<{estimated:number;recommended:number}>()
 const [limit,setLimit]=useState('')
 const [estimateError,setEstimateError]=useState(false)
 const {status}=guide
 const activity=status?.activity
 const paused=status?.state==='paused'
 const working=guide.busy
 const currentUsage=activity??status?.guide?.usage
 const [resuming,setResuming]=useState(false)
 const failed=status?.state==='failed'
 const [changeModel,setChangeModel]=useState(false)
 const recover=failed&&['contextWindow','output','outputLimit','timeout','provider','connection'].includes(status.error_code??'')&&!!activity?.run_id&&!changeModel
 const previous=failed?status?.profile_id:undefined
 useEffect(()=>{
  if(!open||recover)return
  const controller=new AbortController()
  setCatalog(undefined);setLoadError(false)
  request<Catalog>(optimizationSettingsPath+'/profiles',{signal:controller.signal}).then(list=>{
   if(controller.signal.aborted)return
   const available=list.profiles.filter(p=>p.verified_at)
   const id=[previous,list.default_id,available[0]?.profile_id].find(id=>available.some(p=>p.profile_id===id))
   setSelected(id??'');setCatalog(list)
  }).catch(()=>{if(!controller.signal.aborted)setLoadError(true)})
  return ()=>controller.abort()
 },[open,reload,previous,recover])
 const profiles=catalog?.profiles.filter(p=>p.verified_at)
 const profile=profiles?.find(p=>p.profile_id===selected)
 useEffect(()=>{
  setPlan(undefined);setEstimateError(false);setLimit('')
  if(!open||!profile||working||paused||recover)return
  const controller=new AbortController()
  request<{estimated:number;recommended:number}>(guide.path+'/estimate',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({profile_id:profile.profile_id}),signal:controller.signal})
   .then(value=>{if(!controller.signal.aborted)setPlan(value)})
   .catch(()=>{if(!controller.signal.aborted)setEstimateError(true)})
  return ()=>controller.abort()
 },[open,profile,working,paused,recover,guide.path,reload])
 const chosenLimit=recover?activity?.call_limit:limit?Number(limit):paused?(activity?.call_limit??0)+Math.max(1,Math.ceil((activity?.estimate??1)/4)):plan?.recommended
 const valid=Number.isSafeInteger(chosenLimit)&&Number(chosenLimit)>(paused?(activity?.call_limit??0):0)&&Number(chosenLimit)<=2147483647
 async function resume(){
  if(!activity||!chosenLimit||resuming)return
  setResuming(true)
  try{await guide.resume(activity.run_id,chosenLimit);setOpen(false)}
  catch(error){setSubmitError((error as Error).message)}
  finally{setResuming(false)}
 }
 const [part,setPart]=useState('')
 const excerpts=(status?.guide?.sections??[]).flatMap(n=>[{node:n,level:1},...(n.children??[]).map(node=>({node,level:2}))]).filter(e=>e.node.method==='source_excerpt')
 async function retryPart(){
  const selected=excerpts[Number(part)]
  if(!activity||!selected||!status?.guide||resuming)return
  setResuming(true)
  try{
   await guide.resume(activity.run_id,Math.max(activity.call_limit,activity.used+1),{guide_id:status.guide.id,anchor:selected.node.anchor,level:selected.level})
   setOpen(false)
  }catch(error){setSubmitError((error as Error).message)}
  finally{setResuming(false)}
 }
 async function submit(){
  if(!profile)return
  setSubmitError('')
  try{if(await guide.generate(profile,limit?Number(limit):undefined))setOpen(false)}
  catch(error){
   if(error instanceof HttpError&&[404,409].includes(error.status)){
    setSubmitError(t('guide.changed'));setReload(n=>n+1);guide.reload()
   }else setSubmitError((error as Error).message)
  }
 }
 return <div className="result-actions guide-actions">
   {guide.reloading?<button className="button" disabled aria-busy="true">{t('guide.readingStatus')}</button>:guide.error?<div role="alert"><small>{guide.error}</small> <button className="button" onClick={guide.reload}>{t('guide.reloadStatus')}</button></div>:status?.enabled||failed||working||paused?
   <button className={'button'+(failed?' guide-failed':'')} aria-haspopup="dialog" onClick={()=>{setSubmitError('');setChangeModel(false);setOpen(true)}}>
    {failed&&<TriangleAlert size={16}/>} {t(paused?'guide.paused':working?'guide.generating':failed?'guide.failed':status?.guide?'guide.details':'guide.generate')}{working&&activity?.total?' · '+activity.done+'/'+activity.total:''}
   </button>:status?<a href="#system">{t('optimization.configure')}</a>:<span role="status">{t('common.states.loading')}</span>}
  {open&&<Modal title={t('guide.generate')} closeLabel={t('common.actions.close')} onClose={()=>setOpen(false)}>
   <div className="guide-form">
    {currentUsage&&<section className="guide-usage" aria-live="polite">
     <strong>{status?.model} · {t(working?(currentUsage.phase==='merge'?'guide.merging':currentUsage.phase==='extract'?'guide.extracting':'guide.queued'):paused?'guide.paused':'guide.usage')}</strong>
     <p>{t('guide.calls',{used:currentUsage.used,limit:currentUsage.call_limit??'—'})}{(working||failed)&&currentUsage.total>0?' · '+currentUsage.done+'/'+currentUsage.total:''}</p>
     <details><summary>{t('guide.usage')}</summary><p>{t('guide.callTime',{elapsed:currentUsage.elapsed==null?'—':Math.round(currentUsage.elapsed),seconds:Math.round(currentUsage.call_seconds??0),failed:currentUsage.failed_calls,repairs:currentUsage.repairs})}</p>
      <p>{t('guide.tokens',{input:currentUsage.input_tokens??'—',output:currentUsage.output_tokens??'—',inputCount:currentUsage.input_recorded,outputCount:currentUsage.output_recorded,total:currentUsage.used})}</p></details>
    </section>}
    {status?.guide?.quality&&<details><summary>{t('guide.quality')}</summary><p>{t('guide.qualityCounts',{invalid:status.guide.quality.invalid_nodes??0,repaired:status.guide.quality.repaired_ranges??0,excerpts:excerpts.length})}</p>{status.guide.quality.last_issue&&<p>{status.guide.quality.last_issue}</p>}{status.guide.quality.merge_issue&&<p>{status.guide.quality.merge_issue}</p>}</details>}
    {status?.guide?.usage&&activity&&status.guide.usage.run_id!==activity.run_id&&<p>{t('guide.publishedUsage',{model:status.guide.model,used:status.guide.usage.used})}</p>}
    {!!excerpts.length&&!working&&activity&&status?.guide?.usage?.run_id===activity.run_id&&<section><label>{t('guide.excerpt')}<select value={part||'0'} onChange={e=>setPart(e.target.value)}>{excerpts.map(({node},i)=><option key={i} value={i}>{node.title}</option>)}</select></label>
     <button className="button" disabled={resuming} onClick={()=>void retryPart()}>{t('guide.retryPart',{model:status.model,limit:Math.max(activity.used+1,activity.call_limit)})}</button></section>}
    {failed&&<div className="guide-issue" role="note"><strong>{t('guide.failedTitle')}{status.model&&' · '+status.model}</strong><p>{t('guide.reasons.'+(status.error_code||'unknown'),{defaultValue:t('guide.reasons.unknown')})}</p></div>}
    {recover&&<p>{t('guide.recoverInfo',{done:activity.done,total:activity.total,batch:activity.done+1,model:status.model,remaining:activity.call_limit-activity.used})}</p>}
    {!working&&!paused&&!recover&&(loadError?<div role="alert">{t('guide.catalogError')} <button className="button" onClick={()=>setReload(n=>n+1)}>{t('common.actions.retry')}</button></div>:
     !catalog?<span role="status">{t('common.states.loading')}</span>:profiles?.length&&status?.enabled?<><label>{t('guide.service')}<select value={selected} onChange={e=>{setSelected(e.target.value);setSubmitError('')}} disabled={guide.busy}>{profiles.map(p=><option key={p.profile_id} value={p.profile_id}>{p.name===p.model?p.model:p.name+' · '+p.model}</option>)}</select></label>
      <small>{profile?.base_url}</small><p>{t('optimization.serviceNotice')}</p></>:<a href="#system">{t('optimization.configure')}</a>)}
    {failed&&['credentials','format'].includes(status.error_code??'')&&<a href="#system">{t('optimization.configure')}</a>}
    {!working&&!recover&&(paused||plan)&&<label>{t('guide.limit')}
      <input type="number" min={paused?(activity?.call_limit??0)+1:1} value={limit} placeholder={String(chosenLimit??'')} onChange={e=>setLimit(e.target.value)}/>
      {!paused&&plan&&<small>{t('guide.estimate',{estimated:plan.estimated,recommended:plan.recommended})}</small>}</label>}
    {estimateError&&<button className="button" onClick={()=>setReload(n=>n+1)}>{t('guide.retryEstimate')}</button>}
    {submitError&&<p role="alert">{submitError}</p>}
    <footer><button className="button" onClick={()=>setOpen(false)}>{t('common.actions.cancel')}</button> {recover&&<button className="button" disabled={resuming} onClick={()=>{setChangeModel(true);setSubmitError('')}}>{t('guide.changeModel')}</button>} {working?null:recover?<button className="primary" disabled={!status?.enabled||resuming} onClick={()=>void resume()}>{t('guide.continueRun')}</button>:paused?<button className="primary" disabled={!valid||resuming} onClick={()=>void resume()}>{t('guide.resume')}</button>:<button className="primary" disabled={!profile||!status?.enabled||!plan||!valid} onClick={()=>void submit()}>{t(status?.guide?'guide.regenerate':'guide.start')}</button>}</footer>
   </div>
  </Modal>}
 </div>
}
