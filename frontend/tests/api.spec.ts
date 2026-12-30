import { expect, test, type Page, type Request as BrowserRequest } from '@playwright/test'

test.use({ baseURL: 'http://127.0.0.1:5273' })

// Silent MPEG-2 Layer III frames, 8 kbps, 16 kHz mono. No OS voice pack required.
const silence = Buffer.alloc(36 * 64)
for (let i = 0; i < silence.length; i += 36) silence.writeUInt32BE(0xfff318c4, i)
const voice = 'data:audio/mpeg;base64,' + silence.toString('base64')
const ok = { status: 'ok', models: { stt: 'ready', llm: 'ready', tts: 'ready' } }
const msg = {
  message_id: 'first', speaker: 'farmer', source_lang: 'ko', target_lang: 'vi',
  source_text: '바구니를 옮겨 주세요.', translated_text: 'Hãy mang giỏ đi.', korean_summary: '바구니 옮기기',
  action_guide: ['바구니 옮기기'], terms_explained: [], audio_base64: voice,
  safety_alert: { is_risk: false, category: 'none', detected_values: [], warning_ko: '', require_confirm: false },
}
const risky = {
  ...msg, message_id: 'risk', korean_summary: '수치 확인', source_text: '수치 재확인 부탁해요.',
  translated_text: 'Vui lòng kiểm tra lại.',
  safety_alert: { is_risk: true, category: 'pesticide', detected_values: ['농약','500배'], warning_ko: '수치 확인', require_confirm: true, warning_target: 'Kiểm tra lại.' },
}
const reply = {
  ...msg, message_id: 'second', speaker: 'worker', source_lang: 'vi', target_lang: 'ko',
  source_text: 'Ở đâu?', translated_text: '어디요?', korean_summary: '위치 문의', action_guide: [],
}

async function press(page: Page) {
  const button = page.locator('.mic')
  await expect(button).toBeEnabled()
  await button.hover()
  await page.mouse.down()
  await expect(page.locator('.recording')).toHaveCount(1)
  await page.waitForTimeout(450)
  // Pointer capture must submit on release even outside the button.
  await page.mouse.move(4, 4)
  await page.mouse.up()
}

async function fields(request: BrowserRequest) {
  expect(request.method()).toBe('POST')
  const type = request.headers()['content-type']
  expect(type).toContain('multipart/form-data; boundary=')
  const form = await new Response(new Uint8Array(request.postDataBuffer()!), { headers: { 'Content-Type': type } }).formData()
  const file = form.get('audio') as File
  expect(file.type).toMatch(/^audio\/webm/)
  expect(file.name).toBe('voice.webm')
  expect(file.size).toBeGreaterThan(100)
  expect(Buffer.from(await file.arrayBuffer()).subarray(0, 4).toString('hex')).toBe('1a45dfa3')
  form.delete('audio')
  return Object.fromEntries(form)
}

test.beforeEach(async ({ page }) => {
  await page.route('**/api/health', route => route.fulfill({ json: ok }))
  await page.goto('/')
  await expect(page.getByText('서버 연결됨')).toBeVisible()
  await expect(page.locator('.count')).toHaveText('0')
  await expect(page.locator('.examples')).toHaveCount(0)
})

test('실제 MediaRecorder로 양방향 전송, 위험 발화 폐기, 작업노트에 승인된 대화만 포함', async ({ page }) => {
  const posts: BrowserRequest[] = []
  const items = [msg, risky, reply]
  await page.route('**/api/translate-voice', route => {
    const result = items[posts.length]
    posts.push(route.request())
    return route.fulfill({ json: result })
  })
  await page.getByLabel('작목 선택').selectOption('마늘')
  await press(page)
  await expect(page.locator('.source')).toHaveText(msg.source_text)
  expect(await fields(posts[0])).toEqual({ crop: '마늘', speaker: 'farmer', context: '' })
  await press(page)
  await expect(page.getByRole('dialog')).toContainText('500배')
  await expect(page.locator('.listen[aria-pressed=true]')).toHaveCount(0)
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain('500배')
  await page.keyboard.press('Escape')
  await page.getByLabel('말하는 사람 바꾸기').click()
  await press(page)
  await expect(page.locator('.source').first()).toHaveText(reply.source_text)
  expect(await fields(posts[2])).toEqual({ crop: '마늘', speaker: 'worker', context: msg.korean_summary })
  await page.route('**/api/work-note', route => route.fulfill({ json: {
    note_id: 'n1', crop: '마늘', title_ko: '마늘 작업', title_vi: 'Tỏi',
    tasks: [{ step: 1, text_ko: msg.korean_summary, text_vi: msg.translated_text }],
    tools_ko: [], tools_vi: [], cautions_ko: [], cautions_vi: [],
    done_criteria_ko: '완료', done_criteria_vi: 'Xong', tts_summary_base64: voice,
  } }))
  const noteRequest = page.waitForRequest('**/api/work-note')
  await page.getByText('대화 마치고 작업노트 만들기').click()
  const sent = await noteRequest
  expect(sent.headers()['content-type']).toContain('application/json')
  expect(sent.postDataJSON()).toEqual({
    crop: '마늘',
    messages: [msg, reply].map(({speaker,source_text,translated_text}) => ({speaker,source_text,translated_text})),
  })
  await expect(page.locator('.note')).toContainText('마늘 작업')
})

test('다시 설명은 선택한 노트의 작목과 농가 발화로 복귀하고 다른 작목의 문맥을 섞지 않음', async ({ page }) => {
  const posts: BrowserRequest[] = []
  await page.route('**/api/translate-voice', route => {
    posts.push(route.request())
    return route.fulfill({ json: posts.length === 2 ? reply : msg })
  })
  await page.route('**/api/work-note', route => route.fulfill({ json: {
    note_id: 'apple', crop: '사과', title_ko: '사과 작업', title_vi: 'Táo',
    tasks: [{ step: 1, text_ko: msg.korean_summary, text_vi: msg.translated_text }],
    tools_ko: [], tools_vi: [], cautions_ko: [], cautions_vi: [],
    done_criteria_ko: '완료', done_criteria_vi: 'Xong', tts_summary_base64: voice,
  } }))

  const crop = page.getByLabel('작목 선택')
  await press(page)
  await page.getByText('대화 마치고 작업노트 만들기').click()
  await expect(page.locator('.note')).toContainText('사과 작업')
  await page.getByRole('button', { name: '현장 통역', exact: true }).click()
  await crop.selectOption('마늘')
  await page.getByLabel('말하는 사람 바꾸기').click()
  await press(page)
  await expect(page.locator('.source')).toHaveText(reply.source_text)

  await page.getByRole('button', { name: '작업노트', exact: true }).click()
  await page.getByRole('button', { name: /다시 설명/ }).click()
  await page.getByText('통역으로 돌아가 설명하기').click()
  await expect(crop).toHaveValue('사과')
  await expect(page.locator('.mic')).toHaveAccessibleName(/농가/)
  await press(page)
  await expect(page.locator('.source')).toHaveText(msg.source_text)
  expect(await fields(posts[2])).toEqual({ crop: '사과', speaker: 'farmer', context: '' })
  await crop.selectOption('마늘')
  await expect(page.locator('.source')).toHaveText(reply.source_text)
})

test('일손 첫 턴은 빈 6개 슬롯, 다음 턴은 직전 값. 미완료 후보 숨김', async ({ page }) => {
  const slots = { date: '내일', location: '안계면', crop: '사과', headcount: 3, work_time: null, experience_level: null }
  const posts: BrowserRequest[] = []
  await page.route('**/api/job-request', route => {
    const done = !!posts.length
    posts.push(route.request())
    return route.fulfill({ json: {
      transcript: '접수 발화', reply_text: done ? '완료' : '추가 조건', reply_audio_base64: voice,
      is_completed: done, updated_slots: done ? { ...slots, work_time: '오전', experience_level: '무관' } : slots,
      missing_fields: done ? [] : ['work_time','experience_level'],
      recommended_workers: [{ worker_id: '1', name: '가상 근로자', match_score: 88, distance_km: 3, experience: '1년', reason: '근거리' }],
    } })
  })
  await page.getByRole('button', { name: '일손 접수' }).click()
  await press(page)
  await expect(page.locator('.missing')).toHaveCount(2)
  await expect(page.getByText('가상 근로자')).toHaveCount(0)
  expect(JSON.parse(String((await fields(posts[0])).current_slots))).toEqual({
    date: null, location: null, crop: null, headcount: null, work_time: null, experience_level: null,
  })
  await press(page)
  await expect(page.locator('.workers')).toContainText('가상 근로자')
  expect(JSON.parse(String((await fields(posts[1])).current_slots))).toEqual(slots)
})

test('서버 오류와 누락된 안전 정보에서 예시나 통역 결과를 재생하지 않음', async ({ page }) => {
  const responses = [
    { status: 422, json: { error_code: 'STT_EMPTY_AUDIO', message: '음성을 다시 입력해 주세요.' } },
    { status: 504, json: { error_code: 'LLM_TIMEOUT' } },
    { status: 500, json: { error_code: 'INTERNAL_ERROR' } },
    { status: 200, json: { ...msg, safety_alert: null } },
  ]
  await page.route('**/api/translate-voice', route => route.fulfill(responses.shift()!))
  for (const expected of ['음성을 다시', '응답이 늦어', '처리하지 못', '응답 형식']) {
    await press(page)
    await expect(page.getByRole('alert')).toContainText(expected)
    await expect(page.locator('.count')).toHaveText('0')
    await expect(page.locator('.mic')).toBeEnabled()
  }
})

test('녹음 도중 창 이탈 시 마이크를 끄고 미전송', async ({ page }) => {
  await page.addInitScript(() => {
    const get = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    navigator.mediaDevices.getUserMedia = async c => {
      const stream = await get(c)
      Object.assign(window, { testTrack: stream.getAudioTracks()[0] })
      return stream
    }
  })
  await page.reload()
  const posts: BrowserRequest[] = []
  page.on('request', req => { if (req.method() === 'POST') posts.push(req) })
  await page.locator('.mic').hover()
  await page.mouse.down()
  await expect(page.locator('.recording')).toHaveCount(1)
  await page.waitForTimeout(390)
  await page.evaluate(() => window.dispatchEvent(new Event('blur')))
  await page.mouse.up()
  await expect(page.locator('.recording')).toHaveCount(0)
  expect(await page.evaluate(() => (window as Window & { testTrack?: MediaStreamTrack }).testTrack?.readyState)).toBe('ended')
  expect(posts).toHaveLength(0)
})

test('첫 권한 확인 중 손을 떼면 뒤늦게 받은 스트림도 중단', async ({ page }) => {
  await page.addInitScript(() => {
    const get = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices)
    navigator.mediaDevices.getUserMedia = async c => {
      const stream = await get(c)
      Object.assign(window, { delayedTrack: stream.getAudioTracks()[0] })
      await new Promise(resolve => setTimeout(resolve, 500))
      return stream
    }
  })
  await page.reload()
  await page.locator('.mic').click()
  await expect(page.getByRole('alert')).toContainText('권한')
  await expect.poll(() => page.evaluate(() =>
    (window as Window & { delayedTrack?: MediaStreamTrack }).delayedTrack?.readyState
  )).toBe('ended')
  await expect(page.locator('.count')).toHaveText('0')
})

test('휴대폰 터치로 길게 눌러 발화하고 손을 떼면 한 번만 전송', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const cd = await page.context().newCDPSession(page)
  await cd.send('Emulation.setTouchEmulationEnabled', { enabled: true })
  let n = 0
  await page.route('**/api/translate-voice', route => {
    n++
    return route.fulfill({ json: msg })
  })
  const box = (await page.locator('.mic').boundingBox())!
  await cd.send('Input.dispatchTouchEvent', {
    type: 'touchStart', touchPoints: [{ x: box.x + box.width/2, y: box.y + box.height/2 }],
  })
  await expect(page.locator('.recording')).toHaveCount(1)
  await page.waitForTimeout(520)
  await cd.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await expect(page.locator('.source')).toHaveText(msg.source_text)
  await expect(page.locator('.recording')).toHaveCount(0)
  expect(n).toBe(1)
})

test('서버의 MP3 통역 음성을 재생하고 새로고침 뒤에도 다시 듣기', async ({ page }) => {
  await page.route('**/api/translate-voice', route => route.fulfill({ json: msg }))
  await page.addInitScript(() => {
    const play = HTMLMediaElement.prototype.play
    HTMLMediaElement.prototype.play = async function () {
      await play.call(this)
      document.body.dataset.audio = this.currentSrc.split(',')[0]
    }
  })
  await page.reload()
  await press(page)
  await expect(page.locator('body')).toHaveAttribute('data-audio', 'data:audio/mpeg;base64')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await page.reload()
  await page.locator('.listen').click()
  await expect(page.locator('body')).toHaveAttribute('data-audio', 'data:audio/mpeg;base64')
  await expect(page.getByRole('alert')).toHaveCount(0)
})
