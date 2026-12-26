(() => {
  const el = id => document.getElementById(id)
  const audio = document.querySelector('audio')
  const english = document.documentElement.lang === 'en'
  const label = (zh, en) => english ? en : zh
  const book = document.querySelector('main')
  const bars = [document.querySelector('header'),book,document.querySelector('footer')]
  const readingSections = [...book.querySelectorAll('section')]
  const sections = readingSections.filter(section=>section.hasAttribute('data-id'))
  const directory = [...document.querySelectorAll('nav a')]
  const links = sections.map((_,i)=>directory.find(link=>Number(link.dataset.track)===i))
  const anchors = new Map(directory.map(link=>[link.hash,link]))
  const key = 'audio-intel:book:1:' + document.body.dataset.book +
    (document.body.dataset.single === '1' ? ':' + sections[0].dataset.id : '')
  let objectUrl
  let index = -1, revision = 0, current, picked, returning, following = true, lastSave = Date.now()
  let cues = [], resume, chosenStart, finished = false
  function storageWarning(){
    if(el('storage-warning'))return
    const warning=document.createElement('small')
    warning.id='storage-warning'
    warning.setAttribute('role','status')
    warning.textContent=label('无法保存续听位置，请记下进度。','Resume unavailable. Note your position.')
    document.querySelector('footer').prepend(warning)
  }
  try { resume = JSON.parse(localStorage.getItem(key)) } catch(error) {
    if(!(error instanceof SyntaxError))storageWarning()
  }
  function clock(t){
    const minutes=Math.floor(t/60)
    const pad=n=>String(n).padStart(2,'0')
    return (minutes>=60?Math.floor(minutes/60)+':'+pad(minutes%60):minutes)+':'+pad(Math.floor(t%60))
  }
  const seek=el('seek')
  const remaining=document.querySelector('time')
  const lengths=sections.map(section=>Number(section.dataset.duration))
  const savedIndex=sections.findIndex(s=>s.dataset.id===resume?.id)
  if(resume && (savedIndex<0 || !Number.isFinite(resume.time) || resume.time<0 ||
      (lengths[savedIndex]>0 && resume.time>lengths[savedIndex]+1))){
    resume={...resume,id:undefined,time:undefined,ended:false}
  }
  const offsets=[0]
  for(const length of lengths)offsets.push(Math.round((offsets.at(-1)+length)*1000)/1000)
  const available=lengths.length>1 && lengths.every(n=>Number.isFinite(n)&&n>0)
  let whole=available && resume?.whole===true, dragging=false
  const scope=el('scope')
  if(available)scope.hidden=false
  else scope.replaceWith(remaining)
  let stream, prepared, lastStored, intent=0
  let Source=null
  if(available && el('audio0')){
    for(const type of [window.MediaSource,window.ManagedMediaSource]){
      try{if(type?.isTypeSupported?.('audio/mpeg')){Source=type;break}}catch{}
    }
  }
  // A new source starts its own media clock at zero. Until the requested
  // position takes effect, only the user's chapter-relative target is valid.
  let loading=false, seeking=false, pendingTime=0
  function settled(){
    return !loading && !seeking && audio.readyState>0
  }
  function localTime(){
    if(!settled())return pendingTime
    return Math.max(0,audio.currentTime-(stream?.start(index)??0))
  }
  function snapshot(){
    const i=stream && settled()?stream.chapter(audio.currentTime):index
    const time=i===index?localTime():audio.currentTime-stream.start(i)
    return {id:sections[i]?.dataset.id,time,ended:finished}
  }
  const speed = el('speed')
  let font = Number.isInteger(resume?.font) ? Math.max(80,Math.min(200,resume.font)) : 100
  speed.value = Number.isFinite(resume?.speed) ? Math.round(resume.speed*10)/10 : 1
  const pitch = el('lower-pitch')
  pitch.checked = resume?.lowerPitch === true
  el('pitch-option').hidden = !('preservesPitch' in audio)
  function applyRate(){
    const rate = Number(speed.value)
    if(audio.defaultPlaybackRate!==rate)audio.defaultPlaybackRate=rate
    if(audio.playbackRate!==rate)audio.playbackRate=rate
    if('preservesPitch' in audio)audio.preservesPitch=!(rate<1 && pitch.checked)
    el('rate').textContent=rate.toFixed(1)+'×'
    el('speed-toggle').setAttribute('aria-label',label('倍速 ','Speed ')+el('rate').textContent)
    speed.setAttribute('aria-valuetext',rate.toFixed(1)+label('倍','×'))
  }
  function applyFont(){
    document.body.style.setProperty('--book-scale',font/100)
    el('font-reset').textContent=font+'%'
    el('larger').disabled=font>=200
    el('smaller').disabled=font<=80
  }
  function persist(state){
    const value=JSON.stringify({...state,whole,speed:Number(speed.value),font,lowerPitch:pitch.checked})
    if(value===lastStored)return
    lastSave=Date.now()
    try {
      localStorage.setItem(key,value)
      lastStored=value
      el('storage-warning')?.remove()
    } catch { storageWarning() }
  }
  function preferences(){if(index>=0)save();else persist(resume)}
  for(const [id,delta] of [['smaller',-10],['larger',10],['font-reset',0]]){
    el(id).onclick=()=>{font=delta?font+delta:100;applyFont();preferences()}
  }
  applyFont()
  applyRate()
  function save() {
    if(index<0 || (!loading && !seeking && !audio.readyState))return
    const state = snapshot()
    resume=state
    persist(state)
  }
  function message(value,error=false){
    el('status').textContent=value
    el('status').classList.toggle('error',error)
  }
  message(sections[0].dataset.title)
  function reveal(node) {
    node = el(node.dataset.picture) || node
    const box = node.getBoundingClientRect()
    if (box.top < 50 || box.bottom > document.querySelector('footer').getBoundingClientRect().top)
      node.scrollIntoView({block:'center'})
  }
  const starts = sections.map(section => [...new Set(
    Array.from(section.querySelectorAll('[data-at]'), node => Number(node.dataset.at))
  )])
  let visibleChapter = -1, pinned = false
  function markChapter(i, link=links[i]) {
    if (visibleChapter === i && link?.hasAttribute('aria-current')) return
    el('toc').querySelector('[aria-current]')?.removeAttribute('aria-current')
    link?.setAttribute('aria-current','location')
    visibleChapter = i
  }
  function cueIndex(times,t) {
    let low=0, high=times.length
    while(low<high){
      const mid=Math.floor((low+high)/2)
      if(times[mid]<=t)low=mid+1
      else high=mid
    }
    return low-1
  }
  function displayTime(value,total){
    const left=clock(Math.max(0,total-value)/Number(speed.value))
    remaining.textContent=available?label(left,left+' left'):label('剩余 ','Remaining ')+left
    seek.style.setProperty('--progress',(100*value/total)+'%')
    seek.setAttribute('aria-valuetext',clock(value)+' / '+clock(total))
  }
  function progress(i,t){
    const duration=!stream && index===i && audio.readyState && Number.isFinite(audio.duration)?audio.duration:lengths[i]
    const total=whole?offsets.at(-1):duration
    seek.disabled=!(total>0)
    if(seek.disabled){
      remaining.textContent=''
      seek.style.setProperty('--progress','0%')
      seek.value=seek.max=0
      seek.removeAttribute('aria-valuetext')
      return
    }
    const elapsed=whole?offsets[i]+Math.min(t,lengths[i]):Math.min(t,total)
    const value=finished?total:elapsed
    seek.max=total
    seek.value=value
    displayTime(value,total)
  }
  function refresh(){
    if(index>=0){sync();return}
    const saved=sections.findIndex(s=>s.dataset.id===resume?.id)
    progress(chosenStart?.index??Math.max(0,saved),chosenStart?.time??(saved>=0&&!resume.ended?resume.time:0))
  }
  function mode(bookMode){
    whole=bookMode
    if(available){
      el('scope-name').textContent=whole?label('全书剩余','Book'):label('本章剩余','Chapter')
      scope.title=whole?label('切换到本章进度','Show chapter progress'):label('切换到全书进度','Show book progress')
      scope.setAttribute('aria-description',scope.title)
    }
    seek.setAttribute('aria-label',whole?label('全书播放位置','Book playback position'):label('播放位置','Playback position'))
    refresh()
  }
  scope.onclick=()=>{mode(!whole);preferences()}
  mode(whole)
  function sync() {
    if(index < 0) return
    if(stream && settled()){
      const i=stream.chapter(audio.currentTime)
      if(i!==index)select(i)
      stream.pump()
    }
    const t=localTime()
    const times = starts[index]
    const pos = cueIndex(times,t)
    el('prev').disabled = index===0 && pos<=0
    el('next').disabled = index===sections.length-1 && pos>=times.length-1
    const hit=cues[pos]
    const active=hit && t<Number(hit.dataset.end) ? hit.dataset.at : null
    if(current!==active){
      sections[index].querySelectorAll('.active').forEach(n=>n.classList.remove('active'))
      current=active
      if(active!==null){
        const matches=sections[index].querySelectorAll('[data-at="'+active+'"]')
        matches.forEach(n=>n.classList.add('active'))
        if(following) reveal(matches[0])
      }
    }
    if(!dragging) progress(index,t)
    if(!audio.paused && Date.now()-lastSave>=5000)save()
    if(!stream && !audio.paused && audio.duration-t<45 && prepared!==false){
      try{prepareNext()}catch{prepared=false}
    }
  }
  // On browsers without MP3 streaming, prepare at most 4 MiB of the next
  // chapter, one block per timeupdate. Never persist the decoded bytes.
  function prepareNext(){
    const node=el('audio'+(index+1))
    if(!node)return
    if(!prepared)prepared={node,input:embeddedAudio(node),parts:[],pos:0}
    if(prepared.pos<prepared.input.length && prepared.parts.length<21){
      prepared.parts.push(prepared.input.read(prepared.pos,262144))
      prepared.pos+=262144
    }
  }
  async function play(automatic=false){
    const request=++intent
    try{await audio.play()}catch(e){
      if(request!==intent || audio.ended)return
      if(automatic && e.name==='AbortError' && audio.paused && !audio.error){
        // Never resume a user pause or a source superseded by a later seek.
        setTimeout(()=>{if(intent===request && audio.paused && !audio.error)void play()},150)
        return
      }
      el('play').classList.remove('playing')
      el('play-label').textContent=label('继续','Resume')
      message(label('播放未开始，请点播放重试。','Playback could not start. Press Play to try again.'),true)
    }
  }
  function select(i){
    if(following){pinned=true;markChapter(i)}
    document.querySelectorAll('.active,.listening').forEach(n=>n.classList.remove('active','listening'))
    index=i
    finished=false
    current=undefined
    cues=[...sections[i].querySelectorAll('[data-at]')].filter((node,j,nodes)=>
      j===0 || node.dataset.at!==nodes[j-1].dataset.at)
    el('prev').textContent=cues.length?label('上一片段','Previous cue'):label('上一章','Previous chapter')
    el('next').textContent=cues.length?label('下一片段','Next cue'):label('下一章','Next chapter')
    el('restart').textContent=cues.length?label('重播本片段','Replay cue'):label('重播本章','Replay chapter')
    el('restart').disabled=false
    links[i]?.classList.add('listening')
    message(sections[i].dataset.title+(cues.length?'':label(' · 本段支持按时间定位',' · Seek by time')))
  }
  function seekMedia(i){
    const target=pendingTime+(stream?.start(i)??0)
    audio.currentTime=stream?target:Math.min(target,audio.duration||target)
    seeking=audio.seeking
  }
  // Explicit navigation is a checkpoint, even when a reload interrupts
  // loading. Normal playback and automatic chapter changes stay coalesced.
  function navigate(i,time=0,start=true,follow=true){
    if(!sections[i])return
    resume={id:sections[i].dataset.id,time,ended:false}
    persist(resume)
    open(i,time,start,follow)
  }
  function open(i,time=0,start=true,follow=true,automatic=false,force=false){
    if(i<0 || i>=sections.length)return
    following=follow
    el('follow').hidden=follow
    pendingTime=time
    finished=false
    if(!force && i===index && (!stream || stream.contains(i,time))){
      if(follow){pinned=true;markChapter(i)}
      if(!loading && audio.readyState)seekMedia(i)
      if(start && audio.paused)void play()
      sync()
      return
    }
    const token=++revision
    loading=true
    seeking=false
    intent++
    stream?.close()
    stream=null
    audio.onpause=null
    el('play').classList.remove('playing')
    audio.pause()
    select(i)
    const embedded=el('audio'+i)
    if(objectUrl)URL.revokeObjectURL(objectUrl)
    objectUrl=null
    if(Source){
      try{
        stream=bookStream(audio,Source,lengths,i,time,()=>{
          if(token===revision)fallback()
        })
        objectUrl=stream.url
      }catch{Source=null}
    }
    if(embedded && !stream){
      const cached=prepared?.node===embedded?prepared:null
      const parts=cached?.parts??[]
      const input=cached?.input??embeddedAudio(embedded)
      try{
        for(let pos=cached?.pos??0;pos<input.length;pos+=262144)parts.push(input.read(pos,262144))
        objectUrl=URL.createObjectURL(new Blob(parts,{type:'audio/mpeg'}))
      }catch{
        prepared=null
        audio.removeAttribute('src')
        audio.load()
        showAudioError()
        return
      }
    }
    prepared=null
    if('disableRemotePlayback' in audio)audio.disableRemotePlayback=!!stream && Source===window.ManagedMediaSource
    audio.src=objectUrl||sections[i].dataset.src
    applyRate()
    audio.onloadedmetadata=()=>{
      if(token!==revision || !audio.readyState || audio.currentSrc!==audio.src)return
      loading=false
      if(pendingTime>0)seekMedia(i)
      sync()
    }
    audio.onpause=()=>{
      if(audio.ended || !audio.paused)return
      intent++
      el('play').classList.remove('playing')
      el('play-label').textContent=label('继续','Resume')
      save()
    }
    sync()
    if(start)void play(automatic)
  }
  function fallback(){
    Source=null
    const time=audio.readyState?localTime():pendingTime
    open(index,time,!audio.paused,following,false,true)
  }
  function restore(state,explicit=false){
    const i=sections.findIndex(s=>s.dataset.id===state?.id)
    if(i>=0 && Number.isFinite(state.time) && state.time>=0){
      const atEnd=i===sections.length-1 && lengths[i]>0 && state.time>=lengths[i]
      const time=state.ended||atEnd?0:state.time
      if(explicit || state.ended || atEnd)navigate(i,time)
      else open(i,time)
      return true
    }
    return false
  }
  function jump(i,t){if(index>=0){returning=snapshot();el('undo').disabled=false}navigate(i,t)}
  if(resume && sections.some(s=>s.dataset.id===resume.id)){
    el('play-label').textContent=resume.ended ? label('重听','Replay') : label('继续 ','Resume ')+clock(resume.time)
    message(sections.find(s=>s.dataset.id===resume.id).dataset.title)
  }
  el('play').onclick=()=>{
    if(index<0){
      if(chosenStart)navigate(chosenStart.index,chosenStart.time)
      else if(!restore(resume))open(0)
    } else if(finished)navigate(index)
    else if(audio.paused)void play()
    else {intent++;audio.pause()}
  }
  audio.onplay=()=>{
    el('play').classList.add('playing')
    el('play-label').textContent=label('暂停','Pause')
    if(el('status').classList.contains('error'))message(sections[index].dataset.title)
  }
  audio.ontimeupdate=sync
  audio.onseeked=()=>{
    if(loading || audio.seeking || !audio.readyState)return
    seeking=false
    sync()
  }
  audio.onended=()=>{
    if(!audio.ended || !settled())return
    sync()
    if(index+1<sections.length)open(index+1,0,true,following,true)
    else{
      finished=true
      el('play').classList.remove('playing')
      el('play-label').textContent=label('重听','Replay')
      sync()
      save()
    }
  }
  audio.onwaiting=()=>stream?.pump()
  audio.onerror=()=>{if(audio.error)stream?fallback():showAudioError()}
  function showAudioError(){message(label('音频无法播放，请重新打开文件或下载当前分段。','Audio unavailable. Reopen the file or download this section again.'),true)}
  el('back').onclick=()=>{if(index>=0)navigate(index,Math.max(0,localTime()-10),!audio.paused,following)}
  if(navigator.mediaSession){
    const actions={
      play:()=>{if(audio.paused)el('play').click()},
      pause:()=>{intent++;audio.pause()},
      seekbackward:()=>el('back').click(),
      nexttrack:()=>navigate(index+1,0,!audio.paused,following),
      previoustrack:()=>navigate(index-1,0,!audio.paused,following)
    }
    for(const [action,handler] of Object.entries(actions)){
      try{navigator.mediaSession.setActionHandler(action,handler)}catch{}
    }
  }
  seek.oninput=()=>{
    dragging=true
    displayTime(Number(seek.value),Number(seek.max))
  }
  seek.onpointercancel=()=>{dragging=false;refresh()}
  seek.onchange=()=>{
    dragging=false
    const value=Number(seek.value)
    const saved=sections.findIndex(s=>s.dataset.id===resume?.id)
    const i=whole?Math.min(sections.length-1,cueIndex(offsets,value)):
      index>=0?index:chosenStart?.index??Math.max(0,saved)
    const time=whole?value-offsets[i]:value
    const playing=!audio.paused
    navigate(i,time,playing,following)
    if(!playing)el('play-label').textContent=label('继续','Resume')
  }
  const panel=el('speed-panel')
  el('speed-toggle').onclick=()=>{
    panel.hidden=!panel.hidden
    el('speed-toggle').setAttribute('aria-expanded',String(!panel.hidden))
    if(!panel.hidden)speed.focus()
  }
  speed.oninput=()=>{applyRate();refresh()}
  speed.onchange=preferences
  pitch.onchange=()=>{applyRate();preferences()}
  el('speed-reset').onclick=()=>{speed.value=1;applyRate();refresh();preferences()}
  document.addEventListener('keydown',e=>{
    if(e.key==='Escape' && !panel.hidden){el('speed-toggle').click();el('speed-toggle').focus()}
  })
  document.addEventListener('click',e=>{
    if(!panel.hidden && !e.target.closest('#speed-panel,#speed-toggle'))el('speed-toggle').click()
  })
  function move(direction){
    if(index<0)return
    const times=starts[index]
    const pos=cueIndex(times,localTime())
    if(direction===0){navigate(index,times[Math.max(0,pos)]??0);return}
    const target=times[pos+direction]
    if(target!==undefined){navigate(index,target);return}
    const adjacent=index+direction
    if(adjacent<0 || adjacent>=sections.length)return
    navigate(adjacent,(direction<0?starts[adjacent].at(-1):starts[adjacent][0])??0)
  }
  el('prev').onclick=()=>move(-1)
  el('restart').onclick=()=>move(0)
  el('next').onclick=()=>move(1)
  el('follow').onclick=()=>{following=true;pinned=true;markChapter(index);el('follow').hidden=true;const node=sections[index]?.querySelector('.active')||sections[index];(el(node?.dataset.picture)||node)?.scrollIntoView({block:'center'})}
  el('undo').onclick=()=>{restore(returning,true);el('undo').disabled=true}
  el('more').onclick=()=>{el('extras').hidden=!el('extras').hidden;el('more').setAttribute('aria-expanded',String(!el('extras').hidden))}
  const nav = el('toc')
  const mobile = matchMedia('(max-width:1199px)')
  function menu(show){
    nav.classList.toggle('open',show)
    el('menu').setAttribute('aria-expanded',String(show))
    for(const bar of bars)bar.inert=show&&mobile.matches
    if(show)(nav.querySelector('[aria-current]')||directory[0])?.focus()
    else el('menu').focus({preventScroll:true})
  }
  mobile.addEventListener('change',()=>{if(nav.classList.contains('open'))menu(false)})
  nav.addEventListener('keydown',e=>{
    if(e.key!=='Tab'||!nav.classList.contains('open')||!mobile.matches)return
    const items=[...nav.querySelectorAll('a,button')]
    const target=e.shiftKey?items.at(-1):items[0]
    if(e.target===(e.shiftKey?items[0]:items.at(-1))){e.preventDefault();target?.focus()}
  })
  el('menu').onclick=()=>menu(!el('toc').classList.contains('open'))
  el('close-toc').onclick=()=>menu(false)
  document.onkeydown=e=>{if(e.key==='Escape'){if(el('toc').classList.contains('open'))menu(false);if(!el('extras').hidden)el('more').click()}}
  function browse(){following=false;el('follow').hidden=index<0}
  function manualScroll(e){
    if(e.target.closest?.('nav,footer,dialog'))return
    pinned=false
    browse()
  }
  for(const evt of ['wheel','touchmove'])addEventListener(evt,manualScroll,{passive:true})
  addEventListener('pointerdown',e=>{if(e.clientX>=document.documentElement.clientWidth)manualScroll(e)})
  addEventListener('keydown',e=>{if(['PageUp','PageDown','ArrowUp','ArrowDown','Home','End',' '].includes(e.key))manualScroll(e)})
  function selectAnchor(hash){
    const target=document.getElementById(hash.slice(1))
    const section=target?.closest('section')
    if(!section || !readingSections.includes(section))return
    const i=sections.indexOf(section)
    pinned=true
    browse()
    const link = anchors.get(hash)
    if(i<0){markChapter(i,anchors.get('#'+section.id));return}
    if(index<0){
      const cues=[...sections[i].querySelectorAll('[data-at]')]
      const cue=target.closest('[data-at]') || cues.find(node=>target.compareDocumentPosition(node)&Node.DOCUMENT_POSITION_FOLLOWING)
      chosenStart=target===sections[i]&&resume?.id===sections[i].dataset.id ? undefined :
        {index:i,time:cue?Number(cue.dataset.at):0}
      el('play-label').textContent=chosenStart ? label('从这里听','Listen here') : label('继续 ','Resume ')+clock(resume.time)
      message(sections[i].dataset.title)
      refresh()
    }
    markChapter(i, link?.classList.contains('section-link') ? link : links[i])
  }
  directory.forEach(link=>link.onclick=e=>{
    if(e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return
    selectAnchor(link.hash)
    if(nav.classList.contains('open')){
      e.preventDefault()
      if(location.hash!==link.hash)history.pushState(null,'',link.hash)
      el(link.hash.slice(1))?.scrollIntoView()
      menu(false)
    }
  })
  addEventListener('hashchange',()=>selectAnchor(location.hash))
  function trackScroll(){
    if(pinned)return
    const line=document.querySelector('header').getBoundingClientRect().bottom+24
    let low=0, high=readingSections.length
    while(low<high){
      const mid=Math.floor((low+high)/2)
      if(readingSections[mid].getBoundingClientRect().top<=line)low=mid+1
      else high=mid
    }
    const atEnd=scrollY>0 && Math.ceil(scrollY+innerHeight)>=document.documentElement.scrollHeight
    const section=readingSections[atEnd?readingSections.length-1:Math.max(0,low-1)]
    const i=sections.indexOf(section)
    markChapter(i,i<0?anchors.get('#'+section.id):links[i])
  }
  addEventListener('scroll',trackScroll,{passive:true})
  addEventListener('resize',trackScroll)
  trackScroll()
  // A reload keeps the last table-of-contents fragment even after playback
  // has moved elsewhere. Honor fresh deep links and subsequent navigation.
  const reload=performance.getEntriesByType('navigation')[0]?.type==='reload'
  if(location.hash && !reload)selectAnchor(location.hash)
  else if(resume?.id && !resume.ended){
    const section=sections[savedIndex]
    const time=starts[savedIndex][Math.max(0,cueIndex(starts[savedIndex],resume.time))]
    const matches=[...section.querySelectorAll('[data-at]')].filter(n=>Number(n.dataset.at)===time)
    matches.forEach(node=>node.classList.add('active'))
    pinned=true
    markChapter(savedIndex)
    if(reload)history.scrollRestoration='manual'
    addEventListener('pageshow',e=>{
      if(e.persisted || index>=0 || !following)return
      const node=matches[0]||section
      const target=el(node.dataset.picture)||node
      target.scrollIntoView({block:matches.length?'center':'start'})
    },{once:true})
  }else if(location.hash)selectAnchor(location.hash)
  document.addEventListener('click',e=>{
    if(el('toc').classList.contains('open') && !e.target.closest('#toc,#menu'))menu(false)
  })
  sections.forEach((s,i)=>{
    const heading=s.querySelector('article > :is(h1,h2)')
    if(heading)heading.after(s.querySelector('.chapter'))
    const action=s.querySelector('.chapter')
    action.onclick=()=>jump(i,Number(s.querySelector('.picked')?.dataset.at||0))
    s.querySelector('article').onclick=e=>{
      const n=e.target.closest('[data-at]')
      if(!n || !getSelection().isCollapsed || e.target.closest('button,summary,a'))return
      picked?.classList.remove('picked')
      picked=n;n.classList.add('picked')
      action.textContent=label('从这里听','Listen here')
      n.after(action)
      action.focus({preventScroll:true})
    }
    const article=s.querySelector('article')
    const targets=[...article.querySelectorAll('[data-at]')].filter((node,j,nodes)=>
      !node.closest('a,summary') && (j===0 || node.dataset.at!==nodes[j-1].dataset.at))
    if(targets.length){
      targets[0].tabIndex=0
      article.setAttribute('aria-label',label('正文，使用方向键选择朗读片段','Text. Use arrow keys to select a narration cue.'))
    }
    s.onkeydown=e=>{
      const at=targets.indexOf(e.target)
      if(at<0)return
      if(e.key==='Enter'||e.key===' '){e.preventDefault();jump(i,Number(e.target.dataset.at));return}
      const direction={ArrowRight:1,ArrowDown:1,ArrowLeft:-1,ArrowUp:-1}[e.key]
      if(!direction||!targets[at+direction])return
      e.preventDefault()
      e.target.tabIndex=-1
      targets[at+direction].tabIndex=0
      targets[at+direction].focus()
    }
  })
  const noteReturns=new Map()
  document.addEventListener('click',e=>{
    const link=e.target.closest('.note-link')
    if(!link)return
    const note=el(link.hash.slice(1))
    if(!note)return
    e.preventDefault()
    if(note instanceof HTMLDetailsElement)note.open=true
    noteReturns.set(note,link)
    let back=note.querySelector('.note-return')
    if(!back){
      back=document.createElement('button')
      back.className='note-return'
      back.textContent=label('返回引用','Back to reference')
      back.onclick=()=>noteReturns.get(note)?.focus()
      note.append(back)
    }
    back.focus()
    note.scrollIntoView({block:'center'})
  })
  const zoom=el('image-dialog')
  let zoomTrigger
  book.addEventListener('click',e=>{
    zoomTrigger=e.target.closest('.image-zoom')
    if(!zoomTrigger)return
    const original=zoomTrigger.querySelector('img')
    const image=zoom.querySelector('img')
    image.src=original.src
    image.alt=original.alt
    zoom.showModal()
  })
  zoom.addEventListener('close',()=>zoomTrigger?.focus())
  const search=el('search-dialog')
  const query=el('search-query')
  let searchIndex, searchTimer
  el('find').onclick=()=>{
    search.showModal()
    query.focus()
  }
  search.addEventListener('close',()=>el('find').focus())
  function find(){
    const list=el('search-results')
    list.replaceChildren()
    const value=query.value.trim()
    if(!value){el('search-status').textContent='';return}
    if(!searchIndex){
      searchIndex=readingSections.map(section=>{
        const walker=document.createTreeWalker(section,NodeFilter.SHOW_TEXT)
        let current, text=''
        const locations=[]
        while((current=walker.nextNode())){
          const parent=current.parentElement
          if(parent.closest('button,summary,.book-anchor'))continue
          locations.push({start:text.length,node:current})
          text+=current.data
        }
        return {section,text,locations}
      })
    }
    let count=0
    const pattern=new RegExp(value.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'),'giu')
    function locate(locations,at){
      let low=0,high=locations.length
      while(low<high){
        const middle=(low+high)>>1
        if(locations[middle].start<=at)low=middle+1
        else high=middle
      }
      return locations[Math.max(0,low-1)]
    }
    for(const entry of searchIndex){
      for(const match of entry.text.matchAll(pattern)){
        if(++count>60)break
        const at=match.index,end=at+match[0].length
        const first=locate(entry.locations,at),last=locate(entry.locations,end-1)
        const node=first?.node.parentElement
        if(!node)continue
        const button=document.createElement('button')
        button.textContent=entry.section.dataset.title+' · '+entry.text.slice(Math.max(0,at-35),end+55).trim()
        button.onclick=()=>{
          search.close()
          pinned=true
          browse()
          const i=sections.indexOf(entry.section)
          markChapter(i,i<0?anchors.get('#'+entry.section.id):links[i])
          if(i>=0&&index<0)chosenStart={index:i,time:Number(node.closest('[data-at]')?.dataset.at||0)}
          refresh()
          const note=node.closest('details')
          if(note)note.open=true
          node.setAttribute('tabindex',node.getAttribute('tabindex')||'-1')
          node.focus({preventScroll:true})
          const range=document.createRange()
          range.setStart(first.node,at-first.start)
          range.setEnd(last.node,end-last.start)
          if(CSS.highlights&&window.Highlight)CSS.highlights.set('book-match',new Highlight(range))
          window.scrollBy(0,range.getBoundingClientRect().top-innerHeight*.35)
        }
        const item=document.createElement('li')
        item.append(button)
        list.append(item)
      }
      if(count>60)break
    }
    el('search-status').textContent=count>60?label('显示前 60 条','Showing the first 60 matches'):label(count+' 条结果',count+' matches')
  }
  query.oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(find,120)}
  let printed=[]
  addEventListener('beforeprint',()=>{
    printed=[...book.querySelectorAll('details.note:not([open])')]
    for(const note of printed)note.open=true
  })
  addEventListener('afterprint',()=>{for(const note of printed)note.open=false;printed=[]})
  addEventListener('pagehide',save)
  document.addEventListener('visibilitychange',()=>{if(document.hidden)save()})
})()
