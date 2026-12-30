import { useCallback, useEffect, useRef, useState, type Dispatch, type SetStateAction } from 'react'
import { storedAudio } from './storage'
import { demo } from './api'
import { speechData } from './contracts'

const playbackFailed = '음성을 재생하지 못했어요. 듣기 버튼을 다시 눌러 주세요.'
const audioMissing = '저장된 음성이 없어요. 화면에서 내용을 확인해 주세요.'

export function usePlayer(warn: Dispatch<SetStateAction<string>>) {
  const current = useRef<HTMLAudioElement | null>(null)
  const sequence = useRef(0)
  const [playing, setPlaying] = useState('')
  const stop = useCallback(() => {
    sequence.current++
    current.current?.pause()
    current.current = null
    setPlaying('')
  }, [])
  useEffect(() => stop, [stop])

  async function play(key: string, data?: string | null) {
    stop()
    if (playing === key) return
    const id = sequence.current
    try {
      const initial = demo && key === 'starter'
      const src = initial ? '/demo/thin.wav' : data || await storedAudio(key)
      if (id !== sequence.current) return
      if (!initial && !speechData.test(src ?? '')) {
        warn(audioMissing)
        return
      }
      const audio = new Audio(src)
      current.current = audio
      audio.onended = () => { if (id === sequence.current) stop() }
      setPlaying(key)
      await audio.play()
      if (id === sequence.current) {
        warn(message => message === playbackFailed || message === audioMissing ? '' : message)
      }
    } catch {
      if (id === sequence.current) {
        stop()
        warn(playbackFailed)
      }
    }
  }
  return { play, stop, playing }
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
      s.stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      if (s !== active.current) { closeMic(s); return }
      const recorder = s.recorder = new MediaRecorder(s.stream, { mimeType })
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
