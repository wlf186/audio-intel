import {useEffect,useState} from 'react'
import {useTranslation} from 'react-i18next'
import {request} from '../lib/api'
import {parseTranscriptRules,type TranscriptReplacement} from '../lib/transcriptExportPreferences'

const endpoint='/api/v1/library/redaction'
type Settings={revision:string;full_names:boolean;short_names:boolean;replacements:TranscriptReplacement[]}

export function RedactionPage(){
 const {t}=useTranslation()
 const [settings,setSettings]=useState<Settings>()
 const [raw,setRaw]=useState('')
 const [error,setError]=useState('')
 const [busy,setBusy]=useState(false)
 const [saved,setSaved]=useState(false)
 const [attempt,setAttempt]=useState(0)
 useEffect(()=>{
  const controller=new AbortController()
  setError('');setSettings(undefined);setSaved(false)
  request<Settings>(endpoint,{signal:controller.signal}).then(value=>{
   setSettings(value);setRaw(value.replacements.map(rule=>rule.source+'='+rule.target).join('\n'))
  }).catch(cause=>{if(!controller.signal.aborted)setError(cause.message)})
  return ()=>controller.abort()
 },[attempt])
 const parsed=parseTranscriptRules(raw)
 async function save(){
  if(!settings||parsed.error)return
  setBusy(true);setError('');setSaved(false)
  try{
   const next=await request<{revision:string}>(endpoint,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({...settings,replacements:parsed.rules})})
   setSettings({...settings,...next,replacements:parsed.rules});setSaved(true)
  }catch(cause){setError((cause as Error).message)}finally{setBusy(false)}
 }
 return <section className="redaction-library">
  <h2>{t('privacy.title')}</h2>
  {settings?<fieldset disabled={busy}><label>{t('transcriptExport.rulesLabel')}<textarea rows={8} value={raw} onChange={event=>{setRaw(event.target.value);setSaved(false)}} placeholder={t('transcriptExport.example')}/></label>
   {parsed.error?<p role="alert">{t('transcriptExport.ruleError',{line:parsed.errorLine,reason:t(`transcriptExport.errors.${parsed.error}`)})}</p>:null}
   {(['full_names','short_names'] as const).map(key=><label key={key}><input type="checkbox" checked={settings[key]} onChange={event=>{setSettings({...settings,[key]:event.target.checked});setSaved(false)}}/>{t(`privacy.${key}`)}</label>)}
   <p>{t('privacy.scope')}</p><button className="primary" disabled={Boolean(parsed.error)} onClick={()=>void save()}>{t('common.actions.save')}</button>
  </fieldset>:!error?<p role="status">{t('privacy.loading')}</p>:null}
  {saved?<p role="status">{t('privacy.saved')}</p>:null}
  {error?<p role="alert">{error} <button className="button" onClick={()=>setAttempt(n=>n+1)}>{t('privacy.reload')}</button></p>:null}
 </section>
}
