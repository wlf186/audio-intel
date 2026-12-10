import {useEffect,useState,type ReactNode} from 'react'
import {useTranslation} from 'react-i18next'
import {api} from '../lib/api'
import {progressPresentation} from '../lib/jobs'
import type {DocumentSectionSummary,JobSummary} from '../lib/types'
import {AudioTransport} from './AudioTransport'
import {ResourceStatePanel} from './ResourceStatePanel'
import {jobQueueDetail} from './JobMini'

type Props={
 job:JobSummary
 active:boolean
 sectionId:string
 onSelectSection:(id:string)=>void
 action:ReactNode
 actionError?:string
}

export function TtsTaskStatus({job,active,sectionId,onSelectSection,action,actionError}:Props){
 const {t}=useTranslation()
 const document=job.purpose==='tts_document'
 const stopping=job.stage==='cancelling'
 const running=job.state==='running'||job.state==='queued'
 const progress=progressPresentation(job,t)
 const [summary,setSummary]=useState<DocumentSectionSummary>()
 const [error,setError]=useState('')
 const [attempt,setAttempt]=useState(0)

 useEffect(()=>{
  if(!document||!active)return
  const controller=new AbortController()
  let timer:ReturnType<typeof setTimeout>
  async function load(){
   try{
    const result=await api.documentSectionSummary(job.id,sectionId,controller.signal)
    if(controller.signal.aborted)return
    setSummary(result)
    setError('')
   }catch(cause){
    if(!controller.signal.aborted)setError((cause as Error).message)
   }finally{
    if(running&&!controller.signal.aborted)timer=setTimeout(load,5000)
   }
  }
  void load()
  return ()=>{controller.abort();clearTimeout(timer)}
 },[active,attempt,document,job.id,running,sectionId,stopping])

 const section=summary?.completed.find(item=>item.id===sectionId)||summary?.completed[0]
 useEffect(()=>{
  if(section&&section.id!==sectionId)onSelectSection(section.id)
 },[section,sectionId,onSelectSection])

 const audio=summary?.selected_audio?.id===section?.id?summary?.selected_audio:undefined
 const src=section?`/api/v1/jobs/${encodeURIComponent(job.id)}/document/sections/${encodeURIComponent(section.id)}/audio`:''
 const generating=job.state==='running'&&!stopping?summary?.generating_position:undefined
 const status=stopping?t('jobs.safelyStopping'):job.state==='running'?t('tts.results.generating'):t(`jobs.states.${job.state}`)
 const stage=generating?t('document.generatingSection',{position:generating}):progress.stage
 const queueDetail=jobQueueDetail(job,t)
 const update=()=>setAttempt(value=>value+1)

 return <section className="audio-card tts-task-status">
  <header className="tts-result-head">
   <div className="tts-result-identity"><h2>{job.display_name}</h2><span className={`tts-result-state ${job.state}`}>{status}</span></div>
   {action}
  </header>
  <div className="tts-task-progress">
   {job.state==='running'&&!stopping?<div className="tts-progress-line">
    <span>{stage}</span>
    <span>{t('tts.results.overallProgress',{percent:progress.percent})}{progress.estimated?` · ${t('jobs.estimated')}`:''}</span>
    <progress max={100} value={progress.percent} aria-label={t('tts.results.overallProgress',{percent:progress.percent})}/>
   </div>:job.state==='queued'?<p>{[stage,queueDetail].filter(Boolean).join(' · ')}</p>:null}
   {job.state==='running'&&!stopping&&queueDetail?<p>{queueDetail}</p>:null}
   {!document&&job.state==='running'&&!stopping&&progress.detail?<p>{progress.detail}</p>:null}
   {summary?<p aria-live="polite">{t('document.completedSections',{completed:summary.completed.length,total:summary.total})}</p>:null}
   {job.error_message?<p className="error" role="alert">{job.error_message}</p>:null}
   {actionError?<p className="error" role="alert">{actionError}</p>:null}
  </div>
  {document?<section className="document-section-preview">
   <h3>{t('document.previewCompleted')}</h3>
   {!summary?<ResourceStatePanel state={error?'error':'loading'} loadingLabel={t('document.loadingSections')} errorLabel={error} retry={update}/>:<>
    {error?<div className="tts-preview-warning" role="alert"><span>{error}</span><button type="button" className="button" onClick={update}>{t('common.actions.retry')}</button></div>:null}
    {section?<><label>{t('document.selectAudio')}
     <select value={section.id} onChange={event=>onSelectSection(event.target.value)}>
      {summary.completed.map(item=><option key={item.id} value={item.id}>{t('document.sectionOption',item)}</option>)}
     </select>
    </label>
    <AudioTransport src={src} active={active} embeddedWaveform peaks={audio?.waveform??undefined} duration={audio?.duration??undefined} documentDownload={src}/>
    </>:<p className="tts-preview-empty">{t(running?'document.sectionsPending':'document.noPlayableSections')}</p>}
    {summary.missing.length?<details>
     <summary>{t('document.missingChunks')}</summary>
     <ul>{summary.missing.map(item=><li key={item.id}>{t('document.sectionOption',item)} · {item.missing_chunks.join(', ')}</li>)}</ul>
    </details>:null}
   </>}
  </section>:null}
 </section>
}
