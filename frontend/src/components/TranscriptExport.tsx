import {useEffect,useRef,useState} from 'react'
import {Download} from 'lucide-react'
import {useTranslation} from 'react-i18next'
import {HttpError,request,requestResponse} from '../lib/api'
import {loadTranscriptExportPreferences,saveTranscriptExportPreferences,exportFormats,preferredExportFormat,type TranscriptExportPreferences} from '../lib/transcriptExportPreferences'
import type {Job,TranscriptExportFormat} from '../lib/types'
import {Modal} from './Modal'
import {transcriptDownloadName,transcriptFilename} from '../lib/transcriptFilename'

export function TranscriptExport({filtered=false,job,formats=['html','json','txt','srt','vtt'],guideId,overview=false}: {filtered?:boolean;job:Job;formats?:TranscriptExportFormat[];guideId?:string;overview?:boolean}){
 const {t,i18n}=useTranslation()
 const [brief,setBrief]=useState(overview)
 const textVersion='original'
 const availableFormats=exportFormats(textVersion,formats)
 const [preferences,setPreferences]=useState(loadTranscriptExportPreferences)
 const updatePreferences=(next:TranscriptExportPreferences)=>{setPreferences(next);saveTranscriptExportPreferences(next);setError('')}

 const [busy,setBusy]=useState(false)
 const [error,setError]=useState('')
 const [remaining,setRemaining]=useState(0)
 const controller=useRef<AbortController|undefined>(undefined)
 const releaseDownload=useRef<(()=>void)|undefined>(undefined)
 const [open,setOpen]=useState(false)
 const [format,setFormat]=useState<TranscriptExportFormat>('html')
 const [summary,setSummary]=useState<{revision:string;count:number;full_names:boolean;short_names:boolean}>()
 const [loadError,setLoadError]=useState('')
 const [attempt,setAttempt]=useState(0)
 useEffect(()=>{
  if(!open||!preferences.redact)return
  const controller=new AbortController()
  setSummary(undefined);setLoadError('')
  request<NonNullable<typeof summary>>('/api/v1/library/redaction?summary=true',{signal:controller.signal})
   .then(setSummary).catch(cause=>{if(!controller.signal.aborted)setLoadError(cause.message)})
  return ()=>controller.abort()
 },[open,preferences.redact,attempt])
 const blocked=busy||remaining>0||(preferences.redact&&!summary)
 useEffect(()=>()=>{controller.current?.abort();releaseDownload.current?.()},[])
 useEffect(()=>{if(!remaining)return;const timer=setTimeout(()=>setRemaining(value=>Math.max(0,value-1)),1000);return()=>clearTimeout(timer)},[remaining])
 async function download(format:TranscriptExportFormat){
  if(controller.current||remaining||!availableFormats.includes(format))return
  const active=new AbortController();controller.current=active
  setBusy(true);setError('')
  try{
   const response=await requestResponse(`/api/v1/jobs/${job.id}/transcript-export`,{method:'POST',headers:{'Content-Type':'application/json','Accept-Language':i18n.language,...(preferences.redact&&summary?{'X-Redaction-Revision':summary.revision}:{})},body:JSON.stringify({format,...(guideId&&['html','docx'].includes(format)?{guide_id:guideId,guide_view:brief?'overview':'full'}:{}),redact:preferences.redact}),signal:active.signal})
   const blob=await response.blob()
   if(active.signal.aborted)return
   releaseDownload.current?.()
   const url=URL.createObjectURL(blob)
   const timer=setTimeout(()=>URL.revokeObjectURL(url),60_000)
   releaseDownload.current=()=>{clearTimeout(timer);URL.revokeObjectURL(url)}
   const link=document.createElement('a');link.href=url;link.download=transcriptDownloadName(response,transcriptFilename(job.display_name,job.id,format));document.body.append(link);link.click();link.remove();updatePreferences({...preferences,textVersion:preferences.textVersion??textVersion,formatByVersion:{...preferences.formatByVersion,[textVersion]:format}});setOpen(false)
  }catch(cause){
   if(active.signal.aborted)return
   if(cause instanceof HttpError){
    if(cause.status===429){setRemaining(Math.ceil(cause.retryAfter||0));setError(t('video.pdfBusy'))}
    else if(cause.status===412){setSummary(undefined);setAttempt(value=>value+1);setError(cause.message)}
    else if(cause.status===413)setError(t('video.pdfTooLarge'))
    else if(cause.status===401)setError(t('video.pdfLogin'))
    else setError(t('video.pdfFailed',{status:cause.status}))
   }else setError(t('video.pdfNetwork'))
  }finally{if(!active.signal.aborted){controller.current=undefined;setBusy(false)}}
 }
 const redaction=<label className="redaction-toggle"><input type="checkbox" disabled={busy} checked={preferences.redact} onChange={event=>updatePreferences({...preferences,redact:event.target.checked})}/>{t('transcriptExport.redact')}</label>
 const details=<div className="redaction-summary">
  <p>{!preferences.redact?t('privacy.off'):summary?[t('privacy.summary',{count:summary.count}),...(summary.full_names?[t('privacy.full_names')]:[]),...(summary.short_names?[t('privacy.short_names')]:[])].join(' · '):loadError||t('privacy.loading')}</p>
  {preferences.redact&&loadError?<button className="button" onClick={()=>setAttempt(n=>n+1)}>{t('privacy.reload')}</button>:null}
  <a href="#library/redaction">{t('privacy.manage')}</a></div>
 const label=busy?t('video.pdfPreparing'):remaining?t('video.pdfRetryIn',{seconds:remaining}):t('common.actions.download')
 return <div className="transcript-export">
  <button className="primary export-mobile-trigger" onClick={()=>{const saved=loadTranscriptExportPreferences();setPreferences(saved);setBrief(overview);setFormat(preferredExportFormat(saved,'original',overview&&guideId?formats.filter(value=>value==='html'||value==='docx'):formats));setSummary(undefined);setOpen(true)}}><Download size={16}/>{t('transcriptExport.open')}</button>
  {error&&!open?<p className="error" role="alert">{error}</p>:null}
  {open?<Modal className="transcript-export-modal" title={t('transcriptExport.open')} closeLabel={t('common.actions.close')} onClose={()=>setOpen(false)}>
   <div className="modal-scroll-body">{filtered&&!brief&&<p role="status">{t('transcriptExport.fullNotice')}</p>}{guideId&&['html','docx'].includes(format)?<label>{t('guide.view')}<select aria-label={t('guide.view')} value={brief?'overview':'full'} onChange={e=>setBrief(e.target.value==='overview')}><option value="full">{t('guide.full')}</option><option value="overview">{t('guide.overview')}</option></select></label>:null}<label>{t('transcriptExport.format')}<select className="export-format" value={format} disabled={busy} onChange={event=>{const next=event.target.value as TranscriptExportFormat;setFormat(next);updatePreferences({...preferences,formatByVersion:{...preferences.formatByVersion,[textVersion]:next}})}}>{(['html','docx','txt','srt','vtt','json'] as const).filter(value=>availableFormats.includes(value)).map(value=><option key={value} value={value}>{value==='html'?t('transcriptExport.html'):value==='docx'?'Word (DOCX)':value.toUpperCase()}</option>)}</select></label>{redaction}{details}{error?<p className="error" role="alert">{error}</p>:null}</div>
   <div className="modal-actions"><button className="button" onClick={()=>setOpen(false)}>{t('common.actions.close')}</button><button className="primary" disabled={blocked} onClick={()=>void download(format)}><Download size={16}/>{label}</button></div>
  </Modal>:null}
 </div>
}
