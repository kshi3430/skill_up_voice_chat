import { z } from 'zod'
import { get, set, del, clear, createStore } from 'idb-keyval'
import { cropSchema, messageSchema, noteSchema, jobSchema } from './contracts'
import { getApiBase, isDemo } from './api'
import { starter } from './demo'

const getScope = () => 'oneulbat.v1.' + (isDemo() ? 'demo' : getApiBase())
const stamp = { key: z.string(), time: z.number() }
const conversation = z.object({ ...stamp, crop: cropSchema, value: messageSchema })
const saved = z.object({ ...stamp, value: noteSchema, feedback: z.enum(['yes', 'repeat']).nullable() })
const turn = z.object({ ...stamp, value: jobSchema })
const schema = z.object({
  crop: cropSchema, autoplay: z.boolean(),
  messages: z.array(conversation), notes: z.array(saved), turns: z.array(turn),
})
export type State = z.infer<typeof schema>
export type Entry = State['messages'][number]
export type Saved = State['notes'][number]
export type Turn = State['turns'][number]
export function stampEntry() {
  const time = Date.now()
  return { key: time + '-' + Math.random().toString(36).slice(2), time }
}

export function empty(): State {
  return { crop: '사과', autoplay: true, messages: [], notes: [], turns: [] }
}
export function load(): State {
  const scope = getScope()
  try {
    const value = localStorage.getItem(scope)
    if (value) return schema.parse(JSON.parse(value))
  } catch { return empty() }
  const state = empty()
  if (isDemo()) state.messages.push({ ...stampEntry(), key: 'starter', crop: '사과', value: starter() })
  return state
}
export function save(state: State) {
  localStorage.setItem(getScope(), JSON.stringify(state, (key, val) => key.endsWith('base64') ? undefined : val))
}

// Only synthesized responses go here. Recordings never touch persistent storage.
let storeScope = ''
let store: ReturnType<typeof createStore> | undefined
const db = () => {
  const activeScope = getScope()
  if (!store || storeScope !== activeScope) {
    storeScope = activeScope
    store = createStore(activeScope, 'tts')
  }
  return store
}
export async function storeAudio(key: string, audio?: string | null) {
  if (!audio) return
  const active = db()
  try { await set(key, audio, active) }
  catch (error) {
    // idb-keyval keeps a rejected open promise on the store. Allow a fresh attempt.
    if (store === active) store = undefined
    throw error
  }
}

export async function saveNote(state: State, note: Saved): Promise<State> {
  const next = {
    ...state, notes: [note, ...state.notes],
    messages: state.messages.filter(m => m.crop !== note.value.crop),
  }
  // Keep all previous recordings reachable until both stores accept the note.
  const audio = note.value.tts_summary_base64
  await storeAudio(note.key, audio)
  try { save(next) }
  catch (error) {
    if (audio) await del(note.key, db())
    throw error
  }
  return next
}
export async function storedAudio(key: string) {
  return get<string>(key, db())
}
export async function forget(entries: { key: string }[]) {
  await Promise.all(entries.map(e => del(e.key, db())))
}
export async function eraseAudio() { await clear(db()) }
