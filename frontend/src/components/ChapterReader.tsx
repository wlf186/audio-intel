import {useEffect,useRef} from 'react'
import {useTranslation} from 'react-i18next'
import {revealReadingNode} from '../lib/readerNavigation'
import {formatTime} from '../lib/api'
import type {OptimizationResult} from '../lib/optimization'
import type {Job} from '../lib/types'
import {useReadingWorkspace} from './ReadingWorkspace'
import {Frame} from './VideoTranscript'
import {highlightText} from './TranscriptSearch'

export function ChapterReader({job,result,query,speaker,illustrated,compare,onSeek,reveal}:{job:Job;result:OptimizationResult;query:string;speaker:string;illustrated:boolean;compare:boolean;onSeek:(time:number)=>void;reveal?:{time:number;token:number}}){
 const {t}=useTranslation(),{target}=useReadingWorkspace()
 const root=useRef<HTMLDivElement>(null)
 const paragraphs=new Map(result.paragraphs.map(p=>[p.id,p]))
 const hiddenFrames=new Set(job.result?.video?.export_hidden_scene_ids)
 const frames=new Map(job.result?.video?.scenes.map(s=>[s.id,s]))
 const sources=new Map(job.result?.segments?.map(s=>[s.id,s]))
 const chapters=result.chapters||[]
 function jump(id:string){
  const node=root.current?.querySelector<HTMLElement>(`[data-chapter="${CSS.escape(id)}"]`)
  if(root.current&&node)revealReadingNode(root.current,node)
 }
 useEffect(()=>{
  if(!reveal)return
  const chapter=chapters.slice().reverse().find(c=>c.start<=reveal.time)||chapters[0]
  if(chapter)jump(chapter.id)
 },[reveal,result])
 useEffect(()=>{if(target)jump(target.id)},[target])
 return <div ref={root} className="optimization-reader chapter-reader">{result.paragraphs.length>0&&result.paragraphs.every(p=>p.generation_method==='basic_cleanup')&&<p role="status">{t('chapterReader.allRestored')}</p>}{chapters.map(c=>{
  const rows=c.paragraph_ids.flatMap(id=>paragraphs.get(id)||[]).filter(p=>speaker==='all'||p.speaker===speaker||p.sources?.some(s=>sources.get(s.segment_id)?.speaker===speaker))
  if(!rows.length||query&&!([c.title,...rows.flatMap(p=>[p.text||'',p.original_text])].join(' ').toLowerCase().includes(query.toLowerCase())))return null
  const pictures=illustrated?c.scene_ids.flatMap(id=>frames.get(id)||[]).filter(s=>s.image&&!hiddenFrames.has(s.id)):[]
  const raw=rows.flatMap(p=>p.sources||[]).map((s,i)=><p key={i}><b>{sources.get(s.segment_id)?.speaker_label||sources.get(s.segment_id)?.speaker}</b> {highlightText(s.text,query)}</p>)
  const body=rows.filter(p=>p.text).map(p=><p key={p.id}>{p.review_details?.method==='source_restored'&&<small>{t('chapterReader.restored')}</small>} <b>{p.speaker_label||p.speaker}</b> {highlightText(p.text||'',query)}</p>)
  return <section key={c.id} data-chapter={c.id}><h3>{c.title}</h3><button className="button" onClick={()=>onSeek(c.start)}>{formatTime(c.start,false)} – {formatTime(c.end,false)}</button>
   {pictures[0]&&<Frame jobId={job.id} scene={pictures[0]}/>}
   {pictures.length>1&&<details><summary>{t('chapterReader.more')} ({pictures.length-1})</summary>{pictures.slice(1).map(s=><Frame key={s.id} jobId={job.id} scene={s}/>)}</details>}
   <div className={compare?'chapter-columns':''}>{compare&&<div className="chapter-original"><h4>{t('chapterReader.original')}</h4>{raw}</div>}<div><h4>{t('chapterReader.edited')}</h4>{body}</div></div>
   {compare&&<details className="chapter-mobile-original"><summary>{t('chapterReader.read')}</summary>{raw}</details>}
  </section>
 })}</div>
}
