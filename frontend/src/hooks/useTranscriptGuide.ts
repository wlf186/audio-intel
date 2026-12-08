import {useEffect,useRef,useState} from 'react'
import type {Profile} from '../components/OptimizationProfiles'
import {createIdempotencyKey,request} from '../lib/api'

export type GuideSection={method?:string;reason?:string;anchor:string;start:number;title:string;summary:string;children?:GuideSection[]}
export type Activity={elapsed:number|null;run_id:string;phase:string;state:string;used:number;call_limit:number;estimate:number;done:number;total:number;repairs:number;failed_calls:number;input_tokens:number|null;output_tokens:number|null;input_recorded:number;output_recorded:number;call_seconds:number|null}
type GuideStatus={activity?:Activity;model?:string;profile_id?:string;error_code?:string;enabled:boolean;state:'idle'|'queued'|'running'|'paused'|'ready'|'failed';guide:{id:string;quality?:{invalid_nodes?:number;repaired_ranges?:number;last_issue?:string;merge_issue?:string};usage?:Activity;model?:string;sections:GuideSection[]}|null;error:string|null}

export function useTranscriptGuide(jobId:string|undefined,revision?:string){
 const [resource,setResource]=useState<{key:string;status?:GuideStatus;error?:string;reloading?:boolean}>()
 const [attempt,setAttempt]=useState(0)
 const [posting,setPosting]=useState('')
 const receipt=useRef<{signature:string;id:string}>(undefined)
 const submitting=useRef(false)
 const key=jobId+'@'+revision
 const activeKey=useRef(key)
 useEffect(()=>{activeKey.current=key;return ()=>{activeKey.current=''}},[key])
 const path='/api/v1/jobs/'+jobId+'/transcript-guide'
 useEffect(()=>{
  if(!jobId)return
  const controller=new AbortController()
  let timer:ReturnType<typeof setTimeout>
  async function poll(){
   try{
    const activity=await request<Activity|null>(path+'/activity',{signal:controller.signal})
    if(controller.signal.aborted)return
    if(activity&&(activity.state==='running'||activity.state==='queued')){
     setResource(previous=>previous?.status?{key,status:{...previous.status,state:activity.state as 'running'|'queued',activity}}:previous)
     timer=setTimeout(poll,1500)
    }else await read()
   }catch{if(!controller.signal.aborted)void read()}
  }
  async function read(){
   try{
    const status=await request<GuideStatus>(path,{signal:controller.signal})
    if(controller.signal.aborted)return
    setResource({key,status})
    if(status.state==='queued'||status.state==='running')timer=setTimeout(poll,1500)
   }catch(error){if(!controller.signal.aborted)setResource(previous=>({key,status:previous?.key===key?previous.status:undefined,error:(error as Error).message}))}
  }
  void read()
  return ()=>{controller.abort();clearTimeout(timer)}
 },[jobId,path,key,attempt])
 const current=resource?.key===key?resource:undefined
 async function generate(profile:Profile,limit?:number){
  if(submitting.current)return false
  submitting.current=true
  setPosting(key)
  try{
   const body=JSON.stringify({max_llm_calls:limit,profile_id:profile.profile_id,expected_service:{base_url:profile.base_url,model:profile.model}})
   const signature=jobId+body
   if(receipt.current?.signature!==signature)receipt.current={signature,id:createIdempotencyKey()}
   const status=await request<GuideStatus>(path,{method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':receipt.current.id},body})
   if(activeKey.current===key){setResource({key,status});setAttempt(n=>n+1)}
   receipt.current=undefined
   return true
  }
  finally{submitting.current=false;setPosting(posted=>posted===key?'':posted)}
 }
 async function resume(run:string,limit:number,section?:{guide_id:string;anchor:string;level:number}){
  const body=JSON.stringify({run_id:run,max_llm_calls:limit,section})
  if(receipt.current?.signature!==body)receipt.current={signature:body,id:createIdempotencyKey()}
  await request(path+'/resume',{method:'POST',headers:{'Content-Type':'application/json','Idempotency-Key':receipt.current.id},body})
  receipt.current=undefined;setAttempt(n=>n+1)
 }
 function reload(){
  setResource(previous=>({key,status:previous?.key===key?previous.status:undefined,reloading:true}))
  setAttempt(n=>n+1)
 }
 return {path,resume,reload,reloading:current?.reloading,status:current?.status,error:current?.error,busy:posting===key||['queued','running'].includes(current?.status?.state??''),generate}
}
