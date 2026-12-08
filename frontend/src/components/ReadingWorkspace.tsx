import {createContext,useContext,useEffect,useRef,useState,type ReactNode} from 'react'
import {useTranslation} from 'react-i18next'
import {formatTime} from '../lib/api'
import type {Segment} from '../lib/types'
import type {GuideSection} from '../hooks/useTranscriptGuide'
import {Modal} from './Modal'
import './reading-workspace.css'

const ReadingContext=createContext<{navigationTools:HTMLElement|null}>({navigationTools:null})
export const useReadingWorkspace=()=>useContext(ReadingContext)

export function OrderedAudio({segments,render}:{segments:Segment[];render:(segment:Segment)=>ReactNode}){
 return <>{segments.map(segment=><div key={segment.id}>{render(segment)}</div>)}</>
}

export function ReadingWorkspace({sections,onSeek,notices,filterTools,children}:{
 sections?:GuideSection[];onSeek:(time:number)=>void;notices?:ReactNode;filterTools?:ReactNode;children:ReactNode
}){
 const {t}=useTranslation()
 const [directory,setDirectory]=useState(false)
 const [tools,setTools]=useState<HTMLElement|null>(null)
 const [desktop,setDesktop]=useState(()=>matchMedia('(min-width:1024px) and (min-height:651px)').matches)
 useEffect(()=>{
  const media=matchMedia('(min-width:1024px) and (min-height:651px)')
  const update=()=>setDesktop(media.matches)
  media.addEventListener('change',update)
  return ()=>media.removeEventListener('change',update)
 },[])
 const workspace=useRef<HTMLDivElement>(null)
 const [wide,setWide]=useState(false)
 const [current,setCurrent]=useState(0)
 const [expanded,setExpanded]=useState<string>()
 useEffect(()=>{
  const el=workspace.current
  if(!el)return
  const measure=()=>setWide(el.clientWidth>=900)
  measure()
  const observer=new ResizeObserver(measure);observer.observe(el)
  return ()=>observer.disconnect()
 },[])
 const sidebar=wide&&Boolean(sections?.length)
 useEffect(()=>{
  const el=workspace.current
  if(!el||!sections?.length)return
  const update=()=>{
   const root=el.querySelector('.reading-content')
   if(!root)return
   const edge=root.getBoundingClientRect().top+48
   let time=0
   for(const node of root.querySelectorAll<HTMLElement>('[data-reader-time]')){
    if(node.getBoundingClientRect().top>edge)break
    time=Number(node.dataset.readerTime)
   }
   setCurrent(time)
  }
  el.addEventListener('scroll',update,true)
  return ()=>el.removeEventListener('scroll',update,true)
 },[sections])
 const active=sections?.filter(section=>section.start<=current).at(-1)??sections?.[0]
 function jump(section:GuideSection){
  setDirectory(false);setCurrent(section.start);onSeek(section.start)
 }
 const navigation=<nav aria-label={t('reading.directory')}>{sections?.map(chapter=>{
  const open=expanded===undefined?active===chapter:expanded===chapter.anchor
  const selected=active===chapter?chapter.children?.filter(child=>child.start<=current).at(-1):undefined
  return <div key={chapter.anchor}><div className="guide-nav-chapter"><button aria-current={active===chapter&&!selected?'location':undefined} onClick={()=>jump(chapter)}>{chapter.title}</button>
   {chapter.children?.length?<button aria-label={t('guide.subsections',{count:chapter.children.length})} aria-expanded={open} onClick={()=>setExpanded(open?'':chapter.anchor)}>{open?'▾':'▸'}</button>:null}</div>
   {open&&chapter.children?.map(child=><button className="guide-nav-child" key={child.anchor} aria-current={child===selected?'location':undefined} onClick={()=>jump(child)}>{child.title}<small>{formatTime(child.start,false)}</small></button>)}</div>
 })}</nav>
 return <ReadingContext.Provider value={{navigationTools:desktop?tools:null}}>
  <div className="reading-workspace" ref={workspace} data-sidebar={sidebar}>
   <div className="reading-workspace-tools">
    {sections?.length&&!sidebar?<button className="button" onClick={()=>setDirectory(true)}>{t('reading.directory')}</button>:null}
    <div className="optimization-filter-row">{filterTools}</div>
    <div className="reading-reader-tools" ref={setTools}/>
    {notices?<details className="reader-options"><summary>{t('reading.mediaStatus')}</summary><div className="optimization-summary">{notices}</div></details>:null}
   </div>
   {sidebar&&<aside className="reading-directory">{navigation}</aside>}
   <div className="reading-content">{children}</div>
   {directory&&sections?<Modal className="reading-directory-modal" title={t('reading.directory')} closeLabel={t('common.actions.close')} onClose={()=>setDirectory(false)}>
    {navigation}
   </Modal>:null}
  </div>
 </ReadingContext.Provider>
}
