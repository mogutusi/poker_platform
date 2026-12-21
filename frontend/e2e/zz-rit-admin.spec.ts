// 0115 / 0116:全下发两次、7-2 开关、加筹码申请(管理员批准 / 拒绝)、亮牌 / 只亮一张、只开一张桌 —— 真界面走一遍。
// 前置:后端在跑,ADMIN_NICKNAMES 含 alice,ONLY_ROOM 留空(用例各开各的房)。

import { expect, test, type Page } from '@playwright/test'
import { FACE_UP_CARD, joinTable, login, seatPoints, whoActs } from './helpers'

async function requestAndApprove(player: Page, admin: Page, nick: string, amount: number, approve: boolean) {
  await player.getByTestId('request-chips').click()
  await player.locator('input[aria-label="申请数额"]').fill(String(amount))
  await player.locator('input[aria-label="申请数额"]').press('Enter')
  await expect(player.getByTestId('my-chip-request')).toBeVisible({ timeout: 10_000 })
  const row = admin.locator(`[data-chip-request="${nick}"]`)
  await expect(row).toBeVisible({ timeout: 10_000 })
  await row.getByRole('button', { name: approve ? '批准' : '拒绝' }).click()
  await expect(player.getByTestId('my-chip-request')).toBeHidden({ timeout: 10_000 })
  await expect(player.getByTestId('my-request-result')).toContainText(approve ? '已批准' : '被拒绝', { timeout: 10_000 })
}

test('lobby has one table and a single enter button', async ({ page }) => {
  await login(page, 'frank')
  await expect(page.getByLabel('房间名')).toHaveCount(0)
  await expect(page.getByTestId('enter-room')).toHaveText('进入牌桌')
})

test('run twice, chip requests, show one card', async ({ browser }) => {
  test.setTimeout(120_000)
  const room = `rit-${Date.now().toString(36)}`
  const a = await (await browser.newContext({ viewport: { width: 1500, height: 900 } })).newPage()
  const b = await (await browser.newContext({ viewport: { width: 1500, height: 900 } })).newPage()
  const errors: string[] = []
  a.on('pageerror', (e) => errors.push(`A: ${e}`))
  b.on('pageerror', (e) => errors.push(`B: ${e}`))

  await joinTable(a, 'alice', room, 1)
  await joinTable(b, 'bob', room, 2)

  // 两手之间:打开 7-2 奖励,两边都看到
  await a.getByRole('button', { name: '房间设置' }).click()
  await a.getByTestId('seven-deuce-toggle').click()
  await expect(b.getByTestId('seven-deuce-on')).toBeVisible({ timeout: 10_000 })
  await a.getByRole('button', { name: '关闭房间设置' }).click()

  // ── 第一手:全下 → 发两次 ──
  await a.getByRole('button', { name: /Start Game/i }).click()
  await expect(a.locator('text=/In game/i')).toBeVisible({ timeout: 10_000 })
  const clock = a.locator('[data-turn-clock]')
  await expect(clock).toBeVisible({ timeout: 10_000 })
  expect(Number(await clock.getAttribute('data-turn-clock'))).toBeGreaterThan(40)
  const first = await whoActs([a, b])
  await first!.getByRole('button', { name: /^All-in$/ }).click()
  const second = first === a ? b : a
  await expect.poll(async () => (await whoActs([a, b])) === second, { timeout: 10_000 }).toBe(true)
  await second.locator('button:enabled').filter({ hasText: /^(Call|All-in)/ }).first().click()
  for (const p of [a, b]) await expect(p.getByTestId('rit-prompt')).toBeVisible({ timeout: 10_000 })
  await a.getByTestId('rit-yes').click()
  await b.getByTestId('rit-yes').click()
  for (const p of [a, b]) await expect(p.getByTestId('second-board')).toBeVisible({ timeout: 15_000 })
  await a.waitForTimeout(6000)
  await a.screenshot({ path: 'test-results/rit-two-boards.png' })
  // 全下:两家的牌都自动翻开,没有「亮牌」可选
  for (const p of [a, b]) await expect(p.getByTestId('show-cards-bar')).toHaveCount(0)

  // ── 加筹码申请:没钱的先申请,alice(管理员)批准;bob 再申请一次被拒 ──
  for (const [p, nick, seat] of [[a, 'alice', 1], [b, 'bob', 2]] as const) {
    if ((await seatPoints(p, seat)) === 0) {
      await requestAndApprove(p, a, nick, 100, true)
      await expect.poll(() => seatPoints(a, seat), { timeout: 10_000 }).toBe(100)
    }
  }
  // 不管输赢,bob 再申请 50,批准 → 桌上 +50
  const bobBefore = await seatPoints(a, 2)
  await requestAndApprove(b, a, 'bob', 50, true)
  await expect.poll(() => seatPoints(a, 2), { timeout: 10_000 }).toBe(bobBefore + 50)
  await b.getByTestId('request-chips').click()
  await b.locator('[data-request-preset]').first().click()
  await expect(a.getByTestId('chip-requests')).toBeVisible({ timeout: 10_000 })
  await a.screenshot({ path: 'test-results/admin-requests.png' })
  const before = await seatPoints(b, 2)
  await a.locator('[data-chip-request="bob"]').getByRole('button', { name: '拒绝' }).click()
  await expect(b.getByTestId('my-request-result')).toContainText('被拒绝', { timeout: 10_000 })
  expect(await seatPoints(b, 2)).toBe(before)
  // 非管理员看不到批准面板,也没有账本
  await expect(b.getByTestId('chip-ledger-open')).toHaveCount(0)
  await a.getByTestId('chip-ledger-open').click()
  await expect(a.locator('[data-ledger-row]').first()).toBeVisible({ timeout: 10_000 })
  await a.getByRole('button', { name: '关闭账本' }).click()

  // ── 第二手:先说话的弃牌,赢家只亮一张 ──
  for (const p of [a, b]) await p.getByRole('button', { name: /^Ready$/ }).click()
  await a.getByRole('button', { name: /Start Game/i }).click()
  await expect(a.locator('text=/In game/i')).toBeVisible({ timeout: 10_000 })
  const folder = await whoActs([a, b])
  await folder!.getByRole('button', { name: /^Fold$/ }).click()
  const winner = folder === a ? b : a
  const winnerSeat = winner === a ? 1 : 2
  await expect(winner.getByTestId('show-cards-bar')).toBeVisible({ timeout: 10_000 })
  await expect(folder!.getByTestId('show-cards-bar')).toBeVisible() // 弃了牌的也可以亮
  await winner.locator('[data-show-card="0"]').click()
  const seatOnOther = folder!.locator(`[data-seat="${winnerSeat}"]`)
  await expect(seatOnOther.locator(FACE_UP_CARD)).toHaveCount(1, { timeout: 10_000 })
  await expect(seatOnOther.locator('img[src*="back.png"]')).toHaveCount(1)
  await expect(winner.locator('[data-show-card="0"]')).toHaveCount(0) // 左边亮过了,只剩右边可亮
  await folder!.screenshot({ path: 'test-results/show-one-card.png' })

  expect(errors).toEqual([])
})
