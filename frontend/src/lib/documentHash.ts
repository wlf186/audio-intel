export function documentHash(file: File, signal: AbortSignal): Promise<string> {
  return new Promise((resolve, reject) => {
    const worker = new Worker(VIDEO_HASH_WORKER_URL, {type:'module'})
    const close = () => { worker.terminate(); signal.removeEventListener('abort', abort) }
    const abort = () => { close(); reject(new DOMException('Cancelled', 'AbortError')) }
    if (signal.aborted) { abort(); return }
    signal.addEventListener('abort', abort, {once:true})
    worker.onmessage = (event: MessageEvent<string>) => { close(); resolve(event.data) }
    worker.onerror = event => { close(); reject(new Error(event.message)) }
    worker.postMessage(file)
  })
}
