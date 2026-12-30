import {Fragment,useMemo} from 'react'
import {useTranslation} from 'react-i18next'
import type {DocumentText,NarrationOptions} from '../lib/types'

export function DocumentReaderText({data,flow,options,onNote}:{data:DocumentText;flow:boolean;options?:NarrationOptions|null;onNote?:(source:number,target:number)=>void}){
 const {t}=useTranslation()
 const paragraphs=useMemo(()=>{
  const chars=Array.from(data.text),end=data.start+chars.length
  if(flow)for(const at of data.pdf_joins||[]){
   const i=at-data.start
   if(chars[i]==='\n')chars[i]=''
  }
  const annotations=data.annotations||[]
  const styles=data.inline_styles||[]
  const technical=(data.technical_ranges||[]).map(([start,end])=>({start,end}))
  const images=data.images||[]
  const imageOffsets=[...new Set(images.map(image=>image.offset))]
  const pageStarts=(data.pages||[]).map(page=>page.start)
  const breaks=flow&&data.analysis_revision&&data.boundaries?data.boundaries.map(b=>b.offset):flow?Array.from(data.text.matchAll(/\n[^\S\n]*\n+/g),m=>data.start+Array.from(data.text.slice(0,m.index!+m[0].length)).length):[]
  const boundaries=[data.start,...breaks.filter(at=>at>data.start&&at<end),end].sort((a,b)=>a-b)
  return boundaries.slice(0,-1).map((start,index)=>{
   const finish=boundaries[index+1],visible=annotations.filter(a=>a.end>start&&a.start<finish)
   const scriptStyles=styles.filter(a=>a.end>start&&a.start<finish)
   const points=[...new Set([start,finish,...[...imageOffsets,...pageStarts].filter(at=>start<at&&at<finish),
    ...[...visible,...scriptStyles,...technical,...(options?.overrides||[])]
     .filter(a=>a.end>start&&a.start<finish).flatMap(a=>[Math.max(start,a.start),Math.min(finish,a.end)])])].sort((a,b)=>a-b)
   const parts=points.slice(0,-1).map((at,i)=>{
    const covering=visible.filter(a=>a.start<=at&&a.end>=points[i+1])
    // A nested citation belongs in the note area, but every covering kind affects speech.
    const annotation=covering.find(a=>a.kind==='note_body')||covering[0]
    const override=options?.overrides?.find(item=>item.start<=at&&item.end>=points[i+1])
    const artifact=technical.some(range=>range.start<=at&&at<range.end)
    const skipped=override?override.action==='skip':!!options?.skip_enabled&&(artifact||covering.some(a=>options.skip_kinds.includes(a.kind)))
    let text=chars.slice(at-data.start,points[i+1]-data.start).join('')
    if(flow&&data.source_format==='pdf'&&data.analysis_revision&&!annotation){
     text=text.replace(/([^\n]{27,}[\p{L}\p{N}]) *\n(?=[a-z\u3400-\u9fff])/gu,(line:string,before:string)=>{
      if(/[=≤≥{};|]|^\s*(?:[•▪◦]|\d+[.)、]\s)/u.test(before))return line
      return /[\u3400-\u9fff]$/.test(before)?before:before+' '
     })
    }
    if(flow)text=text.replace(/\n[^\S\n]*\n+$/,'')
    return {text,annotation,artifact,skipped,at,end:points[i+1],style:scriptStyles.find(a=>a.start<=at&&a.end>=points[i+1])?.kind}
   })
   if(flow&&data.source_format==='pdf'){
    const spoken=parts.filter(p=>p.annotation?.kind!=='page_number'&&p.annotation?.kind!=='note_body')
    for(let i=1;i<spoken.length;i++){
     if(/[\u3400-\u9fff]\s*$/.test(spoken[i-1].text)&&/^\s*[\u3400-\u9fff]/.test(spoken[i].text)){
      spoken[i-1].text=spoken[i-1].text.trimEnd();spoken[i].text=spoken[i].text.trimStart()
     }
    }
   }
   return parts
  })
 },[data,flow,options])
 const renderImages=(at:number)=>(data.images||[]).filter(image=>image.offset===at).map((image,index)=><span className="document-preview-image" key={image.name+index}>
  <img loading="lazy" decoding="async" src={image.url} alt={image.alt} width={image.width} height={image.height}/>
 </span>)
 const render=(part:typeof paragraphs[number][number])=>{
  if(flow&&part.artifact)return <Fragment key={part.at}>{renderImages(part.at)}</Fragment>
  const mark=part.annotation
  const target=mark?.target_start
  if(flow&&onNote&&mark?.kind==='note_reference'&&target!=null&&mark.target_end!=null&&
     target>=0&&mark.target_end>target&&mark.target_end<=data.total_chars&&part.at===mark.start&&part.end===mark.end){
   return <Fragment key={part.at}>{renderImages(part.at)}<button type="button" className="document-note-link"
    data-offset={part.at} data-end={part.end} aria-label={t('document.openNote',{label:part.text})}
    onClick={()=>onNote(part.at,target)}>{part.text}</button></Fragment>
  }
  const content=part.style==='sup'?<sup>{part.text}</sup>:part.style==='sub'?<sub>{part.text}</sub>:part.text
  return <Fragment key={part.at}>{renderImages(part.at)}<span data-offset={part.at} data-end={part.end} className={part.annotation||part.artifact?`document-annotation document-annotation-${part.annotation?.kind||"technical"}${part.skipped?' is-skipped':''}`:undefined} title={part.annotation||part.artifact?t(part.skipped?'document.narration.skipped':'document.narration.retained'):undefined}>{content}</span></Fragment>
 }
 const end=data.start+Array.from(data.text).length
 if(!flow)return <pre>{paragraphs.flat().map(render)}{renderImages(end)}</pre>
 return <div className="document-reader-flow">{paragraphs.map((parts,index)=><section className="document-flow-paragraph" key={index}>
  <p>{parts.filter(p=>p.annotation?.kind!=='page_number'&&p.annotation?.kind!=='note_body').map(render)}</p>
  {parts.some(p=>p.annotation?.kind==='page_number'||p.annotation?.kind==='note_body')?<aside className="document-reader-notes">{parts.filter(p=>p.annotation?.kind==='page_number'||p.annotation?.kind==='note_body').map(p=>p.annotation?.kind==='page_number'?<div key={p.at} className={p.skipped?'document-annotation is-skipped':'document-annotation'}>{t('document.narration.sourcePage',{page:p.text.trim()})}</div>:render(p))}</aside>:null}
 </section>)}{renderImages(end)}</div>
}
