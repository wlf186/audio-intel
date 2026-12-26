import {useEffect,useId,useRef,useState} from 'react'
import {useTranslation} from 'react-i18next'
import type {DocumentEstimate,DocumentResult} from '../lib/types'
import {api,artifactUrl,size} from '../lib/api'
import {AudioTransport} from './AudioTransport'
import {BookSectionPicker,BookSummary,type BookSelection} from './BookSectionPicker'
import {ResourceStatePanel} from './ResourceStatePanel'
import './document.css'

function bookParams(selection:BookSelection,html:boolean){
 const params=new URLSearchParams()
 for(const section of selection.sections)params.append('section_ids',section.id)
 if(html)params.set('include_read_only',String(selection.includeReadOnly))
 return params
}

function useEstimate(jobId:string,locale:string,active:boolean,selection?:BookSelection){
 const [response,setResponse]=useState<{locale:string;selection?:BookSelection;value?:DocumentEstimate}>()
 const current=response?.locale===locale&&response.selection===selection?response:undefined
 useEffect(()=>{
  if(!active||current)return
  const controller=new AbortController()
  const body=selection?bookParams(selection,true):undefined
  void api.documentEstimate(jobId,locale,controller.signal,body).then(value=>{
   if(!controller.signal.aborted)setResponse({locale,selection,value})
  }).catch(()=>{if(!controller.signal.aborted)setResponse({locale,selection})})
  return()=>controller.abort()
 },[active,jobId,locale,selection,current])
 const state=!current?'loading':current.value?'ready':'error'
 return {state,value:current?.value,retry:()=>setResponse(undefined)} as const
}

// Give the native download manager the stream directly even for thousands of IDs.
function submitDownload(action:string,target:string,params:URLSearchParams){
 const form=document.createElement('form')
 form.method='post'
 form.target=target
 form.action=action
 form.hidden=true
 form.addEventListener('formdata',event=>{
  for(const [name,value] of params)event.formData.append(name,value)
 })
 document.body.append(form)
 try{form.submit()}finally{form.remove()}
}

export function DocumentResults({jobId,result,active=true,selectedSectionId,onSelectSection}:{jobId:string;result:DocumentResult;active?:boolean;selectedSectionId?:string;onSelectSection:(id:string)=>void}){
 const {t,i18n}=useTranslation()
 const locale=i18n.language.startsWith('en')?'en':'zh-CN'
 const [choosing,setChoosing]=useState(false)
 const [selection,setSelection]=useState<BookSelection>()
 const selected=selection?.sections??result.sections
 const full=useEstimate(jobId,locale,active)
 const subset=useEstimate(jobId,locale,active&&!!selection,selection)
 const currentEstimate=selection?subset:full
 const estimate=currentEstimate.value
 const statePanel=(resource:typeof full)=><ResourceStatePanel state={resource.state} retry={resource.retry}
  loadingLabel={t('document.estimating')} errorLabel={t('document.estimateFailed')}/>
 const [error,setError]=useState('')
 const [requested,setRequested]=useState(false)
 const frameId=useId()
 const frames=useRef(new Map<string,HTMLIFrameElement>())
 useEffect(()=>()=>{for(const frame of frames.current.values())frame.remove();frames.current.clear()},[jobId])
 const download=(mode:string,sectionId?:string,quality="original",selection?:BookSelection)=>{
  setError('');setRequested(true)
  const params=new URLSearchParams({mode,quality,locale,...(sectionId?{section_id:sectionId}:{})})
  let frame=frames.current.get(mode+quality)
  if(!frame){
   frame=document.createElement('iframe')
   frame.hidden=true
   frame.title=t('document.downloadWindow')
   frame.name=frameId+mode+quality
   document.body.appendChild(frame)
   frames.current.set(mode+quality,frame)
  }
  const target=frame
  target.onload=()=>{
   try{
    const document=target.contentDocument
    if(!document)throw new Error('Download navigation failed')
    if(document.URL==='about:blank'||!document.body?.textContent)return
    const problem=JSON.parse(document.body.textContent) as {status?:number;detail?:string;retry_after_seconds?:number}
    if(problem.status===401)window.dispatchEvent(new Event('audio-intel:unauthorized'))
    const detail=typeof problem.detail==='string'&&problem.detail.trim()?problem.detail:t('document.downloadError')
    setError(problem.retry_after_seconds?t('errors.retryAfter',{detail,seconds:problem.retry_after_seconds}):detail)
    setRequested(false)
   }catch{setError(t('document.downloadError'));setRequested(false)}
  }
  target.onerror=()=>{setError(t('document.downloadError'));setRequested(false)}
  const url=root+'?'+params
  if(selection)submitDownload(url,target.name,bookParams(selection,mode==='html_complete'))
  else target.src=url
 }
 const index=Math.max(0,result.sections.findIndex(section=>section.id===selectedSectionId))
 const item=result.sections[index]
 const root=`/api/v1/jobs/${jobId}/document/download`
 const audio=t('document.audioFormat')
 const webpage=t('document.offlineHtml')
 const current=item?t('document.currentPart',{number:item.index,title:item.title}):''
 const all=t('document.allParts',{count:result.sections.length})
 const sectionLink=(scope:string,format:string,mode?:string,sectionId?:string)=>{
  const label=t('document.downloadFormat',{format})
  const href=mode?root+'?'+new URLSearchParams({mode,locale,...(sectionId?{section_id:sectionId}:{})}):artifactUrl(jobId,item.artifact_name)
  const estimateLabel=mode==='html_sections'&&full.value?.chapters_bytes?`≈ ${size(full.value.chapters_bytes,i18n.language)}`:''
  return <a className="button" href={href} aria-label={label+' · '+scope}
   onClick={mode?event=>{event.preventDefault();download(mode,sectionId)}:undefined}>{label}{estimateLabel?` · ${estimateLabel}`:''}</a>
 }
 return <section className="document-results">
  {item?<div className="document-section-preview">
   <h3>{t('document.previewCompleted')}</h3>
   <label>{t('document.selectAudio')}<select value={index} onChange={event=>onSelectSection(result.sections[Number(event.target.value)].id)}>{result.sections.map((section,i)=><option key={section.id} value={i}>{t('document.sectionOption',{position:section.index,title:section.title})}</option>)}</select></label>
   <AudioTransport active={active} src={artifactUrl(jobId,item.artifact_name)} duration={item.duration} documentDownload={artifactUrl(jobId,item.artifact_name)}/>
  </div>:null}
  <div className="book-export-heading">
   <div><h3>{t('document.whole')}</h3>
    <p><BookSummary selected={selected} total={result.sections.length}/>
     {full.value?.has_cover&&<> · {t('document.withCover')}</>}
     {selection&&!selection.includeReadOnly&&<> · {t('document.referencesOff')}</>}</p>
   </div>
   <button className="button" aria-haspopup="dialog" onClick={()=>setChoosing(true)}>{t('document.chooseDownload')}</button>
  </div>
  {choosing&&active&&<BookSectionPicker sections={result.sections} selection={selection}
   readOnlyCount={full.value?.read_only_count??estimate?.read_only_count}
   estimateStatus={statePanel(full)}
   onClose={()=>setChoosing(false)} onApply={choice=>{
    setSelection(choice);setChoosing(false);setError('');setRequested(false)
   }}/>}
  {statePanel(currentEstimate)}
  <table className="book-exports" aria-label={t('document.whole')}>
   <thead><tr>{(['format','compact','original'] as const).map(key=><th key={key} scope="col">{t(`document.${key}`)}</th>)}</tr></thead>
   <tbody>{['complete','html_complete'].map(mode=><tr key={mode}><th scope="row">{mode==='complete'?audio:webpage}</th>
    {(['compact','original'] as const).map(quality=>{
     const estimatedBytes=mode==='complete'?(quality==='original'?estimate?.mp3_original_bytes:estimate?.mp3_compact_bytes):
      (quality==='original'?estimate?.original_bytes:estimate?.compact_bytes)
     const text='↓ '+(estimatedBytes?'≈ '+size(estimatedBytes,i18n.language):t(`document.${quality}`))
     const label=t('document.whole')+' · '+(mode==='complete'?audio:webpage)+' · '+t(`document.${quality}`)
     const custom=selection&&(mode==='html_complete'||selected.length!==result.sections.length)
     return <td key={quality}>{custom?
      <button className="button" aria-label={label} onClick={()=>download(mode,undefined,quality,selection)}>{text}</button>:
      <a className="button" aria-label={label} href={root+'?'+new URLSearchParams({mode,quality,locale})} onClick={e=>{e.preventDefault();download(mode,undefined,quality)}}>{text}</a>}
     </td>
    })}</tr>)}</tbody></table>
  <details className="book-extra"><summary>{t('document.parts')}</summary>
   {item&&<fieldset><legend>{current}</legend><div className="part-links">
    {sectionLink(current,audio)}
    {sectionLink(current,webpage,'html_section',item.id)}
   </div></fieldset>}
   <fieldset><legend>{all}</legend><p>{t('document.zipContents')}</p>{selection&&statePanel(full)}<div className="part-links">
    {sectionLink(all,audio,'sections')}
    {sectionLink(all,webpage,'html_sections')}
   </div></fieldset>
   <p>{t('document.partQuality')}</p>
  </details>
  {error?<p role="alert">{error}</p>:requested?<p role="status">{t('document.downloadRequested')}</p>:null}
  <details><summary>{t('document.downloadHelp')}</summary><p>{t('document.streamNote')}</p></details>
 </section>
}
