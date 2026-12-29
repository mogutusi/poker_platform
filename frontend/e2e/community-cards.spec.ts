import { expect, test, type Page } from '@playwright/test'
import { advanceHand, FACE_UP_CARD, joinTable, seatPoints, whoActs } from './helpers'

// 视口、桌型、单排及双排的最小牌槽宽度。最后回到桌面，方便操作下一手。
const screens = [
  [320, 568, 'portrait', 24, 24],
  [390, 844, 'portrait', 30, 30],
  [844, 390, 'compact', 25, 25],
  [1024, 680, 'wide', 54, 37],
  [1280, 720, 'wide', 60, 45],
  [1920, 919, 'wide', 80, 74],
  [1440, 900, 'wide', 60, 50],
] as const

type Phase = 'river' | 'showdown' | 'twice'

async function checkBoard(page: Page, phase: Phase) {
  const twice = phase === 'twice'
  const board = page.locator('.community-row')
  await expect(board.locator(FACE_UP_CARD)).toHaveCount(twice ? 10 : 5, { timeout: 10_000 })
  if (phase !== 'river') {
    // 组成最佳五张牌最多用两张底牌，每排至少应高亮三张公共牌。
    for (const row of twice ? ['[data-run1-card]', '[data-run2-card]'] : ['[data-board-slot]']) {
      await expect.poll(() => board.locator(row + ' .ring-amber-300').count()).toBeGreaterThanOrEqual(3)
    }
  }
  await page.mouse.move(0, 0)
  for (const [width, height, layout, singleMin, doubleMin] of screens) {
    await page.setViewportSize({ width, height })
    await expect(page.locator('[data-table-layout]')).toHaveAttribute('data-table-layout', layout)
    const issues = await board.evaluate(async (root, { phase, minWidth, ring }) => {
      await document.fonts.ready
      const animations = root.getAnimations({ subtree: true }).filter(a => a.effect?.getComputedTiming().endTime !== Infinity)
      await Promise.all(animations.map(a => a.finished.catch(() => {})))
      const errors: string[] = []
      const boxes: { name: string; left: number; right: number; top: number; bottom: number }[] = []
      const addBox = (name: string, node: Element | null, pad = 0) => {
        if (!node?.checkVisibility({ opacityProperty: true, visibilityProperty: true })) {
          errors.push(name + ' 不可见')
          return
        }
        const { left, right, top, bottom, width, height } = node.getBoundingClientRect()
        if (!width || !height || left - pad < 0 || right + pad > innerWidth) errors.push(name + ' 超出左右边界或尺寸为零')
        for (const box of boxes) {
          if (left - pad < box.right - 0.25 && right + pad > box.left + 0.25 &&
              top - pad < box.bottom - 0.25 && bottom + pad > box.top + 0.25) {
            errors.push(name + ' 与 ' + box.name + ' 重叠')
          }
        }
        boxes.push({ name, left: left - pad, right: right + pad, top: top - pad, bottom: bottom + pad })
      }

      const slots = [...root.querySelectorAll('[data-board-slot]')]
      if (slots.length !== (phase === 'twice' ? 10 : 5)) errors.push('公共牌槽数量不符')
      for (const [i, slot] of slots.entries()) {
        const name = '公共牌 ' + (i + 1)
        const card = slot.querySelector('[data-card-face]')?.parentElement
        if (!card) {
          errors.push(name + ' 缺少牌面')
          continue
        }
        const rect = card.getBoundingClientRect()
        const frame = slot.getBoundingClientRect()
        if (Math.abs(frame.width - rect.width) > 1 || Math.abs(frame.height - rect.height) > 1 ||
            Math.abs(frame.left - rect.left) > 1 || Math.abs(frame.top - rect.top) > 1) {
          errors.push(name + ' 和牌框没有对齐')
        }
        if (rect.width < minWidth - 2 || rect.height < rect.width * 1.25) {
          errors.push(name + ' 尺寸过小 ' + rect.width + '×' + rect.height)
        }
        // 保留金边的空间，避免断言是否通过取决于随机发到哪几张获胜牌。
        addBox(name, card, phase === 'river' ? 0 : ring)
      }
      if (phase === 'river') addBox('底池', document.querySelector('[data-testid="pot-amount"]')?.parentElement ?? null)
      else addBox('摊牌提示', document.querySelector('[data-testid="showdown-recap"]'))
      if (phase === 'twice') {
        addBox('发两次', document.querySelector('[data-testid="rit-twice-badge"]'))
        for (const n of [1, 2]) addBox('第 ' + n + ' 排编号', document.querySelector('[data-run-label="' + n + '"]'))
      }
      const table = root.closest('[data-testid="table-box"]')!.getBoundingClientRect()
      const frame = root.getBoundingClientRect()
      if (frame.top < table.top || frame.left < table.left || frame.right > table.right || frame.bottom > table.bottom) {
        errors.push('公共牌超出牌桌')
      }
      const result = document.querySelector('.table-result:not(:empty)')?.getBoundingClientRect()
      for (const el of document.querySelectorAll('.player-plate, [data-seat] [data-card-face], [data-hand-name]')) {
        const r = el.getBoundingClientRect()
        for (const other of [frame, result]) {
          if (other && Math.min(r.right, other.right) > Math.max(r.left, other.left) &&
              Math.min(r.bottom, other.bottom) > Math.max(r.top, other.top)) {
            errors.push('座位与' + (other === frame ? '公共牌' : '结算面板') + '重叠')
          }
        }
      }
      return errors
    }, { phase, minWidth: twice ? doubleMin : singleMin, ring: layout === 'wide' ? 2 : 1 })
    expect.soft(issues, phase + ' ' + width + '×' + height).toEqual([])
  }
}

test('公共牌在河牌、单排摊牌和发两次时留足牌面、金边和标签空间', async ({ browser }) => {
  test.setTimeout(180_000)
  const room = 'board-' + Date.now().toString(36)
  const a = await browser.newPage()
  const b = await browser.newPage()
  const pages = [a, b]
  const pause = a.getByTestId('table-pause-toggle')
  try {
    await joinTable(a, 'carol', room, 1)
    // A 的左上方，窗口较窄时结算面板容易压到这里的手牌。
    await joinTable(b, 'dave', room, 4)
    await a.getByRole('button', { name: /Start Game/i }).click()
    await expect(pause).toHaveText('本手后暂停')
    await pause.click() // 测量结算布局期间不让服务器自动开下一手。
    await expect(pause).toHaveText('取消暂停')
    expect(await advanceHand(pages, async () => await a.locator('.community-row [data-card-face]').count() === 5)).toBe(true)
    await checkBoard(a, 'river')
    expect(await advanceHand(pages, () => a.getByTestId('showdown-recap').isVisible())).toBe(true)
    // 输家可以盖牌，赢家才一定有本人牌型标签。要检查它和公共牌的间距。
    const winner = await a.locator('[data-viewer] [data-hand-name]').count() ? a : b
    await expect(winner.locator('[data-viewer] [data-hand-name]')).toBeVisible()
    await checkBoard(winner, 'showdown')

    await pause.click()
    for (const page of pages) await page.getByTestId('next-hand-vote').click()
    await expect(pause).toHaveText('本手后暂停')
    await pause.click()
    await expect(pause).toHaveText('取消暂停')
    await expect.poll(async () => !!(await whoActs(pages))).toBe(true)
    const first = (await whoActs(pages))!
    const second = first === a ? b : a
    await first.getByRole('button', { name: 'All-in', exact: true }).click()
    await second.locator('button:enabled').filter({ hasText: /^(Call|All-in)/ }).first().click()
    for (const page of pages) await page.getByTestId('rit-yes').click()
    await expect(a.getByTestId('second-board')).toBeVisible()
    await expect(a.locator('[data-run2-card] [data-card-face]')).toHaveCount(5, { timeout: 10_000 })
    // 输光时会弹补筹码窗口，选仍有筹码的一侧量牌桌。
    await checkBoard((await seatPoints(a, 1)) > 0 ? a : b, 'twice')
    for (const page of pages) {
      await page.locator('header').getByRole('button', { name: '离开牌桌', exact: true }).click()
      await expect(page).toHaveURL(/\/lobby/)
    }
  } finally {
    await Promise.all(pages.map(p => p.close()))
  }
})
