import {useRef,useState} from 'react'
import {useTranslation} from 'react-i18next'
import {createIdempotencyKey,request,HttpError} from '../lib/api'
import type {VoiceprintSample} from '../lib/types'
import {publicAlignerLanguages} from '../lib/preferences'
import {previewReferenceRange,type ReferenceRange} from '../lib/referenceRanges'
import {ConfirmDialog} from './ConfirmDialog'

export type TrimOptions={
 onSaved:(sample:VoiceprintSample)=>void
 onRefresh:()=>void
}

type Props=TrimOptions&{
 sample:VoiceprintSample
 selection:ReferenceRange
 duration:number
 disabled:boolean
 onClose:()=>void
 onBusy:(value:boolean)=>void
 pause:()=>void
}

export function TrimActions({sample,selection,duration,disabled,onSaved,onRefresh,onClose,onBusy,pause}:Props){
 const {t}=useTranslation()
 const [name,setName]=useState(()=>Array.from(sample.name||'').slice(0,70).join('')+t('trim.suffix'))
 const [language,setLanguage]=useState('')
 const [replace,setReplace]=useState(false)
 const [confirm,setConfirm]=useState(false)
 const [saving,setSaving]=useState(false)
 const [error,setError]=useState('')
 const [conflict,setConflict]=useState(false)
 const retry=useRef({signature:'',key:''})
 const preview=previewReferenceRange(sample,selection,duration)
 const partial=sample.words.some(word=>[selection.start,selection.end].some(edge=>word.start<edge&&edge<word.end))
 const uncertain=partial||!preview.text
 const suggested=preview.text||sample.transcript||''
 const signature=JSON.stringify([selection.start,selection.end])
 const [edit,setEdit]=useState({signature:'',text:''})
 const transcript=edit.signature===signature?edit.text:suggested
 const [checked,setChecked]=useState('')
 const manual=uncertain||transcript.trim()!==suggested.trim()
 const needLanguage=manual&&!publicAlignerLanguages.includes(sample.language)
 const invalid=disabled||!duration||selection.start===0&&selection.end===duration||!transcript.trim()||
  !replace&&!name.trim()||uncertain&&checked!==signature||needLanguage&&!language
 const save=async()=>{
  if(invalid||saving)return
  pause()
  setSaving(true);onBusy(true);setError('');setConflict(false)
  const body=JSON.stringify({mode:replace?'replace':'copy',audio_revision:sample.audio_revision,
   start_seconds:selection.start,end_seconds:selection.end,name:replace?undefined:name,
   transcript:manual?transcript.trim():undefined,language:needLanguage?language:undefined})
  try{
   if(retry.current.signature!==body)retry.current={signature:body,key:createIdempotencyKey()}
   const saved=await request<VoiceprintSample>('/api/v1/voiceprints/people/'+sample.person_id+'/samples/'+sample.id+'/trim',
    {method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':retry.current.key},body})
   onSaved(saved)
  }catch(cause){
   setError((cause as Error).message)
   setConflict(cause instanceof HttpError&&[404,409].includes(cause.status))
  }finally{setSaving(false);onBusy(false);setConfirm(false)}
 }
 return <>
  <fieldset className="trim-actions" disabled={saving}>
   <label>{t('referenceRange.transcript')}<textarea rows={3} value={transcript} onChange={event=>{setEdit({signature,text:event.target.value});setChecked('')}}/></label>
   {uncertain?<label className="trim-check"><input type="checkbox" checked={checked===signature} onChange={event=>setChecked(event.target.checked?signature:'')}/>{t('trim.verify')}</label>:null}
   {needLanguage?<label>{t('trim.language')}<select value={language} onChange={event=>setLanguage(event.target.value)}><option value="">—</option>{publicAlignerLanguages.map(lang=><option key={lang}>{lang}</option>)}</select></label>:null}
   <div className="trim-target"><label>{t('trim.mode')}<select value={replace?'replace':'copy'} onChange={event=>setReplace(event.target.value==='replace')}><option value="copy">{t('trim.copy')}</option><option value="replace">{t('trim.replace')}</option></select></label>
   {!replace?<label>{t('voiceprintNames.sampleName')}<input value={name} maxLength={80} onChange={event=>setName(event.target.value)}/></label>:null}
   </div>
   {error?<div role="alert" className="error">{error}{conflict?<button className="button" onClick={onRefresh}>{t('common.actions.reload')}</button>:null}</div>:null}
   <div className="reference-range-footer"><button className="reference-range-button quiet" onClick={onClose}>{t('referenceRange.cancel')}</button>
    <button className={replace?'button danger-action':'primary'} disabled={invalid} onClick={()=>{pause();if(replace)setConfirm(true);else void save()}}>{t(saving?'common.states.processing':replace?'trim.replace':'trim.copy')}</button></div>
  </fieldset>
  {confirm?<ConfirmDialog title={t('trim.replace')} description={t('trim.warning',{name:sample.name})} confirmLabel={t('trim.replace')} danger busy={saving} onClose={()=>{if(!saving)setConfirm(false)}} onConfirm={()=>void save()}/>:null}
 </>
}
