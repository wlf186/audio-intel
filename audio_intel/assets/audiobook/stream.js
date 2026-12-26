// Read aligned Base64 slices from the embedded script without copying the whole book.
function embeddedAudio(node){
  const text=node.firstChild
  const single=text && !text.nextSibling
  const data=single?null:node.textContent
  const length=single?text.length:data.length
  function read(pos,size){
    const chunk=single?text.substringData(pos,size):data.slice(pos,pos+size)
    if(Uint8Array.fromBase64)return Uint8Array.fromBase64(chunk)
    const binary=atob(chunk), bytes=new Uint8Array(binary.length)
    for(let i=0;i<bytes.length;i++)bytes[i]=binary.charCodeAt(i)
    return bytes
  }
  return {length,read}
}

// For distant seeks, start one second early on a frame boundary. Only use this
// shortcut for the 24 kHz MPEG-2 mono CBR streams written by the book exporter.
function mp3Start(input,time,duration){
  // loadedmetadata can fire after just one 48 KiB append (~4 seconds
  // at 96 kbps). Keep the initial seek inside that buffer, otherwise
  // a browser can silently clamp it to the end of the first append.
  if(time<3)return {pos:0,skip:0}
  const head=input.read(0,16)
  let start=0
  if(head[0]===73 && head[1]===68 && head[2]===51){
    start=10+head.slice(6,10).reduce((n,b)=>n*128+b,0)
  }
  const pos=Math.floor(start/3)*4
  const frame=input.read(pos,64).subarray(start%3)
  const size=frame[2]===0xa4?288:frame[2]===0x44?96:0
  if(!size || frame[0]!==255 || frame[1]!==243 || (frame[3]&192)!==192)throw Error('Unknown MP3 framing')
  if(['Info','Xing'].includes(String.fromCharCode(...frame.slice(13,17))))start+=size
  const frames=Math.floor((time-1)/.024)
  if(Math.abs((input.length*.75-start)/size*.024-duration)>.2)throw Error('Unknown MP3 duration')
  const byte=start+frames*size
  return {pos:Math.floor(byte/3)*4,discard:byte%3,skip:frames*.024}
}

function bookStream(audio,Source,lengths,first,time,fail){
  const media=new Source()
  const inputAt=i=>embeddedAudio(document.getElementById('audio'+i))
  let next=first,input=inputAt(next)
  let {pos,skip,discard=0}=mp3Start(input,time,lengths[first])
  // Actual decoded boundaries include encoder padding. Keep all UI positions
  // chapter-relative even when the source starts partway through a chapter.
  const starts=[-skip]
  let buffer,closed=false,ahead=120,managed=Source===window.ManagedMediaSource
  const url=URL.createObjectURL(media)
  const watchdog=setTimeout(abort,12000)
  function close(){
    closed=true
    clearTimeout(watchdog)
  }
  function abort(){
    if(closed)return
    close()
    fail()
  }
  function pump(){
    if(closed || !buffer || buffer.updating || media.readyState!=='open')return
    try{
      const ranges=buffer.buffered
      const end=ranges.length?ranges.end(ranges.length-1):0
      if(end>0)clearTimeout(watchdog)
      if(pos>=input.length){
        if(end<=starts.at(-1))return abort()
        if(next===lengths.length-1){
          media.endOfStream()
          close()
          return
        }
        starts.push(end)
        input=inputAt(++next)
        pos=0
      }
      if(ranges.length && audio.currentTime-ranges.start(0)>40){
        buffer.remove(0,audio.currentTime-30)
        return
      }
      if(end-audio.currentTime>=ahead || (managed && !media.streaming))return
      // 48 KiB decoded per append. Only advance after appendBuffer accepts it.
      const count=Math.min(65536,input.length-pos)
      const bytes=input.read(pos,count)
      buffer.appendBuffer(bytes.subarray(discard))
      pos+=count
      discard=0
    }catch(e){
      if(e.name==='QuotaExceededError' && ahead>30){
        ahead/=2
        if(audio.currentTime>5 && buffer.buffered.length && buffer.buffered.start(0)<audio.currentTime-5){
          try{buffer.remove(0,audio.currentTime-5);return}catch{}
        }
        if(buffer.buffered.length && buffer.buffered.end(buffer.buffered.length-1)>audio.currentTime+ahead)return
      }
      abort()
    }
  }
  media.addEventListener('sourceopen',()=>{
    if(closed)return
    try{
      buffer=media.addSourceBuffer('audio/mpeg')
      buffer.addEventListener('error',abort)
      buffer.addEventListener('updateend',pump)
      if(managed)media.addEventListener('startstreaming',pump)
      pump()
    }catch{abort()}
  },{once:true})
  return {
    url,close,pump,
    start:i=>starts[i-first],
    chapter(t){
      let i=starts.length-1
      while(i>0 && starts[i]>t)i--
      return first+i
    },
    contains(i,t){
      const point=starts[i-first]+t
      const ranges=audio.buffered
      for(let j=0;j<ranges.length;j++){
        if(point>=ranges.start(j) && point<ranges.end(j))return true
      }
      return false
    }
  }
}
