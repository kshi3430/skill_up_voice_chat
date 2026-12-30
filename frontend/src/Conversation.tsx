import { useEffect, useRef, useState } from 'react'
import { BookOpenText, Check, ClipboardList, MessagesSquare, NotebookPen, ShieldCheck, Trash2, TriangleAlert } from 'lucide-react'
import { needsCheck, type Message } from './contracts'
import type { Entry } from './storage'
import { Flag, Listen, Modal } from './Controls'
import type { Player } from './voice'
import { demo } from './api'

export const time = (ms: number) => new Date(ms).toLocaleTimeString('ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false })

function Utterance({ entry, player, locked }: { entry: Entry, player: Player, locked: boolean }) {
  const { value: m } = entry
  const ko = m.speaker === 'farmer'
  return <article className="utterance">
    <div className="row from">
      <Flag farmer={ko}/><strong>{ko ? '농가' : '근로자'}</strong>
      <span>{ko ? '한국어' : 'Tiếng Việt'}</span>
      {m.detected_crop && (
        <span className={'topicBadge' + (m.detected_crop === '일상' ? ' daily' : '')}>
          {m.detected_crop === '일상' ? '일상 대화' : m.detected_crop === '기타' ? '농작업' : m.detected_crop}
        </span>
      )}
      <time>{time(entry.time)}</time>{entry.key === 'starter' && <span className="sampleMark">예시</span>}
    </div>
    <p className="source" lang={m.source_lang}>{m.source_text}</p>
    <div className="translation">
      <div className="row spread">
        <div className="row"><Flag farmer={!ko}/><b>{ko ? 'Tiếng Việt' : '한국어'}</b></div>
        <Listen player={player} disabled={locked} id={entry.key} data={m.audio_base64} text={m.translated_text} lang={m.target_lang} label="듣기"/>
      </div>
      <p lang={m.target_lang}>{m.translated_text}</p>
    </div>
    {needsCheck(m) && <p className="riskLine"><ShieldCheck size={19}/>수치 재확인 완료 · {m.safety_alert.detected_values.join(' / ')}</p>}
    {!!m.action_guide.length && <div className="steps">
      <h3><ClipboardList size={20}/>작업 순서</h3>
      <ol>{m.action_guide.map((step, i) => <li key={i}><span>{i + 1}</span>{step}</li>)}</ol>
    </div>}
    {!!m.terms_explained.length && <div className="terms">
      <BookOpenText size={19} aria-label="용어 풀이"/>
      <div>{m.terms_explained.map((term, i) => <span key={i}><b>{term.term}</b> {term.meaning}</span>)}</div>
    </div>}
  </article>
}

export function Conversation({ entries, player, locked, finish, reset }: {
  entries: Entry[], player: Player, locked: boolean, finish: () => void, reset: () => void
}) {
  const latest = useRef<HTMLDivElement>(null)
  useEffect(() => { if (latest.current) latest.current.scrollTop = 0 }, [entries.at(-1)?.key])
  return <section className="panel conversation" aria-label="대화 기록">
    <div className="panelHead row spread">
      <h2>대화 기록 <span className="count">{entries.length}</span></h2>
      <button className="quiet" disabled={locked || !entries.length} onClick={reset}><Trash2 size={17}/>비우기</button>
    </div>
    <div className="scroll" ref={latest} tabIndex={0} aria-label="최근 대화부터 표시">
      {entries.length ? [...entries].reverse().map(entry =>
        <Utterance key={entry.key} entry={entry} player={player} locked={locked}/>) :
        <div className="empty"><MessagesSquare size={44}/><h3>첫 대화를 시작해 보세요</h3>
          <p>말할 사람을 고르고 마이크를 길게 누르세요.</p>
          <p lang="vi">Chọn người nói rồi nhấn giữ micrô.</p></div>}
    </div>
    <div className="panelFoot"><button className="primary wide" disabled={locked || !entries.length} onClick={finish}>
      <NotebookPen size={21}/>대화 마치고 작업노트 만들기
    </button></div>
  </section>
}

export function Safety({ message, confirm, discard }: {
  message: Message, confirm: () => void, discard: () => void
}) {
  const [checked, setChecked] = useState(false)
  const alert = message.safety_alert
  const pesticide = alert.category === 'pesticide' || message.source_text.includes('농약')
  return <Modal title="안전 확인" close={discard} danger>
    <div className="warning">
      <h3><TriangleAlert/> {demo ? '시연용 위험 발화' : '통역 전 확인이 필요해요'}</h3>
      <div className="values">{alert.detected_values.map((s, i) => <strong key={i}>{s}</strong>)}</div>
      <p>{alert.warning_ko || '작업 지시와 수치를 두 사람이 함께 확인해 주세요.'}</p>
      <p lang={message.target_lang}>{alert.warning_target}</p>
    </div>
    <h3>원문과 통역문</h3>
    <p lang={message.source_lang}>{message.source_text}</p>
    <p lang={message.target_lang}>{message.translated_text}</p>
    {pesticide ? <p className="rule">발화 속 수치는 권장량이 아닙니다. 제품 라벨의 적용 작물과 사용기준을 확인하세요. <a href="https://psis.rda.go.kr/psis/agc/res/agchmRegistStusLst.ps" target="_blank" rel="noreferrer">농촌진흥청 농약안전사용기준 ↗</a></p> :
      <p className="rule">현장 담당자와 작업 전 안전 수칙을 확인하세요. <a href="https://farmer.rda.go.kr/farmAttach/healthSafety/leaflet/243945_MF_ATTACH_01.pdf" target="_blank" rel="noreferrer">농업인안전365 점검표 ↗</a></p>}
    <label className="confirm"><input type="checkbox" checked={checked} onChange={e => setChecked(e.target.checked)}/>
      <span>두 사람이 원문과 통역 내용을 대조했어요<small lang="vi">Hai bên đã đối chiếu nội dung và các con số.</small></span></label>
    <div className="row actions"><button className="outline" onClick={discard}>취소</button>
      <button className="primary" disabled={!checked} onClick={confirm}><Check size={20}/>확인 후 전달</button></div>
  </Modal>
}
