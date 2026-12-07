import {ChapterReader} from './ChapterReader'
import {ReadingBlocks} from './ReadingBlocks'
import {hasReadingContent,pictureNumbers,relatedTextStart} from '../lib/videoPresentation'
import {VideoFramePreview} from './VideoFramePreview'
import {createPortal} from 'react-dom'
import {useReadingWorkspace,readingScenes,readingParagraphs,RelatedTopics,TopicHeading} from './ReadingWorkspace'
import {memo,useDeferredValue,useLayoutEffect,useMemo,useRef,useState,useId} from 'react'
import {useTranslation} from 'react-i18next'
import type {Job} from '../lib/types'
import type {OptimizationController} from '../hooks/useOptimization'
import type {OptimizationParagraph} from '../lib/optimization'
import {useReaderBookmark} from '../hooks/useReaderBookmark'
import {checkpointWorkspace,readOptimizationChanges,readReaderBookmark,saveOptimizationChanges,readSourceDetails,saveSourceDetails} from '../lib/workspaceSession'
import {transcriptDiff,type TextChange} from '../lib/transcriptDiff'
import {readingIndex,revealReadingNode} from '../lib/readerNavigation'
import {formatTime} from '../lib/api'
import {Frame} from './VideoTranscript'
import {highlightText,TranscriptSearchNavigation} from './TranscriptSearch'
import './optimization.css'

function changedText(parts:TextChange[],side:'original'|'edited',query:string){
 return parts.map((part,index)=>part.changed?side==='original'?<del key={index}>{highlightText(part.text,query)}</del>:<ins key={index}>{highlightText(part.text,query)}</ins>:<span key={index}>{highlightText(part.text,query)}</span>)
}
function insightTexts(paragraph:OptimizationParagraph){
 return [paragraph.group_summary,...paragraph.group_summary?.subgroups||[]].flatMap(summary=>summary?.state==='ready'?summary.sentences:[])
}
const Pair=memo(function Pair({paragraph,compare,showChanges,showSources,query,onSeek}:{paragraph:OptimizationParagraph;compare:boolean;showChanges:boolean;showSources:boolean;query:string;onSeek:(time:number)=>void}){
 const {t}=useTranslation()
 const [expanded,setExpanded]=useState(false)
 const comparisonId=useId()
 const comparing=compare||expanded
 const [detailed,setDetailed]=useState(false)
 const [selectedSource,setSelectedSource]=useState<number>()
 const [expandedInsights,setExpandedInsights]=useState(false)
 const details=paragraph.group_summary?.subgroups||[]
 const insightMatch=Boolean(query.trim()&&details.some(detail=>detail.state==='ready'&&detail.sentences.some(text=>text.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))))
 const showInsights=expandedInsights||insightMatch
 const diff=useMemo(()=>comparing&&showChanges&&paragraph.text!==null?transcriptDiff(paragraph.original_text,paragraph.text):null,[comparing,showChanges,paragraph.original_text,paragraph.text])
 const wholeRewrite=Boolean(diff&&(diff.edited.reduce((n,p)=>n+(p.changed?p.text.length:0),0)>Math.max(1,paragraph.text?.length||0)*.6||diff.original.reduce((n,p)=>n+(p.changed?p.text.length:0),0)>Math.max(1,paragraph.original_text.length)*.6))
 const showDiff=diff&&(!wholeRewrite||detailed)&&!query.trim()
 const reviewMethod=paragraph.review_details?.method
 const reviewLabel=reviewMethod==='source_restored'&&paragraph.review_details?.independent_model?'reviewedAndRestored':reviewMethod
 const restorationReason=reviewMethod==='source_restored'?paragraph.review_details?.restoration_reason:null
 const hasReview=paragraph.review_outcome&&['fact','uncertain','unavailable'].includes(paragraph.review_outcome)
 return <article className={`optimization-paragraph${comparing?' optimization-pair':''}`} data-search-owner={paragraph.id} data-reader-id={paragraph.id} data-reader-time={paragraph.start} data-reader-end={paragraph.end} data-reader-source-ids={paragraph.segment_ids.join(',')} data-reader-selected-source={selectedSource}>
  <header>{!compare?<button className="button optimization-compare-paragraph" aria-expanded={expanded} aria-controls={comparisonId} onClick={()=>setExpanded(value=>!value)}>{t(expanded?'optimization.collapseParagraph':'optimization.compareParagraph')}</button>:null}<strong>{paragraph.speaker_label||paragraph.speaker||t('optimization.unknownSpeaker')}</strong><button className="optimization-time" onClick={()=>onSeek(paragraph.start)}>{formatTime(paragraph.start,false)}–{formatTime(paragraph.end,false)}</button><small>{t('optimization.sourceCount',{count:paragraph.merged_source_count||paragraph.segment_ids.length})}</small>{reviewLabel?<small>{t(`optimization.reviewMethods.${reviewLabel}`)}{restorationReason?` · ${t(`optimization.restorationReasons.${restorationReason}`)}`:''}</small>:null}{paragraph.review_outcome==='fact'?<small className="optimization-review-badge">{t('optimization.factConcern')}</small>:null}</header>
  {wholeRewrite?<div className="optimization-rewrite-note"><span>{t('optimization.wholeRewrite')}</span><button className="button" aria-pressed={detailed} onClick={()=>setDetailed(v=>!v)}>{t('optimization.detailedChanges')}</button></div>:null}
  {comparing?<div id={comparisonId} className="optimization-pair-columns"><div><small>{t('optimization.original')}</small><p>{showDiff?changedText(diff!.original,'original',compare?query:''):highlightText(paragraph.original_text,compare?query:'')}</p></div><div><small>{t('optimization.draft')}</small><p>{paragraph.omitted?t('optimization.omitted'):showDiff?changedText(diff!.edited,'edited',query):highlightText(paragraph.text||'',query)}</p></div></div>:<p>{highlightText(paragraph.text||'',query)}</p>}
  {paragraph.group_summary?.state==='ready'?<aside className="optimization-group-summary" aria-label={t('optimization.groupSummary')}><small>{t('optimization.groupSummary')}{paragraph.group_summary.generation_method==='model_keywords'||paragraph.group_summary.generation_method==='source_excerpt'?` · ${t(paragraph.group_summary.generation_method==='model_keywords'?'optimization.keywordInsight':'optimization.sourceInsight')}`:''}</small><div>{paragraph.group_summary.sentences.map((text,index)=><p key={index}>{highlightText(text,query)}</p>)}</div></aside>:paragraph.group_summary?.state==='unavailable'?<p className="optimization-summary-missing">{t('optimization.summaryMissing')}</p>:null}
  {showSources?<div className="optimization-sources" aria-label={t('optimization.sourceDetails')}>{paragraph.sources?.map(source=><div className="optimization-source" key={`${source.segment_id}:${source.start_offset}`} data-source-id={source.segment_id} data-source-time={source.start}><button className="optimization-time" onClick={()=>{setSelectedSource(source.segment_id);onSeek(source.start)}} aria-label={t('optimization.listenSource',{time:formatTime(source.start,false)})}>{formatTime(source.start,false)}</button><p>{source.text}</p></div>)}</div>:null}
  {details.length?<section className="optimization-fine-insights">
   <button className="button" aria-expanded={showInsights} aria-controls={'insights-'+paragraph.id} onClick={()=>setExpandedInsights(value=>!value)}>{t('optimization.detailSummaries',{count:details.length})}</button>
   {showInsights?<div id={'insights-'+paragraph.id}>{details.map(detail=><div className="optimization-fine-insight" key={detail.id}>
    <button className="optimization-time" onClick={()=>onSeek(detail.start)}>{formatTime(detail.start,false)}–{formatTime(detail.end,false)}</button>
    <div>{detail.state==='ready'?<>{detail.sentences.map((text,index)=><p key={index}>{highlightText(text,query)}</p>)}{detail.quality_notice?<small>{t(detail.quality_notice==='keywords'?'optimization.keywordInsight':'optimization.sourceInsight')}</small>:null}</>:<p>{t(detail.state==='not_applicable'?'optimization.noSubstantiveInsight':detail.state==='unavailable'?'optimization.summaryMissing':'optimization.loading')}</p>}</div>
   </div>)}</div>:null}
  </section>:null}
  {hasReview?<details className="optimization-review-details"><summary>{t('optimization.checkDetails')}</summary><p>{paragraph.review_outcome==='fact'?paragraph.review_details?.issues?.map(issue=>issue.reason).join('；')||t('optimization.factConcern'):t(paragraph.review_outcome==='uncertain'?'optimization.uncertainReviewHelp':'optimization.unavailableReviewHelp')}</p></details>:null}
 </article>
})

function LegacyOptimizationReader({job,controller,query,speaker,onSeek,onModeChange,reveal,illustrated=true}:{reveal?:{sceneId?:string;time:number;token:number};illustrated?:boolean;job:Job;onModeChange:()=>void;controller:OptimizationController;query:string;speaker:string;onSeek:(time:number)=>void}){
 const {t}=useTranslation(),compare=controller.compare
 const workspace=useReadingWorkspace()
 const key=`${job.id}:${compare?'comparison':'optimized'}${illustrated?'':':text'}${workspace.grouped&&workspace.outline?':topic':''}`
 const bookmark=readReaderBookmark(key)
 const deferred=useDeferredValue(query)
 const {paragraphFilter:filter,setParagraphFilter:setFilter}=controller
 const [visible,setVisible]=useState(bookmark?.visibleCount||80)
 const [showChanges,setShowChanges]=useState(()=>readOptimizationChanges(job.id))
 const [showSources,setShowSources]=useState(()=>readSourceDetails(job.id))
 const root=useRef<HTMLDivElement>(null)
 const {result,resultError}=controller
 useReaderBookmark(key,root,{active:true,ready:Boolean(result),revision:result?.revision,visibleCount:visible,query:deferred,speakerFilter:speaker})
 const numbers=useMemo(()=>pictureNumbers(result?.scenes||[]),[result?.scenes])
 const sceneTitles=useMemo(()=>new Map(result?.scenes.map(scene=>[scene.id,scene.title_summary?.title||''])),[result?.scenes])
 const filtered=useMemo(()=>result?.paragraphs.filter(p=>{
  if((!compare&&p.omitted)||(speaker!=='all'&&p.speaker!==speaker)||(compare&&filter!=='all'&&!(filter==='review'?p.review_outcome==='fact':p.text!==null&&p.text!==p.original_text)))return false
  const needle=deferred.trim().toLocaleLowerCase()
  return !needle||[...(compare?[p.original_text,p.text||'']:[p.text||'']),...insightTexts(p),sceneTitles.get(p.scene_ids?.[0]||'')||''].some(text=>text.toLocaleLowerCase().includes(needle))
 })||[],[result,speaker,deferred,compare,filter,sceneTitles])
 const filteredByScene=useMemo(()=>{
  const map=new Map<string,OptimizationParagraph[]>()
  for(const p of filtered){const id=p.scene_ids?.[0]||'';const bucket=map.get(id)||[];bucket.push(p);map.set(id,bucket)}
  return map
 },[filtered])
 const searchEntries=useMemo(()=>{
  const entry=(p:OptimizationParagraph)=>({id:p.id,texts:[...(compare?[p.original_text,p.text||'']:[p.text||'']),...insightTexts(p)]})
  if(!result?.scenes.length)return filtered.map(entry)
  return result.scenes.flatMap(scene=>[
   ...((speaker==='all'&&filter==='all'||filteredByScene.has(scene.id))?[{id:`scene-title:${scene.id}`,texts:[sceneTitles.get(scene.id)||'']}]:[]),
   ...(filteredByScene.get(scene.id)||[]).map(entry)
  ]).concat((filteredByScene.get('')||[]).map(entry))
 },[result?.scenes,filtered,compare,speaker,filter,filteredByScene,sceneTitles])
 const revealedToken=useRef(reveal?.token)
 useLayoutEffect(()=>{
  if(!reveal||!result||revealedToken.current===reveal.token)return
  if(deferred.trim()||speaker!=='all')return
  if(filter!=='all'){setFilter('all');return}
  const candidates=reveal.sceneId?filtered.filter(p=>p.scene_ids?.includes(reveal.sceneId!)):filtered
  const target=candidates[readingIndex(candidates,reveal.time)]
  if(target){
   const index=filtered.findIndex(p=>p.id===target.id)
   if(index>=visible){setVisible(index+1);return}
   const node=[...root.current?.querySelectorAll<HTMLElement>('[data-reader-id]')||[]].find(node=>node.dataset.readerId===target.id)
   if(node&&root.current){revealedToken.current=reveal.token;revealReadingNode(root.current,node)}
  }else{
   const node=[...root.current?.querySelectorAll<HTMLElement>('[data-scene-id]')||[]].find(node=>node.dataset.sceneId===reveal.sceneId)
   if(node&&root.current){revealedToken.current=reveal.token;revealReadingNode(root.current,node)}
  }
 },[reveal,result,deferred,speaker,filter,setFilter,filtered,visible])
 const shown=useMemo(()=>filtered.slice(0,visible),[filtered,visible])
 const byScene=useMemo(()=>{
  const map=new Map<string,OptimizationParagraph[]>()
  for(const p of shown){const id=p.scene_ids?.[0]||'';const bucket=map.get(id)||[];bucket.push(p);map.set(id,bucket)}
  return map
 },[shown])
 const orderedScenes=useMemo(()=>readingScenes(result?.scenes||[],workspace.outline,workspace.grouped),[result?.scenes,workspace.outline,workspace.grouped])
 const orderedAudio=useMemo(()=>readingParagraphs(shown,workspace.outline,workspace.grouped),[shown,workspace.outline,workspace.grouped])
 const pair=(p:OptimizationParagraph)=><Pair key={`${result?.run_id}:${p.id}`} paragraph={p} compare={compare} showChanges={showChanges} showSources={showSources} query={deferred} onSeek={onSeek}/>
 return <>
  {result&&workspace.tools?createPortal(<details className="reader-options"><summary>{t('reading.options')}</summary><div className="optimization-summary"><span>{t('optimization.readingCount',{count:filtered.length,total:result.paragraphs.length})}</span><div className="optimization-reading-options">
   {compare?<><label className="optimization-diff-toggle"><input type="checkbox" checked={showChanges} onChange={event=>{checkpointWorkspace();setShowChanges(event.target.checked);saveOptimizationChanges(job.id,event.target.checked)}}/>{t('optimization.showChanges')}</label><label>{t('optimization.paragraphFilter')}<select aria-label={t('optimization.paragraphFilter')} value={filter} onChange={event=>{setFilter(event.target.value);setVisible(80)}}><option value="all">{t('optimization.filterAll')}</option><option value="changed">{t('optimization.filterChanged')}</option><option value="review">{t('optimization.filterReview')}</option></select></label></>:null}
   <label className="optimization-diff-toggle"><input type="checkbox" checked={showSources} onChange={event=>{checkpointWorkspace();setShowSources(event.target.checked);saveSourceDetails(job.id,event.target.checked)}}/>{t('optimization.sourceDetails')}</label>
  </div></div></details>,workspace.tools):null}
  <TranscriptSearchNavigation query={deferred} entries={searchEntries} visibleRevision={`${visible}:${showChanges}:${showSources}:${compare}:${illustrated}`} root={root} onReveal={id=>{const index=filtered.findIndex(p=>id.startsWith('scene-title:')?p.scene_ids?.[0]===id.slice(12):p.id===id);setVisible(n=>Math.max(n,index+1))}}/>
  <div className="optimization-reader" ref={root} aria-busy={!result&&!resultError}>
   {resultError?<p className="error" role="alert">{resultError} <button className="button" onClick={controller.retry}>{t('common.actions.retry')}</button></p>:null}
   {!result?!resultError?<p role="status">{t('optimization.loading')}</p>:null:<>
    {!compare&&!deferred.trim()&&speaker==='all'&&filter==='all'&&result.paragraphs.length>0&&result.paragraphs.every(p=>p.omitted)?<p className="reader-empty-note" role="note">{t('optimization.allOmitted')} <button className="button" onClick={onModeChange}>{t('optimization.viewOmittedSources')}</button></p>:null}
    {result.scenes.length?orderedScenes.map(({scene,group})=>{
     const owned=byScene.get(scene.id)||[]
     const related=owned.length?undefined:relatedTextStart(scene,filtered)
     if(!hasReadingContent({...scene,paragraphs:filteredByScene.get(scene.id)}))return null
     if(!owned.length&&(speaker!=='all'||filter!=='all'||deferred.trim()&&!(sceneTitles.get(scene.id)||'').toLocaleLowerCase().includes(deferred.trim().toLocaleLowerCase())))return null
     if(!owned.length&&filteredByScene.has(scene.id))return null
     return <section key={scene.id} className={`optimization-scene${scene.image?'':' video-text-only'}`} data-scene-id={scene.id}>{group?<TopicHeading group={group}/>:null}<h3 className="optimization-scene-meta">{scene.image?t('video.scene',{number:numbers.get(scene.id)}):t('video.unillustrated')} <small>{formatTime(scene.start,false)}–{formatTime(scene.end,false)}</small></h3>{scene.title_summary?.title?<h4 className="optimization-scene-title" data-search-owner={`scene-title:${scene.id}`}>{highlightText(scene.title_summary.title,deferred)}{scene.title_summary.generation_method==='model_keywords'||scene.title_summary.generation_method==='source_excerpt'?<small className="optimization-insight-method">{t(scene.title_summary.generation_method==='model_keywords'?'optimization.keywordInsight':'optimization.sourceInsight')}</small>:null}</h4>:null}<div className={illustrated&&scene.image?'optimization-scene-columns':'optimization-scene-text'}>{illustrated&&scene.image?<div className="optimization-scene-picture"><Frame jobId={job.id} scene={scene}/></div>:null}<div className="optimization-scene-prose">{owned.length?owned.map(pair):related!==undefined?<button className="button" onClick={()=>onSeek(related)}>{t('video.relatedText',{time:formatTime(related,false)})}</button>:null}</div></div>{illustrated&&!scene.image?<VideoFramePreview jobId={job.id} time={scene.start}/>:null}</section>
    }):orderedAudio.map(({scene,group})=><div key={scene.id}>{group?<TopicHeading group={group}/>:null}{pair(scene)}</div>)}
    <RelatedTopics/>
    {result.scenes.length?(byScene.get('')||[]).map(pair):null}
    {!filtered.length&&(deferred.trim()||speaker!=='all'||filter!=='all')&&!searchEntries.some(entry=>entry.texts.some(text=>deferred.trim()&&text.toLocaleLowerCase().includes(deferred.trim().toLocaleLowerCase())))?<p>{t('asr.results.noMatches')}{filter!=='all'?<button className="button" onClick={()=>setFilter('all')}>{t('optimization.filterAll')}</button>:null}</p>:null}
    {visible<filtered.length?<button className="button" onClick={()=>setVisible(n=>n+80)}>{t('asr.results.loadMore')}</button>:null}
   </>}
  </div>
 </>
}

export function OptimizationReader(props:Parameters<typeof LegacyOptimizationReader>[0]){
 const {job,controller,query,speaker,onSeek,onModeChange,illustrated,reveal}=props
 const result=controller.result,workspace=useReadingWorkspace(),{t}=useTranslation()
 const deferred=useDeferredValue(query)
 const paragraphs=useMemo(()=>new Map(result?.paragraphs.map(p=>[p.id,p])),[result])
 const [showChanges,setShowChanges]=useState(()=>readOptimizationChanges(job.id)),[showSources,setShowSources]=useState(()=>readSourceDetails(job.id))
 if(result?.reading_plan_version===3)return <ChapterReader reveal={reveal} job={job} result={result} query={deferred} speaker={speaker} illustrated={illustrated!==false} onSeek={onSeek} compare={controller.compare}/>
 if(result?.reading_plan_version!==2)return <LegacyOptimizationReader {...props}/>
 const filter=controller.paragraphFilter
 if(!controller.compare&&!deferred.trim()&&result.paragraphs.length>0&&result.paragraphs.every(p=>p.omitted))return <div className="optimization-reader"><p>{t('optimization.allOmitted')} <button className="button" onClick={onModeChange}>{t('optimization.viewOmittedSources')}</button></p></div>
 return <>
 {workspace.tools?createPortal(<details className="reader-options"><summary>{t('reading.options')}</summary><div className="optimization-summary"><div className="optimization-reading-options">
  {controller.compare?<><label className="optimization-diff-toggle"><input type="checkbox" checked={showChanges} onChange={e=>{setShowChanges(e.target.checked);saveOptimizationChanges(job.id,e.target.checked)}}/>{t('optimization.showChanges')}</label><label>{t('optimization.paragraphFilter')}<select aria-label={t('optimization.paragraphFilter')} value={filter} onChange={e=>controller.setParagraphFilter(e.target.value)}><option value="all">{t('optimization.filterAll')}</option><option value="changed">{t('optimization.filterChanged')}</option><option value="review">{t('optimization.filterReview')}</option></select></label></>:null}
  <label className="optimization-diff-toggle"><input type="checkbox" checked={showSources} onChange={e=>{setShowSources(e.target.checked);saveSourceDetails(job.id,e.target.checked)}}/>{t('optimization.sourceDetails')}</label>
 </div></div></details>,workspace.tools):null}
 <ReadingBlocks key={`${workspace.runId}:${controller.mode}:${workspace.grouped}`} job={job} query={deferred} speaker={speaker} illustrated={illustrated} mode={controller.mode} reveal={reveal}
  include={block=>{const p=paragraphs.get(block.paragraph_id||'');return Boolean(p&&(controller.compare||!p.omitted)&&(!controller.compare||filter==='all'||(filter==='review'?p.review_outcome==='fact':p.text!==p.original_text)))}}
  texts={block=>{const p=paragraphs.get(block.paragraph_id||'');return p?[...(controller.compare?[p.original_text]:[]),p.text||'',...insightTexts(p)]:[]}}
  render={block=>{const p=paragraphs.get(block.paragraph_id||'');return p?<Pair key={`${result.run_id}:${p.id}`} paragraph={p} compare={controller.compare} showChanges={showChanges} showSources={showSources} query={deferred} onSeek={onSeek}/>:null}}/>
 </>
}
