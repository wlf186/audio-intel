import {useEffect,useState} from 'react'
import {useTranslation} from 'react-i18next'
import {request} from '../lib/api'
import {optimizationSettingsPath} from '../lib/optimization'

type Check={state:'error'|'rejected'|'mismatch'|'verified';checked_at:string}
const modalities=['image','images','video'] as const
export function ModelModalities({profileId}:{profileId:string}){
 const {t,i18n}=useTranslation()
 const [checks,setChecks]=useState<Record<string,Check>>()
 const [error,setError]=useState('')
 const [busy,setBusy]=useState('')
 const [attempt,setAttempt]=useState(0)
 const url=optimizationSettingsPath+'/profiles/'+encodeURIComponent(profileId)+'/modalities'
 useEffect(()=>{
  const abort=new AbortController()
  request<Record<string,Check>>(url,{signal:abort.signal}).then(setChecks).catch(e=>{if(!abort.signal.aborted)setError(e.message)})
  return ()=>abort.abort()
 },[url,attempt])
 async function probe(kind:string){
  setBusy(kind);setError('')
  try{const check=await request<Check>(url+'/'+kind,{method:'POST'});setChecks(current=>({...current,[kind]:check}))}
  catch(e){setError((e as Error).message)}finally{setBusy('')}
 }
 return <details><summary>{t('modality.title')}</summary><p>{t('modality.help')}</p>
  {checks?modalities.map(kind=><div className="model-probe" key={kind}><button className="button" disabled={Boolean(busy)} onClick={()=>void probe(kind)}>{t(`modality.${kind}`)}</button><span role="status">{t(`modality.${busy===kind?'checking':checks[kind]?.state??'unknown'}`)}{checks[kind]?' · '+new Date(checks[kind].checked_at).toLocaleString(i18n.language):''}</span></div>):!error?<p role="status">{t('common.states.loading')}</p>:null}
  {error?<p role="alert">{error} <button className="button" onClick={()=>{setError('');setAttempt(n=>n+1)}}>{t('common.actions.retry')}</button></p>:null}
 </details>
}
