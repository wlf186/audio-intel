import {useEffect,useState} from 'react'
import {useTranslation} from 'react-i18next'
import {api} from '../lib/api'
import type {DocumentSectionPage} from '../lib/types'

export function DocumentCheckpoints({jobId,running}:{jobId:string;running:boolean}){
 const {t}=useTranslation()
 const [offset,setOffset]=useState(0)
 const [page,setPage]=useState<DocumentSectionPage>()
 const [error,setError]=useState('')
 const [refresh,setRefresh]=useState(0)
 const [chosen,setChosen]=useState('')
 useEffect(()=>{
  let current=true
  let timer:ReturnType<typeof setTimeout>
  setPage(undefined)
  setError('')
  async function load(){
   try{
    const result=await api.documentSections(jobId,offset,20)
    if(current){
     setPage(result)
     if(running)timer=setTimeout(load,5000)
    }
   }catch(cause){if(current)setError((cause as Error).message)}
  }
  void load()
  return ()=>{current=false;clearTimeout(timer)}
 },[jobId,running,offset,refresh])
 if(error)return <div role="alert">{error}<button onClick={()=>setRefresh(v=>v+1)}>{t('common.actions.retry')}</button></div>
 if(!page)return <p>{t('tts.results.loading')}</p>
 const entries=page.items.filter(s=>s.state==='complete')
 const section=entries.find(s=>s.id===chosen)||entries[0]
 const src=section?`/api/v1/jobs/${jobId}/document/sections/${section.id}/audio`:''
 return <div>
  {page.items.filter(s=>s.missing_chunks?.length).map(s=><p key={s.id}>{s.title} · {t('document.missingChunks')} {s.missing_chunks!.join(', ')}</p>)}
  {section&&<><label>{t('document.selectAudio')}<select value={section.id} onChange={e=>setChosen(e.target.value)}>{entries.map(s=><option key={s.id} value={s.id}>{s.position}. {s.title}</option>)}</select></label><audio controls preload="none" src={src} style={{maxWidth:'100%'}}/><a href={src} download>{section.title} · MP3</a></>}
  {page.total>20&&<div><button disabled={!offset} onClick={()=>setOffset(offset-20)}>←</button> {Math.floor(offset/20)+1} / {Math.ceil(page.total/20)} <button disabled={offset+20>=page.total} onClick={()=>setOffset(offset+20)}>→</button></div>}
 </div>
}
