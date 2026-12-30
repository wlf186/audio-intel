import type {JobResult,Segment,Speaker,VideoParagraph} from './types'

export function displayId(segment:Segment){
 const person=segment.voiceprint_match?.person_id
 return person?'person:'+person:segment.speaker
}

export function displaySpeaker(result:JobResult|undefined,segment:Segment):Speaker|undefined{
 const match=segment.voiceprint_match
 return match?{id:displayId(segment),name:match.name,note:match.note,label:segment.speaker_label,label_source:'voiceprint',voiceprint_match:match}
  :result?.speakers?.find(s=>s.id===segment.speaker)
}

export function speakerOptions(result?:JobResult){
 const labels=new Map<string,string>()
 for(const s of result?.segments||[])if(s.text.trim())labels.set(displayId(s),s.speaker_label)
 const counts=new Map<string,number>()
 for(const label of labels.values())counts.set(label,(counts.get(label)||0)+1)
 return Array.from(labels,([id,label])=>({id,label:counts.get(label)!>1?label+' · '+id.slice(-8):label}))
}

export function matchesSpeaker(segment:Segment,filter:string){
 return filter==='all'||displayId(segment)===filter
}

export function paragraphFilter(segments:Segment[]|undefined,filter:string){
 const byId=new Map(segments?.map(s=>[s.id,s]))
 return (p:VideoParagraph):VideoParagraph[]=>{
  const rows=p.segment_ids.map(id=>byId.get(id)).filter((s):s is Segment=>!!s)
  if(!rows.length)return filter==='all'||p.speaker===filter?[p]:[]
  const first=rows[0]
  if(rows.every(s=>displayId(s)===displayId(first))){
   if(!matchesSpeaker(first,filter))return []
   return p.speaker_label===first.speaker_label?[p]:[{...p,speaker_label:first.speaker_label}]
  }
  return rows.filter(s=>matchesSpeaker(s,filter)).map(s=>({speaker:s.speaker,speaker_label:s.speaker_label,start:s.start,end:s.end,text:s.text,segment_ids:[s.id]}))
 }
}
