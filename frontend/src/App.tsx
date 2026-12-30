import { useEffect, useRef, useState } from 'react'
import { ArrowUp, CheckCheck, CirclePlay, Languages, MessageCircle, NotebookText, RefreshCw, RotateCcw, Settings, ShieldAlert, UsersRound, Volume2, VolumeX, X } from 'lucide-react'
import { needsCheck, type Health, type Message, type Speaker } from './contracts'
import { Modal, Station } from './Controls'
import { Conversation, Safety } from './Conversation'
import { Notes, Request } from './Records'
import { empty, eraseAudio, forget, load, save, saveNote, stampEntry, storeAudio, type State } from './storage'
import { isUsableAudioDataUri, useMic, usePlayer } from './voice'
import { formatApiBaseLabel, getApiBase, getLastTiming, health, isDemo, job, prefetchSpeech, setApiBase, summarize, translate } from './api'

const pages = [
  { id: 'talk', label: '현장 통역', icon: Languages },
  { id: 'notes', label: '작업노트', icon: NotebookText },
  { id: 'job', label: '일손 접수', icon: UsersRound },
] as const
type Page = typeof pages[number]['id']
type Popup = 'settings' | 'clear' | 'reset' | 'erase' | null

export default function App() {
  const [state, set] = useState(load)
  const savedNoteState = useRef<State | null>(null)
  const [page, setPage] = useState<Page>('talk')
  const [speaker, setSpeaker] = useState<Speaker>('farmer')
  const [popup, setPopup] = useState<Popup>(null)
  const [pending, hold] = useState<Message | null>(null)
  const [busy, setBusy] = useState('')
  const [error, warn] = useState('')
  const [storageError, storageWarn] = useState('')
  const [server, setServer] = useState<Health | 'wait' | 'offline'>('wait')
  const [serverInput, setServerInput] = useState(() => getApiBase())
  const results = useRef<HTMLDivElement>(null)
  const player = usePlayer(warn)
  const demoMode = isDemo()
  const { messages, notes, turns, autoplay } = state
  const entries = messages
  const currentJob = turns.at(-1)?.value
  const isJob = page === 'job'
  const complete = !!currentJob?.is_completed
  const mic = useMic(blob => isJob ? requestWorkers(blob) : talk(speaker, false, blob), warn, player.stop)
  const locked = !!busy || mic.phase !== 'idle' || !!pending
  const ready = typeof server === 'object' && server.status === 'ok' && Object.values(server.models).every(s => s === 'ready')
  const status = demoMode ? '시연 모드' : ready ? '서버 연결됨' : server === 'offline' ? '연결 실패' : server === 'wait' ? '연결 중' : '모델 준비 중'
  function checkServer() {
    if (isDemo()) {
      setServer('wait')
      return
    }
    setServer('wait')
    health().then(setServer).catch(() => setServer('offline'))
  }
  function applyServerUrl(next: string | null) {
    setApiBase(next)
    setServerInput(getApiBase())
    if (isDemo()) {
      setServer('wait')
    } else {
      checkServer()
    }
  }
  useEffect(() => { if (!demoMode) checkServer() }, [])
  useEffect(() => {
    if (state === savedNoteState.current) {
      savedNoteState.current = null
      return
    }
    try { save(state) }
    catch { storageWarn('이 기기에 저장하지 못했어요. 새로고침 전에 저장 공간을 확인해 주세요.') }
  }, [state])
  useEffect(() => {
    document.title = '오늘밭 AI · ' + pages.find(p => p.id === page)!.label
  }, [page])

  function audioError() { storageWarn('합성 음성을 보관하지 못했어요. 브라우저 저장 공간을 확인해 주세요.') }
  function received(key: string, data?: string | null, fallbackText?: string, fallbackLang: 'ko' | 'vi' = 'vi') {
    if (isUsableAudioDataUri(data)) storeAudio(key, data).catch(audioError)
    if (autoplay) void player.play(key, data, fallbackText, fallbackLang)
    else if (!isDemo() && !isUsableAudioDataUri(data) && fallbackText) {
      void prefetchSpeech(key, fallbackText, fallbackLang, storeAudio)
    }
  }
  function showResults() {
    if (matchMedia('(max-width: 800px)').matches)
      requestAnimationFrame(() => results.current?.scrollIntoView({ block: 'start' }))
  }
  function navigate(id: Page) {
    player.stop()
    warn('')
    setPage(id)
    window.scrollTo(0, 0)
  }
  function patch(update: Partial<State>) { set(s => ({ ...s, ...update })) }
  function returnToTalk() {
    setSpeaker('farmer')
    navigate('talk')
  }
  async function run(label: string, task: () => Promise<void>) {
    player.stop()
    warn('')
    setBusy(label)
    try { await task() }
    catch (e) { warn(e instanceof Error ? e.message : '다시 시도해 주세요.') }
    finally { setBusy('') }
  }
  function deliver(value: Message) {
    const detected = value.detected_crop
    const entryCrop = detected && detected !== '일상' ? detected : '기타'
    const entry = { ...stampEntry(), crop: entryCrop, value }
    patch({ messages: [...messages, entry] })
    hold(null)
    received(entry.key, value.audio_base64, value.translated_text, value.target_lang)
    showResults()
  }
  function talk(who: Speaker, risk = false, audio?: Blob, textInput?: string, daily = false) {
    setSpeaker(who)
    void run('통역하는 중', async () => {
      const value = await translate(who, entries.map(e => e.value), audio, risk, textInput, daily)
      if (needsCheck(value)) {
        hold(value)
        // 안전 확인 모달을 읽는 동안 백그라운드로 음성만 미리 합성(자동 재생은 확인 후에만 수행)
        if (!isDemo() && !isUsableAudioDataUri(value.audio_base64)) {
          void prefetchSpeech(null, value.translated_text, value.target_lang)
        }
      } else deliver(value)
    })
  }
  function finish() {
    void run('노트 정리 중', async () => {
      const value = await summarize(entries.map(e => e.value))
      const item = { ...stampEntry(), value, feedback: null }
      let next: State
      try { next = await saveNote(state, item) }
      catch {
        throw new Error('작업노트를 저장하지 못했어요. 대화는 그대로예요. 저장 공간을 확인한 뒤 다시 시도해 주세요.')
      }
      savedNoteState.current = next
      set(next)
      forget(entries).catch(audioError)
      navigate('notes')
      const noteSummaryVi = [
        value.title_vi,
        ...value.tasks.slice(0, 4).map(t => t.text_vi ? `Bước ${t.step}: ${t.text_vi}` : '').filter(Boolean),
        value.done_criteria_vi,
      ].filter(Boolean).join('. ')
      if (autoplay) void player.play(item.key, value.tts_summary_base64, noteSummaryVi, 'vi')
      else if (!isDemo() && !isUsableAudioDataUri(value.tts_summary_base64) && noteSummaryVi) {
        void prefetchSpeech(item.key, noteSummaryVi, 'vi', storeAudio)
      }
    })
  }
  function requestWorkers(audio?: Blob, textInput?: string) {
    void run('요청 확인 중', async () => {
      const value = await job(currentJob?.updated_slots ?? null, audio, textInput)
      const next = { ...stampEntry(), value }
      patch({ turns: [...turns, next] })
      received(next.key, value.reply_audio_base64, value.reply_text, 'ko')
      if (results.current) results.current.querySelector('.scroll')!.scrollTop = 0
      showResults()
    })
  }
  function open(which: Popup) { player.stop(); warn(''); setPopup(which) }
  function clearRecords() {
    if (popup === 'erase') {
      storageWarn('')
      set(empty())
      eraseAudio().catch(audioError)
      setSpeaker('farmer')
      navigate('talk')
    } else if (popup === 'reset') {
      patch({ turns: [] })
      forget(turns).catch(audioError)
    } else {
      patch({ messages: [] })
      forget(entries).catch(audioError)
    }
    setPopup(null)
  }

  return <>
    <header><div className="wrap bar">
      <div className="brand"><img src="/mark.svg" alt=""/>오늘밭 <span>AI</span></div>
      <nav aria-label="주 메뉴">{pages.map(p =>
        <button key={p.id} aria-current={page === p.id ? 'page' : undefined} disabled={locked} onClick={() => navigate(p.id)}>
          <p.icon size={21}/>{p.label}
        </button>)}</nav>
      <div className="row utilities">
        <button className={'status ' + (!demoMode && !ready ? 'offline' : '')} onClick={() => open('settings')} disabled={locked}><i/>{status}</button>
        <button className="icon" aria-label="설정" onClick={() => open('settings')} disabled={locked}><Settings size={23}/></button>
      </div>
    </div></header>
    <main className="wrap">
      <div className="toolbar row spread">
        <div className="row">
          <h1>{page === 'talk' ? '현장 통역' : isJob ? '일손 접수' : '오늘의 작업노트'}</h1>
          {page === 'talk' && <span className="autoChip">AI 자동 판별</span>}
          {isJob && !!turns.length && <button className="quiet" disabled={locked} onClick={() => open('reset')}><RotateCcw size={18}/>새 요청</button>}
        </div>
        {page !== 'notes' && <button className="autoplay" role="switch" aria-checked={autoplay}
          disabled={locked} onClick={() => { player.stop(); patch({ autoplay: !autoplay }) }}>
          {autoplay ? <Volume2 size={20}/> : <VolumeX size={20}/>}자동 재생<i/>
        </button>}
      </div>
      {storageError && <p className="storage" role="alert">{storageError}</p>}
      {error && <div className="toast" role="alert"><span>{error}</span><button className="icon" aria-label="알림 닫기" onClick={() => warn('')}><X size={22}/></button></div>}
      {page === 'notes' ? <Notes notes={notes} player={player} back={returnToTalk}
        feedback={(key, feedback) => patch({ notes: notes.map(n => n.key === key ? { ...n, feedback } : n) })}/> :
        <>
          <div className="workspace">
            <Station mic={mic} speaker={speaker} busy={busy} job={isJob} complete={isJob && complete} example={demoMode}
              onSendText={text => isJob ? requestWorkers(undefined, text) : talk(speaker, false, undefined, text)}
              choose={who => { player.stop(); setSpeaker(who); warn('') }}/>
            <div className="results" ref={results}>
              {isJob ? <Request turns={turns} player={player} locked={locked}/> :
                <Conversation entries={entries} player={player} locked={locked} finish={finish} reset={() => open('clear')}/>}
              <button className="back" disabled={locked} onClick={() => window.scrollTo(0, 0)}><ArrowUp size={18}/>마이크로 돌아가기</button>
            </div>
            {demoMode && <div className="examples">
              <b><CirclePlay size={21}/>예시로 체험하기</b>
              {isJob ? complete ? <button disabled={locked} onClick={() => open('reset')}><RotateCcw size={18}/>다시 접수하기</button> :
                <button disabled={locked} onClick={() => requestWorkers()}><MessageCircle size={18}/>{turns.length ? '시간·숙련도 답하기' : '사과밭 3명 요청하기'}</button> :
                <>
                  <button disabled={locked} onClick={() => talk('farmer')}><MessageCircle size={18}/>농가 지시</button>
                  <button disabled={locked} onClick={() => talk('farmer', false, undefined, undefined, true)}><MessageCircle size={18}/>일상 대화</button>
                  <button disabled={locked} onClick={() => talk('worker')}><CheckCheck size={18}/>근로자 답변</button>
                  <button disabled={locked} onClick={() => talk('farmer', true)}><ShieldAlert size={18}/>안전 확인</button>
                </>}
            </div>}
          </div>
        </>}
    </main>
    {pending && <Safety message={pending} discard={() => hold(null)} confirm={() => deliver(pending)}/>}
    {popup === 'settings' && <Modal title="설정" close={() => setPopup(null)}>
      <h3>{status}</h3>
      <p>{formatApiBaseLabel()}</p>
      {!demoMode && typeof server === 'object' && <div className="models">{Object.entries(server.models).map(([name, model]) => <span key={name}>{name.toUpperCase()} · {model}</span>)}</div>}
      {!demoMode && typeof server === 'object' && server.diagnostics && (() => {
        const d = server.diagnostics
        const t = getLastTiming()
        const serverTiming = t ?? (d.last_timings_ms && Object.keys(d.last_timings_ms).length ? d.last_timings_ms : null)
        const sec = (ms?: number) => typeof ms === 'number' ? `${(ms / 1000).toFixed(2)}초` : '-'
        return <div className="diagnosticsBox" style={{ marginTop: 8, padding: '8px 10px', borderRadius: 10, background: 'rgba(15, 23, 42, 0.04)', fontSize: 12.5, lineHeight: 1.55 }}>
          <div><b>STT 실행</b> · {d.stt_device || 'auto'} ({d.stt_compute_type || 'auto'}) · beam {d.stt_beam_size ?? 1}</div>
          {d.stt_device === 'cpu' && <div style={{ color: '#b45309' }}>⚠ CPU 모드로 동작 중입니다. GPU 속도를 확인해 주세요.</div>}
          {d.stt_fallback_reason && <div style={{ color: '#b45309' }}>{d.stt_fallback_reason}</div>}
          {serverTiming && <div>
            <b>최근 응답 속도</b> · 체감 {sec(serverTiming.client_ms ?? serverTiming.total_ms)} (STT {sec(serverTiming.stt_ms)} · LLM {sec(serverTiming.llm_ms)})
          </div>}
        </div>
      })()}
      <div className="serverEditor">
        <div className="serverPresets">
          <button type="button" className="outline" onClick={() => applyServerUrl('.')}>현재 접속 서버</button>
          <button type="button" className="outline" onClick={() => applyServerUrl('http://127.0.0.1:8000')}>로컬 PC (8000)</button>
        </div>
        <div className="serverInputRow">
          <input type="text" value={serverInput} placeholder="예: . 또는 http://127.0.0.1:8000" aria-label="AI 서버 주소" onChange={e => setServerInput(e.target.value)} />
          <button type="button" className="primary" onClick={() => applyServerUrl(serverInput)}>적용</button>
        </div>
      </div>
      {!demoMode && <button className="outline wide" onClick={checkServer} disabled={server === 'wait'}><RefreshCw size={18}/>연결 다시 확인</button>}
      <h3>이 기기의 기록</h3>
      <p>작목별 대화, 작업노트, 일손 요청과 합성 음성이 현재 브라우저에 저장돼요. 녹음 원본은 저장하지 않아요.</p>
      <button className="outline wide" onClick={() => open('erase')}>저장된 기록 모두 지우기</button>
    </Modal>}
    {popup && popup !== 'settings' && <Modal title={popup === 'clear' ? '현재 대화를 비울까요?' : popup === 'reset' ? '일손을 새로 요청할까요?' : '기록을 모두 지울까요?'} close={() => setPopup(null)}>
      <p>{popup === 'clear' ? '작업노트로 만들지 않은 현재 대화 기록이 삭제돼요.' : popup === 'reset' ? '지금까지 입력한 조건과 추천 목록이 삭제돼요.' : '현재 모드의 대화, 노트, 일손 요청과 합성 음성이 이 기기에서 삭제돼요.'}</p>
      <div className="row actions"><button className="outline" onClick={() => setPopup(null)}>취소</button><button className="primary" onClick={clearRecords}>지우기</button></div>
    </Modal>}
  </>
}
