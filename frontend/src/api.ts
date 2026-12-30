import * as examples from './demo'
import { z } from 'zod'
import { healthSchema, jobSchema, messageSchema, noteSchema, type Crop, type Message, type Slots, type Speaker } from './contracts'

export const base = (import.meta.env.VITE_API_BASE_URL ?? '').trim().replace(/\/+$/, '')
export const demo = !base
const invalid = 'AI 서버의 응답 형식을 확인해 주세요. 이전 기록은 그대로 남아 있어요.'

async function request<T>(route: string, schema: z.ZodType<T>, body?: BodyInit): Promise<T> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), body ? 45000 : 5000)
  try {
    const response = await fetch(base + '/api/' + route, {
      signal: controller.signal, method: body ? 'POST' : 'GET', body,
      headers: typeof body === 'string' ? { 'Content-Type': 'application/json' } : {},
      cache: 'no-store', redirect: 'error', credentials: 'omit',
    })
    const data = await response.json()
    if (!response.ok) {
      const defaults: Record<string, string> = {
        STT_EMPTY_AUDIO: '음성이 들리지 않았어요. 마이크를 누른 채 다시 말씀해 주세요.',
        LLM_TIMEOUT: '응답이 늦어지고 있어요. 잠시 후 다시 시도해 주세요.',
        INTERNAL_ERROR: 'AI 서버에서 처리하지 못했어요. 잠시 후 다시 시도해 주세요.',
      }
      throw new Error(typeof data?.message === 'string' && data.message || defaults[data?.error_code] || '요청을 처리하지 못했어요.')
    }
    const result = schema.safeParse(data)
    if (!result.success) throw new Error(invalid)
    return result.data
  } catch (error) {
    if (controller.signal.aborted) throw new Error('서버 응답 시간이 초과됐어요. 다시 시도해 주세요.')
    if (error instanceof TypeError) throw new Error('로컬 AI 서버에 연결할 수 없어요. 주소와 연결 상태를 확인해 주세요.')
    if (error instanceof SyntaxError) throw new Error(invalid)
    throw error
  } finally { clearTimeout(timer) }
}

function recording(audio?: Blob) {
  if (!audio?.size) throw new Error('녹음된 소리가 없어요. 다시 말씀해 주세요.')
  const form = new FormData()
  form.append('audio', audio, audio.type.includes('wav') ? 'voice.wav' : 'voice.webm')
  return form
}

export const health = () => request('health', healthSchema)

export async function translate(crop: Crop, speaker: Speaker, previous: Message[], audio?: Blob, risk = false) {
  if (demo) return examples.translateExample(crop, speaker, risk, previous)
  const form = recording(audio)
  form.append('speaker', speaker)
  form.append('crop', crop)
  form.append('context', previous.at(-1)?.korean_summary ?? '')
  const result = await request('translate-voice', messageSchema, form)
  if (result.speaker !== speaker || result.source_lang !== (speaker === 'farmer' ? 'ko' : 'vi')
    || result.target_lang === result.source_lang) throw new Error(invalid)
  return result
}

export async function summarize(crop: Crop, messages: Message[]) {
  if (demo) return examples.noteExample(crop, messages)
  const result = await request('work-note', noteSchema, JSON.stringify({
    crop, messages: messages.map(({ speaker, source_text, translated_text }) => ({ speaker, source_text, translated_text })),
  }))
  if (result.crop !== crop) throw new Error(invalid)
  return result
}

export async function job(slots: Slots | null, audio?: Blob) {
  if (demo) return examples.jobExample(slots)
  const form = recording(audio)
  // FastAPI expects a JSON object even before the first answer.
  const current: Slots = slots ?? {
    date: null, location: null, crop: null, headcount: null, work_time: null, experience_level: null,
  }
  form.append('current_slots', JSON.stringify(current))
  return request('job-request', jobSchema, form)
}
