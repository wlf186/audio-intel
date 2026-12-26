import {useId,useState,type ReactNode} from 'react'
import {createPortal} from 'react-dom'
import {useTranslation} from 'react-i18next'
import {formatTime} from '../lib/api'
import type {DocumentResult} from '../lib/types'
import {Modal} from './Modal'
import {SettingToggleRow} from './SettingToggleRow'

type Sections=DocumentResult['sections']
export type BookSelection={sections:Sections;includeReadOnly:boolean}

export function BookSummary({selected,total}:{selected:Sections;total:number}){
 const {t}=useTranslation()
 const duration=selected.reduce((sum,section)=>sum+section.duration,0)
 return <>{t('document.downloadSummary',{selected:selected.length,total})}
  {Number.isFinite(duration)&&<>{' · '}<time>{formatTime(Math.round(duration),false)}</time></>}
 </>
}

type Props={
 sections:Sections
 selection?:BookSelection
 readOnlyCount?:number
 estimateStatus:ReactNode
 onApply:(selection?:BookSelection)=>void
 onClose:()=>void
}

export function BookSectionPicker({sections,selection,readOnlyCount,estimateStatus,onApply,onClose}:Props){
 const {t}=useTranslation()
 const toggleId=useId()
 const [query,setQuery]=useState('')
 const [ids,setIds]=useState(()=>new Set((selection?.sections??sections).map(section=>section.id)))
 const [includeReadOnly,setIncludeReadOnly]=useState(selection?.includeReadOnly??true)
 const search=query.trim().toLowerCase()
 const visible=search?sections.filter(section=>section.title.toLowerCase().includes(search)):sections
 const selected=sections.filter(section=>ids.has(section.id))
 function toggle(rows:Sections,checked:boolean){
  const next=new Set(ids)
  for(const {id} of rows){
   if(checked)next.add(id)
   else next.delete(id)
  }
  setIds(next)
 }
 function apply(){
  if(!selected.length)return
  if(selection&&selection.includeReadOnly===includeReadOnly&&selection.sections.length===selected.length
    &&selection.sections.every(section=>ids.has(section.id))){
   onClose()
   return
  }
  onApply(selected.length===sections.length&&includeReadOnly?undefined:{sections:selected,includeReadOnly})
 }
 return createPortal(<Modal title={t('document.downloadSelection')} closeLabel={t('common.actions.close')}
  className="book-picker" focusTitle onClose={onClose}>
  <p>{t('document.downloadScope')}</p>
  <div className="book-filter">
   <input type="search" value={query} onChange={event=>setQuery(event.target.value)}
    aria-label={t('document.searchSections')} placeholder={t('document.searchSections')}/>
   <button className="button" disabled={!visible.length} onClick={()=>toggle(visible,true)}>{t(search?'document.selectMatches':'document.selectAll')}</button>
   <button className="button" disabled={!visible.length} onClick={()=>toggle(visible,false)}>{t(search?'document.clearMatches':'document.clearAll')}</button>
  </div>
  <div className="book-choices">
   {visible.map(section=><label key={section.id}>
    <input type="checkbox" checked={ids.has(section.id)} onChange={event=>toggle([section],event.target.checked)}/>
    <span>{t('document.sectionOption',{position:section.index,title:section.title})}</span>
    {Number.isFinite(section.duration)&&<time>{formatTime(Math.round(section.duration),false)}</time>}
   </label>)}
   {!visible.length&&<p role="status">{t('document.noMatchingSections')}</p>}
  </div>
  {readOnlyCount==null?estimateStatus:readOnlyCount>0&&<SettingToggleRow id={toggleId} label={t('document.includeReferences')}
    description={t('document.referencesHelp',{total:readOnlyCount})} checked={includeReadOnly} onChange={setIncludeReadOnly}/>}
  <div className="book-apply">
   <div role="status">{selected.length?<BookSummary selected={selected} total={sections.length}/>:t('document.needAudioSection')}</div>
   <button className="button" onClick={onClose}>{t('common.actions.cancel')}</button>
   <button className="primary" disabled={!selected.length} onClick={apply}>{t('document.applySelection')}</button>
  </div>
 </Modal>,document.body)
}
