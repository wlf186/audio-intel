import {displayId,displaySpeaker,matchesSpeaker,speakerOptions} from '../lib/speakerFilter'
import {VoiceprintAudit,VoiceprintPreview} from '../components/VoiceprintAudit'
import {GuideActions} from '../components/GuideActions'
import {useTranscriptGuide,type GuideSection} from '../hooks/useTranscriptGuide'
import {useCompactWorkspace} from '../hooks/useCompactWorkspace'
import {MediaTimeline} from '../components/MediaTimeline'
import {EnrollmentTrack,type EnrollmentAudioTrack} from '../components/EnrollmentTrack'
import {highlightText,TranscriptSearchNavigation} from '../components/TranscriptSearch'
import {ReadingWorkspace,OrderedAudio} from '../components/ReadingWorkspace'
import {SceneDetection} from '../components/SceneDetection'
import {request} from '../lib/api'
import {ProfileChoice} from '../components/OptimizationProfiles'
import {needsServiceNotice,optimizationSettingsPath,type OptimizationConfiguration,type GuideOptions} from '../lib/optimization'
import {SceneDetectionFields,SceneModeChoice,SceneDetailChoice} from '../components/SceneDetectionFields'
import {loadSceneDetail,saveSceneDetail,type SceneDetail,loadSceneMode,saveSceneMode,loadDetection,saveDetection,detectionDefaults,validDetection,type SceneDetectionSettings} from '../lib/sceneDetection'
import { memo, useCallback, useDeferredValue, useEffect, useMemo, useRef, useState } from 'react'
import {ActionPopover} from '../components/ActionPopover'
import {activeIntervalIndex,readingIndex,revealReadingNode} from '../lib/readerNavigation'
import { ChevronDown, Download, Layers, FileAudio, Pause, Pencil, Play, RotateCcw, Search, UploadCloud, UserPlus, X } from 'lucide-react'
import { api, HttpError, size, formatTime, isUploadCancelled, sourceUrl, uploadLimitMessage, type SubmissionProgress as UploadProgress } from '../lib/api'
import type { AsrStrengthCapability, AsrModelCapability, ComputeDevice, HotwordLibraryCapability, HotwordList, Job, JobDetailResource, JobResult, JobSummary, ResourceState, ResultRevealRequest, VideoScene, Segment, Speaker, VoiceprintGroup, VoiceprintPerson } from '../lib/types'
import './asr.css'
import {groupLabel,ungroupedId} from '../components/VoiceprintGroups'
import {VoiceprintGroupSelect} from '../components/VoiceprintGroupSelect'
import {VoiceprintScope} from '../components/VoiceprintScope'
import {TranscriptExport} from '../components/TranscriptExport'
import {EnhancementSummary} from '../components/EnhancementSummary'
import {VideoTimeline} from '../components/VideoTimeline'
import {useVideoScenes} from '../hooks/useVideoScenes'
import {VideoTranscript} from '../components/VideoTranscript'
import {VideoSpeakerEnrollment} from '../components/VideoSpeakerEnrollment'
import {enrollmentPerson} from '../lib/voiceprintEnrollment'
import {VideoRegionPicker} from '../components/VideoRegionPicker'
import {submitVideo,loadVideoResume,discardVideoUpload,type VideoCapability,type VideoRegion} from '../lib/videoUpload'
import { ResourceStatePanel } from '../components/ResourceStatePanel'
import { Waveform } from '../components/Waveform'
import {SettingToggleRow} from '../components/SettingToggleRow'
import {EnhancementSettings} from '../components/EnhancementSettings'
import { EnhancedWaveform } from '../components/EnhancedWaveform'
import { JobMini } from '../components/JobMini'
import { Modal } from '../components/Modal'
import { WorkbenchDivider } from '../components/WorkbenchDivider'
import { clearAsrPreferences, combinedAudioEnhancement, defaultAsrPreferences, loadAsrPreferences, publicAlignerLanguages, publicAsrLanguages, saveAsrPreferences, type AsrPreferences } from '../lib/preferences'
import { visibleWorkspaceJobs } from '../lib/jobs'
import { computeUnavailableReason, voiceprintPersonLabel, speakerIdentity, hotwordListDisplayName } from '../lib/presentation'
import { SubmissionProgress } from '../components/SubmissionProgress'
import { useTranslation } from 'react-i18next'
import {checkpointWorkspace,readAsrSession,saveAsrSession,readReaderBookmark,saveReaderBookmark,readReadingFilter,saveReadingFilter} from '../lib/workspaceSession'
import {useReaderBookmark} from '../hooks/useReaderBookmark'
import type { TFunction } from 'i18next'
const segmentBatchSize=40
function hotwordStats(lists: HotwordList[], ids: Set<string>) {
  const unique = new Map<string, string>()
  lists
    .filter((item) => ids.has(item.id))
    .forEach((item) =>
      item.terms.forEach((raw) => {
        const term = raw.normalize('NFKC').trim().replace(/\s+/g, ' ')
        const key = term.toLocaleLowerCase()
        if (term && !unique.has(key)) unique.set(key, term)
      }),
    )
  const terms = [...unique.values()]
  return {
    terms: terms.length,
    promptChars: terms.length ? `Vocabulary: ${terms.join(', ')}.`.length : 0,
  }
}
function hotwordLimitIssue(listCount: number, stats: { terms: number; promptChars: number }, limits: HotwordLibraryCapability | undefined, prefix: string, t: TFunction) {
  const violations: string[] = []
  const maxLists = limits?.max_selected_lists || 8
  const maxTerms = limits?.max_selected_terms || 500
  const maxPromptChars = limits?.max_prompt_chars || 8000
  if (listCount > maxLists) violations.push(t('asr.hotwords.listLimit', { count: listCount, max: maxLists }))
  if (stats.terms > maxTerms) violations.push(t('asr.hotwords.termLimit', { count: stats.terms, max: maxTerms }))
  if (stats.promptChars > maxPromptChars) violations.push(t('asr.hotwords.characterLimit', { count: stats.promptChars, max: maxPromptChars }))
  return violations.length ? t('asr.hotwords.limitIssue', { prefix, violations: violations.join(t('common.separator.semicolon')) }) : ''
}

const SegmentRow = memo(function SegmentRow({ query, segment, speaker, active, currentTime, onPlay, onSeekWord, selected, selectionSpeaker, onToggle, onRename }: { query:string; segment: Segment; speaker?: Speaker; active: boolean; currentTime: number; onPlay: (segment: Segment) => void; onSeekWord: (start: number) => void; selected: boolean; selectionSpeaker?: string; onToggle: (segment: Segment) => void; onRename: (segment: Segment) => void }) {
  const { t } = useTranslation()
  const [expanded, setExpanded] = useState(false)
  const disabled = Boolean(selectionSpeaker && selectionSpeaker !== displayId(segment))
  const identity = segment.voiceprint_match ? {name:segment.voiceprint_match.name,note:segment.voiceprint_match.note || ''} : speakerIdentity(speaker, segment.speaker_label)
  return (
    <article className={`segment-row ${active ? 'active ' : ''}${selected ? 'selected-segment' : ''}`} data-search-owner={segment.id} data-reader-id={segment.id} data-reader-time={segment.start} data-reader-end={segment.end} data-source-id={segment.id}>
      <label className="segment-select" title={t('asr.results.selectForVoiceprint')}>
        <input type="checkbox" checked={selected} disabled={disabled} aria-label={t('asr.segment.select', { number: segment.id + 1 })} onChange={() => onToggle(segment)} />
      </label>
      <div className="segment-time">
        <b>{formatTime(segment.start)}</b>
        <span>—</span>
        <b>{formatTime(segment.end)}</b>
      </div>
      <button className={`speaker s${Number(segment.speaker.split('_')[1]) % 4}`} aria-label={t('asr.segment.renameNamed', { name: segment.speaker_label })} title={t('asr.segment.renameHelp')} onClick={() => onRename(segment)}>
        <i />
        <span className="speaker-identity">
          <b>{identity.name}</b>
          {identity.note ? <small>（{identity.note}）</small> : null}
        </span>
        <Pencil size={12} />
      </button>
      <div className="segment-copy">
        {expanded && !query.trim() && segment.words?.length ? (
          <div className="words">
            {segment.words.map((word, index) => (
              <button className={active && currentTime >= word.start && currentTime < word.end ? 'active' : ''} key={index} onClick={() => onSeekWord(word.start)}>
                {word.text}
                <small>{formatTime(word.start)}</small>
              </button>
            ))}
          </div>
        ) : (
          <p>{highlightText(segment.text,query)}</p>
        )}
        {!query.trim() && segment.words?.length ? (
          <button className="word-toggle" onClick={() => setExpanded((value) => !value)}>
            {expanded ? t('asr.segment.collapseWords') : t('asr.segment.viewWords', { count: segment.words.length })}
          </button>
        ) : null}
      </div>
      <button className="icon-button" aria-label={t('asr.segment.play', { number: segment.id + 1 })} onClick={() => onPlay(segment)}>
        <Play size={17} />
      </button>
    </article>
  )
})

type Props = {
  jobsReady: boolean
  jobsError: string
  refreshJobs: () => Promise<void>
  refreshHotwords: () => Promise<void>
  onManageJobs: () => void
  jobs: JobSummary[]
  jobDetails: Record<string, JobDetailResource>
  loadJobDetail: (job: JobSummary, force?: boolean) => void
  onJobSubmitted: (job: Job) => void
  onJobResultUpdated: (jobId: string, result: JobResult) => void
  selectedJobId?: string
  restoreState: ResourceState
  restoreError: string
  restoreSelected: (force?:boolean)=>void
  onSelect: (job: JobSummary) => void
  gpuAvailable?: boolean
  defaultComputeDevice: ComputeDevice
  maxSpeakers: number
  maxUploadBytes?: number
  gainAvailable?: boolean
  denoiseAvailable?: boolean
  gainStrengthCapability?: AsrStrengthCapability
  noiseStrengthCapability?: AsrStrengthCapability
  followupSupported?: boolean
  guideSupported?: boolean
  transcriptExportFormats?: import('../lib/types').TranscriptExportFormat[]
  videoCapability?: VideoCapability
  audioFormats?: string[]
  asrLanguages?: string[]
  alignerLanguages?: string[]
  asrModels: AsrModelCapability[]
  hotwordLists: HotwordList[]
  hotwordsState: ResourceState
  hotwordLimits?: HotwordLibraryCapability
  voiceprintGroups: VoiceprintGroup[]
  voiceprintGroupsState: ResourceState
  refreshVoiceprintGroups: () => Promise<void>
  voiceprints: VoiceprintPerson[]
  voiceprintVersion?: number
  voiceprintsState: ResourceState
  refreshVoiceprints: () => Promise<void>
  refreshPeopleAndHotwords: () => Promise<void>
  revealRequest?: ResultRevealRequest
  onRevealHandled: (token: number) => void
}

export function AsrPage({ jobsReady, jobsError, refreshJobs, refreshHotwords, onManageJobs, jobs, jobDetails, loadJobDetail, onJobSubmitted, onJobResultUpdated, selectedJobId, restoreState, restoreError, restoreSelected, onSelect, gpuAvailable, defaultComputeDevice, maxSpeakers, maxUploadBytes, gainAvailable, denoiseAvailable, gainStrengthCapability, noiseStrengthCapability, videoCapability, followupSupported, guideSupported = false, transcriptExportFormats, audioFormats, asrLanguages = publicAsrLanguages, alignerLanguages = publicAlignerLanguages, asrModels, hotwordLists, hotwordsState, hotwordLimits, voiceprints, voiceprintsState, voiceprintVersion, voiceprintGroups, voiceprintGroupsState, refreshVoiceprintGroups, refreshVoiceprints, refreshPeopleAndHotwords, revealRequest, onRevealHandled }: Props) {
  const { t, i18n } = useTranslation()
  const [view, setView] = useState<'create'|'video'|'results'>(()=>readAsrSession().view)
  const compact=useCompactWorkspace()
  const [settingsOpen, setSettingsOpen] = useState(false)
  const [advancedOpen,setAdvancedOpen]=useState(false)
  const [hotwordsOpen, setHotwordsOpen] = useState(false)
  const [hotwordQuery, setHotwordQuery] = useState('')
  const [lastSubmitted, setLastSubmitted] = useState<JobSummary>()
  const [renameBusy, setRenameBusy] = useState(false)
  const [libraryBusy, setLibraryBusy] = useState(false)
  const [renameError, setRenameError] = useState('')
  const [resultNotice, setResultNotice] = useState('')
  const [resultError, setResultError] = useState('')
  const [audioFile, setAudioFile] = useState<File>()
  const [videoFile, setVideoFile] = useState<File>()
  const [videoRoi,setVideoRoi]=useState<VideoRegion>()
  const [resume,setResume]=useState(loadVideoResume)
  const [discardOpen,setDiscardOpen]=useState(false)
  const [videoReading,setVideoReading]=useState(()=>readAsrSession().videoReading)
  const [audioTimelineOpen,setAudioTimelineOpen]=useState(true)
  useEffect(()=>{saveAsrSession({view,videoReading})},[view,videoReading])
  const [sceneReveal,setSceneReveal]=useState<{sceneId?:string;time:number;token:number}>()
  const [segmentReveal,setSegmentReveal]=useState<{time:number;token:number}>()
  const navigationSequence=useRef(0)
  const revealedSegmentToken=useRef<number|undefined>(undefined)
  useEffect(()=>{setSceneReveal(undefined);setSegmentReveal(undefined)},[selectedJobId])
  const [videoEnrollment,setVideoEnrollment]=useState<{jobId:string;speakerId:string;segmentIds:number[]}>()
  useEffect(()=>setVideoEnrollment(undefined),[selectedJobId])
  const isVideoTab=view==='video'
  const [autoGuideLimit,setAutoGuideLimit]=useState('')
  const [autoGuide,setAutoGuide]=useState(()=>{try{return localStorage.getItem('audio-intel:auto-guide')==='true'}catch{return false}})
  const [sceneDraft,setSceneDraft]=useState<SceneDetectionSettings>()
  const [connection,setConnection]=useState<OptimizationConfiguration>()
  const [connectionError,setConnectionError]=useState('')
  const [reloadConnection,setReloadConnection]=useState(0)
  const locked=isVideoTab?resume:undefined
  const sceneCapability=videoCapability?.scene_detection
  const sceneSettings=sceneCapability?(locked?(locked.params.video_scene_detection as SceneDetectionSettings??detectionDefaults(sceneCapability)):sceneDraft??loadDetection(sceneCapability)):undefined
  const [preferredDetail,setPreferredDetail]=useState(loadSceneDetail)
  const sceneDetail=locked?(locked.params.video_scene_detail as SceneDetail??'balanced'):preferredDetail
  const [preferredMode,setPreferredMode]=useState(loadSceneMode)
  const sceneMode=!sceneCapability?.modes?'custom':locked?(locked.params.video_scene_mode==='auto'?'auto':'custom'):preferredMode
  const invalidScene=sceneMode==='custom'&&Boolean(isVideoTab&&sceneSettings&&sceneCapability&&!validDetection(sceneSettings,sceneCapability))
  const savedOptions=locked?.params.guide_after_transcription as GuideOptions|undefined
  const wantsGuide=locked?Boolean(savedOptions):autoGuide
  const options:typeof savedOptions=followupSupported&&wantsGuide?(savedOptions??{...(autoGuideLimit?{max_llm_calls:Number(autoGuideLimit)}:{}),...(connection?.enabled?{profile_id:connection.profile_id,expected_service:{base_url:connection.base_url,model:connection.model}}:{})}):undefined
  const waitingForConfiguration=Boolean(options&&!locked&&(!connection?.enabled||(autoGuideLimit&&(!Number.isSafeInteger(Number(autoGuideLimit))||Number(autoGuideLimit)<1||Number(autoGuideLimit)>2147483647))))
  useEffect(()=>{
    if(view==='results'){setSceneDraft(undefined);return}
    setPreferredMode(loadSceneMode());setPreferredDetail(loadSceneDetail())
  },[view])
  useEffect(()=>{
    if(!followupSupported||!wantsGuide||view==='results'||locked)return
    const controller=new AbortController()
    setConnection(undefined);setConnectionError('')
    void request<OptimizationConfiguration>(optimizationSettingsPath,{signal:controller.signal})
      .then(value=>{if(!controller.signal.aborted)setConnection(value)})
      .catch(error=>{if(!controller.signal.aborted)setConnectionError(error.message)})
    return ()=>controller.abort()
  },[view,wantsGuide,followupSupported,locked,reloadConnection])
  function updateScene(value:SceneDetectionSettings){
    setSceneDraft(value)
    if(sceneCapability&&validDetection(value,sceneCapability))saveDetection(value)
  }
  const file=isVideoTab?videoFile:audioFile
  const setFile=(next:File|undefined)=>{if(isVideoTab){setVideoFile(next);if(!resume)setVideoRoi(undefined)}else setAudioFile(next)}
  const formats=isVideoTab?videoCapability?.formats:audioFormats
  const uploadLimit=isVideoTab?videoCapability?.max_upload_bytes:maxUploadBytes
  const [auditId,setAuditId]=useState<string>()
  const [groupsOpen,setGroupsOpen]=useState(false)
  const [groupSelectionWarning,setGroupSelectionWarning]=useState(false)
  const strengthDefaults={speech:gainStrengthCapability?.default??1,noise:noiseStrengthCapability?.default??.5}
  const [enhancementSettingsOpen,setEnhancementSettingsOpen]=useState(false)
  const enhancementAvailabilityNote=gainAvailable===true&&denoiseAvailable===true?'':t(`asr.enhancement.${gainAvailable===true&&denoiseAvailable===false?'denoiseOnlyUnavailable':gainAvailable===false&&denoiseAvailable===true?'gainOnlyUnavailable':gainAvailable===false&&denoiseAvailable===false?'bothUnavailable':'availabilityUnknown'}`)
  const strengthLabel=(value:number)=>value===0?t('asr.enhancement.skip'):`${Math.round(value*100)}%`
  const [preferences, setPreferences] = useState<AsrPreferences>(() => loadAsrPreferences(maxSpeakers,defaultComputeDevice,strengthDefaults))
  useEffect(()=>{const reset=()=>setPreferences(current=>({...current,hotwordListIds:[]}));addEventListener('audio-intel:library-replaced',reset);return()=>removeEventListener('audio-intel:library-replaced',reset)},[])
  const customEnhancementStrengths=preferences.speechEnhancementStrength!==strengthDefaults.speech||preferences.backgroundDenoiseStrength!==strengthDefaults.noise
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [uploadProgress,setUploadProgress]=useState<UploadProgress>()
  const [mediaError, setMediaError] = useState('')
  const [mediaLoading, setMediaLoading] = useState(true)
  const [enhancedPlayback,setEnhancedPlayback]=useState(false)
  const pendingAudioSwitch=useRef<{time:number;playing:boolean}|undefined>(undefined)
  const [query, setQuery] = useState(()=>readReadingFilter(selectedJobId).query)
  const deferredQuery = useDeferredValue(query)
  const segmentFilterGeneration=useRef(0)
  const [speakerFilter, setSpeakerFilter] = useState(()=>readReadingFilter(selectedJobId).speaker)
  const [visibleSegmentCount, setVisibleSegmentCount] = useState(()=>readReaderBookmark(`${selectedJobId}:segments`)?.visibleCount||segmentBatchSize)
  const [readerJobId,setReaderJobId]=useState(selectedJobId)
  if(readerJobId!==selectedJobId){
    const bookmark=readReaderBookmark(`${selectedJobId}:segments`)
    setReaderJobId(selectedJobId);setQuery(readReadingFilter(selectedJobId).query);setSpeakerFilter(readReadingFilter(selectedJobId).speaker);setVisibleSegmentCount(bookmark?.visibleCount||segmentBatchSize)
  }
  const [selectedSegments, setSelectedSegments] = useState<Set<number>>(() => new Set())
  const [wholeRename,setWholeRename]=useState(false)
  const [renameSpeaker, setRenameSpeaker] = useState<{
    id: string
    row:number
    currentIds:number[]
    key:string
    ids:number[]
    revision:number
    label: string
  }>()
  const [renameValue, setRenameValue] = useState('')
  const [renameNote, setRenameNote] = useState('')
  const [renamePersonId, setRenamePersonId] = useState('')
  const renamePersonValue = useMemo(() => voiceprintsState === 'ready' ? voiceprints.find(person =>
    person.id === renamePersonId && person.name === renameValue && (person.note || '') === renameNote,
  )?.id || '' : '', [voiceprints, voiceprintsState, renamePersonId, renameValue, renameNote])
  const [enrollmentTrack,setEnrollmentTrack]=useState<EnrollmentAudioTrack>('original')
  const [libraryOpen, setLibraryOpen] = useState(false)
  const libraryNameRef=useRef<HTMLInputElement>(null)
  const [libraryError,setLibraryError]=useState('')
  const [libraryAmbiguous,setLibraryAmbiguous]=useState(false)
  const [targetPersonId, setTargetPersonId] = useState('')
  const [newPersonName, setNewPersonName] = useState('')
  const [newPersonNote, setNewPersonNote] = useState('')
  const [newPersonHotword, setNewPersonHotword] = useState(true)
  const [newPersonGroupId, setNewPersonGroupId] = useState(ungroupedId)
  const [currentTime, setCurrentTime] = useState(0)
  const [playing, setPlaying] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  const audio = useRef<HTMLAudioElement>(null)
  const resultPanel = useRef<HTMLElement>(null)
  const segmentList = useRef<HTMLDivElement>(null)
  const selectWorkspace = (next: 'create'|'video'|'results') => {
    checkpointWorkspace()
    setView(next)
  }
  const loadMoreSentinel = useRef<HTMLDivElement>(null)
  const stopAt = useRef<number | undefined>(undefined)
  const uploadController=useRef<AbortController|undefined>(undefined)
  const asrJobs = useMemo(() => jobs.filter((job) => job.kind === 'asr'), [jobs])
  const selectedSummary = asrJobs.find((job) => job.id === selectedJobId)
  const visibleJobs = useMemo(() => visibleWorkspaceJobs(asrJobs, selectedSummary?.id), [asrJobs, selectedSummary?.id])
  const detail = selectedSummary ? jobDetails[selectedSummary.id] : undefined
  const selected = detail?.job
  const guide=useTranscriptGuide(guideSupported&&view==='results'&&selected?.state==='succeeded'?selected.id:undefined,selected?.updated_at)
  const published=guide.status?.guide
  const [overviewId,setOverviewId]=useState('')
  const overview=Boolean(published&&overviewId===published.id)
  const byAnchor=useMemo(()=>{
    const groups=new Map<string,GuideSection[]>()
    for(const chapter of published?.sections??[])for(const node of [chapter,...chapter.children??[]]){
      groups.set(node.anchor,[...groups.get(node.anchor)??[],node])
    }
    return groups
  },[published])
  function guideHeading(anchor:string){
    return byAnchor.get(anchor)?.map((section,i)=><header key={anchor+':'+i} className="reading-topic-heading">
      {published?.sections.includes(section)?<h2>{section.title}</h2>:<h3>{section.title}</h3>}<p>{section.method==='source_excerpt'&&<strong>{t('guide.excerpt')} · </strong>}{section.summary}</p></header>)
  }
  const changeVideoReading=(next:boolean)=>{
    checkpointWorkspace()
    setSceneReveal(undefined);setSegmentReveal(undefined);setVideoReading(next)
  }
  const [sceneDetectionOpen,setSceneDetectionOpen]=useState(false)
  useEffect(()=>setSceneDetectionOpen(false),[selected?.id])
  const result = selected?.result
  const textHeadings=useMemo(()=>{
    const headings=new Map<string,GuideSection[]>()
    const items=result?.segments?.filter(segment=>segment.text.trim())??[]
    let index=0
    for(const entries of byAnchor.values()){
      const section=entries[0]
      if(!items.length)break
      while(index+1<items.length&&items[index].end<=section.start)index++
      const anchor=result?.video?String(items[index].id):section.anchor
      const group=headings.get(anchor)??[]
      group.push(section)
      headings.set(anchor,group)
    }
    return headings
  },[byAnchor,result])
  const videoScenes=useVideoScenes(selected?.id,result)
  const enhancedAudio=result?.audio_enhancement?.playback_url
  const originalDownloadUrl=result?.playback_url?`${result.playback_url}${result.playback_url.includes('?')?'&':'?'}download=true`:undefined
  const playbackUrl=enhancedPlayback&&enhancedAudio?enhancedAudio:result?.playback_url||selected?.source_url||(selected?sourceUrl(selected.id):undefined)
  useReaderBookmark(selectedSummary?`${selectedSummary.id}:segments`:'',segmentList,{active:!overview&&(view==='results'&&!videoReading||view==='results'&&!result?.video),ready:Boolean(result)&&query===deferredQuery,visibleCount:visibleSegmentCount,query:deferredQuery.trim().toLocaleLowerCase(),speakerFilter})
  const filterOptions=useMemo(()=>speakerOptions(result),[result])
  useEffect(()=>{
    if(result&&selected?.id===selectedJobId&&speakerFilter!=='all'&&!filterOptions.some(option=>option.id===speakerFilter)){
      setSpeakerFilter('all')
      saveReadingFilter(selected.id,query,'all')
    }
  },[filterOptions,query,result,selected?.id,selectedJobId,speakerFilter])
  const speakerById = useMemo(() => new Map((result?.speakers || []).map((speaker) => [speaker.id, speaker])), [result?.speakers])
  const verification = renameSpeaker && renameSpeaker.key===renameSpeaker.id && speakerById.get(renameSpeaker.id)?.verification
  const alignmentDowngraded = Boolean(selected?.request.language === 'Auto' && selected.request.align === true && result?.timestamp_precision === 'segment' && result.language && !alignerLanguages.includes(result.language))
  const duration = result?.duration || 0
  const normalizedQuery = deferredQuery.trim().toLocaleLowerCase()
  const segments = useMemo(() => {
    const values = result?.segments || []
    return values.filter((segment) => segment.text.trim() && (!normalizedQuery || segment.text.toLocaleLowerCase().includes(normalizedQuery)) && matchesSpeaker(segment,speakerFilter))
  }, [result?.segments, normalizedQuery, speakerFilter])
  const searchEntries = useMemo(()=>segments.map(s=>({id:String(s.id),texts:[s.text]})),[segments])
  const visibleSegments = useMemo(() => segments.slice(0, visibleSegmentCount), [segments, visibleSegmentCount])
  const revealedSegmentId=segmentReveal&&Math.abs(currentTime-segmentReveal.time)<.01?segments[readingIndex(segments,segmentReveal.time)]?.id:undefined
  const activeSegmentIndex = useMemo(() => activeIntervalIndex(segments,currentTime), [currentTime, segments])
  const selectedRow = segments.find(s=>selectedSegments.has(s.id))
  const selectionSpeaker = selectedRow && displayId(selectedRow)
  const selectionLabel = selectedRow?.speaker_label || ''
  useEffect(()=>{
    if(!selectedSegments.size)return
    const visible=new Set(segments.map(s=>s.id))
    if([...selectedSegments].some(id=>!visible.has(id)))setSelectedSegments(new Set())
  },[segments,selectedSegments])
  const models: AsrModelCapability[] = asrModels.length
    ? asrModels
    : [
        {
          id: 'qwen3-asr-0.6b',
          name: 'Qwen3-ASR 0.6B',
          default: true,
          installed: true,
          installation_state: 'installed',
          revision: '',
          compute_devices: [
            {
              id: 'cpu',
              available: true,
              default: gpuAvailable === false,
              quantized: false,
              label: 'CPU',
              precision: 'FP32',
            },
            {
              id: 'gpu',
              available: gpuAvailable !== false,
              default: gpuAvailable !== false,
              quantized: false,
              label: 'GPU',
              precision: 'BF16',
            },
          ],
        },
      ]
  const chosenModel = models.find((item) => item.id === preferences.model) || models.find((item) => item.default) || models[0]
  const gpuCapability = chosenModel.compute_devices.find((item) => item.id === 'gpu')
  const { language, speakerCount: speakers, align, useVoiceprints, computeDevice, accelerateSingleTask } = preferences
  const model = chosenModel.id
  const effectiveComputeDevice: ComputeDevice = computeDevice === 'gpu' && gpuCapability?.available === false ? 'cpu' : computeDevice
  const manualGroups=preferences.voiceprintGroupMode==='selected'
  const scopeGroups=voiceprintGroups.filter(group=>!manualGroups||preferences.voiceprintGroupIds.includes(group.id))
  const scopeLabel=voiceprintGroupsState==='ready'?t('workspaceUx.voiceprintScope',{groups:manualGroups?scopeGroups.map(group=>groupLabel(group,t('voiceprintGroups.ungrouped'))).join('、'):t('voiceprintGroups.allGroups'),count:scopeGroups.reduce((total,group)=>total+group.person_count,0)}):t(voiceprintGroupsState==='error'?'voiceprintGroups.failed':'voiceprintGroups.loading')
  const groupSelectionIssue=useVoiceprints&&manualGroups?(voiceprintGroupsState!=='ready'?t('voiceprintGroups.failed'):!preferences.voiceprintGroupIds.length?t('voiceprintGroups.chooseAtLeastOne'):''):''
  const selectedHotwordIds = useMemo(() => new Set(preferences.hotwordListIds), [preferences.hotwordListIds])
  const matchingHotwords = hotwordLists.filter(item=>hotwordListDisplayName(item,t).toLocaleLowerCase().includes(hotwordQuery.trim().toLocaleLowerCase()))
  const selectedHotwordStats = useMemo(() => hotwordStats(hotwordLists, selectedHotwordIds), [hotwordLists, selectedHotwordIds])
  const selectedHotwordIssue = hotwordLimitIssue(selectedHotwordIds.size, selectedHotwordStats, hotwordLimits, t('asr.hotwords.currentSelection'), t)
  const fileLimitError=file?uploadLimitMessage(file,uploadLimit,t,i18n.resolvedLanguage||'zh-CN'):''
  const submitLabel=uploadProgress?.phase==='verifying'?t('video.verifying'):uploadProgress?.phase==='creating'?t('asr.submit.creating'):uploadProgress?.phase==='uploading'&&uploadProgress.percent!==undefined?t('asr.submit.uploading',{percent:uploadProgress.percent}):uploadProgress?t('asr.submit.preparing'):busy?t('common.states.processing'):t('asr.submit.start')
  const hotwordSelectionIssue = (item: HotwordList) => {
    if (selectedHotwordIds.has(item.id)) return ''
    if (!item.term_count) return t('asr.hotwords.emptySystemList')
    const ids = new Set(selectedHotwordIds)
    ids.add(item.id)
    return hotwordLimitIssue(ids.size, hotwordStats(hotwordLists, ids), hotwordLimits, t('asr.hotwords.selectionWouldExceed',{name:hotwordListDisplayName(item,t)}), t)
  }
  const updatePreference = <K extends keyof AsrPreferences>(key: K, value: AsrPreferences[K]) =>
    setPreferences((current) => {
      const next = { ...current, [key]: value }
      saveAsrPreferences(next)
      return next
    })

  useEffect(() => {
    if (speakers !== 'auto' && Number(speakers) > maxSpeakers) updatePreference('speakerCount', 'auto')
  }, [maxSpeakers, speakers])
  useEffect(() => {
    if (hotwordsState !== 'ready') return
    const selectableIds = new Set(hotwordLists.filter((item) => item.term_count > 0).map((item) => item.id))
    setPreferences((current) => {
      const hotwordListIds = current.hotwordListIds.filter((id) => selectableIds.has(id))
      if (hotwordListIds.length === current.hotwordListIds.length) return current
      const next = { ...current, hotwordListIds }
      saveAsrPreferences(next)
      return next
    })
  }, [hotwordLists, hotwordsState])
  useEffect(() => {
    if (view === 'results' && selectedSummary?.state === 'succeeded') loadJobDetail(selectedSummary)
  }, [loadJobDetail, selectedSummary, view])
  useEffect(()=>{if(view==='results'&&jobsReady&&selectedJobId&&!selectedSummary)restoreSelected()},[view,jobsReady,selectedJobId,selectedSummary,restoreSelected])
  useEffect(() => {
    if (view === 'results' && jobsReady && !selectedJobId && asrJobs[0]) onSelect(asrJobs[0])
  }, [view, jobsReady, selectedJobId, asrJobs, onSelect])
  useEffect(() => { if (view !== 'results') audio.current?.pause() }, [view])
  useEffect(()=>()=>uploadController.current?.abort(),[])
  useEffect(()=>{
    if(!isVideoTab)return
    const saved=loadVideoResume();setResume(saved)
    if(!saved)return
    const p=saved.params
    setPreferences(current=>({...current,model:String(p.model||current.model),language:String(p.language||'Auto'),speakerCount:p.speaker_count?String(p.speaker_count):'auto',align:p.align!==false,useVoiceprints:p.use_voiceprint_library!==false,computeDevice:p.compute_device==='cpu'?'cpu':'gpu',accelerateSingleTask:p.accelerate_single_task!==false,audioEnhancement:combinedAudioEnhancement(p.speech_enhancement,p.background_denoise,p.audio_enhancement==='auto'?'auto':'off'),speechEnhancementStrength:typeof p.speech_enhancement_strength==='number'?p.speech_enhancement_strength:strengthDefaults.speech,backgroundDenoiseStrength:typeof p.background_denoise_strength==='number'?p.background_denoise_strength:strengthDefaults.noise,hotwordListIds:Array.isArray(p.hotword_list_ids)?p.hotword_list_ids as string[]:[],voiceprintGroupMode:Array.isArray(p.voiceprint_group_ids)?'selected':'all',voiceprintGroupIds:Array.isArray(p.voiceprint_group_ids)?p.voiceprint_group_ids as string[]:[]}))
    setVideoRoi(p.video_roi as VideoRegion|undefined)
  },[isVideoTab])
  useEffect(() => {
    const player = audio.current
    if (player) {
      player.pause()
      player.currentTime = 0
      player.load()
    }
    stopAt.current = undefined
    pendingAudioSwitch.current=undefined
    setEnhancedPlayback(false)
    setCurrentTime(0)
    setPlaying(false)
    setMediaError('')
    setMediaLoading(true)
    setSelectedSegments(new Set())
    setRenameSpeaker(undefined)
    setLibraryOpen(false)
    setResultError('')
    setResultNotice('')
  }, [selectedSummary?.id])

  useEffect(() => {
    if (activeSegmentIndex < visibleSegmentCount) return
    setVisibleSegmentCount(Math.ceil((activeSegmentIndex + 1) / segmentBatchSize) * segmentBatchSize)
  }, [activeSegmentIndex, visibleSegmentCount])
  useEffect(()=>{
    if(!segmentReveal||(result?.video&&videoReading)||query!==deferredQuery||revealedSegmentToken.current===segmentReveal.token)return
    const index=readingIndex(segments,segmentReveal.time)
    if(index<0)return
    if(index>=visibleSegmentCount){setVisibleSegmentCount(index+1);return}
    const node=[...segmentList.current?.querySelectorAll<HTMLElement>('[data-reader-id]')||[]].find(node=>node.dataset.readerId===String(segments[index].id))
    if(node&&segmentList.current){revealedSegmentToken.current=segmentReveal.token;revealReadingNode(segmentList.current,node,true)}
  },[segmentReveal,result?.video,videoReading,segments,visibleSegmentCount,query,deferredQuery])
  function updateVideoResult(id:string,next:JobResult){
    onJobResultUpdated(id,next)
    guide.reload()
  }
  const revealTimelineTime=useCallback((time:number)=>{
    const token=++navigationSequence.current
    if(selectedJobId)saveReadingFilter(selectedJobId,'','all')
    if(result?.video&&videoReading){
      setQuery('');setSpeakerFilter('all')
      const items=videoScenes.data?.scenes||[]
      const scene=items[readingIndex(items,time)]
      setSceneReveal({sceneId:scene?.id,time,token})
    }else {setQuery('');setSpeakerFilter('all');setSegmentReveal({time,token})}
  },[result?.video,videoReading,videoScenes.data,selectedJobId])
  function seekScene(scene:VideoScene){
    stopAt.current=undefined
    seekWord(scene.start)
    revealTimelineTime(scene.start)
  }
  const loadMoreSegments = useCallback(() => setVisibleSegmentCount((current) => Math.min(segments.length, current + segmentBatchSize)), [segments.length])
  useEffect(() => {
    const root = segmentList.current
    const target = loadMoreSentinel.current
    if (view !== 'results' || query!==deferredQuery || !root || !target || visibleSegmentCount >= segments.length) return
    let active=true
    const generation=segmentFilterGeneration.current
    const observer = new IntersectionObserver((entries) => {if(active&&generation===segmentFilterGeneration.current&&entries.some((entry) => entry.isIntersecting))loadMoreSegments()}, {root,rootMargin:'0px 0px 360px'})
    observer.observe(target)
    return () => {active=false;observer.disconnect()}
  }, [loadMoreSegments, segments.length, visibleSegmentCount, view, videoReading,query,deferredQuery])
  useEffect(() => {
    if (!revealRequest) return
    setView('results')
    const frame = requestAnimationFrame(() => {
      document.querySelector<HTMLElement>('#main-content')?.scrollTo({top:0,left:0,behavior:'auto'})
      window.scrollTo({top:0,left:0,behavior:'auto'})
      resultPanel.current?.focus({preventScroll:true})
      onRevealHandled(revealRequest.token)
    })
    return () => cancelAnimationFrame(frame)
  }, [onRevealHandled, revealRequest])


  useEffect(()=>{
    if(voiceprintGroupsState!=='ready'||preferences.voiceprintGroupMode!=='selected')return
    const ids=preferences.voiceprintGroupIds.filter(id=>voiceprintGroups.some(group=>group.id===id))
    if(ids.length!==preferences.voiceprintGroupIds.length){setGroupSelectionWarning(true);setPreferences(current=>{const next={...current,voiceprintGroupIds:ids};saveAsrPreferences(next);return next})}
  },[voiceprintGroups,voiceprintGroupsState,preferences.voiceprintGroupMode,preferences.voiceprintGroupIds])

  const submit = async () => {
    if(groupSelectionIssue){setError(groupSelectionIssue);setGroupsOpen(true);return}
    if (selectedHotwordIds.size && hotwordsState !== 'ready') { setError(t('asr.workspace.hotwordsUnavailable')); return }
    if (selectedHotwordIssue) {
      setError(selectedHotwordIssue)
      return
    }
    if (!file) {
      input.current?.click()
      return
    }
    if(fileLimitError){setError(fileLimitError);return}
    setBusy(true)
    setError('')
    setNotice('')
    try {
      const controller=new AbortController()
      uploadController.current=controller
      const data = new FormData()
      if(options)data.set('guide_after_transcription',JSON.stringify(options))
      data.set('file', file)
      const modified=new Date(file.lastModified)
      const offset=-modified.getTimezoneOffset()
      const two=(v:number)=>String(v).padStart(2,'0')
      const fileTimes:Record<string,string>={}
      if(Number.isFinite(offset)&&file.lastModified>0){
        const local=new Date(modified.getTime()+offset*60000).toISOString().slice(0,19)
        fileTimes.source_modified_at=local+(offset<0?'-':'+')+two(Math.floor(Math.abs(offset)/60))+':'+two(Math.abs(offset)%60)
        data.set('source_modified_at',fileTimes.source_modified_at)
      }
      data.set('model', model)
      data.set('language', language)
      data.set('speaker_count', speakers)
      data.set('diarize', 'true')
      data.set('align', String(align))
      data.set('use_voiceprint_library', String(useVoiceprints))
      if(manualGroups)data.set('voiceprint_group_ids',JSON.stringify(preferences.voiceprintGroupIds))
      data.set('export_formats', 'json,srt,vtt,txt')
      data.set('compute_device', effectiveComputeDevice)
      data.set('accelerate_single_task', String(accelerateSingleTask))
      data.set('audio_enhancement',preferences.audioEnhancement)
      const strengthParams=gainStrengthCapability&&noiseStrengthCapability?{speech_enhancement_strength:preferences.speechEnhancementStrength,background_denoise_strength:preferences.backgroundDenoiseStrength}:{}
      for(const [name,value] of Object.entries(strengthParams))data.set(name,String(value))
      if (selectedHotwordIds.size) data.set('hotword_list_ids', [...selectedHotwordIds].join(','))
      const job = isVideoTab?await submitVideo(file,{...fileTimes,...(options?{guide_after_transcription:options}:{}),model,language,speaker_count:speakers==='auto'?null:Number(speakers),diarize:true,align,use_voiceprint_library:useVoiceprints,...(manualGroups?{voiceprint_group_ids:preferences.voiceprintGroupIds}:{}),compute_device:effectiveComputeDevice,accelerate_single_task:accelerateSingleTask,audio_enhancement:preferences.audioEnhancement,...strengthParams,hotword_list_ids:[...selectedHotwordIds],video_roi:videoRoi||null,...(videoCapability?.scene_detection?(sceneMode==='auto'?{video_scene_mode:'auto',...(sceneCapability?.detail_levels?{video_scene_detail:sceneDetail}:{})}:{video_scene_detection:sceneSettings}):{})},{signal:controller.signal,onProgress:setUploadProgress}):await api.submitAsr(data,{signal:controller.signal,onProgress:setUploadProgress})
      onJobSubmitted(job)
      setLastSubmitted(job)
      onSelect(job)
      setFile(undefined)
      setNotice(t('asr.notices.submitted'))
      if (input.current) input.current.value = ''
    } catch (cause) {
      if(isUploadCancelled(cause))setNotice(t(isVideoTab?'video.paused':'asr.notices.uploadCancelled'))
      else setError((cause as Error).message)
    } finally {
      setResume(loadVideoResume())
      uploadController.current=undefined
      setUploadProgress(undefined)
      setBusy(false)
    }
  }
  const switchAudio = (enhanced:boolean) => {
    if(enhanced===enhancedPlayback||!audio.current||!enhancedAudio)return
    pendingAudioSwitch.current={time:audio.current.currentTime,playing:!audio.current.paused}
    audio.current.pause()
    setMediaError('');setMediaLoading(true);setEnhancedPlayback(enhanced)
  }
  const play = async () => {
    const player = audio.current
    if (!player) return
    setMediaError('')
    stopAt.current = undefined
    try {
      if (player.paused) await player.play()
      else player.pause()
    } catch {
      setMediaError(t('asr.results.playbackError'))
    }
  }
  const playSegment = useCallback(async (segment: Segment) => {
    const player = audio.current
    if (!player) return
    setMediaError('')
    player.currentTime = segment.start
    setCurrentTime(segment.start)
    stopAt.current = segment.end
    try {
      await player.play()
    } catch {
      setMediaError(t('asr.results.playbackError'))
    }
  }, [])
  const seekWord = useCallback((start: number) => {
    const player = audio.current
    if (player) {
      player.currentTime = start
      setCurrentTime(start)
    }
  }, [])
  const seek = useCallback((ratio: number) => {
    const player = audio.current
    if (!player || !duration) return
    stopAt.current = undefined
    player.currentTime = Math.max(0, Math.min(duration, ratio * duration))
    const time = player.currentTime
    setCurrentTime(time)
    if (overview) return
    revealTimelineTime(time)
  }, [duration, overview, selectedJobId, query, speakerFilter, revealTimelineTime])
  const chooseFile=(next?:File)=>{if(!next)return;const extension=next.name.split('.').pop()?.toLowerCase();if(formats&&!formats.includes(extension||'')){setError(t('video.unsupportedFormat'));return}setFile(next);setError('');setNotice('')}
  const chooseDropped = (event: React.DragEvent<HTMLElement>) => {
    event.preventDefault()
    const next = event.dataTransfer.files[0]
    chooseFile(next)
  }
  const toggleSegment = useCallback(
    (segment: Segment) =>
      setSelectedSegments((current) => {
        const next = new Set(current)
        if (next.has(segment.id)) next.delete(segment.id)
        else next.add(segment.id)
        return next
      }),
    [],
  )
  const resetSegmentFilter=(nextQuery:string,nextSpeaker:string)=>{
    if(selectedSummary)saveReadingFilter(selectedSummary.id,nextQuery,nextSpeaker)
    if(nextQuery.trim().toLocaleLowerCase()===query.trim().toLocaleLowerCase()&&nextSpeaker===speakerFilter)return
    checkpointWorkspace();segmentFilterGeneration.current++
    if(selectedSummary)saveReaderBookmark(`${selectedSummary.id}:segments`,{anchorId:'',time:0,offset:0,scrollTop:0,visibleCount:segmentBatchSize,query:nextQuery.trim().toLocaleLowerCase(),speakerFilter:nextSpeaker})
    setVisibleSegmentCount(segmentBatchSize)
  }
  const changeSpeakerFilter = (next: string) => {
    resetSegmentFilter(query,next)
    if (selectionSpeaker && next !== 'all' && next !== selectionSpeaker) setSelectedSegments(new Set())
    setSpeakerFilter(next)
  }
  const openRename = useCallback((segment: Segment,currentIds=[segment.id]) => {
    setRenameError('')
    setRenamePersonId('')
    setWholeRename(false)
    const key=displayId(segment)
    const ids=(result?.segments||[]).filter(s=>s.text.trim()&&displayId(s)===key).map(s=>s.id)
    setRenameSpeaker({ id: segment.speaker, label: segment.speaker_label, key, ids, currentIds, row:segment.id, revision:result?.speaker_revision??0 })
    const identity = segment.voiceprint_match ? {name:segment.voiceprint_match.name,note:segment.voiceprint_match.note || ''} : speakerIdentity(speakerById.get(segment.speaker), segment.speaker_label)
    setRenameValue(identity.name)
    setRenameNote(identity.note)
  }, [speakerById,result])
  const saveRename = async () => {
    if (!selected || !renameSpeaker || !renameValue.trim()) return
    setRenameBusy(true)
    setRenameError('')
    try {
      const next = await api.renameSpeaker(selected.id, renameSpeaker.id, renameValue.trim(), renameNote.trim() || null,{
        display_id:renameSpeaker.key,segment_ids:wholeRename?renameSpeaker.ids:renameSpeaker.currentIds,whole:wholeRename,revision:renameSpeaker.revision
      })
      const updated = next.segments?.find(segment => segment.id === renameSpeaker.row)
      const updatedId = updated ? displayId(updated) : 'all'
      if(selectedSegments.size>1)setSelectedSegments(new Set())
      if(speakerFilter!=='all'&&!speakerOptions(next).some(option=>option.id===speakerFilter)){
        const replacement=updatedId
        resetSegmentFilter(query,replacement)
        setSpeakerFilter(replacement)
      }
      const updatedLabel = updated?.speaker_label || renameValue.trim()
      onJobResultUpdated(selected.id, next)
      setRenameSpeaker(undefined)
      setResultNotice(t('asr.notices.renamed',{from:renameSpeaker.label,to:updatedLabel}))
    } catch (cause) {
      setRenameError((cause as Error).message)
    } finally {
      setRenameBusy(false)
    }
  }
  const openLibrary = () => {
    setEnrollmentTrack('original')
    const speaker = selectedRow ? displaySpeaker(result,selectedRow) : undefined
    const {identity,match,ambiguous}=enrollmentPerson(speaker,selectionLabel,voiceprints)
    setLibraryError('')
    setLibraryAmbiguous(ambiguous)
    setTargetPersonId(match?.id || (ambiguous?'__choose__':''))
    setNewPersonName(/^Speaker[ _]\d+$/i.test(identity.name) ? '' : identity.name)
    setNewPersonNote(identity.note)
    setNewPersonHotword(true)
    setNewPersonGroupId(ungroupedId)
    setLibraryOpen(true)
  }
  const addToLibrary = async () => {
    if (!selected || !selectedSegments.size || !selectedRow || segments.filter(s=>selectedSegments.has(s.id)&&displayId(s)===selectionSpeaker).length!==selectedSegments.size || targetPersonId==='__choose__') return
    setLibraryBusy(true)
    setLibraryError('')
    let creatingPerson=!targetPersonId
    let created=false
    try {
      let personId = targetPersonId
      if (!personId) {
        if (voiceprintGroupsState!=='ready'||!voiceprintGroups.some(group=>group.id===newPersonGroupId)) throw new Error(t('voiceprintGroups.unavailable'))
        if (!newPersonName.trim()) throw new Error(t('asr.library.nameRequired'))
        const person = await api.addVoiceprintPerson(newPersonName.trim(), newPersonNote.trim() || null, newPersonHotword, newPersonGroupId)
        personId = person.id
        setTargetPersonId(personId)
        created = true
        creatingPerson = false
      }
      await api.addAsrSamples(personId, selected.id, [...selectedSegments],enrollmentTrack)
      setSelectedSegments(new Set())
      setLibraryOpen(false)
      setResultNotice(t('asr.notices.addedToVoiceprints'))
      if(!created)await refreshVoiceprints().catch(cause=>setResultError((cause as Error).message))
    } catch (cause) {
      setLibraryError(cause instanceof HttpError&&cause.status===409&&creatingPerson?t('voiceprintNames.personConflict'):(cause as Error).message)
      if(creatingPerson&&cause instanceof HttpError&&cause.status===422)await refreshVoiceprintGroups().catch(()=>undefined)
      if(creatingPerson)libraryNameRef.current?.focus()
    } finally {
      if(created)await refreshPeopleAndHotwords().catch(cause=>setResultError((cause as Error).message))
      setLibraryBusy(false)
    }
  }
  const resetPreferences = () => {
    const next = { ...defaultAsrPreferences, speechEnhancementStrength:strengthDefaults.speech,backgroundDenoiseStrength:strengthDefaults.noise,computeDevice: defaultComputeDevice, hotwordListIds: [] }
    clearAsrPreferences()
    saveAsrPreferences(next)
    setPreferences(next)
    setNotice(t('asr.defaultsRestored'))
    setError('')
  }

  const segmentTools=(<div className="transcript-tools">
              {selected&&result?.voiceprint_library?.enabled&&<button className="icon-button audit-trigger" title={t('audit.title')} aria-label={t('audit.title')} onClick={()=>setAuditId(selected.id)}><Layers size={18}/></button>}
              <Search size={18} />
              <input value={query} onChange={(event) => {resetSegmentFilter(event.target.value,speakerFilter);setQuery(event.target.value)}} placeholder={t('optimization.searchOriginal')} />
              <select aria-label={t('asr.results.filterSpeaker')} value={speakerFilter} onChange={(event) => changeSpeakerFilter(event.target.value)}>
                <option value="all">{t('asr.results.allSpeakers')}</option>
                {filterOptions.map((speaker) => (
                  <option key={speaker.id} value={speaker.id}>
                    {speaker.label}
                  </option>
                ))}
              </select>
              {query||speakerFilter!=='all'?<button className="button" onClick={()=>{resetSegmentFilter('','all');setQuery('');changeSpeakerFilter('all')}}>{t('optimization.clearFilters')}</button>:null}
              {!overview?<span className="transcript-count">{t('optimization.originalCount',{count:segments.length,total:result?.segments?.filter(s=>s.text.trim()).length||0})}</span>:null}
            </div>)
  const seekVideo = useCallback((seconds:number)=>{stopAt.current=undefined;seekWord(seconds)},[seekWord])
  const navigateReading=useCallback((time:number)=>{seekVideo(time);revealTimelineTime(time)},[seekVideo,revealTimelineTime])
  const renameVideo = useCallback((ids:number[])=>{const segment=result?.segments?.find(item=>item.id===ids[0]);if(segment)openRename(segment,ids)},[result?.segments,openRename])
  const enrollVideo = useCallback((speakerId:string,segmentIds:number[])=>{
    const row=result?.segments?.find(s=>s.id===segmentIds[0])
    if(!selected?.id||!row)return
    audio.current?.pause()
    setVideoEnrollment({jobId:selected.id,speakerId:displayId(row),segmentIds})
  },[selected?.id,result])
  const selectionActions=!overview && selectedSegments.size ? (
              <div className="segment-selection" role="region" aria-label={t('asr.results.selectionActions')}>
                <b>
                  {t('asr.results.selectedSegments',{count:selectedSegments.size,speaker:selectionLabel})}
                </b>
                <button onClick={openLibrary}>
                  <UserPlus size={16} />
                  {t('asr.results.addToVoiceprints')}
                </button>
                <button className="icon-button" aria-label={t('asr.results.clearSelection')} onClick={() => setSelectedSegments(new Set())}>
                  <X />
                </button>
              </div>
            ) : null
  return (
    <div className={`workbench hud-page asr-workspace${view==='results'?' view-results':''}`}>
      <div className="asr-tabs workspace-tabs" role="tablist" aria-label={t('asr.title')} onKeyDown={event=>{
        if(busy)return
        const tabs=Array.from(event.currentTarget.querySelectorAll<HTMLButtonElement>('[role=tab]'))
        const index=tabs.indexOf(document.activeElement as HTMLButtonElement)
        const next=event.key==='Home'?0:event.key==='End'?tabs.length-1:event.key==='ArrowRight'?(index+1)%tabs.length:event.key==='ArrowLeft'?(index+tabs.length-1)%tabs.length:-1
        if(next<0)return
        event.preventDefault();tabs[next]?.focus();selectWorkspace((tabs[next]?.dataset.view||'create') as 'create'|'video'|'results')
      }}>
        {(['create',...(videoCapability?.supported?['video' as const]:[]),'results'] as const).map(item=><button key={item} data-view={item} disabled={busy} id={`asr-tab-${item}`} role="tab" aria-selected={view===item} aria-controls={item==='results'?'asr-results':'asr-create'} tabIndex={view===item?0:-1} onClick={()=>selectWorkspace(item)}>{t(`asr.workspace.${item}`)}</button>)}
      </div>
      <aside className="control-panel asr-create resizable-workbench" id="asr-create" role="tabpanel" aria-labelledby={isVideoTab?'asr-tab-video':'asr-tab-create'} hidden={view==='results'}>
      <div className={`asr-upload${file?' has-file':''}`} id="asr-input-pane">

        <input ref={input} hidden type="file" accept={formats?formats.map(item=>'.'+item).join(','):isVideoTab?'video/*':'audio/*'} disabled={busy} onChange={(event) => chooseFile(event.target.files?.[0])} />
        {!file?<button className="dropzone" disabled={busy} onClick={() => input.current?.click()} onDragOver={(event) => event.preventDefault()} onDrop={chooseDropped}>
          <UploadCloud size={44} />
          <b>{t(isVideoTab?'video.dropzone':'asr.dropzone.title')}</b>
          <span>{formats?.map(item=>item.toUpperCase()).join(' / ')||t('asr.dropzone.formats')}</span>
        </button>:<div className="asr-file-info" onDragOver={event=>event.preventDefault()} onDrop={chooseDropped}><span><b>{file.name}</b><small>{size(file.size,i18n.resolvedLanguage)}</small></span><div className="asr-file-actions"><button className="button" disabled={busy} onClick={()=>input.current?.click()}>{t('workspaceSplit.changeFile')}</button><button className="button" disabled={busy} onClick={()=>{setFile(undefined);if(input.current)input.current.value='';setError('')}}>{t('asr.workspace.removeFile')}</button></div></div>}
        <p>{t('video.uploadLimit',{limit:size(uploadLimit||0,i18n.resolvedLanguage)})}</p>
        <p>{t(isVideoTab?'video.uploadHelp':'asr.subtitle')}</p>
        {isVideoTab&&resume?<div className="video-resume"><p>{t('video.resumeNotice',{name:resume.name})}</p><button className="button" disabled={busy} onClick={()=>setDiscardOpen(true)}>{t('video.discard')}</button></div>:null}
        {followupSupported?<fieldset className="upload-followup" disabled={busy||Boolean(locked)}>
          <legend>{t('guide.title')}</legend>
          <SettingToggleRow id="asr-auto-guide" label={t('guide.auto')} description={t('uploadOptions.remember')} checked={wantsGuide} onChange={value=>{setAutoGuide(value);try{localStorage.setItem('audio-intel:auto-guide',String(value))}catch{}}}/>
          {options?<>
            {!locked&&<label>{t('guide.limit')}<input type="number" min="1" placeholder={t('guide.autoLimit')} value={autoGuideLimit} onChange={e=>setAutoGuideLimit(e.target.value)}/></label>}
            {!locked?(connectionError?<p role="alert">{connectionError} <button className="button" onClick={()=>setReloadConnection(n=>n+1)}>{t('common.actions.retry')}</button></p>:!connection?<p role="status">{t('common.states.loading')}</p>:connection.enabled?<div><ProfileChoice value={connection} onChange={setConnection}/>{needsServiceNotice(connection.base_url)?<> · {connection.base_url}<br/>{t('optimization.serviceNotice')}</>:null}</div>:<p>{t('uploadOptions.unavailable')} <a href="#system">{t('optimization.configure')}</a></p>):null}
          </>:null}
        </fieldset>:null}
        {isVideoTab&&sceneCapability&&sceneSettings?<fieldset className="upload-followup" disabled={busy||Boolean(locked)}>
          <legend>{t('sceneDetection.title')}</legend>
          {sceneCapability.modes?<SceneModeChoice value={sceneMode} disabled={busy||Boolean(locked)} onChange={mode=>{setPreferredMode(mode);saveSceneMode(mode)}}/>:null}
          {sceneMode==='auto'&&sceneCapability.detail_levels?<SceneDetailChoice value={sceneDetail} disabled={busy||Boolean(locked)} onChange={v=>{setPreferredDetail(v);saveSceneDetail(v)}}/>:null}
          {sceneMode==='custom'?<><SceneDetectionFields values={sceneSettings} capability={sceneCapability} disabled={busy||Boolean(locked)} onChange={updateScene}/>
          <button className="button" onClick={()=>updateScene(detectionDefaults(sceneCapability))}>{t('sceneDetection.reset')}</button></>:null}
        </fieldset>:null}
        {isVideoTab&&file?<VideoRegionPicker file={file} value={videoRoi} onChange={setVideoRoi} disabled={busy||Boolean(resume)}/>:null}
      </div>
      <WorkbenchDivider workbench="asr"/>
      <section className={`asr-settings${settingsOpen?' expanded':''}`} id="asr-settings-pane">
        <div className="settings-heading"><button className="asr-settings-toggle" aria-expanded={!compact||settingsOpen} aria-controls="asr-settings-body" onClick={()=>{if(compact)setSettingsOpen(value=>!value)}}>{t('asr.workspace.settings')} · {effectiveComputeDevice.toUpperCase()}{compact&&!settingsOpen?<small className="asr-voiceprint-status">{t(useVoiceprints?'asr.voiceprints.enabled':'asr.voiceprints.disabled')}</small>:null}</button><button className="reset-settings" title={t('asr.restoreDefaults')} aria-label={t('asr.restoreDefaults')} onClick={resetPreferences}><RotateCcw size={16}/></button></div>
        {compact&&(!settingsOpen||!advancedOpen)&&computeDevice==='gpu'&&effectiveComputeDevice==='cpu'?<p className="notice">{computeUnavailableReason(gpuCapability,t)}</p>:null}
        {selectedHotwordIds.size>0&&hotwordsState!=='ready'?<ResourceStatePanel state={hotwordsState} loadingLabel={t('asr.workspace.loadingHotwords')} errorLabel={t('asr.workspace.hotwordsUnavailable')} retry={()=>void refreshHotwords().catch(()=>undefined)}/>:null}
        {selectedHotwordIssue?<p id="asr-hotword-submit-error" className="error" role="alert">{selectedHotwordIssue}</p>:null}
        <fieldset id="asr-settings-body" className="asr-settings-body" disabled={busy||(isVideoTab&&Boolean(resume))}>
        <label>
          {t('asr.language')}
          <select value={language} onChange={(event) => updatePreference('language', event.target.value)}>
            {asrLanguages.map((item) => (
              <option key={item} value={item}>
                {item === 'Auto' ? t('common.languages.Auto') : item}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t('asr.speakerCount')}
          <select value={speakers} onChange={(event) => updatePreference('speakerCount', event.target.value)}>
            <option value="auto">{t('asr.auto')}</option>
            {Array.from({ length: maxSpeakers }, (_, index) => index + 1).map((value) => (
              <option key={value}>{value}</option>
            ))}
          </select>
        </label>
        <label>
          {t('asr.timestamps.label')}
          <select value={align ? 'word' : 'segment'} onChange={(event) => updatePreference('align', event.target.value === 'word')}>
            <option value="word">{t('asr.timestamps.word')}</option>
            <option value="segment">{t('asr.timestamps.segment')}</option>
          </select>
        </label>
        <section className="asr-processing-options" aria-label={t('asr.processingOptions')}>
          <h2>{t('asr.processingOptions')}</h2>
          <SettingToggleRow id="asr-voiceprints" label={t('asr.voiceprints.label')} description={t('asr.voiceprints.description')} checked={useVoiceprints} onChange={checked=>updatePreference('useVoiceprints',checked)} help={t('asr.voiceprints.help')} helpLabel={t('asr.voiceprints.label')}>
            {useVoiceprints?<><span className="voiceprint-scope-summary">{scopeLabel}</span>
              <button type="button" className="button voiceprint-scope-button" aria-label={t('voiceprintGroups.scopeButton')} onClick={()=>{setGroupsOpen(true);void refreshVoiceprints().catch(()=>{})}}><Layers size={16}/>{t('workspaceUx.changeScope')}</button>
            </>:null}
          </SettingToggleRow>
          <SettingToggleRow id="asr-acceleration" label={t('asr.acceleration')} description={t('asr.accelerationDescription')} checked={accelerateSingleTask} onChange={checked=>updatePreference('accelerateSingleTask',checked)} help={t('asr.accelerationHelp')}/>
          <SettingToggleRow id="asr-enhancement" label={t('asr.enhancement.label')} description={t('asr.enhancement.description')} checked={preferences.audioEnhancement==='auto'} onChange={checked=>updatePreference('audioEnhancement',checked?'auto':'off')} help={t('asr.enhancement.help')} helpLabel={t('asr.enhancement.helpLabel')}>
            {preferences.audioEnhancement==='off'||(gainStrengthCapability&&noiseStrengthCapability)||enhancementAvailabilityNote?<>
            {preferences.audioEnhancement==='off'?<span>{t('asr.enhancement.originalAudio')}</span>:gainStrengthCapability&&noiseStrengthCapability?<>
              <span>{t('asr.enhancement.savedStrengths',{gain:strengthLabel(preferences.speechEnhancementStrength),noise:strengthLabel(preferences.backgroundDenoiseStrength)})}</span>
              {customEnhancementStrengths?<span className="setting-toggle-custom">{t('asr.enhancement.custom')}</span>:null}
            </>:null}
            {gainStrengthCapability&&noiseStrengthCapability?<button type="button" className="button enhancement-settings-button" aria-label={t('asr.enhancement.settings')} disabled={preferences.audioEnhancement==='off'} onClick={()=>setEnhancementSettingsOpen(true)}>{t('asr.enhancement.adjust')}</button>:null}
            {preferences.audioEnhancement==='off'?gainStrengthCapability&&noiseStrengthCapability?<p className="setting-toggle-note">{t('asr.enhancement.enableToAdjust')}</p>:null:enhancementAvailabilityNote?<p className="setting-toggle-note" role="note">{enhancementAvailabilityNote}</p>:null}
            </>:null}
          </SettingToggleRow>
        </section>
        <div className={`asr-advanced${advancedOpen?' expanded':''}`}><button type="button" className="asr-advanced-toggle" aria-expanded={!compact||advancedOpen} aria-controls="asr-advanced-body" onClick={()=>setAdvancedOpen(value=>!value)}>{t('asr.workspace.advanced')} · {chosenModel.name} · {effectiveComputeDevice.toUpperCase()}<ChevronDown size={16} aria-hidden="true"/></button><div className="asr-advanced-body" id="asr-advanced-body">
        <label>
          {t('asr.model')}
          <select aria-label={t('asr.model')} value={model} onChange={(event) => updatePreference('model', event.target.value)}>
            {models.map((item) => (
              <option key={item.id} value={item.id} disabled={!item.installed}>
                {item.name}
                {item.installed ? '' : t('asr.notInstalled')}
              </option>
            ))}
          </select>
        </label>
        <label>
          {t('asr.computeDevice')}
          <select aria-label={t('asr.computeDeviceAria')} aria-describedby={computeDevice==='gpu'&&effectiveComputeDevice==='cpu'?'asr-device-warning':undefined} title={t('asr.computeHelp')} value={effectiveComputeDevice} onChange={(event) => updatePreference('computeDevice', event.target.value as ComputeDevice)}>
            <option value="gpu" disabled={gpuCapability?.available === false}>
              GPU · BF16
              {gpuCapability?.available === false ? t('asr.modelUnavailable') : t('asr.defaultMark')}
            </option>
            <option value="cpu">CPU · FP32</option>
          </select>
        </label>
        {computeDevice === 'gpu' && effectiveComputeDevice === 'cpu' ? <small id="asr-device-warning" className="device-hint asr-device-warning">{computeUnavailableReason(gpuCapability,t)}</small> : null}
        </div></div>
        {groupSelectionIssue?<p className="error" role="alert">{groupSelectionIssue}</p>:null}
        <div className="asr-hotword-summary">
          <span>{t('asr.hotwords.label')}</span>
          <p>{hotwordsState==='ready'?t('asr.workspace.hotwordSummary',{lists:selectedHotwordIds.size,terms:selectedHotwordStats.terms}):t(hotwordsState==='loading'?'asr.workspace.loadingHotwords':'asr.workspace.hotwordsUnavailable')}</p>
          <button className="button" onClick={()=>setHotwordsOpen(true)}>{t('asr.workspace.chooseHotwords')}</button>
          {selectedHotwordIds.size?<button className="button" onClick={()=>updatePreference('hotwordListIds',[])}>{t('asr.workspace.clearHotwords')}</button>:null}
        </div>
        </fieldset>
        <div className="submission-actions">
          {error||fileLimitError ? (
            <p className="error" role="alert">
              {error||fileLimitError}
            </p>
          ) : null}
          {notice ? (
            <p className="notice" role="status">
              {notice}
            </p>
          ) : null}
          {lastSubmitted?<div className="asr-submitted"><span>{lastSubmitted.display_name}</span><button className="button" onClick={()=>{onSelect(lastSubmitted);setView('results')}}>{t('asr.workspace.viewSubmitted')}</button></div>:null}
          {uploadProgress?<SubmissionProgress label={t('asr.uploadLabel')} progress={uploadProgress} onCancel={()=>uploadController.current?.abort()} cancelLabel={isVideoTab?t('video.pause'):undefined}/>:null}
          <button className="primary" disabled={busy || invalidScene || waitingForConfiguration || !chosenModel.installed || Boolean(selectedHotwordIssue) || Boolean(groupSelectionIssue) || Boolean(fileLimitError) || (selectedHotwordIds.size>0&&hotwordsState!=='ready')} aria-describedby={selectedHotwordIssue ? 'asr-hotword-submit-error' : undefined} onClick={submit}>
            <Play size={18} />
            {submitLabel}
          </button>
        </div>
      </section>
      </aside>
      <section className="asr-results" id="asr-results" role="tabpanel" aria-labelledby="asr-tab-results" hidden={view!=='results'}>
        <aside className="asr-task-list">
          <h2>{t('asr.taskList')}</h2>
          <ResourceStatePanel state={jobsError?'error':jobsReady?'ready':'loading'} loadingLabel={t('asr.workspace.loadingJobs')} errorLabel={jobsError} retry={()=>void refreshJobs()}/>
          {jobsReady&&visibleJobs.length?<>
            <label className="asr-task-picker"><span className="sr-only">{t('asr.workspace.selectTask')}</span><select value={selectedSummary?.id||''} onChange={event=>{const job=visibleJobs.find(item=>item.id===event.target.value);if(job)onSelect(job)}}>
              {!selectedSummary?<option value="">{t('asr.workspace.selectTask')}</option>:null}
              {visibleJobs.map(job=><option key={job.id} value={job.id}>{job.display_name} · {t(`jobs.states.${job.state}`)}</option>)}
            </select></label>
            <div className="asr-recent-jobs">{visibleJobs.map(job=><JobMini key={job.id} job={job} isSelected={job.id===selectedSummary?.id} onOpen={onSelect}/>)}</div>
          </>:jobsReady&&!jobsError?<p>{t('asr.results.empty')}</p>:null}
          <button className="button asr-manage" onClick={onManageJobs}>{t('asr.workspace.manage')}</button>
        </aside>
      <section ref={resultPanel} tabIndex={-1} hidden={!jobsReady&&!selectedSummary} className={`result-panel${result?.video?' video-result':''}${overview?' optimized-view':''}`} data-module="TRANSCRIPT_CORE / TRN_01">
        {resultNotice?<p className="notice" role="status">{resultNotice}</p>:null}
        {resultError?<div className="error" role="alert"><p>{resultError}</p><button className="button" onClick={()=>void refreshPeopleAndHotwords().then(()=>setResultError('')).catch(cause=>setResultError((cause as Error).message))}>{t('common.actions.retry')}</button></div>:null}
        {selectedSummary&&selectedSummary.state!=='succeeded'?<div className="asr-task-status" role="status">
          <JobMini job={selectedSummary} onOpen={onManageJobs}/>
          {selectedSummary.error_message?<p className="error">{selectedSummary.error_message}</p>:null}
          <p>{t('asr.workspace.pending')}</p>
        </div>:selectedJobId&&!selectedSummary&&jobsReady?(restoreState==='ready'?<p role="status">{t('asr.workspace.unavailable')}</p>:<ResourceStatePanel state={restoreState} loadingLabel={t('asr.results.loading')} errorLabel={restoreError} retry={()=>restoreSelected(true)}/>):!selectedSummary&&!jobsReady?<ResourceStatePanel state={jobsError?'error':'loading'} loadingLabel={t('asr.workspace.loadingJobs')} errorLabel={jobsError} retry={()=>void refreshJobs()}/>:
        selectedSummary && (!detail || (detail.state === 'loading'&&!detail.job)) ? (
          <div className="empty" role="status">
            <FileAudio size={52} />
            <h2>{t('asr.results.loading')}</h2>
            <p>{t('asr.results.loadingHelp')}</p>
          </div>
        ) : selectedSummary && detail?.state === 'error' ? (
          <div className="empty" role="alert">
            <FileAudio size={52} />
            <h2>{t('asr.results.loadFailed')}</h2>
            <p>{detail.error || t('asr.results.tryLater')}</p>
            <button onClick={() => loadJobDetail(selectedSummary, true)}>{t('common.actions.reload')}</button>
          </div>
        ) : selected && result ? (
          <>
            <div className="result-head">
              {detail?.state==='loading'?<small role="status">{t('asr.results.loading')}</small>:null}
              <div className="result-identity"><span>
                <FileAudio size={20} />
                {selected.display_name}
              </span>
              <span hidden={Boolean(mediaError)||mediaLoading}>
                {String(result.model_name || selected.request.model || 'Qwen3-ASR')} · {formatTime(duration)} · {(result.compute_device || selected.request.compute_device || 'gpu').toString().toUpperCase()} {result.precision || ''} · <span>{result.language} · {result.timestamp_precision === 'word_or_character' ? t('asr.results.wordAlignment') : t('asr.results.segmentTimestamps')}</span>
              </span>
              {mediaLoading&&!mediaError?<span className="media-loading" role="status">{t('asr.results.loadingAudio')}</span>:null}
              {mediaError?<div className="playback-feedback" role="alert"><span>{t('asr.results.playbackFailed')}</span><button className="button" onClick={()=>{audio.current?.load();stopAt.current=undefined;setCurrentTime(0);setPlaying(false);setMediaError('');setMediaLoading(true)}}>{t('asr.results.retryPlayback')}</button><a href={sourceUrl(selected.id,true)}>{t('asr.results.downloadSource')}</a></div>:null}
              </div>
              {guideSupported&&<GuideActions key={`guide-actions:${selected.id}`} guide={guide}/>}
              <TranscriptExport filtered={!!query.trim()||speakerFilter!=='all'} key={selected.id} job={selected} formats={transcriptExportFormats} guideId={published?.id} overview={overview}/>
            </div>
            <audio
              ref={audio}
              className="sr-only"
              preload={view==='results'?'metadata':'none'}
              src={playbackUrl}
              onPlay={() => setPlaying(true)}
              onPause={() => setPlaying(false)}
              onEnded={() => setPlaying(false)}
              onLoadStart={() => { setMediaLoading(true); setMediaError('') }}
              onLoadedMetadata={event => {
                const player=event.currentTarget
                if(player.currentSrc!==new URL(playbackUrl!,location.href).href)return
                setMediaLoading(false)
                const pending=pendingAudioSwitch.current
                if(pending){pendingAudioSwitch.current=undefined;player.currentTime=Math.min(pending.time,player.duration);setCurrentTime(player.currentTime);if(pending.playing)void player.play().catch(()=>setMediaError(t('asr.results.playbackError')))}
              }}
              onError={() => { pendingAudioSwitch.current=undefined;setMediaLoading(false); setMediaError(t('asr.results.playbackError')) }}
              onTimeUpdate={(event) => {
                if(pendingAudioSwitch.current)return
                const value = event.currentTarget.currentTime
                setCurrentTime(value)
                if (stopAt.current !== undefined && value >= stopAt.current - 0.03) {
                  event.currentTarget.pause()
                  stopAt.current = undefined
                }
              }}
            />
            <div className="asr-enhancement-row" role="group" aria-label={t('asr.enhancement.label')}>
              <div className="player-row">
              <button className="round" aria-label={playing ? t('asr.results.pause') : t('asr.results.play')} onClick={play}>
                {playing ? <Pause /> : <Play />}
              </button>
              <strong>{formatTime(currentTime,false)}</strong>
              <span>/ {formatTime(duration,false)}</span>

              <span className="grow" />

            </div>
              <ActionPopover label={t('reading.audioOptions')} className="transport-audio-menu">
               {enhancedAudio?<div className="asr-audio-segmented" role="group" aria-label={t('asr.enhancement.listenTracks')}><button type="button" aria-pressed={!enhancedPlayback} onClick={()=>switchAudio(false)}>{t('asr.enhancement.original')}</button><button type="button" aria-pressed={enhancedPlayback} onClick={()=>switchAudio(true)}>{t('asr.enhancement.enhanced')}</button></div>:null}
               <div className="asr-audio-downloads" role="group" aria-label={t('asr.enhancement.downloadTracks')}>{originalDownloadUrl?<a className="button" href={originalDownloadUrl} download><Download size={16}/>{t('asr.enhancement.downloadOriginal')}</a>:<><button className="button" disabled>{t('asr.enhancement.downloadOriginal')}</button><p>{t('asr.enhancement.originalUnavailable')}</p></>}
               {enhancedAudio?<a className="button" href={enhancedAudio} download><Download size={16}/>{t('asr.enhancement.download')}</a>:null}
               </div><EnhancementSummary value={result.audio_enhancement} inline/>
              </ActionPopover>
            </div>
            <MediaTimeline selection={selectionActions} key={selected.id} title={t(result.video?'timeline.label':'asr.results.audioTimeline')}>{result.video?<VideoTimeline key={`video-timeline:${selected.id}`} jobId={selected.id} duration={duration} currentTime={currentTime} enhanced={Boolean(enhancedPlayback&&enhancedAudio)} available={Boolean(enhancedPlayback&&enhancedAudio||result.playback_url)} scenes={videoScenes} onSeek={seconds=>{stopAt.current=undefined;seekWord(seconds)}} onSceneSeek={seekScene} onSeekCommit={revealTimelineTime}/>:<details className="audio-wave-options" open={audioTimelineOpen} onToggle={event=>setAudioTimelineOpen(event.currentTarget.open)}><summary>{t(audioTimelineOpen?'video.hideTimeline':'video.showTimeline')}</summary><div className="wave-area">
              {enhancedPlayback&&enhancedAudio?<EnhancedWaveform key={enhancedAudio} src={enhancedAudio} peaks={result.audio_enhancement?.waveform} currentTime={currentTime} duration={duration} onSeek={seek}/>:<Waveform peaks={result.waveform} currentTime={currentTime} duration={duration} onSeek={seek}/>}
              <div className="time-ruler"><span>00:00</span><span>{formatTime(duration/2,false)}</span><span>{formatTime(duration,false)}</span></div>
            </div></details>}</MediaTimeline>


            {sceneDetectionOpen&&result.video&&videoCapability?.scene_detection?<SceneDetection position={currentTime} jobId={selected.id} result={result} capability={videoCapability.scene_detection} onClose={()=>setSceneDetectionOpen(false)} onUpdated={updateVideoResult}/>:null}
            <div className="optimization-toolbar guide-toolbar">{published?<div role="group" aria-label={t('guide.title')} className="optimization-modes">{[false,true].map(brief=><button className="button" key={String(brief)} aria-pressed={overview===brief} onClick={()=>setOverviewId(brief?published.id:'')}>{t(brief?'guide.overview':'guide.full')}</button>)}</div>:null}
              {result.video&&!overview?<div role="group" className="optimization-modes">{[true,false].map(pictures=><button className="button" key={String(pictures)} aria-pressed={videoReading===pictures} onClick={()=>changeVideoReading(pictures)}>{t(pictures?'guide.pictures':'guide.text')}</button>)}</div>:null}
              {result.video&&videoCapability?.scene_detection?.preview?<button className="button" disabled={!videoScenes.data||videoScenes.loading||Boolean(videoScenes.error)} onClick={()=>setSceneDetectionOpen(true)}>{t('sceneDetection.title')}</button>:null}</div>
            <ReadingWorkspace key={`reader:${selected.id}`} sections={overview?undefined:published?.sections} onSeek={navigateReading} filterTools={!overview&&segmentTools} notices={alignmentDowngraded?<p className="notice alignment-notice" role="note">{t('asr.results.alignmentDowngraded',{language:result.language})}</p>:null}>


            {overview?<div className="segments guide-overview">{published?.sections.map(section=><section key={section.anchor}><h2><button className="button" onClick={()=>{setOverviewId('');navigateReading(section.start)}}>{formatTime(section.start,false)} · {section.title}</button></h2><p>{section.method==='source_excerpt'&&<strong>{t('guide.excerpt')} · </strong>}{section.summary}</p>{section.children?.length?<details><summary>{t('guide.subsections',{count:section.children.length})}</summary>{section.children.map(child=><div key={child.anchor}><button className="button" onClick={()=>{setOverviewId('');navigateReading(child.start)}}>{child.title}</button><p>{child.method==='source_excerpt'&&<strong>{t('guide.excerpt')} · </strong>}{child.summary}</p></div>)}</details>:null}</section>)}</div>:result.video&&videoReading?<VideoTranscript guideHeading={guideHeading} query={query} speakerFilter={speakerFilter} key={`video-transcript:${selected.id}`} job={selected} resource={videoScenes} reveal={sceneReveal} currentTime={currentTime} onUpdated={(id,next)=>{updateVideoResult(id,next);if(next.video?.applied_preview_id&&next.video.applied_preview_id!==result.video?.applied_preview_id)setSceneReveal({time:currentTime,token:++navigationSequence.current})}} onSeek={seekVideo} onEnroll={enrollVideo} onRename={renameVideo}/>:<>
            <TranscriptSearchNavigation query={deferredQuery} entries={searchEntries} visibleRevision={visibleSegmentCount} root={segmentList} onReveal={id=>setVisibleSegmentCount(n=>Math.max(n,segments.findIndex(s=>String(s.id)===id)+1))}/>
            <div ref={segmentList} className="segments" aria-busy={query!==deferredQuery}>
              {segments.length ? (
                <><OrderedAudio segments={visibleSegments} render={(segment) => {
                  const active = currentTime >= segment.start && currentTime < segment.end || revealedSegmentId===segment.id
                  return <>{textHeadings.get(String(segment.id))?.map(section=>guideHeading(section.anchor))}<SegmentRow query={deferredQuery} key={segment.id} segment={segment} speaker={speakerById.get(segment.speaker)} active={active} currentTime={active ? currentTime : -1} onPlay={playSegment} onSeekWord={seekWord} selected={selectedSegments.has(segment.id)} selectionSpeaker={selectionSpeaker} onToggle={toggleSegment} onRename={openRename} /></>
                }}/>{visibleSegments.length<segments.length?<div ref={loadMoreSentinel} className="segment-load-more"><span>{t('asr.results.matchSummary',{visible:visibleSegments.length,total:segments.length})}</span><button type="button" className="button" onClick={loadMoreSegments}>{t('asr.results.loadMore')}</button></div>:null}</>
              ) : (
                <div className="empty search-empty">
                  <Search size={38} />
                  <p>{t('asr.results.noMatches')}</p>
                </div>
              )}
            </div>
            </>}
            </ReadingWorkspace>
          </>
        ) : (
          <div className="empty">
            <FileAudio size={52} />
            <h2>{t('asr.results.empty')}</h2>
            <p>{t('asr.results.emptyHelp')}</p>
          </div>
        )}
      </section>
      </section>
      {enhancementSettingsOpen&&gainStrengthCapability&&noiseStrengthCapability?<EnhancementSettings gain={gainStrengthCapability} noise={noiseStrengthCapability} gainValue={preferences.speechEnhancementStrength} noiseValue={preferences.backgroundDenoiseStrength} onClose={()=>setEnhancementSettingsOpen(false)} onChange={(gain,noise)=>setPreferences(current=>{const next={...current,speechEnhancementStrength:gain,backgroundDenoiseStrength:noise};saveAsrPreferences(next);return next})}/>:null}
      {discardOpen?<Modal title={t('video.discard')} closeLabel={t('common.actions.close')} onClose={()=>setDiscardOpen(false)}><p>{t('video.discardHelp')}</p><div className="modal-actions"><button className="button" onClick={()=>setDiscardOpen(false)}>{t('common.actions.cancel')}</button><button className="primary" onClick={()=>void discardVideoUpload().then(()=>{setResume(undefined);setDiscardOpen(false);setError('')}).catch(cause=>{setError(cause.message);setDiscardOpen(false)})}>{t('video.discard')}</button></div></Modal>:null}
      {hotwordsOpen?<Modal title={t('asr.hotwords.label')} closeLabel={t('common.actions.close')} onClose={()=>setHotwordsOpen(false)}>
        <ResourceStatePanel state={hotwordsState} loadingLabel={t('asr.workspace.loadingHotwords')} errorLabel={t('asr.workspace.hotwordsUnavailable')} retry={()=>void refreshHotwords().catch(()=>undefined)}/>
        {selectedHotwordIds.size?<button className="button" onClick={()=>updatePreference('hotwordListIds',[])}>{t('asr.workspace.clearHotwords')}</button>:null}
        {hotwordsState==='ready'?<><input aria-label={t('asr.workspace.searchHotwords')} placeholder={t('asr.workspace.searchHotwords')} value={hotwordQuery} onChange={event=>setHotwordQuery(event.target.value)}/>
        {hotwordLists.length>0&&matchingHotwords.length===0?<p role="status">{t('asr.workspace.noHotwordMatches')}</p>:null}
        <fieldset className="hotword-picker">
          <legend>{t('asr.hotwords.label')}</legend>
          {hotwordLists.length ? (
            matchingHotwords.map((item) => {
              const issue = hotwordSelectionIssue(item)
              const issueId = issue ? `hotword-option-issue-${item.id}` : undefined
              return (
                <label key={item.id} className={issue ? 'hotword-option blocked' : 'hotword-option'} title={issue || undefined}>
                  <input
                    type="checkbox"
                    checked={selectedHotwordIds.has(item.id)}
                    disabled={Boolean(issue)}
                    aria-describedby={issueId}
                    onChange={() => setPreferences((current) => {
                      const selected = new Set(current.hotwordListIds)
                      selected.has(item.id) ? selected.delete(item.id) : selected.add(item.id)
                      const next = { ...current, hotwordListIds: [...selected] }
                      saveAsrPreferences(next)
                      return next
                    })}
                  />
                  <span>
                    {hotwordListDisplayName(item,t)}
                    {item.kind === 'system' ? <em>{t('hotwords.system')}</em> : null}
                  </span>
                  <small className="hotword-option-count">{t('asr.hotwords.termCount',{count:item.term_count})}</small>
                  {issue ? (
                    <small id={issueId} className="hotword-option-issue">
                      {issue}
                    </small>
                  ) : null}
                </label>
              )
            })
          ) : (
            <small className="device-hint">{t('asr.hotwords.emptyHelp')}</small>
          )}
          {hotwordLists.length ? (
            <small className={`hotword-selection-summary${selectedHotwordIssue ? ' invalid' : ''}`}>
              {t('asr.hotwords.summary',{lists:selectedHotwordIds.size,maxLists:hotwordLimits?.max_selected_lists||8,terms:selectedHotwordStats.terms,maxTerms:hotwordLimits?.max_selected_terms||500,characters:selectedHotwordStats.promptChars,maxCharacters:hotwordLimits?.max_prompt_chars||8000})}
            </small>
          ) : null}
          {selectedHotwordIssue ? (
            <p id="asr-hotword-limit-error" className="hotword-limit-error" role="alert">
              {selectedHotwordIssue} {t('asr.hotwords.removeOne')}
            </p>
          ) : null}
        </fieldset>

        </>:null}
        <button className="button" onClick={()=>setHotwordsOpen(false)}>{t('asr.workspace.close')}</button>
      </Modal>:null}
      {renameSpeaker ? (
        <Modal title={t('asr.rename.title')} closeLabel={t('asr.rename.close')} onClose={() => {if(!renameBusy)setRenameSpeaker(undefined)}}>
          {renameError?<p className="error" role="alert">{renameError}</p>:null}
          <label>{t('asr.rename.scope')}<select value={wholeRename?'whole':'single'} disabled={renameBusy} onChange={e=>setWholeRename(e.target.value==='whole')}>
            <option value="single">{t('asr.rename.single')}</option>
            <option value="whole">{t('asr.rename.whole',{name:renameSpeaker.label})}</option>
          </select></label>
          <p>{t('asr.rename.help',{name:renameSpeaker.label,total:wholeRename?renameSpeaker.ids.length:renameSpeaker.currentIds.length})}</p>
          <p>{result?.segments?.filter(s=>renameSpeaker.currentIds.includes(s.id)).map(s=>s.text).join('')}</p>
          {verification ? <p>{t(`verification.reason.${verification.reason}`)}{verification.clips>0&&<> · {t(verification.enhanced ? "verification.dual" : "verification.original",{count:verification.clips})}</>}</p> : null}

          <ResourceStatePanel state={voiceprintsState} loadingLabel={t('voiceprints.loadingPeople')} errorLabel={t('voiceprints.loadFailed')} retry={() => void refreshVoiceprints().catch(() => {})} />
          <label>
            {t('asr.rename.libraryPerson')}
            <select value={renamePersonValue} disabled={renameBusy || voiceprintsState !== 'ready' || !voiceprints.length} onChange={event => {
              const person = voiceprints.find(item => item.id === event.target.value)
              setRenamePersonId(person?.id || '')
              if (person) {
                setRenameValue(person.name)
                setRenameNote(person.note || '')
              }
            }}>
              <option value="">{voiceprintsState === 'ready' ? t(voiceprints.length ? 'asr.rename.manual' : 'asr.rename.emptyPeople') : t(voiceprintsState === 'loading' ? 'voiceprints.loadingPeople' : 'voiceprints.loadFailed')}</option>
              {voiceprintsState === 'ready' ? voiceprints.map(person => <option key={person.id} value={person.id}>{voiceprintPersonLabel(person)}</option>) : null}
            </select>
            <small>{t('asr.rename.libraryHelp')}</small>
          </label>
          <label>
            {t('asr.rename.newName')}
            <input data-initial-focus value={renameValue} disabled={renameBusy} onChange={(event) => {
              setRenamePersonId('')
              setRenameValue(event.target.value)
            }} />
          </label>
          <label>
            {t('voiceprints.noteOptional')}
            <input value={renameNote} maxLength={20} disabled={renameBusy} placeholder={t('voiceprints.notePlaceholder')} onChange={(event) => {
              setRenamePersonId('')
              setRenameNote(event.target.value)
            }} />
            <small>{t('voiceprints.noteCount',{current:renameNote.trim().length})}</small>
          </label>
          <button className="primary" disabled={renameBusy || !renameValue.trim()} onClick={saveRename}>
            {t('asr.rename.save')}
          </button>
        </Modal>
      ) : null}
      {selected&&auditId===selected.id&&<VoiceprintAudit job={selected} onClose={()=>setAuditId(undefined)}/>}
      {groupsOpen?<Modal title={t('voiceprintGroups.scopeTitle')} closeLabel={t('common.actions.cancel')} onClose={()=>setGroupsOpen(false)}>
        <p>{t('voiceprintGroups.scopeHelp')}</p>
        <VoiceprintScope groups={voiceprintGroups} state={voiceprintGroupsState} mode={preferences.voiceprintGroupMode} ids={preferences.voiceprintGroupIds} refresh={refreshVoiceprintGroups} onChange={(mode,ids)=>{setGroupSelectionWarning(false);setPreferences(current=>{const next={...current,voiceprintGroupMode:mode,voiceprintGroupIds:ids};saveAsrPreferences(next);return next})}}/>
        <ResourceStatePanel state={voiceprintsState} loadingLabel={t('voiceprints.loadingPeople')} errorLabel={t('voiceprints.loadFailed')} retry={()=>void refreshVoiceprints().catch(()=>{})}/>
        {voiceprintsState==='ready'&&voiceprintGroupsState==='ready'&&<VoiceprintPreview people={voiceprints} groups={voiceprintGroups} scope={scopeGroups} version={voiceprintVersion}/>}
        {groupSelectionWarning?<p className="notice" role="status">{t('voiceprintGroups.staleSelection')}</p>:null}
        {groupSelectionIssue?<p className="error" role="alert">{groupSelectionIssue}</p>:null}
        <div className="modal-actions"><button className="primary" onClick={()=>setGroupsOpen(false)}>{t('common.actions.done')}</button></div>
      </Modal>:null}
      {videoEnrollment&&selected&&videoEnrollment.jobId===selected.id?<VideoSpeakerEnrollment key={`${selected.id}:${videoEnrollment.speakerId}`} job={selected} speakerId={videoEnrollment.speakerId} initialSegmentIds={videoEnrollment.segmentIds} people={voiceprints} peopleState={voiceprintsState} groups={voiceprintGroups} groupsState={voiceprintGroupsState} refreshGroups={refreshVoiceprintGroups} refreshPeople={refreshVoiceprints} refreshPeopleAndHotwords={refreshPeopleAndHotwords} onClose={()=>setVideoEnrollment(undefined)} onSuccess={count=>{setVideoEnrollment(undefined);setResultNotice(t('video.enrolledCount',{count}))}}/>:null}
      {libraryOpen ? (
        <Modal title={t('asr.library.title')} closeLabel={t('asr.library.close')} onClose={() => {if(!libraryBusy)setLibraryOpen(false)}}>
          <p>
            {t('asr.library.help',{count:selectedSegments.size,speaker:selectionLabel})}
          </p>
          <EnrollmentTrack value={enrollmentTrack} onChange={setEnrollmentTrack} available={Boolean(enhancedAudio)} busy={libraryBusy}/>
          {libraryError?<p className="error" role="alert">{libraryError}</p>:null}
          {libraryAmbiguous?<p>{t('voiceprintNames.ambiguousPerson')}</p>:null}
          {voiceprints.length ? (
            <label>
              {t('asr.library.person')}
              <select value={targetPersonId} onChange={(event) => setTargetPersonId(event.target.value)}>
                {libraryAmbiguous?<option value="__choose__" disabled>{t('voiceprintNames.choosePerson')}</option>:null}
                <option value="">{t('asr.library.newPerson')}</option>
                {voiceprints.map((person) => (
                  <option key={person.id} value={person.id}>
                    {voiceprintPersonLabel(person)} · {t('voiceprints.sampleCount',{count:person.sample_count})}
                  </option>
                ))}
              </select>
            </label>
          ) : null}
          {!targetPersonId ? (
            <>
              <label>
                {t('asr.library.newPersonName')}
                <input ref={libraryNameRef} value={newPersonName} maxLength={80} placeholder={t('asr.library.namePlaceholder')} onChange={(event) => setNewPersonName(event.target.value)} />
              </label>
              <label>
                {t('voiceprints.noteOptional')}
                <input value={newPersonNote} maxLength={20} placeholder={t('voiceprints.notePlaceholder')} onChange={(event) => setNewPersonNote(event.target.value)} />
              </label>
              <label className="toggle-label person-hotword-toggle">
                <input type="checkbox" checked={newPersonHotword} onChange={(event) => setNewPersonHotword(event.target.checked)} />
                <span>{t('voiceprints.addToHotwords')}</span>
                <small>{t('voiceprints.addToHotwordsHelp')}</small>
              </label>
              <VoiceprintGroupSelect groups={voiceprintGroups} state={voiceprintGroupsState} value={newPersonGroupId} onChange={setNewPersonGroupId} refresh={refreshVoiceprintGroups} disabled={libraryBusy}/>
            </>
          ) : (
            <p className="notice" hidden={targetPersonId==='__choose__'}>
              {t('asr.library.matched')}
              {voiceprints.filter(person=>person.id===targetPersonId).map(voiceprintPersonLabel).join('')}
            </p>
          )}
          <button className="primary" disabled={libraryBusy || targetPersonId==='__choose__' || (!targetPersonId && (!newPersonName.trim()||voiceprintGroupsState!=='ready'||!voiceprintGroups.some(group=>group.id===newPersonGroupId)))} onClick={addToLibrary}>
            {libraryBusy ? t('voiceprints.saving') : t('asr.library.confirm')}
          </button>
        </Modal>
      ) : null}
    </div>
  )
}
