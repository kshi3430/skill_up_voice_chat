import { expect, test } from '@playwright/test'
import { existsSync } from 'node:fs'

// Fresh clones omit local rehearsal voices. Exercise WAV playback with two seconds of PCM silence.
test.beforeEach(async ({ page }) => {
  if (existsSync('public/demo/worker.wav')) return
  const pcm = Buffer.alloc(32000)
  const header = Buffer.from('52494646247d000057415645666d74201000000001000100401f0000803e00000200100064617461007d0000', 'hex')
  await page.route('**/demo/*.wav', route => route.fulfill({
    contentType: 'audio/wav', body: Buffer.concat([header, pcm]),
  }))
})

test('예시 대화, 작목 분리, 위험 보류와 취소, 노트 생성 및 이해 상태 복원', async ({ page }) => {
  const requests: string[] = []
  page.on('request', r => requests.push(r.url()))
  await page.goto('/')
  const count = page.locator('.count')
  await expect(count).toHaveText('1')
  await page.getByLabel('작목 선택').selectOption('마늘')
  await expect(count).toHaveText('0')
  await page.getByText('농가 지시').click()
  await expect(count).toHaveText('1')
  await expect(page.locator('.source')).toContainText('바구니')
  await page.getByLabel('작목 선택').selectOption('사과')
  await expect(page.locator('.source')).toContainText('적과')
  await page.getByText('근로자 답변').click()
  await expect(count).toHaveText('2')
  await page.getByText('농가 지시').click()
  await expect(count).toHaveText('3')
  await page.getByText('안전 확인', { exact: true }).click()
  await expect(page.getByRole('dialog')).toContainText('500배')
  const confirm = page.getByText('확인 후 전달')
  await expect(confirm).toBeDisabled()
  await expect(count).toHaveText('3')
  await expect(page.locator('.listen[aria-pressed=true]')).toHaveCount(0)
  await page.getByText('취소').click()
  await expect(count).toHaveText('3')
  await page.getByText('안전 확인', { exact: true }).click()
  await page.getByRole('checkbox').check()
  await confirm.click()
  await expect(count).toHaveText('4')
  await expect(page.locator('.riskLine')).toContainText('500배')
  await page.getByText('대화 마치고 작업노트 만들기').click()
  await expect(page.locator('.note')).toContainText('농약 지시 재확인 전 작업 보류')
  await expect(page.locator('.note')).toContainText('적과가위')
  expect(requests.some(u => u.endsWith('/demo/noteBothRisk.wav'))).toBeTruthy()
  await page.getByRole('button', { name: /다시 설명/ }).click()
  await expect(page.locator('.local')).toContainText('다시 설명 요청')
  await page.reload()
  await expect(count).toHaveText('0')
  await page.getByRole('button', { name: '작업노트', exact: true }).click()
  await expect(page.locator('.local')).toContainText('다시 설명 요청')
  await page.locator('.listen').click()
  await expect(page.locator('.listen')).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: /이해했어요/ }).click()
  await page.reload()
  await page.getByRole('button', { name: '작업노트', exact: true }).click()
  await expect(page.locator('.local')).toContainText('이해 확인')
  await page.getByLabel('설정').click()
  await page.getByText('저장된 기록 모두 지우기').click()
  await page.getByRole('button', { name: '지우기' }).click()
  await page.getByRole('button', { name: '작업노트', exact: true }).click()
  await expect(page.locator('.noteEmpty')).toBeVisible()
  expect(requests.filter(u => u.includes('/api/') || !u.startsWith('http://127.0.0.1:5272/'))).toEqual([])
})

test('모바일 일손 접수의 중간 저장, 추천, 초기화', async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 800 })
  await page.goto('/')
  const go = () => page.getByRole('button', { name: '일손 접수' }).click()
  await go()
  await page.getByText('사과밭 3명 요청하기').click()
  await expect(page.locator('.missing')).toHaveCount(2)
  await expect(page.locator('.workers')).toHaveCount(0)
  await page.reload()
  await go()
  await page.getByText('시간·숙련도 답하기').click()
  await expect(page.locator('.workers article')).toHaveCount(3)
  await expect(page.locator('.missing')).toHaveCount(0)
  await expect(page.locator('.mic')).toBeDisabled()
  await page.getByText('새 요청').click()
  await page.getByText('지우기', { exact: true }).click()
  await expect(page.locator('.missing')).toHaveCount(6)
})

test('좁은 화면에서도 마이크와 주요 동작이 보임', async ({ page }) => {
  await page.goto('/')
  for (const width of [320, 360, 390, 412, 768, 820, 1024, 1440]) {
    await page.setViewportSize({ width, height: 740 })
    await expect(page.locator('.mic')).toBeInViewport({ ratio: 1 })
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(width)
  }
})

test('권한이 거부되면 녹음하지 않고 예시로 진행 가능', async ({ page }) => {
  await page.addInitScript(() => {
    navigator.mediaDevices.getUserMedia = async () => { throw new DOMException('denied', 'NotAllowedError') }
  })
  await page.goto('/')
  await page.locator('.mic').click()
  await expect(page.getByRole('alert')).toContainText('권한')
  await page.getByLabel('알림 닫기').click()
  await page.getByText('근로자 답변').click()
  await expect(page.locator('.count')).toHaveText('2')
})

test('자동 재생이 차단된 후 듣기에 성공하면 재생 실패 안내가 사라짐', async ({ page }) => {
  await page.goto('/')
  await page.evaluate(() => {
    const play = HTMLMediaElement.prototype.play
    HTMLMediaElement.prototype.play = function () {
      HTMLMediaElement.prototype.play = play
      return Promise.reject(new DOMException('Autoplay blocked', 'NotAllowedError'))
    }
  })
  await page.getByText('근로자 답변').click()
  await expect(page.getByRole('alert')).toContainText('재생하지 못했어요')
  const listen = page.locator('.listen').first()
  await listen.click()
  await expect(listen).toHaveText('멈추기')
  await expect(page.getByRole('alert')).toHaveCount(0)
})

for (const target of ['localStorage', 'IndexedDB']) {
  test(`작업노트 ${target} 저장 실패 시 기존 대화와 음성을 보존하고 재시도 가능`, async ({ page }) => {
    await page.goto('/')
    await page.getByRole('switch').click()
    await page.getByText('근로자 답변').click()
    await expect(page.locator('.count')).toHaveText('2')
    const audioKeys = () => page.evaluate(() => new Promise<IDBValidKey[]>((resolve, reject) => {
      const open = indexedDB.open('oneulbat.v1.demo')
      open.onerror = () => reject(open.error)
      open.onsuccess = () => {
        const db = open.result
        const keys = db.transaction('tts').objectStore('tts').getAllKeys()
        keys.onsuccess = () => resolve(keys.result)
        keys.onerror = () => reject(keys.error)
        db.close()
      }
    }))
    await expect.poll(audioKeys).toHaveLength(1)
    const original = await audioKeys()
    await page.evaluate(target => {
      if (target === 'localStorage') {
        const save = Storage.prototype.setItem
        Storage.prototype.setItem = function (key, value) {
          if (key === 'oneulbat.v1.demo' && JSON.parse(value).notes.length) {
            throw new DOMException('Storage full', 'QuotaExceededError')
          }
          save.call(this, key, value)
        }
      } else {
        IDBObjectStore.prototype.put = () => { throw new DOMException('Storage full', 'QuotaExceededError') }
      }
    }, target)
    const finish = page.getByText('대화 마치고 작업노트 만들기')
    await finish.click()
    await expect(page.getByRole('alert')).toBeVisible()
    await expect(finish).toBeEnabled()
    await expect(page.locator('.count')).toHaveText('2')
    expect(await audioKeys()).toEqual(original)
    await page.reload()
    await expect(page.locator('.count')).toHaveText('2')
    const latest = page.locator('.listen').first()
    await latest.click()
    await expect(latest).toHaveText('멈추기')
    await expect(page.getByRole('alert')).toHaveCount(0)
    await finish.click()
    await expect(page.locator('.noteList button')).toHaveCount(1)
    await expect.poll(audioKeys).toHaveLength(1)
    expect(await audioKeys()).not.toEqual(original)
    await page.reload()
    await expect(page.locator('.count')).toHaveText('0')
    await page.getByRole('button', { name: '작업노트', exact: true }).click()
    await page.locator('.listen').click()
    await expect(page.locator('.listen')).toHaveText('멈추기')
  })
}

test('처음 음성 저장소가 열리지 않아도 새로고침 없이 노트 저장을 다시 시도할 수 있음', async ({ page }) => {
  await page.goto('/')
  await page.evaluate(() => {
    const open = IDBFactory.prototype.open
    IDBFactory.prototype.open = function (name) {
      IDBFactory.prototype.open = open
      const request = open.call(this, name)
      request.addEventListener('upgradeneeded', event => {
        event.stopImmediatePropagation()
        request.transaction!.abort()
      })
      return request
    }
  })
  const finish = page.getByText('대화 마치고 작업노트 만들기')
  await finish.click()
  await expect(page.getByRole('alert')).toBeVisible()
  await expect(finish).toBeEnabled()
  await finish.click()
  await expect(page.locator('.noteList button')).toHaveCount(1)
  await expect(page.getByRole('alert')).toHaveCount(0)
})
