export type TranscriptExportFormat='html'|'docx'|'json'|'txt'|'srt'|'vtt'
export type VideoParagraph={speaker:string;speaker_label:string;start:number;end:number;text:string;segment_ids:number[]}
export type VideoScene={id:string;start:number;end:number;frame_time:number|null;image:string|null;paragraphs?:VideoParagraph[]}
export type VideoResult={video_scene_detail?:import('./sceneDetection').SceneDetail;detector?:string;scene_detection_mode?:string;contract_version:1|2;revision:number;duration:number;scenes:VideoScene[];original_scenes:VideoScene[];export_hidden_scene_ids?:string[];automatic_scenes?:VideoScene[];scene_detection?:import('./sceneDetection').SceneDetectionSettings|null;applied_preview_id?:string}
import type {VideoCapability} from './videoUpload'
import type {ReferenceRangeCapability} from './referenceRanges'
export type JobState='queued'|'running'|'succeeded'|'failed'|'cancelled'
export type ComputeDevice='cpu'|'gpu'
export type ResourceState='loading'|'ready'|'error'
export type ResultRevealRequest={jobId:string;token:number}
export type Artifact={name:string;path:string;mime_type:string;size_bytes:number}
export type Word={text:string;start:number;end:number;speaker?:string}
export type Segment={voiceprint_match?:Speaker['voiceprint_match'];id:number;start:number;end:number;speaker:string;speaker_label:string;text:string;words:Word[]}
export type Speaker={verification?:{reason:'accepted'|'short'|'low'|'mixed'|'inconsistent'|'close'|'conflict';clips:number;enhanced:boolean};id:string;label:string;name?:string;note?:string|null;label_source?:'default'|'voiceprint'|'manual';voiceprint_match?:{person_id:string;name:string;note?:string;score:number}}
export type Acceleration={requested:boolean;active:boolean;device:ComputeDevice;target_batch_size:number;stage_batch_sizes:Record<string,number>;oom_fallbacks:Array<{stage:string;from:number;to:number}>}
export type HotwordContext={enabled:boolean;list_ids:string[];list_names:string[];term_count:number}
export type TtsSequenceResult={contract_version:1;items:Array<ReferenceUsage&{id:string;artifact_name:string;duration:number;sample_rate:number}>}
export type ReferenceUsage={reference_start_seconds_used?:number;reference_end_seconds_used?:number;reference_text_used?:string;reference_duration_original?:number;reference_duration_used?:number;reference_truncated?:boolean}
export type TtsGenerationGuard={version:1;checked_chunks:number;retried_chunks:number;retry_attempts:number;recovered_chunks:number}
export type AsrStrengthCapability={min:number;max:number;step:number;default:number;unit:"gain_db_multiplier"|"mix_ratio"}
export type AsrAudioControl={strength?:number;enabled:boolean;status:'off'|'bypassed'|'applied'|'fallback';reason:string;model?:string;model_revision?:string;wet_ratio?:number;max_gain_db?:number}
export type AsrEnhancement={speech_enhancement?:AsrAudioControl;background_denoise?:AsrAudioControl;mode:'auto'|'off';status:'off'|'bypassed'|'applied'|'fallback';reason:string;model?:string;model_revision?:string;compute_device?:'cpu';max_gain_db?:number;denoised_seconds?:number;gain_seconds?:number;wet_ratio?:number;processing_version?:number;pause_attenuated_seconds?:number;max_pause_attenuation_db?:number;pause_suppression_reason?:string;elapsed_seconds?:number;input_samples?:number;playback_url?:string;waveform?:number[]}
export type VoiceprintDiagnostics={
 pipeline?:string;matched_speakers?:number
 enabled?:boolean;status?:string;version?:number;selected_people?:number;indexed_samples?:number;skipped_samples?:number;missing_person_ids?:string[]
 coverage?:{indexed_people:number;total_samples:number;reason_counts:Record<string,number>;excluded:{person:string;sample?:string|null;note?:string|null;reason:string}[]}
}
export type JobResult=ReferenceUsage&{speaker_revision?:number;voiceprint_library?:VoiceprintDiagnostics;audio_enhancement?:AsrEnhancement;video?:VideoResult;playback_url?:string;generation_guard?:TtsGenerationGuard;document?:DocumentResult;sequence?:TtsSequenceResult;text?:string;language?:string;duration?:number;timestamp_precision?:string;segments?:Segment[];speakers?:Speaker[];waveform?:number[];artifacts?:Artifact[];speaker?:string;format?:string;model?:string;model_name?:string;model_revision?:string;instruct?:string;hotword_context?:HotwordContext;compute_device?:ComputeDevice;compute_device_name?:string;precision?:string;quantized?:boolean;voiceprint_person_id?:string;voiceprint_sample_id?:string;reference_duration_original?:number;reference_duration_used?:number;reference_truncated?:boolean;acceleration?:Acceleration}
export type JobQueue={scope:'asr'|'tts';position?:number;depth:number;capacity:number;waiting_for?:'worker'|'gpu'}
export type ProgressBasis='observed'|'estimated'
export type JobProgressActivity={sequence:number;current:number;total?:number;unit:'codec_frame'|'output_token'|'model_layer'|string;basis:ProgressBasis;updated_at:string}
export type JobProgressDetail={stage_code:string;stage_progress?:number;basis?:ProgressBasis;current?:number;total?:number;unit?:string;activity?:JobProgressActivity}
export type TimeRange={lower:number;upper:number}
export type JobEstimate={state:'warming_up'|'ready';confidence?:'low'|'medium'|'high';sample_count:number;start_after_seconds?:TimeRange;remaining_seconds?:TimeRange;completes_at?:{earliest:string;latest:string};updated_at:string}
export type JobSummary={purpose?:string;id:string;kind:'asr'|'tts';state:JobState;stage:string;progress:number;display_name:string;created_at:string;updated_at?:string;started_at?:string;finished_at?:string;processing_seconds?:number;processing_as_of?:string;attempts?:number;error_code?:string;error_message?:string;source_url?:string;compute_device?:ComputeDevice;compute_device_name?:string;queue?:JobQueue;progress_detail?:JobProgressDetail;estimate?:JobEstimate;poll_after_seconds?:number}
export type Job=JobSummary&{request:Record<string,unknown>;result?:JobResult}
export type JobDetailResource={state:ResourceState;version:string;job?:Job;error?:string}
export type JobListResponse={items:JobSummary[];count:number;total:number;limit:number;offset:number;has_more:boolean}
export type JobListQuery={kind?:JobSummary['kind'];state?:JobState;q?:string;limit?:number;offset?:number}
export type JobHistoryQuery={kind:'all'|JobSummary['kind'];state:'all'|JobState;search:string;limit:25|50|100;offset:number}
export type VoiceprintSample={matching_status?:'unknown'|'usable'|'duration'|'speech'|'embedding'|'unavailable';verification_quality?:'unknown'|'short'|'noise'|'clipped'|'mixed'|'inconsistent'|'confusable'|'clear';audio_revision?:string;trim_offset_seconds?:number;name?:string;id:string;person_id:string;state:'pending'|'ready'|'failed';language:string;transcript?:string;words:Word[];duration?:number;source_job_id?:string;source_segment_id?:number;source_speaker_id?:string;error_message?:string;created_at:string;updated_at:string;tts_eligible:boolean;embedding_status:'pending'|'ready'|'failed';audio_url?:string}
export type VoiceprintGroup={id:string;name:string;builtin:boolean;person_count:number;created_at:string;updated_at:string}
export type VoiceprintPerson={group_id?:string;id:string;name:string;sort_initial?:string;note?:string;include_in_hotword_library:boolean;sample_count:number;samples:VoiceprintSample[];created_at:string;updated_at:string}
export type LibraryMode='merge'|'replace'
export type LibraryCounts={redaction_rules?:number|null;groups?:number;people:number;samples:number;hotword_lists:number}
export type LibraryPreview={mode:LibraryMode;preview_revision:string;source:LibraryCounts;target:LibraryCounts;added:LibraryCounts;removed:LibraryCounts;merged_people:number;merged_hotword_lists:number;skipped_samples:number;renamed_samples:number;warnings:string[]}
export type LibraryImport={id:string;name:string;state:'queued'|'validating'|'ready'|'applying'|'completed'|'failed'|'expired';size_bytes:number;created_at:string;updated_at:string;mode?:LibraryMode;error?:string;preview?:LibraryPreview;result?:LibraryPreview;backup_url?:string}
export type TtsVoiceMode='preset'|'profile'|'inline_clone'|'voiceprint'|'voice_design'
export type TtsControls={reference_range?:ReferenceRangeCapability;instruction_voice_modes:TtsVoiceMode[];instruction_required_voice_modes:TtsVoiceMode[];max_instruction_chars:number;speaking_rate_parameter:boolean;pitch_parameter:boolean;sampling_parameters:boolean}
export type ComputeCapability={id:ComputeDevice;available:boolean;default:boolean;quantized:boolean;label?:string;precision:string;minimum_memory_mib?:number;total_memory_mib?:number;unavailable_reason_code?:string;unavailable_reason?:string}
export type AsrModelCapability={id:string;name:string;default:boolean;installed:boolean;installation_state:string;revision:string;compute_devices:ComputeCapability[]}
export type TtsCheckpointCapability={variant:'base'|'custom_voice'|'voice_design'|string;name:string;revision:string;installed:boolean;installation_state:string}
export type TtsModelCapability={id:string;name:string;default:boolean;installed:boolean;installation_state:string;voice_modes:TtsVoiceMode[];compute_devices:ComputeCapability[];controls:TtsControls;checkpoints:TtsCheckpointCapability[]}
export type HotwordList={id:string;name:string;kind:'custom'|'system';terms:string[];term_count:number;created_at:string;updated_at:string}
export type HotwordLibraryCapability={supported:boolean;max_lists:number;max_terms_per_list:number;max_selected_lists:number;max_selected_terms:number;max_prompt_chars:number;max_name_chars:number;max_term_chars:number}
export type DeploymentCapability={profile:'full'|'cpu';default_compute_device:ComputeDevice;gpu_runtime_installed:boolean}
export type Capabilities={deployment?:DeploymentCapability;asr:{voiceprint_version?:number;transcript_guide?:{supported:boolean;after_transcription:boolean};transcript_optimization?:{after_transcription?:boolean;topics?:{supported:boolean;version:number;default:boolean;fusion_enabled:boolean};summaries?:{version:number;automatic_fallback?:boolean;max_model_calls_per_node?:number;node_timeout_seconds?:number;group_sentences:number;continuous_script_chars:number;word_script_words:number;scene_title_chars:number;scene_title_words:number;retry_missing:boolean};supported:boolean;provider:string;minimum_context:number;output_tokens:number;rewrite_modes?:('polish'|'rewrite'|'editorial')[];default_rewrite_mode?:'polish'|'rewrite'|'editorial';text_versions:('original'|'optimized'|'comparison')[]};audio_enhancement?:{speech_enhancement?:{strength?:AsrStrengthCapability;supported:boolean;available:boolean;default:boolean};background_denoise?:{strength?:AsrStrengthCapability;supported:boolean;available:boolean;default:boolean;model?:string;model_revision?:string};supported:boolean;available:boolean;default:'auto';modes:('auto'|'off')[];model:string;model_revision:string;compute_device:'cpu';preserves_all_speakers:boolean;enhanced_playback:boolean};video?:VideoCapability;audio_formats?:string[];concise_pdf?:boolean;model?:string;default_model:string;models:AsrModelCapability[];hotword_library:HotwordLibraryCapability;speaker_count:{min:number;max:number;default:'auto'};voiceprint_library:boolean;voiceprint_group_selection?:boolean;transcript_export?:{formats:TranscriptExportFormat[];redact_default:boolean;max_replacements:number};languages?:string[];default_language?:string;aligner_languages?:string[];single_task_acceleration?:{supported:boolean;default:boolean}};tts?:{document_jobs?:DocumentCapability;default_model:string;model_capabilities:TtsModelCapability[];languages?:string[];default_language?:string;preset_speaker_native_languages?:Record<string,string>;single_task_acceleration?:{supported:boolean;default:boolean};controls?:TtsControls};limits:{max_clone_reference_seconds:number;max_upload_bytes?:number;max_queued_asr?:number;max_queued_tts?:number;max_concurrent_submissions?:number;min_free_disk_bytes?:number};events?:{sse:boolean;global_url:string;heartbeat_seconds:number;history_replay:boolean;global_mode:'summary_delta'}}
export type BatchDeleteResult={requested_count:number;deleted_count:number;failed_count:number;reclaimed_bytes:number;database_reclaimed_bytes:number;database_compacted:boolean;database_compaction_status:'not_needed'|'scheduled'|'completed'|'failed';maintenance_error?:string;deleted:Array<{id:string;reclaimed_bytes:number}>;failed:Array<{id:string;code:string;message:string}>}
export type Probe={status:string;version:string;offline:boolean}
export type AuthSession={required:boolean;authenticated:boolean}
export type TlsBootstrap={protocol:'http'|'https';ca_installation_available:boolean;ca_sha256_fingerprint?:string;ca_download_urls?:{cer:string;pem:string}}
export type Health={status:string;version:string;offline:boolean;deployment:DeploymentCapability;bind:string;services:string[];workers:Array<{id:string;kind:string;state:string;current_job_id?:string;heartbeat_at:string}>;hardware:{cpu_percent?:number;memory_used?:number;memory_total?:number;disk_used?:number;disk_total?:number;gpu?:{name:string;memory_used_mib:number;memory_free_mib?:number;memory_total_mib:number;memory_system_reserved_mib?:number;utilization:number}};models:Array<{name:string;device:string;installed:boolean;state:'missing'|'empty_marker'|'revision_mismatch'|'incomplete'|'installed';revision:string;actual_revision?:string;missing_files:string[];path:string}>;storage:Record<string,string>}

export type NarrationKind='page_number'|'note_reference'|'note_body'|'running_header_footer'|'toc_locator'|'bibliography'|'book_index'|'url'
export type NarrationOptions={skip_enabled:boolean;skip_kinds:NarrationKind[];natural_pauses:boolean;analysis_revision?:string|null;overrides?:{start:number;end:number;action:'speak'|'skip'}[]}
export type DocumentAnnotation={start:number;end:number;kind:NarrationKind;reason:string;page?:number;target_start?:number;target_end?:number}
export type DocumentLocation={offset:number;label:string;page?:number|null}
export type DocumentText={technical_ranges?:[number,number][];pdf_joins?:number[]|null;text:string;start:number;total_chars:number;analysis_revision?:string|null;source_format?:string|null;annotations?:DocumentAnnotation[];boundaries?:{offset:number;kind:'paragraph'|'chapter'}[];inline_styles?:{start:number;end:number;kind:'sup'|'sub'}[];images?:{offset:number;name:string;url:string;alt:string;width:number;height:number;page?:number|null;text_ranges?:[number,number][]}[];pages?:{number:number;start:number;end:number}[]}
export type DocumentEstimate={
 original_bytes:number;compact_bytes:number;chapters_bytes?:number
 mp3_original_bytes:number;mp3_compact_bytes:number;read_only_count:number;has_cover:boolean
}
export type DocumentCapability={supported:boolean;formats:string[];max_upload_bytes:number;max_total_chars:number;max_sections:number;default_target_section_chars:number;min_target_section_chars:number;max_target_section_chars:number}
export type DocumentImport={replacement_required?:boolean;id:string;name:string;size_bytes:number;storage_bytes:number;created_at:string;updated_at:string;state:'queued'|'running'|'ready'|'failed';metadata:{title?:string;total_chars?:number;warnings?:string[];analysis_revision?:string;narration_version?:number;reanalysis_error?:string|null};error?:string}
export type DocumentSection={spoken_chars?:number|null;speakable?:boolean;id:string;index:number;title:string;start:number;end:number;char_count:number;basis:string;page_start?:number|null;page_end?:number|null;content_hash?:string|null}
export type DocumentNoteRisk={section_id:string;kind:'note_reference'|'note_body';count:number;chars:number;offset:number}
export type DocumentPreview={has_technical_ranges?:boolean;note_risks?:DocumentNoteRisk[];analysis_revision?:string|null;analysis_required?:boolean;analysis_stale?:boolean;narration_options?:NarrationOptions|null;spoken_chars?:number|null;annotation_counts?:Record<string,number>;preview_revision:string;segmentation_mode:'auto'|'length';target_section_chars:number;sections:DocumentSection[];total_chars:number;title:string;warnings:string[];extraction_version?:number|null;diagnostics?:{message:string;count:number;pages:number[]}[]}
export type DocumentSelection={narration_options?:NarrationOptions;selected_chars?:number;spoken_chars?:number;importId:string;name:string;preview_revision:string;segmentation_mode:'auto'|'length';target_section_chars:number;section_ids:string[]}
export type DocumentResult={contract_version:1;title:string;sections:Array<{id:string;index:number;title:string;artifact_name:string;duration:number;sample_rate:number}>;downloads:{sections:string;complete:string}}


export type DocumentSectionSummaryItem={id:string;position:number;title:string}
export type DocumentSectionSummary={
  total:number
  generating_position:number|null
  completed:DocumentSectionSummaryItem[]
  selected_audio:{id:string;duration:number|null;waveform:number[]|null}|null
  missing:(DocumentSectionSummaryItem&{missing_chunks:number[]})[]
}

export type JobStorageItem={id:string;status:'ready'|'error'|'not_found';bytes:number|null;checked_at:string;basis:'allocated'|'logical'|null}
export type JobWaveform={track:'original'|'enhanced';duration:number;start:number;end:number;waveform:number[]}
export type VideoScenes={revision:number;scenes:VideoScene[]}
