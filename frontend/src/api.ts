import * as examples from './demo'
import { z } from 'zod'
import { healthSchema, jobSchema, messageSchema, noteSchema, ttsSchema, type Message, type Slots, type Speaker } from './contracts'

export const CUSTOM_BASE_KEY = 'oneulbat.api_base'
const envBase = (import.meta.env.VITE_API_BASE_URL ?? '').trim().replace(/\/+$/, '')

function readCustomBase(): string | null {
  try {
    const raw = window.localStorage.getItem(CUSTOM_BASE_KEY)
    if (raw === null) return null
    return raw.trim().replace(/\/+$/, '')
  } catch {
    return null
  }
}

export function getApiBase(): string {
  const custom = readCustomBase()
  if (custom !== null) return custom
  return envBase
}

export function setApiBase(next: string | null) {
  try {
    if (next === null) window.localStorage.removeItem(CUSTOM_BASE_KEY)
    else window.localStorage.setItem(CUSTOM_BASE_KEY, next.trim().replace(/\/+$/, ''))
  } catch { /* ignore storage errors */ }
}

export function isDemo(): boolean {
  return !getApiBase()
}

export function formatApiBaseLabel(): string {
  const active = getApiBase()
  if (!active) return '시연 모드 (예시 데이터)'
  if (active === '.') return `${window.location.origin} (현재 서버 자동 연결)`
  return active
}

// Initial snapshot exports kept for backwards compatibility with existing imports.
export const base = envBase
export const demo = !envBase

const invalid = 'AI 서버의 응답 형식을 확인해 주세요. 이전 기록은 그대로 남아 있어요.'

function canFallbackToLocal8000(): boolean {
  if (typeof window === 'undefined') return false
  const { hostname, port } = window.location
  const isLocalHost = hostname === 'localhost' || hostname === '127.0.0.1'
  return isLocalHost && port !== '8000' && port !== '5272' && port !== '5273'
}

async function fetchJsonOnce(url: string, body?: BodyInit, sameOrigin = false) {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), body ? 65000 : 12000)
  const headers: Record<string, string> = { 'X-Pinggy-No-Screen': '1' }
  if (typeof body === 'string') headers['Content-Type'] = 'application/json'

  try {
    const response = await fetch(url, {
      signal: controller.signal,
      method: body ? 'POST' : 'GET',
      body,
      headers,
      cache: 'no-store',
      redirect: 'follow',
      credentials: sameOrigin ? 'same-origin' : 'omit',
    })
    const contentType = response.headers.get('content-type') || ''
    const rawText = await response.text()
    if (!contentType.includes('application/json') && rawText.trim().startsWith('<')) {
      throw new SyntaxError('Received HTML instead of JSON')
    }
    const data = JSON.parse(rawText)
    return { response, data }
  } catch (error) {
    if (controller.signal.aborted) {
      throw new Error('서버 응답 시간이 초과됐어요. 다시 시도해 주세요.')
    }
    throw error
  } finally {
    clearTimeout(timer)
  }
}

async function request<T>(route: string, schema: z.ZodType<T>, body?: BodyInit): Promise<T> {
  const activeBase = getApiBase()
  const prefix = activeBase === '.' ? '' : activeBase
  const primaryUrl = `${prefix}/api/${route}`
  const sameOrigin = prefix === '' || (typeof window !== 'undefined' && prefix === window.location.origin)

  let response: Response
  let data: Record<string, unknown>

  try {
    const res = await fetchJsonOnce(primaryUrl, body, sameOrigin)
    response = res.response
    data = res.data
  } catch (error) {
    // 로컬 개발 서버(예: localhost:5186)에서 동일 출처 /api 연결이 막힌 경우 127.0.0.1:8000으로 1회 폴백
    if (sameOrigin && canFallbackToLocal8000() && (error instanceof TypeError || error instanceof SyntaxError)) {
      try {
        const res = await fetchJsonOnce(`http://127.0.0.1:8000/api/${route}`, body, false)
        response = res.response
        data = res.data
      } catch {
        throw new Error('로컬 AI 서버에 연결할 수 없어요. 백엔드 서버가 실행 중인지 확인하고 설정에서 주소를 점검해 주세요.')
      }
    } else if (error instanceof TypeError) {
      throw new Error('로컬 AI 서버에 연결할 수 없어요. 주소와 연결 상태를 확인해 주세요.')
    } else if (error instanceof SyntaxError) {
      throw new Error(invalid)
    } else {
      throw error
    }
  }

  if (!response.ok) {
    const defaults: Record<string, string> = {
      STT_EMPTY_AUDIO: '음성이 들리지 않았어요. 마이크를 누른 채 다시 말씀해 주세요.',
      LLM_TIMEOUT: '응답이 늦어지고 있어요. 잠시 후 다시 시도해 주세요.',
      INTERNAL_ERROR: 'AI 서버에서 처리하지 못했어요. 잠시 후 다시 시도해 주세요.',
    }
    const errMsg = typeof data?.message === 'string' && data.message ? data.message : ''
    const errCode = typeof data?.error_code === 'string' ? data.error_code : ''
    throw new Error(errMsg || defaults[errCode] || '요청을 처리하지 못했어요.')
  }

  const result = schema.safeParse(data)
  if (!result.success) throw new Error(invalid)
  return result.data
}

function recording(audio?: Blob) {
  if (!audio?.size) throw new Error('녹음된 소리가 없어요. 다시 말씀해 주세요.')
  const form = new FormData()
  form.append('audio', audio, audio.type.includes('wav') ? 'voice.wav' : 'voice.webm')
  return form
}

export const health = () => request('health', healthSchema)

export async function synthesizeSpeech(text: string, lang: 'ko' | 'vi'): Promise<string> {
  const result = await request('tts', ttsSchema, JSON.stringify({ text, lang }))
  return result.audio_base64
}

function inferCropHint(messages: Message[]): string {
  for (let i = messages.length - 1; i >= 0; i--) {
    const dc = messages[i].detected_crop
    if (dc && dc !== '일상' && dc !== '기타') return dc
  }
  return 'auto'
}

export async function translate(
  speaker: Speaker,
  previous: Message[],
  audio?: Blob,
  risk = false,
  textInput?: string,
  daily = false,
) {
  const trimmed = textInput?.trim()
  if (isDemo()) {
    if (trimmed) return examples.translateTextExample(speaker, trimmed)
    return examples.translateExample(speaker, risk, previous, daily)
  }

  const form = trimmed ? new FormData() : recording(audio)
  form.append('speaker', speaker)
  const last = previous.at(-1)
  const ctxSummary = last ? (last.detected_crop && last.detected_crop !== '일상' ? `[${last.detected_crop}] ${last.korean_summary}` : last.korean_summary) : ''
  form.append('context', ctxSummary)
  if (trimmed) form.append('text_override', trimmed)

  const result = await request('translate-voice', messageSchema, form)
  if (
    result.speaker !== speaker ||
    result.source_lang !== (speaker === 'farmer' ? 'ko' : 'vi') ||
    result.target_lang === result.source_lang
  ) {
    throw new Error(invalid)
  }
  return result
}

export async function summarize(messages: Message[]) {
  if (isDemo()) return examples.noteExample(messages)
  const cropHint = inferCropHint(messages)
  const result = await request(
    'work-note',
    noteSchema,
    JSON.stringify({
      crop: cropHint,
      messages: messages.map(({ speaker, source_text, translated_text }) => ({
        speaker,
        source_text,
        translated_text,
      })),
    }),
  )
  return result
}

export async function job(slots: Slots | null, audio?: Blob, textInput?: string) {
  const trimmed = textInput?.trim()
  if (isDemo()) return examples.jobExample(slots, trimmed)

  const form = trimmed ? new FormData() : recording(audio)
  // FastAPI expects a JSON object even before the first answer.
  const current: Slots = slots ?? {
    date: null,
    location: null,
    crop: null,
    headcount: null,
    work_time: null,
    experience_level: null,
  }
  form.append('current_slots', JSON.stringify(current))
  if (trimmed) form.append('text_override', trimmed)
  return request('job-request', jobSchema, form)
}
