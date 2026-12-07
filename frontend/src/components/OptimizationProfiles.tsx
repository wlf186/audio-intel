import {useEffect,useState} from 'react'
import {useTranslation} from 'react-i18next'
import {request} from '../lib/api'
import {optimizationSettingsPath,type OptimizationConfiguration} from '../lib/optimization'

export type Profile = OptimizationConfiguration & {profile_id:string;name:string}
export type Catalog = {default_id:string|null;profiles:Profile[]}

export function ProfileChoice({value,onChange}:{value:OptimizationConfiguration;onChange:(profile:OptimizationConfiguration)=>void}){
 const {t}=useTranslation()
 const [catalog,setCatalog]=useState<Catalog>()
 const [error,setError]=useState('')
 const [attempt,setAttempt]=useState(0)
 useEffect(()=>{
  const abort=new AbortController()
  setError('')
  request<Catalog>(optimizationSettingsPath+'/profiles',{signal:abort.signal}).then(setCatalog).catch(e=>{if(!abort.signal.aborted)setError(e.message)})
  return ()=>abort.abort()
 },[attempt])
 if(error)return <span role="alert">{error} <button type="button" onClick={()=>setAttempt(n=>n+1)}>{t('common.actions.retry')}</button></span>
 if(!catalog)return <span role="status">{t('common.states.loading')}</span>
 const profiles=catalog.profiles.filter(p=>p.verified_at)
 if(profiles.length<2)return <span>{t('optimization.model')} · {value.model}</span>
 return <label>{t('optimization.model')} <select value={value.profile_id??catalog.default_id??''} onChange={event=>{
  const profile=profiles.find(p=>p.profile_id===event.target.value)
  if(profile)onChange({...profile,enabled:value.enabled})
 }}>{profiles.map(p=><option key={p.profile_id} value={p.profile_id}>{p.name} · {p.model}</option>)}</select></label>
}
