import { useEffect, useRef, useState, type ReactNode } from 'react'
import { ArrowLeftRight, Mic as MicIcon, Volume2, Square, X, LoaderCircle, AudioLines, Check, ChevronDown, SendHorizontal, Sprout } from 'lucide-react'
import kr from 'flag-icons/flags/4x3/kr.svg'
import vi from 'flag-icons/flags/4x3/vn.svg'
import { crops, type Crop, type Speaker } from './contracts'
import type { Mic, Player } from './voice'

export function Flag({ farmer }: { farmer: boolean }) {
  return <img className="flag" alt="" src={farmer ? kr : vi} />
}

export function CropSelect({ crop, setCrop, disabled }: { crop: Crop, setCrop: (v: Crop) => void, disabled: boolean }) {
  return <label className="crop">
    {crop === '사과' ? <svg viewBox="0 0 28 28" width="24" height="24" aria-hidden="true">
      <path d="M14 10Q14 1 23 3Q23 9 14 10" fill="#499134"/>
      <path d="M14 12Q14 7 11 4" stroke="#624c23" strokeWidth="2" fill="none" strokeLinecap="round"/>
      <path d="M14 10C3 4-1 17 8 25C10 27 13 25 14 25C16 25 18 27 21 24C29 15 24 5 14 10" fill="#ef5641"/>
      <path d="M7 15Q7 13 9 13" stroke="#ffe5cd" strokeWidth="2" fill="none" strokeLinecap="round"/>
    </svg> : <Sprout size={22}/>}
    {crop}<ChevronDown size={18}/>
    <select aria-label="작목 선택" value={crop} disabled={disabled} onChange={e => setCrop(e.target.value as Crop)}>
      {crops.map(v => <option key={v}>{v}</option>)}
    </select>
  </label>
}

export function Modal({ close, children, title, danger = false }: {
  close: () => void, children: ReactNode, title: string, danger?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const el = ref.current!
    el.showModal()
    return () => el.close()
  }, [])
  return <dialog ref={ref} className={danger ? 'danger' : ''} aria-label={title}
    onCancel={e => { e.preventDefault(); close() }}>
    <div className="row spread"><h2>{title}</h2>
      <button className="icon" aria-label="닫기" onClick={close}><X/></button>
    </div>{children}
  </dialog>
}

export function Listen({ player, id, data, label, disabled, text, lang }: {
  player: Player, id: string, data?: string | null, label: string, disabled?: boolean, text?: string, lang?: 'ko' | 'vi'
}) {
  const playing = player.playing === id
  const loading = player.loading === id
  return <button type="button" className="listen" aria-pressed={playing} disabled={disabled || loading}
    onClick={() => player.play(id, data, text, lang)}>
    {loading ? <LoaderCircle size={18} className="spin"/> : playing ? <Square size={16} fill="currentColor"/> : <Volume2 size={20}/>}
    {loading ? '음성 준비 중' : playing ? '멈추기' : label}
  </button>
}

const bars = [4,7,13,9,21,32,16,38,52,24,44,25,15,23,10,6]
function Wave() {
  return <span className="wave" aria-hidden="true">{bars.map((height, i) =>
    <i key={i} style={{ height, animationDelay: -i * 0.13 + 's' }}/>)}</span>
}

export function Station({ mic, speaker, choose, busy, job, complete, example, onSendText }: {
  mic: Mic, speaker: Speaker, choose: (s: Speaker) => void, busy: string,
  job: boolean, complete: boolean, example: boolean, onSendText: (text: string) => void
}) {
  const farmer = job || speaker === 'farmer'
  const held = mic.phase === 'recording'
  const waiting = !!busy || mic.phase === 'finishing'
  const locked = !!busy || mic.phase !== 'idle'
  const [draft, setDraft] = useState('')
  const who = farmer ? '농가' : '근로자'
  const title = complete ? '요청서가 완성됐어요' : busy || (held ? '듣고 있어요' :
    mic.phase === 'permission' ? '마이크 연결 중' : '누르고 말하세요')
  const detail = complete ? '가상 추천 인력을 확인해 주세요' : held ? '다 말하면 손을 떼세요' :
    waiting ? '잠시만 기다려 주세요' : job ? '필요한 일손을 말씀하거나 채팅으로 보내세요' :
      farmer ? '손을 떼면 베트남어로 통역해요' : 'Nhấn giữ để nói, thả ra để dịch'
  const chatPlaceholder = complete
    ? '접수가 완료되었어요'
    : job
      ? '채팅으로 일손 요청 (예: 내일 사과밭 3명)'
      : farmer
        ? '채팅으로 작업 지시 입력 (사투리 가능)'
        : 'Nhập tin nhắn bằng tiếng Việt...'
  const pointer = useRef<number | null>(null)
  const key = useRef('')
  function toggle() { choose(farmer ? 'worker' : 'farmer') }
  function submitChat(text: string) {
    const cleaned = text.trim()
    if (!cleaned || locked || complete) return
    setDraft('')
    onSendText(cleaned)
  }
  return <section className={'station' + (held ? ' recording' : '')} aria-label={job ? '음성 접수' : '양방향 통역'}>
    {job ? <div className="jobLang"><Flag farmer/> 한국어로 요청</div> :
      <div className="languages" role="group" aria-label="말하는 사람 선택">
        {(['farmer', 'worker'] as const).map((s, i) => {
          const isKo = s === 'farmer'
          return <div className="langChoice" key={s}>
            {i === 1 && <button className="switcher" disabled={locked} onClick={toggle} aria-label="말하는 사람 바꾸기"><ArrowLeftRight size={24}/></button>}
            <button className="lang" disabled={locked} aria-pressed={s === speaker} onClick={() => choose(s)}>
              <Flag farmer={isKo}/><span>{isKo ? '한국어' : 'Tiếng Việt'}<small>{isKo ? '농가' : '근로자'}</small></span>
              {speaker === s && <Check className="selected" size={18} strokeWidth={3}/>}
            </button>
          </div>
        })}
      </div>}
    <div className="voiceBlock">
      <div className="voiceRow"><Wave/>
        <button className="mic" type="button" aria-label={who + ' 마이크, 누르고 말하기'} aria-pressed={held}
          disabled={!!busy || complete} onContextMenu={e => e.preventDefault()}
          onPointerDown={e => {
            if (!e.isPrimary || e.button !== 0 || locked) return
            pointer.current = e.pointerId
            e.currentTarget.setPointerCapture(e.pointerId)
            void mic.start()
          }}
          onPointerUp={e => {
            if (pointer.current !== e.pointerId) return
            pointer.current = null
            mic.release()
          }}
          onPointerCancel={() => { pointer.current = null; mic.cancel() }}
          onLostPointerCapture={e => {
            if (pointer.current === e.pointerId) { pointer.current = null; mic.cancel() }
          }}
          onKeyDown={e => {
            if (![' ', 'Enter'].includes(e.key)) return
            e.preventDefault()
            if (!e.repeat && !locked) { key.current = e.key; void mic.start() }
          }}
          onKeyUp={e => { if (e.key === key.current) { e.preventDefault(); key.current = ''; mic.release() } }}
          onBlur={() => { if (key.current) { key.current = ''; mic.cancel() } }}
          onClick={e => {
            if (e.detail === 0 && !key.current) {
              if (held) mic.release()
              else if (!locked) void mic.start()
            }
          }}>
          {complete ? <Check/> : waiting ? <LoaderCircle className="spin"/> : held ? <AudioLines/> : <MicIcon/>}
        </button>
        <Wave/>
      </div>
      <div className="prompt" role="status">
        <strong>{title}</strong><span>{detail}</span>
        {example && !locked && !complete && <small>시연 중에는 예시 음성으로 답해요</small>}
      </div>
    </div>
    <form className="chatForm" onSubmit={e => { e.preventDefault(); submitChat(draft) }}>
      <input
        type="text"
        className="chatInput"
        value={draft}
        disabled={locked || complete}
        placeholder={chatPlaceholder}
        aria-label="채팅 메시지 입력"
        onChange={e => setDraft(e.target.value)}
        onKeyDown={e => {
          if (e.key === 'Enter' && e.nativeEvent.isComposing) e.preventDefault()
        }}
      />
      <button
        type="submit"
        className="chatSend"
        disabled={locked || complete || !draft.trim()}
        aria-label="채팅 전송"
      >
        <SendHorizontal size={18}/>
        <span>전송</span>
      </button>
    </form>
  </section>
}
