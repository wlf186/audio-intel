import type {DocumentPreview, DocumentSection, DocumentSelection} from './types'

export type DocumentDraft = Partial<DocumentSelection> & {
 version?: number
 review?: boolean
 fingerprints?: string[]
 allSpeakable?: boolean
 reanalyzing?: boolean
}

export type DocumentInputState =
 | {selection: DocumentSelection; reason?: never}
 | {selection?: never; reason: 'chooseDocument'|'reanalyzing'|'loadingPreviewSections'|'chooseSections'|'noSpeakable'|'checkSelection'|'previewFailed'|'processingDocument'}

function uniqueHashes(sections: DocumentSection[]) {
 const counts=new Map<string,number>()
 for(const {content_hash:hash} of sections){
  if(hash)counts.set(hash,(counts.get(hash)||0)+1)
 }
 return new Set([...counts].filter(([,count])=>count===1).map(([hash])=>hash))
}

export function selectionDraft(preview:DocumentPreview, chosen:Set<string>){
 const unique=uniqueHashes(preview.sections)
 const available=preview.sections.filter(section=>section.speakable!==false)
 return {
  allSpeakable:available.length>0&&available.every(section=>chosen.has(section.id)),
  fingerprints:available.flatMap(({id,content_hash:hash})=>chosen.has(id)&&hash&&unique.has(hash)?[hash]:[])
 }
}

export function restoreSelection(previous:DocumentDraft, preview:DocumentPreview){
 const available=preview.sections.filter(s=>s.speakable!==false)
 const ids=previous.section_ids
 if(!ids||(previous.allSpeakable&&!previous.review)){
  return {ids:available.map(s=>s.id),review:false}
 }
 if(!ids.length)return {ids:[],review:false}
 const selected=new Set(ids)
 let matches:DocumentSection[]
 if(previous.preview_revision===preview.preview_revision||!previous.preview_revision){
  matches=available.filter(s=>selected.has(s.id))
 }else{
  const unique=uniqueHashes(preview.sections)
  const hashes=new Set(previous.fingerprints)
  matches=available.filter(({content_hash:hash})=>hash&&unique.has(hash)&&hashes.has(hash))
 }
 // Version 3 required confirmation even for an unchanged full selection.
 const legacyFull=previous.version===3&&previous.preview_revision===preview.preview_revision&&matches.length===available.length
 return {
  ids:matches.map(s=>s.id),
  review:matches.length>0&&((!!previous.review&&!legacyFull)||matches.length!==ids.length)
 }
}
