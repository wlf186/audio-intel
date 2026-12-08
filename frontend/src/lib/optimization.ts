export type GuideOptions={max_llm_calls?:number;profile_id?:string;expected_service?:{base_url:string;model:string}}

export type OptimizationConfiguration={profile_id?:string;token_usage_mode?:'automatic'|'include_usage'|'unavailable'|null;max_output_tokens?:number;protocol?:'openai_chat_completions';has_api_key?:boolean;extra_body?:Record<string,unknown>;structured_output_mode?:'json_schema'|'json_object'|'prompt'|null;base_url:string;use_proxy:boolean;model:string;enabled:boolean;context_length?:number;model_context_length?:number;observed_context_length?:number|null;verified_at?:string;verification_token?:string}
export const optimizationSettingsPath='/api/v1/settings/external-models'

export function needsServiceNotice(address:string):boolean{
 try{
  const url=new URL(address.trim())
  if(!['http:','https:'].includes(url.protocol)||url.username||url.password||url.search||url.hash)return false
  const host=url.hostname.toLowerCase().replace(/\.$/,'')
  return !(host==='localhost'||host==='[::1]'||/^127\.\d+\.\d+\.\d+$/.test(host))
 }catch{return false}
}
