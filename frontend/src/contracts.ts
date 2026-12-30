import { z } from 'zod'

export const crops = ['사과', '마늘', '복숭아', '자두', '기타'] as const
export const detectedCrops = ['사과', '마늘', '복숭아', '자두', '기타', '일상'] as const
export const cropSchema = z.enum(crops)
export const detectedCropSchema = z.enum(detectedCrops)
export const speakerSchema = z.enum(['farmer', 'worker'])
export type Crop = z.infer<typeof cropSchema>
export type DetectedCrop = z.infer<typeof detectedCropSchema>
export type Speaker = z.infer<typeof speakerSchema>
const text = z.string().trim().min(1)
const strings = z.array(z.string())
// Never pass a URL from a response to Audio. Empty audio still leaves readable text.
export const speechData = /^data:audio\/(?:mpeg|wav);base64,[a-z0-9+/]+=*$/i
const audio = z.string().regex(speechData).nullish().catch('')
export const healthSchema = z.object({
  status: text,
  models: z.object({ stt: text, llm: text, tts: text }),
  diagnostics: z.object({
    stt_model: z.string().optional(),
    stt_device: z.string().optional(),
    stt_compute_type: z.string().optional(),
    stt_beam_size: z.number().optional(),
    stt_fallback_reason: z.string().nullable().optional(),
    llm_model: z.string().optional(),
    tts_cache_size: z.number().optional(),
    last_timings_ms: z.record(z.string(), z.number()).optional(),
  }).nullish(),
})
export const ttsSchema = z.object({
  lang: z.enum(['ko', 'vi']),
  audio_base64: z.string().regex(speechData),
})
export const messageSchema = z.object({
  message_id: text, speaker: speakerSchema,
  source_lang: z.enum(['ko', 'vi']), target_lang: z.enum(['ko', 'vi']),
  detected_crop: detectedCropSchema.optional(),
  source_text: text, translated_text: text, korean_summary: z.string(),
  action_guide: strings, terms_explained: z.array(z.object({ term: text, meaning: text })),
  safety_alert: z.object({
    is_risk: z.boolean(), category: text, detected_values: strings,
    warning_ko: z.string(), warning_target: z.string().default(''), require_confirm: z.boolean(),
  }),
  audio_base64: audio,
})
export const noteSchema = z.object({
  note_id: text, crop: cropSchema, title_ko: text, title_vi: text,
  tasks: z.array(z.object({ step: z.number().int(), text_ko: text, text_vi: text })),
  tools_ko: strings, tools_vi: strings, cautions_ko: strings, cautions_vi: strings,
  done_criteria_ko: z.string(), done_criteria_vi: z.string(), tts_summary_base64: audio,
})
export const fields = {
  date: '날짜', location: '장소', crop: '작목', headcount: '인원',
  work_time: '작업 시간', experience_level: '숙련도',
}
export type Field = keyof typeof fields
export const keys = Object.keys(fields) as Field[]
const slots = z.object({
  date: text.nullable(), location: text.nullable(), crop: text.nullable(),
  headcount: z.number().int().positive().nullable(),
  work_time: text.nullable(), experience_level: text.nullable(),
})
const worker = z.object({
  worker_id: text, name: text, match_score: z.number(), distance_km: z.number(),
  experience: text, reason: text,
})
export const jobSchema = z.object({
  transcript: text, updated_slots: slots, missing_fields: z.array(z.enum(keys)),
  is_completed: z.boolean(), reply_text: text, reply_audio_base64: audio,
  recommended_workers: z.array(worker).nullish().transform(value => value ?? []),
}).refine(job => !job.is_completed || (
  job.missing_fields.length === 0 && keys.every(k => job.updated_slots[k] !== null)
))
export type Health = z.infer<typeof healthSchema>
export type Message = z.infer<typeof messageSchema>
export type Note = z.infer<typeof noteSchema>
export type Job = z.infer<typeof jobSchema>
export type Slots = Job['updated_slots']
export const needsCheck = (m: Message) => m.safety_alert.is_risk || m.safety_alert.require_confirm
