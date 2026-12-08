import {createContext,useContext,useEffect,useState,type ReactNode} from 'react'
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
 return <ReadingContext.Provider value={{navigationTools:desktop?tools:null}}>
  <div className="reading-workspace">
   <div className="reading-workspace-tools">
    {sections?.length?<button className="button" onClick={()=>setDirectory(true)}>{t('reading.directory')}</button>:null}
    <div className="optimization-filter-row">{filterTools}</div>
    <div className="reading-reader-tools" ref={setTools}/>
    {notices?<details className="reader-options"><summary>{t('reading.mediaStatus')}</summary><div className="optimization-summary">{notices}</div></details>:null}
   </div>
   <div className="reading-content">{children}</div>
   {directory&&sections?<Modal className="reading-directory-modal" title={t('reading.directory')} closeLabel={t('common.actions.close')} onClose={()=>setDirectory(false)}>
    <nav>{sections.map(section=><button className="button" key={section.anchor} onClick={()=>{setDirectory(false);onSeek(section.start)}}>{formatTime(section.start,false)} · {section.title}</button>)}</nav>
   </Modal>:null}
  </div>
 </ReadingContext.Provider>
}
