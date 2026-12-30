import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react'
import { storedAudio, storeAudio } from './storage'
import { isDemo, synthesizeSpeech } from './api'
import { speechData } from './contracts'

const playbackFailed = '음성을 재생하지 못했어요. 듣기 버튼을 다시 눌러 주세요.'
const audioMissing = '저장된 음성이 없어요. 화면에서 내용을 확인해 주세요.'

/**
 * 백엔드가 edge-tts 오프라인/실패 폴백으로 돌려주는 0.25초 무음 WAV data URI인지 판별한다.
 * data:audio/mpeg;base64,...(MP3)는 항상 false이므로 실제 뉴럴 음성은 영향받지 않는다.
 */
export function isSilentWavDataUri(src?: string | null): boolean {
  if (!src || !src.startsWith('data:audio/wav;base64,')) return false
  try {
    const b64 = src.slice('data:audio/wav;base64,'.length)
    const binary = atob(b64)
    if (binary.length <= 44 || binary.length > 24000) return false
    for (let i = 44; i < binary.length; i++) {
      if (binary.charCodeAt(i) !== 0) return false
    }
    return true
  } catch {
    return false
  }
}

export function isUsableAudioDataUri(src?: string | null): src is string {
  return !!src && speechData.test(src) && !isSilentWavDataUri(src)
}

function speakWithBrowser(text: string, lang: 'ko' | 'vi', onEnd: () => void): boolean {
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) return false
  const cleaned = text.trim()
  if (!cleaned) return false
  try {
    const synth = window.speechSynthesis
    const voices = synth.getVoices()
    const prefix = lang === 'vi' ? 'vi' : 'ko'
    const matched = voices.find(v => v.lang.toLowerCase().startsWith(prefix))
    if (!matched) return false

    const utter = new SpeechSynthesisUtterance(cleaned)
    utter.voice = matched
    utter.lang = matched.lang
    utter.rate = 0.96
    utter.onend = onEnd
    utter.onerror = onEnd
    synth.cancel()
    synth.speak(utter)
    return true
  } catch {
    return false
  }
}

export function usePlayer(warn: Dispatch<SetStateAction<string>>) {
  const current = useRef<HTMLAudioElement | null>(null)
  const playingKeyRef = useRef('')
  const usingSynthRef = useRef(false)
  const sequence = useRef(0)
  const [playing, setPlaying] = useState('')
  const [loading, setLoading] = useState('')
  const stop = useCallback(() => {
    sequence.current++
    current.current?.pause()
    current.current = null
    if (usingSynthRef.current && typeof window !== 'undefined' && 'speechSynthesis' in window) {
      try { window.speechSynthesis.cancel() } catch { /* ignore */ }
    }
    usingSynthRef.current = false
    playingKeyRef.current = ''
    setLoading('')
    setPlaying('')
  }, [])
  useEffect(() => stop, [stop])

  async function play(key: string, data?: string | null, fallbackText?: string, fallbackLang: 'ko' | 'vi' = 'vi') {
    const activelyPlayingSame =
      playingKeyRef.current === key && (
        usingSynthRef.current ||
        (!!current.current && !current.current.paused && !current.current.ended)
      )
    stop()
    if (activelyPlayingSame) return

    const id = sequence.current
    try {
      const initial = isDemo() && key === 'starter'
      let src: string | null | undefined = initial ? '/demo/thin.wav' : data

      if (!initial && !isUsableAudioDataUri(src)) {
        const cached = await storedAudio(key)
        if (id !== sequence.current) return
        if (isUsableAudioDataUri(cached)) src = cached
        else src = ''
      }

      if (!initial && !isUsableAudioDataUri(src)) {
        const trimmedFallback = fallbackText?.trim() || ''
        if (!isDemo() && trimmedFallback) {
          setLoading(key)
          try {
            const fresh = await synthesizeSpeech(trimmedFallback, fallbackLang)
            if (id !== sequence.current) return
            if (isUsableAudioDataUri(fresh)) {
              src = fresh
              storeAudio(key, fresh).catch(() => {})
            }
          } catch {
            if (id !== sequence.current) return
          } finally {
            if (id === sequence.current) setLoading('')
          }
        }
        if (!isUsableAudioDataUri(src)) {
          if (trimmedFallback && speakWithBrowser(trimmedFallback, fallbackLang, () => { if (id === sequence.current) stop() })) {
            usingSynthRef.current = true
            playingKeyRef.current = key
            setPlaying(key)
            warn(message => message === playbackFailed || message === audioMissing ? '' : message)
            return
          }
          warn(audioMissing)
          return
        }
      }

      const audio = new Audio(src!)
      current.current = audio
      playingKeyRef.current = key
      audio.onended = () => { if (id === sequence.current) stop() }
      setPlaying(key)
      await audio.play()
      if (id === sequence.current) {
        warn(message => message === playbackFailed || message === audioMissing ? '' : message)
      }
    } catch {
      if (id === sequence.current) {
        const trimmedFallback = fallbackText?.trim() || ''
        if (trimmedFallback && speakWithBrowser(trimmedFallback, fallbackLang, () => { if (id === sequence.current) stop() })) {
          usingSynthRef.current = true
          playingKeyRef.current = key
          setPlaying(key)
          warn(message => message === playbackFailed || message === audioMissing ? '' : message)
          return
        }
        stop()
        warn(playbackFailed)
      }
    }
  }
  return { play, stop, playing, loading }
}
export type Player = ReturnType<typeof usePlayer>

type Session = {
  stream?: MediaStream
  recorder?: MediaRecorder
  timer?: number
  started?: number
  released?: boolean
}
const closeMic = (s: Session) => {
  clearTimeout(s.timer)
  s.stream?.getTracks().forEach(track => track.stop())
}
export function useMic(onAudio: (file: Blob) => void, warn: (text: string) => void, stopPlaying: () => void) {
  const active = useRef<Session | null>(null)
  const [phase, setPhase] = useState<'idle' | 'permission' | 'recording' | 'finishing'>('idle')
  const cancel = useCallback(() => {
    const s = active.current
    if (!s) return
    active.current = null
    if (s.recorder?.state === 'recording') s.recorder.stop()
    closeMic(s)
    setPhase('idle')
  }, [])
  useEffect(() => {
    const hidden = () => { if (document.hidden) cancel() }
    window.addEventListener('blur', cancel)
    window.addEventListener('pagehide', cancel)
    document.addEventListener('visibilitychange', hidden)
    return () => {
      window.removeEventListener('blur', cancel)
      window.removeEventListener('pagehide', cancel)
      document.removeEventListener('visibilitychange', hidden)
      cancel()
    }
  }, [cancel])

  function release() {
    const s = active.current
    if (!s || s.released) return
    if (!s.recorder) {
      cancel()
      warn('마이크 권한을 허용한 뒤 버튼을 누른 채 말해 주세요.')
      return
    }
    s.released = true
    setPhase('finishing')
    if (s.recorder.state === 'recording') s.recorder.stop()
    closeMic(s)
  }

  async function start() {
    if (active.current) return
    stopPlaying()
    warn('')
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      warn('마이크는 HTTPS 또는 이 기기의 localhost에서 사용할 수 있어요.')
      return
    }
    const mimeType = typeof MediaRecorder !== 'undefined' &&
      ['audio/webm;codecs=opus', 'audio/webm', 'audio/wav'].find(t => MediaRecorder.isTypeSupported(t))
    if (!mimeType) {
      warn('WebM 또는 WAV 녹음이 필요해요. 최신 Chrome에서 열어 주세요.')
      return
    }
    const s: Session = {}
    active.current = s
    setPhase('permission')
    try {
      try {
        s.stream = await navigator.mediaDevices.getUserMedia({
          audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
        })
      } catch {
        s.stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      }
      if (s !== active.current) { closeMic(s); return }
      let recorder: MediaRecorder
      try {
        recorder = s.recorder = new MediaRecorder(s.stream, { mimeType, audioBitsPerSecond: 24000 })
      } catch {
        recorder = s.recorder = new MediaRecorder(s.stream, { mimeType })
      }
      const chunks: Blob[] = []
      recorder.ondataavailable = event => { if (event.data.size) chunks.push(event.data) }
      recorder.onerror = () => {
        if (active.current !== s) return
        cancel()
        warn('녹음이 중단됐어요. 마이크를 확인하고 다시 시도해 주세요.')
      }
      recorder.onstop = () => {
        closeMic(s)
        if (active.current !== s) return
        active.current = null
        setPhase('idle')
        const voice = new Blob(chunks, { type: recorder.mimeType || mimeType })
        if (!s.released || !voice.size || performance.now() - s.started! < 300) {
          warn('마이크를 누른 채 말씀하고, 다 말한 뒤 손을 떼세요.')
        } else onAudio(voice)
      }
      recorder.start()
      s.started = performance.now()
      setPhase('recording')
      s.timer = window.setTimeout(release, 60000)
    } catch (e) {
      if (active.current !== s) return
      cancel()
      warn(e instanceof DOMException && e.name === 'NotAllowedError'
        ? '마이크 권한이 없어요. 사이트 설정에서 마이크를 허용한 뒤 다시 시도해 주세요.'
        : '마이크를 열 수 없어요. 기기 연결과 녹음 권한을 확인해 주세요.')
    }
  }
  return { start, cancel, release, phase }
}
export type Mic = ReturnType<typeof useMic>
