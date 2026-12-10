import {useEffect,useRef,useState} from 'react'
import {useTranslation} from 'react-i18next'
import type {Artifact,DocumentEstimate,DocumentResult} from '../lib/types'
import {api,artifactUrl,size} from '../lib/api'
import {AudioTransport} from './AudioTransport'
import './document.css'
export function DocumentResults({jobId,result,artifacts,active=true}:{jobId:string;result:DocumentResult;artifacts?:Artifact[];active?:boolean}){
 const {t,i18n}=useTranslation()
 const locale=i18n.language.startsWith('en')?'en':'zh-CN'
 const [estimate,setEstimate]=useState<DocumentEstimate>()
 const [index,setIndex]=useState(0)
 const [error,setError]=useState('')
 const [requested,setRequested]=useState(false)
 const frames=useRef(new Map<string,HTMLIFrameElement>())
 useEffect(()=>()=>{for(const frame of frames.current.values())frame.remove();frames.current.clear()},[jobId])
 useEffect(()=>{
  setEstimate(undefined)
  if(!active)return
  const controller=new AbortController()
  void api.documentEstimate(jobId,locale,controller.signal).then(value=>{if(!controller.signal.aborted)setEstimate(value)}).catch(()=>{})
  return()=>controller.abort()
 },[active,jobId,locale])
 const download=(mode:string,sectionId?:string,quality="original")=>{
  setError('');setRequested(true)
  const params=new URLSearchParams({mode,quality,locale,...(sectionId?{section_id:sectionId}:{})})
  let frame=frames.current.get(mode+quality)
  if(!frame){frame=document.createElement('iframe');frame.hidden=true;frame.title=t('document.downloadWindow');document.body.appendChild(frame);frames.current.set(mode+quality,frame)}
  const target=frame
  target.onload=()=>{
   try{
    const document=target.contentDocument
    if(!document)throw new Error('Download navigation failed')
    if(document.URL==='about:blank'||!document.body?.textContent)return
    const problem=JSON.parse(document.body.textContent) as {status?:number;detail?:string;retry_after_seconds?:number}
    if(problem.status===401)window.dispatchEvent(new Event('audio-intel:unauthorized'))
    const detail=problem.detail||t('document.downloadError')
    setError(problem.retry_after_seconds?t('errors.retryAfter',{detail,seconds:problem.retry_after_seconds}):detail)
    setRequested(false)
   }catch{setError(t('document.downloadError'));setRequested(false)}
  }
  target.onerror=()=>{setError(t('document.downloadError'));setRequested(false)}
  target.src=`/api/v1/jobs/${jobId}/document/download?${params}`
 }
 const item=result.sections[index]||result.sections[0]
 const original=artifacts?.reduce((sum,a)=>sum+a.size_bytes,0)
 const compact=result.sections.reduce((sum,s)=>sum+s.duration*4000,0)
 const root=`/api/v1/jobs/${jobId}/document/download`
 const audio=t('document.audioFormat')
 const webpage=t('document.offlineHtml')
 const current=item?t('document.currentPart',{number:item.index,title:item.title}):''
 const all=t('document.allParts',{count:result.sections.length})
 const sectionLink=(scope:string,format:string,mode?:string,sectionId?:string)=>{
  const label=t('document.downloadFormat',{format})
  const href=mode?root+'?'+new URLSearchParams({mode,locale,...(sectionId?{section_id:sectionId}:{})}):artifactUrl(jobId,item.artifact_name)
  const estimateLabel=mode==='html_sections'&&estimate?`≈ ${size(estimate.chapters_bytes,i18n.language)}`:''
  return <a className="button" href={href} aria-label={label+' · '+scope}
   onClick={mode?event=>{event.preventDefault();download(mode,sectionId)}:undefined}>{label}{estimateLabel?` · ${estimateLabel}`:''}</a>
 }
 return <section className="document-results">
  <label>{t('document.selectAudio')}<select value={index} onChange={e=>setIndex(Number(e.target.value))}>{result.sections.map((s,i)=><option key={s.id} value={i}>{s.index}. {s.title}</option>)}</select></label>
  {item&&<AudioTransport active={active} key={item.id} src={artifactUrl(jobId,item.artifact_name)} duration={item.duration}/>}
  <table className="book-exports"><caption>{t('document.whole')}</caption>
   <thead><tr>{(['format','compact','original'] as const).map(key=><th key={key} scope="col">{t(`document.${key}`)}</th>)}</tr></thead>
   <tbody>{['complete','html_complete'].map(mode=><tr key={mode}><th scope="row">{mode==='complete'?audio:webpage}</th>
    {(['compact','original'] as const).map(quality=>{
     const estimatedBytes=mode==='complete'?(quality==='original'?original:compact):
      (quality==='original'?estimate?.original_bytes:estimate?.compact_bytes)
     const size=estimatedBytes && (estimatedBytes<100000 ? `${Math.ceil(estimatedBytes/1000)} kB` : `${(estimatedBytes/1e6).toFixed(1)} MB`)
     const label=t('document.whole')+' · '+(mode==='complete'?audio:webpage)+' · '+t(`document.${quality}`)
     return <td key={quality}><a className="button" aria-label={label} href={root+'?'+new URLSearchParams({mode,quality,locale})} onClick={e=>{e.preventDefault();download(mode,undefined,quality)}}>↓ {size?`≈ ${size}`:t(`document.${quality}`)}</a></td>
    })}</tr>)}</tbody></table>
  <details className="book-extra"><summary>{t('document.parts')}</summary>
   {item&&<fieldset><legend>{current}</legend><div className="part-links">
    {sectionLink(current,audio)}
    {sectionLink(current,webpage,'html_section',item.id)}
   </div></fieldset>}
   <fieldset><legend>{all}</legend><p>{t('document.zipContents')}</p><div className="part-links">
    {sectionLink(all,audio,'sections')}
    {sectionLink(all,webpage,'html_sections')}
   </div></fieldset>
   <p>{t('document.partQuality')}</p>
  </details>
  {error?<p role="alert">{error}</p>:requested?<p role="status">{t('document.downloadRequested')}</p>:null}
  <details><summary>{t('document.downloadHelp')}</summary><p>{t('document.streamNote')}</p></details>
 </section>
}
