import { useState } from 'react'
import { Check, CircleCheck, Clock3, ClipboardList, CornerUpLeft, MapPin, NotebookPen, RotateCcw, TriangleAlert, UsersRound, Wrench } from 'lucide-react'
import { fields, keys } from './contracts'
import { time } from './Conversation'
import { Listen } from './Controls'
import type { Saved, Turn } from './storage'
import type { Player } from './voice'

export function Notes({ notes, player, feedback, back }: {
  notes: Saved[], player: Player, feedback: (key: string, choice: Saved['feedback']) => void, back: () => void,
}) {
  const [selected, setSelected] = useState(notes[0]?.key)
  const item = notes.find(n => n.key === selected)
  if (!item) return <div className="panel empty noteEmpty"><NotebookPen size={46}/><h2>첫 작업노트를 만들어 보세요</h2>
    <p>현장 통역에서 대화를 마치면 작업 순서와 주의사항을 정리해 드려요.</p>
    <button className="primary" onClick={() => back()}>통역 시작하기</button></div>
  const n = item.value
  const noteSummaryVi = [
    n.title_vi,
    ...n.tasks.slice(0, 4).map(t => t.text_vi ? `Bước ${t.step}: ${t.text_vi}` : '').filter(Boolean),
    n.done_criteria_vi,
  ].filter(Boolean).join('. ')
  return <div className="noteGrid">
    <aside className="panel noteList" aria-label="저장한 작업노트">
      {notes.map(note => <button key={note.key} aria-pressed={selected === note.key}
        onClick={() => { player.stop(); setSelected(note.key) }}>
        <span>{new Date(note.time).toLocaleDateString('ko-KR')} &nbsp; {time(note.time)}</span>
        <strong>{note.value.title_ko}</strong>
        <span>{note.feedback === 'yes' ? '이해 확인 완료' : note.feedback === 'repeat' ? '다시 설명 요청' : '이해 확인 전'}</span>
      </button>)}
    </aside>
    <article className="panel note">
      <div className="row spread"><div><h2>{n.title_ko}</h2><p lang="vi">{n.title_vi}</p></div>
        <Listen player={player} id={item.key} data={n.tts_summary_base64} text={noteSummaryVi} lang="vi" label="요약 듣기 · Nghe"/></div>
      <section className="steps"><h3><ClipboardList size={21}/>작업 순서 · Các bước</h3>
        <ol>{n.tasks.map((task, i) => <li key={i}><span>{task.step}</span><div>{task.text_ko}<p lang="vi">{task.text_vi}</p></div></li>)}</ol>
      </section>
      <section><h3><Wrench size={20}/>준비 도구 · Dụng cụ</h3>{n.tools_ko.join(', ') || '별도 지시 없음'}<p lang="vi">{n.tools_vi.join(', ') || 'Không có chỉ dẫn riêng'}</p></section>
      <section><h3><TriangleAlert size={20}/>주의사항 · Lưu ý</h3>{n.cautions_ko.join(' / ') || '별도 지시 없음'}<p lang="vi">{n.cautions_vi.join(' / ') || 'Không có chỉ dẫn riêng'}</p></section>
      <section><h3><CircleCheck size={20}/>완료 기준 · Hoàn thành</h3>{n.done_criteria_ko}<p lang="vi">{n.done_criteria_vi}</p></section>
      <div className="feedback">
        <button className="outline" aria-pressed={item.feedback === 'repeat'} onClick={() => feedback(item.key, 'repeat')}><RotateCcw size={20}/><span>다시 설명<small lang="vi">Giải thích lại</small></span></button>
        <button className="primary" aria-pressed={item.feedback === 'yes'} onClick={() => feedback(item.key, 'yes')}><Check/><span>이해했어요<small lang="vi">Tôi đã hiểu</small></span></button>
      </div>
      <p className="local" role="status">{item.feedback === 'repeat' ? '다시 설명 요청을 이 기기에 기록했어요.' : item.feedback === 'yes' ? '이해 확인을 이 기기에 기록했어요.' : '응답은 이 기기에만 저장돼요.'}</p>
      {item.feedback === 'repeat' && <button className="outline wide" onClick={() => back()}><CornerUpLeft size={19}/>통역으로 돌아가 설명하기</button>}
    </article>
  </div>
}

export function Request({ turns, player, locked }: { turns: Turn[], player: Player, locked: boolean }) {
  const last = turns.at(-1)
  const job = last?.value
  const missing = job?.missing_fields ?? keys
  return <section className="panel request">
    <div className="panelHead row spread"><h2>일손 요청서</h2><b>{keys.length - missing.length} / 6개 입력</b></div>
    <div className="scroll">
      <div className="ask">
        <h3><Clock3 size={18}/>{job?.is_completed ? '조건 확인 완료' : job ? '추가 질문' : '어떤 일손이 필요하세요?'}</h3>
        <p>{job?.reply_text ?? '날짜와 장소, 작목, 인원을 편하게 말씀하세요. 빠진 내용은 다시 물어볼게요.'}</p>
        {last && <Listen id={last.key} data={last.value.reply_audio_base64} text={last.value.reply_text} lang="ko" player={player} disabled={locked} label="다시 듣기"/>}
      </div>
      {job?.is_completed && <div className="workers"><h3><UsersRound/>추천 인력 · 가상</h3>
        <p>시연용 후보이며 실제 배치는 이루어지지 않아요.</p>
        {job.recommended_workers.map(w => <article key={w.worker_id}>
          <div className="row spread"><strong>{w.name}</strong><b>일치도 {w.match_score}%</b></div>
          <span><MapPin size={16}/>{w.distance_km} km · {w.experience}</span><p>{w.reason}</p>
        </article>)}
        {!job.recommended_workers.length && <p>조건에 맞는 후보가 없어요.</p>}
      </div>}
      <dl className="slots">{keys.map(field => <div key={field}>
        <dt>{fields[field]}</dt><dd className={missing.includes(field) ? 'missing' : ''}>
          {missing.includes(field) ? '확인 필요' : <>{job?.updated_slots[field]}{field === 'headcount' && '명'}</>}
        </dd>
      </div>)}</dl>
      {!!turns.length && <div className="history"><h3>접수 대화</h3>
        {turns.map(t => <div key={t.key}><p><b>농가</b> {t.value.transcript}</p><p><b>오늘밭</b> {t.value.reply_text}</p></div>)}
      </div>}
    </div>
  </section>
}
