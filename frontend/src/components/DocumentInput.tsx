import {useEffect,useId,useLayoutEffect,useMemo,useRef,useState} from 'react'
import {useTranslation} from 'react-i18next'
import {restoreSelection,selectionDraft,type DocumentDraft as Draft,type DocumentInputState} from '../lib/documentSelection'
import {documentHash} from '../lib/documentHash'
import {api,HttpError,createIdempotencyKey} from '../lib/api'
import {handleTabKeys} from '../lib/tabs'
import {sectionKind,segmentationSummary} from '../lib/documentPresentation'
import type {SubmissionProgress} from '../lib/api'
import {DocumentLibrary} from './DocumentLibrary'
import type {DocumentCapability,DocumentImport,DocumentPreview,DocumentSection} from '../lib/types'
import {Modal} from './Modal'
import {DocumentReaderText} from './DocumentReaderText'
import {DocumentNarrationControls} from './DocumentNarrationControls'
import type {DocumentLocation,DocumentText,NarrationOptions} from '../lib/types'
import './document.css'

const storageKey='audio-intel:document-draft'
function persist(draft:Draft){
 const data=JSON.stringify(draft)
 if(sessionStorage.getItem(storageKey)!==data)sessionStorage.setItem(storageKey,data)
}
function restore():Draft{try{return JSON.parse(sessionStorage.getItem(storageKey)||'{}')}catch{return {}}}
export function DocumentInput({capability,onChange}:{capability:DocumentCapability;onChange:(value:DocumentInputState)=>void}){
 const {t}=useTranslation()
 const [initialDraft]=useState(restore)
 const saved=useRef(initialDraft)
 const [id,setId]=useState(saved.current.importId||'')
 const [record,setRecord]=useState<DocumentImport>()
 const [preview,setPreview]=useState<DocumentPreview>()
 const [selected,setSelected]=useState<string[]>(saved.current.section_ids||[])
 const [review,setReview]=useState(saved.current.review||false)
 const chosen=useMemo(()=>new Set(selected),[selected])
 const chosenSections=preview?.sections.filter(section=>chosen.has(section.id))
 const selectedChars=chosenSections?.reduce((n,s)=>n+s.char_count,0)||0
 const spokenChars=preview?.narration_options&&chosenSections?.every(section=>section.spoken_chars!=null)
  ?chosenSections.reduce((n,s)=>n+(s.spoken_chars??0),0):undefined
 const readerText=useRef<HTMLDivElement>(null)
 const [mode,setMode]=useState<'auto'|'length'>(saved.current.segmentation_mode||'auto')
 const [target,setTarget]=useState(saved.current.target_section_chars||capability.default_target_section_chars)
 const [error,setError]=useState('')
 const [uploadError,setUploadError]=useState('')
 const [libraryBusy,setLibraryBusy]=useState(false)
 const [errorPhase,setErrorPhase]=useState<'query'|'parse'|'preview'|'narration'|'reanalyze'>('query')
 const pendingFile=useRef<File|undefined>(undefined)
 const uploadController=useRef<AbortController|undefined>(undefined)
 const [progress,setProgress]=useState<SubmissionProgress>()
 const [library,setLibrary]=useState(false)
 const [libraryRevision,setLibraryRevision]=useState(0)
 const [busy,setBusy]=useState(false)
 const [retry,setRetry]=useState(0)
 const [page,setPage]=useState(0)
 const [splitOpen,setSplitOpen]=useState(false)
 const [compact,setCompact]=useState(()=>matchMedia('(max-width:1199px)').matches)
 const allInput=useRef<HTMLInputElement>(null)
 const listRef=useRef<HTMLOListElement>(null)
 const [reading,setReading]=useState<DocumentSection>()
 const [narrationDialog,setNarrationDialog]=useState(false)
 const [readerMode,setReaderMode]=useState<'original'|'flow'>('original')
 const readerId=useId()
 const [readStart,setReadStart]=useState(0)
 const [windows,setWindows]=useState<number[]>([])
 const [locating,setLocating]=useState(false)
 const [locateKind,setLocateKind]=useState('text')
 const [locateQuery,setLocateQuery]=useState('')
 const [locations,setLocations]=useState<DocumentLocation[]>()
 const [locateError,setLocateError]=useState('')
 const locateController=useRef<AbortController|undefined>(undefined)
 const [noteOrigin,setNoteOrigin]=useState<{section:DocumentSection;start:number;windows:number[];offset:number}>()
 const focusCitation=useRef<number|undefined>(undefined)
 const scrollAnchor=useRef<number|undefined>(undefined)
 const [text,setText]=useState<DocumentText>()
 const [narration,setNarration]=useState<NarrationOptions|undefined>(saved.current.narration_options)
 const reanalysisKey=useRef<string|undefined>(undefined)
 const [textError,setTextError]=useState('')
 const [textRetry,setTextRetry]=useState(0)
 const epoch=useRef(0)
 useEffect(()=>{
  if(!id)return
  const current=++epoch.current
  let stopped=false
  let timer:ReturnType<typeof setTimeout>
  setError('');setErrorPhase('query');setRecord(undefined);setPreview(undefined)
  const poll=async()=>{try{
   const item=await api.documentImport(id)
   if(stopped||epoch.current!==current)return
   setRecord(item)
   if(item.state==='queued'||item.state==='running'){timer=setTimeout(()=>void poll(),1000);return}
   if(item.state==='failed'){setErrorPhase('parse');setError(item.error||t('document.previewError'));return}
   setErrorPhase('preview')
   const value=await api.documentPreview(id,saved.current.importId===id?saved.current.segmentation_mode||'auto':'auto',saved.current.importId===id?saved.current.target_section_chars||capability.default_target_section_chars:capability.default_target_section_chars,saved.current.importId===id?saved.current.narration_options:undefined)
   if(stopped||epoch.current!==current)return
   setPreview(value);setNarration(value.narration_options||undefined);setMode(value.segmentation_mode);setTarget(value.target_section_chars)
   const previous=saved.current.importId===id?saved.current:{}
   const restored=restoreSelection(previous,value)
   setSelected(restored.ids);setReview(restored.review);setPage(0)
  }catch(cause){if(!stopped&&epoch.current===current)setError((cause as Error).message)}}
  void poll()
  return()=>{stopped=true;clearTimeout(timer);epoch.current++}
 },[id,retry,capability.default_target_section_chars])
 useEffect(()=>{
  const selection=preview&&{
   importId:id,name:record?.name||preview.title,section_ids:selected,
   preview_revision:preview.preview_revision,segmentation_mode:preview.segmentation_mode,
   target_section_chars:preview.target_section_chars,narration_options:preview.narration_options||undefined
  }
  const draft:Draft=selection&&preview
   ?{version:4,...selection,review,...selectionDraft(preview,chosen)}
   :{...saved.current,importId:id}
  if(error)onChange({reason:'previewFailed'})
  else if(!id&&!busy)onChange({reason:'chooseDocument'})
  else if((busy&&errorPhase==='reanalyze')||(!preview&&draft.reanalyzing))onChange({reason:'reanalyzing'})
  else if(busy||libraryBusy||record?.state==='queued'||record?.state==='running')onChange({reason:'processingDocument'})
  else if(!preview||!selection)onChange({reason:'loadingPreviewSections'})
  else if(!preview.sections.some(s=>s.speakable!==false))onChange({reason:'noSpeakable'})
  else if(!selected.length)onChange({reason:'chooseSections'})
  else if(review)onChange({reason:'checkSelection'})
  else onChange({selection:{...selection,spoken_chars:spokenChars,selected_chars:selectedChars}})
  if(id&&(!saved.current.importId||saved.current.importId===id||preview)){
   saved.current=draft
   persist(draft)
  }
 },[id,preview,selected,record,busy,libraryBusy,error,errorPhase,onChange,chosen,review,spokenChars,selectedChars])
 useEffect(()=>{
  let active=true
  setText(undefined);setTextError('')
  if(reading)void api.documentText(id,readStart,Math.min(4000,Math.max(1,reading.end-readStart)),reading.end,preview?.analysis_revision).then(value=>{if(active)setText({...value,start:value.start??readStart})}).catch(cause=>{if(active)setTextError((cause as Error).message)})
  return()=>{active=false}
 },[reading,id,readStart,textRetry,preview?.analysis_revision])
 useLayoutEffect(()=>{
  const body=readerText.current
  if(!body||!text)return
  if(focusCitation.current!=null){
   const link=body.querySelector<HTMLButtonElement>(`button[data-offset="${focusCitation.current}"]`)
   focusCitation.current=undefined
   if(link){
    link.focus({preventScroll:true})
    link.scrollIntoView({block:'center'})
    return
   }
  }
  const offset=scrollAnchor.current
  scrollAnchor.current=undefined
  if(offset===undefined){body.scrollTop=0;return}
  let anchor:HTMLElement|undefined
  for(const node of body.querySelectorAll<HTMLElement>('[data-offset]')){
   if(Number(node.dataset.offset)<=offset&&(!anchor||Number(node.dataset.offset)>=Number(anchor.dataset.offset)))anchor=node
  }
  if(anchor){
   const rect=anchor.getBoundingClientRect()
   const first=Number(anchor.dataset.offset),last=Number(anchor.dataset.end)
   const fraction=last>first?Math.max(0,Math.min(1,(offset-first)/(last-first))):0
   body.scrollTop+=rect.top-body.getBoundingClientRect().top+fraction*rect.height-12
  }
 },[text,readerMode])
 useEffect(()=>()=>{uploadController.current?.abort();locateController.current?.abort()},[])
 const [duplicate,setDuplicate]=useState<DocumentImport>()
 const selectImport=(value:DocumentImport)=>{
  epoch.current++
  pendingFile.current=undefined
  reanalysisKey.current=undefined
  saved.current={importId:value.id}
  setPreview(undefined);setRecord(undefined);setSelected([]);setId(value.id)
  setRetry(v=>v+1);setPage(0);setLibraryRevision(v=>v+1)
 }
 const resolveDuplicate=async(parse:boolean)=>{
  if(!duplicate)return
  if(duplicate.id===id&&duplicate.state==='ready'&&preview){
   setDuplicate(undefined);pendingFile.current=undefined
   if(parse)await reanalyze()
   return
  }
  setBusy(true)
  try{
   if(parse){
    if(duplicate.state==='failed')await api.retryDocumentImport(duplicate.id)
    else await api.reanalyzeDocumentImport(duplicate.id,createIdempotencyKey())
   }
   selectImport(duplicate);setDuplicate(undefined)
  }catch(cause){setUploadError((cause as Error).message);setDuplicate(undefined)}
  finally{setBusy(false)}
 }
 const upload=async(file:File)=>{
  if(uploadController.current)return
  pendingFile.current=file;setUploadError('')
  if(file.size>capability.max_upload_bytes){setUploadError(t('document.limits',{formats:capability.formats.join(', '),mb:Math.floor(capability.max_upload_bytes/1048576)}));return}
  setBusy(true);setReading(undefined);setProgress(undefined)
  const controller=new AbortController();uploadController.current=controller
  try{
   setProgress({phase:'verifying',loadedBytes:0,totalBytes:file.size})
   const sha=await documentHash(file,controller.signal)
   const lookup=()=>api.lookupDocument(sha,file.size,controller.signal)
   const existing=await lookup()
   if(existing){setDuplicate(existing);return}
   const data=new FormData();data.set('file',file)
   try{selectImport(await api.submitDocumentImport(data,{signal:controller.signal,onProgress:setProgress}))}
   catch(cause){
    if(cause instanceof HttpError&&cause.status===409){
     const raced=await lookup()
     if(raced){setDuplicate(raced);return}
    }
    throw cause
   }
  }catch(cause){setUploadError(controller.signal.aborted?t('errors.uploadCancelled'):(cause as Error).message)}finally{uploadController.current=undefined;setProgress(undefined);setBusy(false)}
 }
 const split=async()=>{setErrorPhase('preview');setBusy(true);setError('');setReading(undefined);const current=++epoch.current;try{const value=await api.documentPreview(id,mode,target,narration);if(current!==epoch.current)return;setPreview(value);setSelected(value.sections.filter(s=>s.speakable!==false).map(s=>s.id));setPage(0);setReview(false);setSplitOpen(false)}catch(cause){if(epoch.current===current)setError((cause as Error).message)}finally{if(epoch.current===current)setBusy(false)}}

 const changeNarration=async(next:NarrationOptions)=>{
  setNarration(next);setBusy(true);setError('');setErrorPhase('narration')
  const current=++epoch.current
  try{const value=await api.documentPreview(id,preview!.segmentation_mode,preview!.target_section_chars,next);if(current!==epoch.current)return;setPreview(value);setSelected(ids=>ids.filter(id=>value.sections.some(s=>s.id===id&&s.speakable!==false)))}catch(cause){if(current===epoch.current)setError((cause as Error).message)}finally{if(current===epoch.current)setBusy(false)}
 }
 const reanalyze=async()=>{
  if(busy)return
  setBusy(true);setError('');setErrorPhase('reanalyze');reanalysisKey.current ||= createIdempotencyKey()
  const current=++epoch.current
  try{
   await api.reanalyzeDocumentImport(id,reanalysisKey.current)
   if(current!==epoch.current)return
   reanalysisKey.current=undefined
   // Keep the last applied split and selection until a fresh preview is available.
   saved.current={...saved.current,importId:id,reanalyzing:true,narration_options:narration?{
    skip_enabled:narration.skip_enabled,skip_kinds:narration.skip_kinds,natural_pauses:narration.natural_pauses
   }:undefined}
   persist(saved.current)
   setNarrationDialog(false);setReading(undefined);setPreview(undefined);setRecord(undefined)
   setRetry(v=>v+1);setLibraryRevision(v=>v+1)
  }catch(cause){
   if(current===epoch.current)setError((cause as Error).message)
  }finally{if(current===epoch.current)setBusy(false)}
 }
 const forget=()=>{epoch.current++;setId('');setRecord(undefined);setPreview(undefined);setSelected([]);setReading(undefined);setError('');setUploadError('');pendingFile.current=undefined;saved.current={};reanalysisKey.current=undefined;sessionStorage.removeItem(storageKey)}
 const retryFailed=async()=>{if(errorPhase==='narration'&&narration){await changeNarration(narration);return}if(errorPhase==='reanalyze'){await reanalyze();return}if(errorPhase==='preview'&&preview){await split();return}if(errorPhase==='parse'){setBusy(true);try{await api.retryDocumentImport(id);setRetry(v=>v+1);setLibraryRevision(v=>v+1)}catch(cause){setError((cause as Error).message)}finally{setBusy(false)}return}setRetry(v=>v+1)}
 useEffect(()=>{
  const media=matchMedia('(max-width:1199px)')
  const update=()=>{setCompact(media.matches);setPage(0)}
  media.addEventListener('change',update)
  return()=>media.removeEventListener('change',update)
 },[])
 useEffect(()=>{if(allInput.current)allInput.current.indeterminate=selected.length>0&&selected.length<(preview?.sections.filter(s=>s.speakable!==false).length||0)},[selected,preview])
 useEffect(()=>{if(listRef.current)listRef.current.scrollTop=0},[page])
 const pageSize=compact?10:20
 const pages=Math.max(1,Math.ceil((preview?.sections.length||0)/pageSize))
 const readingIndex=preview?.sections.findIndex(section=>section.id===reading?.id)??-1
 const readSection=(section:DocumentSection,offset=section.start)=>{
  setNoteOrigin(undefined)
  focusCitation.current=undefined
  if(!reading)setReaderMode('original')
  setReading(section);setReadStart(offset);setWindows([]);setLocating(false)
 }
 const openNote=(offset:number,target:number)=>{
  const section=preview?.sections.find(s=>s.start<=target&&target<s.end)
  if(!section||!reading)return
  readSection(section,target)
  setNoteOrigin({section:reading,start:readStart,windows,offset})
 }
 const returnToCitation=()=>{
  if(!noteOrigin)return
  readSection(noteOrigin.section,noteOrigin.start)
  setWindows(noteOrigin.windows)
  setReaderMode('flow')
  focusCitation.current=noteOrigin.offset
 }
 const openLocation=(offset:number)=>{
  const section=preview?.sections.find(s=>s.start<=offset&&offset<s.end)
  if(section)readSection(section,offset)
 }
 const locate=async(kind=locateKind,query=locateQuery)=>{
  locateController.current?.abort()
  const controller=new AbortController()
  locateController.current=controller
  if(!query.trim())return
  setLocateError('');setLocations(undefined)
  try{
   const result=await api.documentLocations(id,query.trim(),kind,preview?.analysis_revision,controller.signal)
   if(!controller.signal.aborted){
    if(kind==='page'&&result.items[0])openLocation(result.items[0].offset)
    else setLocations(result.items)
   }
  }catch(cause){if(!controller.signal.aborted)setLocateError((cause as Error).message)}
 }
 const switchReader=(next:'original'|'flow')=>{
  if(next===readerMode)return
  const body=readerText.current
  if(body){
   const top=body.getBoundingClientRect().top
   const anchor=Array.from(body.querySelectorAll<HTMLElement>('[data-offset]')).find(node=>node.getBoundingClientRect().bottom>top)
   if(anchor){
    const rect=anchor.getBoundingClientRect()
    const fraction=rect.height?Math.max(0,(top-rect.top)/rect.height):0
    const start=Number(anchor.dataset.offset),end=Number(anchor.dataset.end)
    scrollAnchor.current=end>start?start+Math.round(fraction*(end-start)):start
   }else scrollAnchor.current=readStart
  }
  setReaderMode(next)
 }
 const windowEnd=text?text.start+Array.from(text.text).length:readStart
 const previousWindow=()=>{
  const previous=windows.at(-1)
  setReadStart(previous??Math.max(reading!.start,readStart-4000))
  setWindows(stack=>stack.slice(0,-1))
 }
 const warnings=preview?.diagnostics?.length?preview.diagnostics:preview?.warnings.map(message=>({message,pages:[] as number[]}))||[]
 const noteHints=(['note_reference','note_body'] as const).flatMap(kind=>{
  const affected=preview?.note_risks?.filter(r=>r.kind===kind&&chosen.has(r.section_id))||[]
  const markers=kind==='note_reference'
  const amount=affected.reduce((sum,r)=>sum+(markers?r.count:r.chars),0)
  if(amount<(markers?5:500))return []
  return [{kind,offset:affected[0].offset,message:t(markers?'document.unresolvedMarkers':'document.unresolvedNotes')}]
 })
 const summary=useMemo(()=>preview?segmentationSummary(preview):undefined,[preview])
 return <section className="document-input" aria-label={t('document.workspace')}>
  <header className="document-source">
   <div><h2>{record?.name||t('document.upload')}</h2>{record?<p>{t(`document.importStates.${record.state}`)}{preview?` · ${t('document.chars',{count:preview.total_chars})}`:''}</p>:<p>{t('document.limits',{formats:capability.formats.join(', ').toUpperCase(),mb:Math.floor(capability.max_upload_bytes/1048576)})}</p>}</div>
   <div className="document-source-actions">
    <label className="document-upload button">{t('document.upload')}<input type="file" accept={capability.formats.map(f=>'.'+f).join(',')} disabled={busy} onChange={event=>{const file=event.target.files?.[0];event.target.value='';if(file)void upload(file)}}/></label>
    <button type="button" disabled={busy} onClick={()=>setLibrary(true)}>{t('document.library')}</button>
    {id?<button type="button" disabled={busy} onClick={forget}>{t('document.clearSelection')}</button>:null}
   </div>
  </header>
  {duplicate?<Modal title={t('document.duplicateTitle')} closeLabel={t('document.cancelUpload')} onClose={()=>{if(!busy)setDuplicate(undefined)}}>
   <p>{duplicate.name}</p>
   {duplicate.error?<p>{duplicate.error}</p>:null}
   <button type="button" disabled={busy} onClick={()=>void resolveDuplicate(false)}>{t(duplicate.state==='ready'?'document.useExisting':'document.viewExisting')}</button>
   {!duplicate.replacement_required&&['ready','failed'].includes(duplicate.state)?<button type="button" disabled={busy} onClick={()=>void resolveDuplicate(true)}>{t('document.narration.reanalyze')}</button>:null}
  </Modal>:null}
  {library?<Modal title={t('document.library')} closeLabel={t('common.dialog.closeNamed',{title:t('document.library')})} onClose={()=>{if(!libraryBusy)setLibrary(false)}}><DocumentLibrary revision={libraryRevision} currentImportId={id} onBusyChange={setLibraryBusy} onSelect={item=>{if(busy||libraryBusy||item.id===id)return;epoch.current++;setUploadError('');pendingFile.current=undefined;setPreview(undefined);setRecord(undefined);setSelected([]);reanalysisKey.current=undefined;saved.current={importId:item.id};setId(item.id);setRetry(v=>v+1);setPage(0);setReading(undefined);setLibrary(false)}} onDeleted={removed=>{if(removed===id)forget()}}/></Modal>:null}
  {busy&&!narrationDialog&&!splitOpen?<p role="status">{t('common.states.processing')}{progress?.percent!==undefined?` · ${progress.percent}%`:''}{progress&&pendingFile.current?<button type="button" onClick={()=>uploadController.current?.abort()}>{t('document.cancelUpload')}</button>:null}</p>:null}
  {uploadError?<div className="document-error" role="alert"><p>{uploadError}</p><button type="button" disabled={busy} onClick={()=>{if(pendingFile.current)void upload(pendingFile.current)}}>{t('document.retry')}</button><button type="button" disabled={busy} onClick={()=>{setUploadError('');pendingFile.current=undefined}}>{t('document.dismissUploadError')}</button></div>:null}
  {error&&!narrationDialog&&!splitOpen?<div className="document-error" role="alert"><p>{error}</p>{record?.replacement_required?null:<button type="button" disabled={busy} onClick={()=>void retryFailed()}>{t('document.retry')}</button>}<button type="button" disabled={busy} onClick={()=>setLibrary(true)}>{t('document.library')}</button></div>:null}
  {id&&!record&&!error?<p role="status">{t('document.loading')}</p>:null}
  {record?.state==='queued'||record?.state==='running'?<p role="status">{t('document.parsing')}</p>:null}
  {record?.state==='ready'?<section className="document-segmentation">
   <button type="button" className="document-split-toggle" aria-haspopup="dialog" onClick={()=>{setMode(preview?.segmentation_mode||mode);setTarget(preview?.target_section_chars||target);setSplitOpen(true)}}>{t('document.adjust')} · {t(preview?.segmentation_mode==='length'?'document.length':'document.auto')}</button>
   {preview&&(preview.analysis_required||preview.narration_options)?<button type="button" aria-haspopup="dialog" onClick={()=>setNarrationDialog(true)}>{t(preview.analysis_required?'document.narration.enable':'document.narration.settings')}{preview.narration_options?' · '+(preview.narration_options.skip_enabled&&preview.narration_options.skip_kinds.length?t('document.narration.rules',{count:preview.narration_options.skip_kinds.length}):preview.has_technical_ranges&&preview.narration_options.skip_enabled?t('document.narration.technicalOnly'):t('document.narration.keep')):''}</button>:null}
   <Modal title={t('document.adjust')} open={splitOpen} closeLabel={t('common.dialog.closeNamed',{title:t('document.adjust')})} onClose={()=>setSplitOpen(false)}>
   {summary?<p className="document-split-summary" role="status">{t(`document.segmentationSummary.${summary}`,{count:preview!.target_section_chars})}</p>:null}
   <div id="document-split-controls">
    <div className="document-controls"><label>{t('document.section')}<select value={mode} disabled={busy} onChange={e=>setMode(e.target.value as 'auto'|'length')}><option value="auto">{t('document.auto')}</option><option value="length">{t('document.length')}</option></select></label><label>{t(mode==='auto'?'document.backupTarget':'document.target')}<input type="number" disabled={busy} aria-describedby="document-split-help" min={capability.min_target_section_chars} max={capability.max_target_section_chars} value={target} onChange={e=>setTarget(Number(e.target.value))}/></label><button type="button" disabled={busy||!Number.isFinite(target)||target<capability.min_target_section_chars||target>capability.max_target_section_chars} onClick={()=>void split()}>{t('document.apply')}</button></div>
    <p id="document-split-help">{t(mode==='auto'?'document.structureHelp':'document.lengthHelp')}</p>
    <small>{t('document.resetNotice')}</small>
   </div>
   {error&&splitOpen?<p role="alert">{error}</p>:null}
   </Modal>
  </section>:null}
  {record?.metadata.reanalysis_error&&record.state==='ready'&&!narrationDialog?<p role="alert">{record.metadata.reanalysis_error}</p>:null}
  {preview?<>
   {preview.extraction_version!=null?<p className="document-analysis-version">{t(preview.analysis_stale?'document.oldExtraction':'document.extractionVersion',{version:preview.extraction_version})}</p>:null}
   {warnings.length+noteHints.length>0?<details className="document-warnings">
    <summary>{t('document.warnings',{count:warnings.length+noteHints.length})}</summary>
    <ul>
     {noteHints.map(hint=><li key={hint.kind}>{hint.message} <button type="button" onClick={()=>openLocation(hint.offset)}>{t('document.showExample')}</button></li>)}
     {warnings.map(group=><li key={group.message}>{group.message}{group.pages.length?<details><summary>{t('document.pagesAffected',{count:group.pages.length})}</summary><div className="document-warning-pages">{group.pages.map(number=><button key={number} type="button" onClick={()=>void locate('page',String(number))}>{t('document.sourcePage',{number})}</button>)}</div></details>:null}</li>)}
    </ul>
   </details>:null}
   {review?<div className="document-selection-review" role="status">{t('document.selectionReview')} <button type="button" id="document-confirm-selection" disabled={!selected.length} onClick={()=>setReview(false)}>{t('document.confirmSelection')}</button></div>:null}
   <div className="document-selection-bar"><label className="document-select-all"><input ref={allInput} type="checkbox" checked={selected.length>0&&selected.length===preview.sections.filter(s=>s.speakable!==false).length} disabled={busy||!preview.sections.some(s=>s.speakable!==false)} onChange={e=>{
    setSelected(e.target.checked?preview.sections.filter(s=>s.speakable!==false).map(s=>s.id):[])
    setReview(false)
   }}/>{t('document.all')}</label><p role="status">{t(spokenChars==null?'document.selected':'document.selectionSpoken',{count:selected.length,chars:selectedChars,spoken:spokenChars})}</p></div>
   <ol ref={listRef} className="document-sections" start={page*pageSize+1}>{preview.sections.slice(page*pageSize,page*pageSize+pageSize).map(section=><li key={section.id}><label><input type="checkbox" checked={chosen.has(section.id)} disabled={busy||section.speakable===false} onChange={e=>setSelected(ids=>e.target.checked?[...ids,section.id]:ids.filter(id=>id!==section.id))}/><span><b>{section.index}. {section.title}</b>{section.speakable===false?<small>{t('document.narration.empty')}</small>:null}<small className={section.basis==='forced'?'document-forced':undefined}>{section.page_start!=null?<>{t('document.pageRange',{start:section.page_start,end:section.page_end??section.page_start})} · </>:null}{t('document.chars',{count:section.char_count})} · {t(`document.sectionKind.${sectionKind(section.basis)}`)} · {sectionKind(section.basis)==='unknown'?section.basis:t(`document.basis.${section.basis}` as 'document.basis.heading')}</small></span></label><button type="button" onClick={()=>readSection(section)}>{t('document.preview')}</button></li>)}</ol>
   <div className="document-pagination"><button type="button" disabled={!page} onClick={()=>setPage(p=>p-1)}>{t('document.previous')}</button><span>{t('document.page',{current:page+1,total:pages})}</span><button type="button" disabled={page+1>=pages} onClick={()=>setPage(p=>p+1)}>{t('document.next')}</button></div>
   {reading?<Modal title={reading.title} closeLabel={t('document.closeReader')} onClose={()=>setReading(undefined)}><section className="document-text-preview">
    {noteOrigin||preview.sections.length>1?<div className="document-reader-navigation">{noteOrigin?<button type="button" onClick={returnToCitation}>{t('document.backToCitation')}</button>:<button type="button" disabled={readingIndex<=0} onClick={()=>readSection(preview.sections[readingIndex-1])}>{t('document.previousSection')}</button>}<span>{t('document.readerSection',{current:readingIndex+1,total:preview.sections.length})}</span><button type="button" disabled={readingIndex+1>=preview.sections.length} onClick={()=>readSection(preview.sections[readingIndex+1])}>{t('document.nextSection')}</button></div>:null}
    <div className="document-reader-mode" role="tablist" aria-label={t('document.readerMode')} onKeyDown={handleTabKeys}>
     {(['original','flow'] as const).map(mode=><button key={mode} type="button" role="tab" id={`${readerId}-${mode}`} aria-selected={readerMode===mode} aria-controls={`${readerId}-panel`} tabIndex={readerMode===mode?0:-1} onClick={()=>switchReader(mode)}>{t(mode==='original'?'document.originalLines':'document.continuousReading')}</button>)}
     <button className="document-locate-toggle" type="button" aria-expanded={locating} onClick={()=>setLocating(v=>!v)}>{t('document.locate')}</button>
    </div>
    {locating?<div className="document-locator">
     <form onSubmit={e=>{e.preventDefault();void locate()}}>
      <select aria-label={t('document.locate')} value={locateKind} onChange={e=>setLocateKind(e.target.value)}>
       <option value="text">{t('document.locateText')}</option><option value="heading">{t('document.locateTitle')}</option>
       {preview.sections.some(s=>s.page_start!=null)?<option value="page">{t('document.locatePage')}</option>:null}
      </select>
      <input type="search" value={locateQuery} maxLength={100} aria-label={t('document.locateQuery')} onChange={e=>setLocateQuery(e.target.value)}/>
      <button type="submit" disabled={!locateQuery.trim()}>{t('document.search')}</button>
     </form>
     {locateError?<p role="alert">{locateError}</p>:null}
     {locations?.length?<ol>{locations.map((location,index)=><li key={index}><button type="button" onClick={()=>openLocation(location.offset)}>{location.page?t('document.sourcePage',{number:location.page})+' · ':''}{location.label}</button></li>)}</ol>:locations?<p role="status">{t('document.noLocations')}</p>:null}
    </div>:null}
    <div className="document-reader-body" ref={readerText} tabIndex={0} role="tabpanel" id={`${readerId}-panel`} aria-labelledby={`${readerId}-${readerMode}`}>
    {textError?<p role="alert">{textError}<button type="button" onClick={()=>setTextRetry(v=>v+1)}>{t('document.retry')}</button></p>:text===undefined?<p role="status">{t('document.loading')}</p>:<DocumentReaderText onNote={openNote} data={text} flow={readerMode==='flow'} options={preview.narration_options}/>}
    </div>
    {reading.end-reading.start>4000||readStart>reading.start?<div className="document-reader-navigation"><button type="button" disabled={!text||readStart<=reading.start} onClick={previousWindow}>{t('document.previous')}</button><span>{text?.pages?.length?t('document.pageRange',{start:text.pages[0].number,end:text.pages.at(-1)!.number}):t('document.windowOffset',{start:readStart+1,end:windowEnd})}</span><button type="button" disabled={!text||windowEnd>=reading.end||windowEnd<=readStart} onClick={()=>{setWindows(stack=>[...stack,readStart]);setReadStart(windowEnd)}}>{t('document.next')}</button></div>:null}
   </section></Modal>:null}
   {narrationDialog?<Modal className="document-narration-dialog" title={t('document.narration.settings')} closeLabel={t('common.dialog.closeNamed',{title:t('document.narration.settings')})} onClose={()=>setNarrationDialog(false)}>
    <p>{t('document.narration.scope')}</p>
    {narration?<DocumentNarrationControls technical={preview.has_technical_ranges} options={narration} counts={preview.annotation_counts} disabled={busy} onChange={next=>void changeNarration(next)}/>:<p>{t('document.narration.analysisRequired')}</p>}
    {busy?<p role="status">{t('common.states.processing')}</p>:null}
    {error?<p role="alert">{error} <button type="button" disabled={busy} onClick={()=>void retryFailed()}>{t('document.retry')}</button></p>:null}
    <footer className="document-reanalysis"><button type="button" disabled={busy} onClick={()=>void reanalyze()}>{t('document.narration.reanalyze')}</button>
    {record?.metadata.reanalysis_error?<p role="alert">{record.metadata.reanalysis_error}</p>:null}
    </footer>
   </Modal>:null}
  </>:null}
 </section>
}
