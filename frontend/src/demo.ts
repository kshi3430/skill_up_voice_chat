import speech from './examples.json'
import { messageSchema, noteSchema, jobSchema, type Crop, type DetectedCrop, type Speaker, type Message, type Slots } from './contracts'

type Clip = keyof typeof speech
const delay = () => new Promise(resolve => setTimeout(resolve, 500))
async function wav(clip: Clip) {
  try {
    const res = await fetch('/demo/' + clip + '.wav')
    if (!res.ok || !res.headers.get('content-type')?.startsWith('audio/')) return ''
    const blob = new Blob([await res.blob()], { type: 'audio/wav' })
    return await new Promise<string>((resolve, reject) => {
      const reader = new FileReader()
      reader.onload = () => resolve(String(reader.result))
      reader.onerror = reject
      reader.readAsDataURL(blob)
    })
  } catch { return '' }
}

const samples = {
  thin: {
    source_text: '이 줄은 적과할 때 중심과 하나만 남기고 단디 따주세요.',
    korean_summary: '열매 뭉치마다 중심과 하나만 남기고 나머지 열매 솎기',
    action_guide: ['열매 뭉치마다 가운데 열매 하나만 남기기', '나머지 열매는 조심해서 따기'],
    terms_explained: [{ term: '적과', meaning: '열매솎기' }, { term: '단디', meaning: '꼼꼼하게' }],
  },
  tools: {
    source_text: '적과가위로 꼭지를 남기고 잘라주세요.',
    korean_summary: '적과가위로 꼭지를 남겨 자르기', action_guide: ['적과가위로 꼭지를 남겨 자르기'],
  },
  other: {
    source_text: '수확한 건 바구니에 담아서 그늘로 옮겨 주세요.',
    korean_summary: '수확물을 바구니에 담아 그늘로 옮기기', action_guide: ['수확물을 바구니에 담기', '바구니를 그늘로 옮기기'],
  },
  daily: {
    source_text: '오늘 많이 덥지요? 물 좀 마시고 10분 쉬었다가 합시다.',
    korean_summary: '안부 인사 및 물 마시며 휴식 안내',
    action_guide: [],
    terms_explained: [],
  },
  worker: { source_text: 'Dùng kéo cắt hay dùng tay hái ạ?', korean_summary: speech.worker },
  basket: { source_text: 'Tôi nên đặt giỏ ở đâu ạ?', korean_summary: speech.basket },
  risk: {
    source_text: '농약 희석 배율이 500배라고 들었는데 다시 확인해 주세요. 라벨 확인 전에는 작업하지 마세요.',
    korean_summary: '농약 배율 재확인 요청. 라벨 확인 전 작업 보류.',
    action_guide: ['작업을 보류하고 제품 라벨과 지시를 다시 확인하기'],
  },
}

function detectDemoCrop(text: string): DetectedCrop {
  const lowered = text.toLowerCase()
  if (/(사과|중심과|적과|반사필름|táo)/.test(lowered)) return '사과'
  if (/(마늘|마늘종|마늘쫑|북주기|멀칭|tỏi)/.test(lowered)) return '마늘'
  if (/(자두|과분|mận)/.test(lowered)) return '자두'
  if (/(복숭아|đào)/.test(lowered)) return '복숭아'
  if (/(바구니|콘티|수확|농약|희석|살포|골|밭|매다|매고|가위|순치기|도장지)/.test(lowered)) return '기타'
  return '일상'
}

function build(clip: keyof typeof samples, speaker: Speaker, audio = '', detectedOverride?: DetectedCrop) {
  const farmer = speaker === 'farmer'
  const sample = samples[clip]
  const translated = clip === 'daily'
    ? 'Hôm nay trời nóng lắm phải không? Uống chút nước rồi nghỉ 10 phút nhé.'
    : speech[clip as Clip]
  const detected_crop = detectedOverride ?? (clip === 'daily' ? '일상' : clip === 'thin' || clip === 'tools' || clip === 'worker' ? '사과' : '기타')
  return messageSchema.parse({
    message_id: 'msg_' + clip + '_' + Date.now(), speaker,
    source_lang: farmer ? 'ko' : 'vi', target_lang: farmer ? 'vi' : 'ko',
    detected_crop,
    action_guide: [], terms_explained: [], ...sample, translated_text: translated,
    safety_alert: clip === 'risk' ? {
      is_risk: true, category: 'pesticide', detected_values: ['농약', '500배'],
      warning_ko: '농약 희석 배율이 감지됐어요. 원문과 통역문의 숫자를 함께 확인하세요.',
      warning_target: 'Hãy kiểm tra lại tỷ lệ pha thuốc với chủ vườn. Đây chỉ là ví dụ.',
      require_confirm: true,
    } : {
      is_risk: false, category: 'none', detected_values: [], warning_ko: '', warning_target: '', require_confirm: false,
    },
    audio_base64: audio,
  })
}

export const starter = () => build('thin', 'farmer', '', '사과')
export async function translateExample(speaker: Speaker, risk: boolean, previous: Message[], daily = false) {
  await delay()
  if (daily) return build('daily', 'farmer', '', '일상')
  const clip = risk ? 'risk' : speaker === 'worker' ? 'worker'
    : previous.at(-1)?.speaker === 'worker' ? 'tools' : 'thin'
  return build(clip, speaker, await wav(clip as Clip))
}

export async function noteExample(messages: Message[]) {
  await delay()
  const detected = [...messages].reverse().find(m => m.detected_crop && m.detected_crop !== '일상')?.detected_crop
  const crop: Crop = detected && detected !== '일상' ? detected : '기타'
  const has = (clip: Clip) => messages.some(m => m.translated_text === speech[clip])
  const fruit = has('thin') || has('tools')
  const basket = has('other')
  const main = fruit ? '열매솎기' : basket ? '수확물 정리' : '작업 전 확인'
  const clip = has('thin') ? (has('tools') ? 'noteBoth' : 'note') : has('tools') ? 'noteTools' : basket ? 'noteOther' : 'noteCheck'
  const tasks: {text_ko: string, text_vi: string}[] = []
  if (has('thin')) tasks.push({ text_ko: '열매 뭉치마다 중심과 하나만 남기기', text_vi: 'Chỉ giữ lại một quả ở giữa mỗi chùm.' })
  if (has('tools')) tasks.push({ text_ko: samples.tools.korean_summary, text_vi: speech.tools })
  else if (has('thin')) tasks.push({ text_ko: '나머지 열매를 조심해서 따기', text_vi: 'Cẩn thận tỉa những quả còn lại.' })
  if (basket) tasks.push({ text_ko: samples.other.korean_summary, text_vi: speech.other })
  if (!tasks.length || has('risk')) tasks.unshift({ text_ko: '작업 시작 전 지시를 다시 확인하기', text_vi: speech.noteCheck })
  const cautions = fruit ? [['중심과가 상하지 않도록 주의', 'Tránh làm hỏng quả ở giữa.']]
    : basket ? [['수확물이 눌리지 않도록 주의', 'Tránh làm dập nông sản.']] : []
  if (has('risk')) cautions.unshift(['농약 지시 재확인 전 작업 보류', 'Chờ xác nhận lại trước khi sử dụng thuốc.'])
  return noteSchema.parse({
    note_id: 'note_' + Date.now(), crop, title_ko: crop + ' · ' + main,
    title_vi: fruit ? 'Hướng dẫn tỉa quả táo' : basket ? 'Thu gom nông sản' : 'Kiểm tra trước khi làm việc',
    tasks: tasks.map((task, i) => ({ step: i + 1, ...task })),
    tools_ko: has('tools') ? ['적과가위'] : basket ? ['수거 바구니'] : [],
    tools_vi: has('tools') ? ['Kéo tỉa quả'] : basket ? ['Giỏ thu gom'] : [],
    cautions_ko: cautions.map(c => c[0]), cautions_vi: cautions.map(c => c[1]),
    done_criteria_ko: has('thin') ? '각 열매 뭉치에 중심과가 하나씩 남으면 완료' : basket ? '바구니를 그늘로 옮기면 완료' : '농가와 확인 필요',
    done_criteria_vi: has('thin') ? 'Mỗi chùm chỉ còn một quả ở giữa.' : basket ? 'Đặt giỏ vào bóng râm.' : 'Cần xác nhận với chủ vườn.',
    tts_summary_base64: await wav(has('risk') ? `${clip}Risk` : clip),
  })
}

export async function translateTextExample(speaker: Speaker, textInput: string) {
  await delay()
  const farmer = speaker === 'farmer'
  const lowered = textInput.toLowerCase()
  const detected_crop = detectDemoCrop(textInput)
  const isRisk = /(농약|살충제|제초제|희석|살포|예초기|사다리|폭염|어지러|구토|손에 묻|thuốc|pha loãng|dính vào tay|chóng mặt|\d+\s*(?:배|ml|l|g|kg|분|도|%))/.test(lowered)
  const detected = isRisk ? [textInput.match(/\d+\s*(?:배|ml|mL|L|g|kg|분|시간|도|%)/)?.[0] || '안전 확인'].filter(Boolean) : []
  const label = detected_crop === '일상' ? '일상 대화' : detected_crop
  return messageSchema.parse({
    message_id: 'msg_txt_' + Date.now(),
    speaker,
    source_lang: farmer ? 'ko' : 'vi',
    target_lang: farmer ? 'vi' : 'ko',
    detected_crop,
    source_text: textInput,
    translated_text: farmer
      ? `[시연 번역 · ${label}] ${textInput}`
      : `[시연 한국어 번역 · ${label}] ${textInput}`,
    korean_summary: textInput,
    action_guide: detected_crop === '일상' ? [] : [textInput],
    terms_explained: [],
    safety_alert: isRisk
      ? {
          is_risk: true,
          category: 'pesticide',
          detected_values: detected,
          warning_ko: '위험 키워드 또는 수치가 감지됐어요. 원문과 통역문을 함께 확인하세요.',
          warning_target: 'Phát hiện từ khóa/con số cần kiểm tra an toàn trước khi làm.',
          require_confirm: true,
        }
      : {
          is_risk: false,
          category: 'none',
          detected_values: [],
          warning_ko: '',
          warning_target: '',
          require_confirm: false,
        },
    audio_base64: '',
  })
}

export async function jobExample(slots: Slots | null, customTranscript?: string) {
  await delay()
  const done = !!slots
  const tomorrow = new Date()
  tomorrow.setDate(tomorrow.getDate() + 1)
  return jobSchema.parse({
    transcript: customTranscript?.trim() || (done ? '아침 8시부터 오후 5시까지, 숙련자로 부탁해요.' : '내일 안계면 사과밭에 세 명 보내줘.'),
    updated_slots: slots ? { ...slots, work_time: '08:00 ~ 17:00', experience_level: '숙련자' } : {
      date: '내일 (' + (tomorrow.getMonth() + 1) + '월 ' + tomorrow.getDate() + '일)',
      location: '의성군 안계면', crop: '사과', headcount: 3, work_time: null, experience_level: null,
    },
    missing_fields: done ? [] : ['work_time', 'experience_level'], is_completed: done,
    reply_text: done ? speech.job2 : speech.job1, reply_audio_base64: await wav(done ? 'job2' : 'job1'),
    recommended_workers: done ? [
      { worker_id: 'w_01', name: '응우옌 반 A', match_score: 94, distance_km: 3.2, experience: '사과 적과·수확 2년', reason: '안계면 근거리, 적과 경험 보유' },
      { worker_id: 'w_02', name: '쩐 티 B', match_score: 91, distance_km: 4.1, experience: '사과 선별·수확 3년', reason: '작업 시간 일치, 선별 작업 숙련' },
      { worker_id: 'w_03', name: '레 반 C', match_score: 88, distance_km: 5.6, experience: '과수원 관리 2년', reason: '사과밭 관리와 수확 경험 보유' },
    ] : [],
  })
}
