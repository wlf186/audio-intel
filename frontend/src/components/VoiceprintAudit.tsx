import {useState} from 'react'
import {useTranslation} from 'react-i18next'
import type {Job,VoiceprintGroup,VoiceprintPerson} from '../lib/types'
import {voiceprintPersonLabel} from '../lib/presentation'
import {groupLabel,ungroupedId} from './VoiceprintGroups'
import {Modal} from './Modal'

export function VoiceprintPreview({people,groups,scope,version}:{
 people:VoiceprintPerson[]; groups:VoiceprintGroup[]; scope:VoiceprintGroup[]; version?:number
}){
 const {t}=useTranslation()
 const [query,setQuery]=useState('')
 const ids=new Set(scope.map(g=>g.id))
 const labels=new Map(groups.map(g=>[g.id,groupLabel(g,t('voiceprintGroups.ungrouped'))]))
 const included=(p:VoiceprintPerson)=>ids.has(p.group_id??ungroupedId)
 const selected=people.filter(included)
 const samples=selected.flatMap(p=>p.samples)
 const cachedPeople=selected.filter(p=>p.samples.some(s=>s.matching_status==='usable')).length
 const usable=samples.filter(s=>s.matching_status==='usable').length
 const pending=samples.filter(s=>!s.matching_status||s.matching_status==='unknown').length
 const excluded=selected.flatMap<{person:string;sample?:string;reason:string}>(p=>p.samples.length?p.samples.flatMap(s=>
   s.matching_status&&!['usable','unknown'].includes(s.matching_status)?[{person:voiceprintPersonLabel(p),sample:s.name,reason:s.matching_status}]:[]
 ):[{person:voiceprintPersonLabel(p),sample:'',reason:'empty'}])
 const key=query.trim().toLocaleLowerCase()
 const matches=key?people.filter(p=>voiceprintPersonLabel(p).toLocaleLowerCase().includes(key)):[]
 return <section className="voiceprint-audit">
  <strong>{t('audit.scope',{people:selected.length,total:samples.length})}</strong>
  <p>{t('audit.estimate',{cachedPeople,usable,pending,excluded:samples.length-usable-pending})}</p>
  {excluded.length>0&&<details><summary>{t('audit.exclusions')}</summary><ul>{excluded.slice(0,100).map((row,i)=>
   <li key={i}>{row.person} {row.sample} · {t(reasonKey(row.reason))}</li>)}</ul>
   {excluded.length>100&&t('audit.limit')}</details>}
  <label>{t('audit.search')}<input type="search" value={query} onChange={e=>setQuery(e.target.value)}/></label>
  {key&&<ul>{matches.length?matches.slice(0,100).map(p=><li key={p.id}>
   {voiceprintPersonLabel(p)} · {labels.get(p.group_id??ungroupedId)??t('audit.unknown')} · {t(included(p)?'audit.in':'audit.out')}
   {included(p)&&<div>{p.samples.length?p.samples.map(s=><div key={s.id}>{s.name} {t(`audit.${s.matching_status??'unknown'}`)}</div>):t('audit.empty')}</div>}
  </li>):<li>{t('audit.none')}</li>}{matches.length>100&&<li>{t('audit.limit')}</li>}</ul>}
 </section>
}

export function VoiceprintAudit({job,onClose}:{job:Job;onClose:()=>void}){
 const {t}=useTranslation()
 const info=job.result?.voiceprint_library
 if(!info)return null
 const groups=job.request?.voiceprint_groups
 const people=job.request?.voiceprint_person_ids
 const coverage=info.coverage
 const missing=t('audit.missing')
 const fallback=info.status==='empty_audio'?t('audit.silent'):info.status==='degraded'?t('audit.degraded'):info.indexed_samples===0?t('audit.noIndex'):missing
 const reasons=Object.entries(coverage?.reason_counts??{})
 return <Modal title={t('audit.title')} closeLabel={t('common.actions.done')} onClose={onClose}>
  <section className="voiceprint-audit">
   <strong>{t('audit.groups')} · {Array.isArray(groups)?groups.map(g=>g.id===ungroupedId?t('voiceprintGroups.ungrouped'):g.name).join('、')||'—':missing}</strong>
   <p>{t('audit.scope',{people:info.selected_people??(Array.isArray(people)?people.length:missing),total:coverage?.total_samples??missing})} {info.version&&`V${info.version}`}</p>
   <p>{t('audit.actual',{people:coverage?.indexed_people??missing,total:info.indexed_samples??missing})}</p>
   {!!info.missing_person_ids?.length&&<p>{t('audit.deleted',{count:info.missing_person_ids.length})}</p>}
   {!coverage&&<p>{t('audit.partial',{skipped:info.skipped_samples??missing})}</p>}
   {coverage&&reasons.length>0&&<details><summary>{t('audit.exclusions')}</summary>
    <p>{reasons.map(([reason,n])=>`${t(reasonKey(reason))} × ${n}`).join(' · ')}</p>
    <ul>{coverage.excluded.map((row,i)=><li key={i}>{row.person} {row.note} {row.sample} · {t(reasonKey(row.reason))}</li>)}</ul>
    {reasons.reduce((sum,[,n])=>sum+n,0)>coverage.excluded.length&&t('audit.limit')}
   </details>}
   <strong>{t('audit.decisions')}</strong>
   <ul>{Array.from(new Map(job.result?.segments?.filter(s=>s.voiceprint_match).map(s=>[s.voiceprint_match!.person_id,s.speaker_label])),([id,label])=><li key={id}>{label} · {t('audit.matched')}</li>)}
   {job.result?.speakers?.filter(s=>!job.result?.segments?.length||job.result.segments.some(row=>row.text.trim()&&!row.voiceprint_match&&row.speaker===s.id)).map(s=><li key={s.id}>{s.label} · {s.verification?t(`verification.reason.${s.verification.reason}`):s.voiceprint_match&&s.label_source!=='manual'?t('audit.matched'):info.status==='matched'?t('audit.unmatched'):fallback}</li>)}</ul>
  </section>
 </Modal>
}

function reasonKey(reason:string){
 switch(reason){
  case 'empty':case 'duration':case 'speech':case 'embedding':case 'unavailable':return `audit.${reason}` as const
  default:return 'audit.unknown'
 }
}
