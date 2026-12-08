import {useEffect,useRef,useState} from 'react'
import {createIdempotencyKey,request} from '../lib/api'

export type GuideSection={anchor:string;start:number;title:string;summary:string}
type GuideStatus={enabled:boolean;state:'idle'|'queued'|'running'|'ready'|'failed';guide:{id:string;sections:GuideSection[]}|null;error:string|null}

export function useTranscriptGuide(jobId:string|undefined,revision?:string){
 const [resource,setResource]=useState<{key:string;status?:GuideStatus;error?:string}>()
 const [attempt,setAttempt]=useState(0)
 const [posting,setPosting]=useState('')
 const key=jobId+'@'+revision
 const activeKey=useRef(key)
 useEffect(()=>{activeKey.current=key;return ()=>{activeKey.current=''}},[key])
 const path='/api/v1/jobs/'+jobId+'/transcript-guide'
 useEffect(()=>{
  if(!jobId)return
  const controller=new AbortController()
  let timer:ReturnType<typeof setTimeout>
  async function read(){
   try{
    const status=await request<GuideStatus>(path,{signal:controller.signal})
    if(controller.signal.aborted)return
    setResource({key,status})
    if(status.state==='queued'||status.state==='running')timer=setTimeout(read,1500)
   }catch(error){if(!controller.signal.aborted)setResource({key,error:(error as Error).message})}
  }
  void read()
  return ()=>{controller.abort();clearTimeout(timer)}
 },[jobId,path,key,attempt])
 const current=resource?.key===key?resource:undefined
 async function generate(){
  setPosting(key)
  try{
   const status=await request<GuideStatus>(path,{method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':createIdempotencyKey()},body:'{}'})
   if(activeKey.current===key){setResource({key,status});setAttempt(n=>n+1)}
  }catch(error){if(activeKey.current===key)setResource({key,status:current?.status,error:(error as Error).message})}
  finally{setPosting(posted=>posted===key?'':posted)}
 }
 return {status:current?.status,error:current?.error||current?.status?.error,busy:posting===key||['queued','running'].includes(current?.status?.state??''),generate,reload:()=>setAttempt(n=>n+1)}
}
