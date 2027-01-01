// node card_smoke.mjs <staged bundle> [--webkit]
// Render real React cards with the packaged CSS and PNGs, without a game server.
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'

const root = fileURLToPath(new URL('../../frontend/', import.meta.url))
const require = createRequire(join(root, 'package.json'))
const { chromium, webkit } = require('@playwright/test')
const sharp = require('sharp')
const dir = process.argv[2]
const { entries } = JSON.parse(readFileSync(join(dir, 'login.json')))
const asset = entry => readFileSync(join(dir, entry.sha256))
const css = entries.filter(e => e.path.endsWith('.css')).map(asset).join('\n')
const script = require('esbuild').buildSync({
  absWorkingDir: root, bundle: true, write: false, jsx: 'automatic',
  define: { 'process.env.NODE_ENV': '"production"' },
  stdin: { resolveDir: root, loader: 'tsx', contents: `
    import { createRoot } from 'react-dom/client'
    import CommunityBoard from './src/components/table/CommunityBoard'
    import PokerCard from './src/components/PokerCard'
    import { toUiCard } from './src/utils/card'
    const root = createRoot(document.getElementById('table'))
    const card = s => ({ rank: s[0], suit: s[1] })
    window.show = (cards, rabbit) => root.render(<>
      <CommunityBoard
        state={{ board: cards.map(card), secondBoard: [], reveals: [], pot: 40,
          handStatus: rabbit ? null : 'playing',
          rabbit: rabbit ? { by: 'test', cards: [card(rabbit)] } : null }}
        shownBoard={cards.length} />
      <div className="hero-hand" style={{position:'absolute',bottom:30,left:500}}>
        <PokerCard card={toUiCard(card('7h'))} size="lg" className="origin-bottom rotate-[10deg]" />
      </div>
    </>)
  ` },
}).outputFiles[0].text

async function checkInk(card, description) {
  const { data, info: { width, height } } = await sharp(await card.screenshot()).removeAlpha().raw()
    .toBuffer({ resolveWithObject: true })
  assert.ok(width > 100 && height > 145, 'card dimensions too small for a desktop board')
  let ink = 0
  // Ignore the border and shadow: a white rectangle still passes a DOM visibility test.
  for (let y = Math.ceil(height * .16); y < height * .84; y++) {
    for (let x = Math.ceil(width * .2); x < width * .8; x++) {
      if (data[(y * width + x) * 3 + 1] < 160) ink++
    }
  }
  assert.ok(ink > width * height * .01, description + ': blank card')
}

const browser = process.argv.includes('--webkit')
  ? await webkit.launch({ executablePath: process.env.WEBKIT_EXECUTABLE_PATH })
  : await chromium.launch()
try {
  const page = await browser.newPage({ viewport: { width: 1280, height: 800 }, deviceScaleFactor: 2 })
  page.setDefaultTimeout(5000)
  await page.route('**/*', route => {
    const path = new URL(route.request().url()).pathname
    if (path === '/') return route.fulfill({ contentType: 'text/html', body:
      '<!doctype html><meta charset="utf-8"><style>' + css + '</style>' +
      '<div id="table" class="table-surface" style="position:relative;width:1080px;height:680px"></div>' })
    const file = entries.find(e => e.path === path)
    if (!file || !path.startsWith('/cards/') || path === '/cards/9d.png') return route.abort()
    return route.fulfill({ contentType: 'image/png', body: asset(file) })
  })
  await page.goto('https://wails.localhost/')
  await page.addScriptTag({ content: script })
  const cards = page.locator('.board-face')
  for (const [board, rabbit, index] of [
    [['4d', '7c', '2s'], null, 1],
    [['As', '8s', '4h', 'Td'], 'Qs', 3],
    [['8d', 'Jc', 'Kc', '6s', '5h'], null, 4],
  ]) {
    await page.evaluate(([cards, rabbit]) => window.show(cards, rabbit), [board, rabbit])
    const targets = [cards.nth(index)]
    if (index === 4) targets.push(page.locator('.hero-hand > div'))
    for (const card of targets) await card.locator('img').evaluate(img => img.decode())
    await page.evaluate(() => Promise.all(document.getAnimations().map(a => a.finished)))
    for (const card of targets) await checkInk(card, 'normal')
    // Simulate loss of the image layer *after* a successful load, not an HTTP error.
    for (const card of targets) await card.locator('img').evaluate(img => { img.style.visibility = 'hidden' })
    for (const card of targets) await checkInk(card, 'after load')
    for (const card of targets) await card.locator('img').evaluate(img => { img.style.visibility = '' })
  }
  await page.evaluate(() => window.show(['4d', '9d', '2s']))
  await page.waitForSelector('img[src="/cards/9d.png"]', { state: 'attached' })
  await checkInk(cards.nth(1), 'failed request')
  console.log(browser.browserType().name(), 'flop, turn, river + hole card, failed image OK')
} finally {
  await browser.close()
}
