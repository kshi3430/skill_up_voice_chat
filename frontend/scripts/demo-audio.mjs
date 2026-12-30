// Optional local rehearsal assets for this Mac. No microphone input or network.
import { execFileSync } from 'node:child_process'
import { mkdirSync, readFileSync } from 'node:fs'
const phrases = JSON.parse(readFileSync(new URL('../src/examples.json', import.meta.url)))
mkdirSync('public/demo', { recursive: true })
for (const [name, text] of Object.entries(phrases)) {
  const voice = /[가-힣]/.test(text) ? 'Yuna' : 'Linh'
  execFileSync('say', ['-v', voice, '-r', '168', '-o', 'public/demo/' + name + '.wav',
    '--file-format=WAVE', '--data-format=LEI16@16000', text])
}
