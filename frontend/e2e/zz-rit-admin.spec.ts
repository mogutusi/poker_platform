// 0115:全下后发两次、7-2 奖励开关、管理员加筹码、行动倒计时 —— 真界面走一遍。
// 前置:后端在跑,且 ADMIN_NICKNAMES 包含 alice(本地测试用;线上是 yang)。

import { expect, test } from '@playwright/test'
import { joinTable, seatPoints, whoActs } from './helpers'

test('all-in → both agree → two boards; admin adds chips; 7-2 toggle', async ({ browser }) => {
  test.setTimeout(90_000)
  const room = `rit-${Date.now().toString(36)}`
  const a = await (await browser.newContext({ viewport: { width: 1500, height: 900 } })).newPage()
  const b = await (await browser.newContext({ viewport: { width: 1500, height: 900 } })).newPage()
  const errors: string[] = []
  a.on('pageerror', (e) => errors.push(`A: ${e}`))
  b.on('pageerror', (e) => errors.push(`B: ${e}`))

  await joinTable(a, 'alice', room, 1)
  await joinTable(b, 'bob', room, 2)

  // 两手之间:alice 打开 7-2 奖励,两边都看到
  await a.getByRole('button', { name: '房间设置' }).click()
  await a.getByTestId('seven-deuce-toggle').click()
  await expect(b.getByTestId('seven-deuce-on')).toBeVisible({ timeout: 10_000 })
  await a.getByRole('button', { name: '关闭房间设置' }).click()

  await a.getByRole('button', { name: /Start Game/i }).click()
  await expect(a.locator('text=/In game/i')).toBeVisible({ timeout: 10_000 })

  // 行动倒计时挂在行动者座位下,从 45 秒往下走
  const clock = a.locator('[data-turn-clock]')
  await expect(clock).toBeVisible({ timeout: 10_000 })
  expect(Number(await clock.getAttribute('data-turn-clock'))).toBeGreaterThan(40)

  // 先说话的人全下,另一个跟(跟注就是全下)
  const first = await whoActs([a, b])
  expect(first).not.toBeNull()
  await first!.getByRole('button', { name: /^All-in$/ }).click()
  const second = first === a ? b : a
  await expect.poll(async () => (await whoActs([a, b])) === second, { timeout: 10_000 }).toBe(true)
  // 跟注就是全下:面板只会让其中一颗可点
  await second.locator('button:enabled').filter({ hasText: /^(Call|All-in)/ }).first().click()

  // 两边都被问「发两次?」,都同意
  for (const p of [a, b]) await expect(p.getByTestId('rit-prompt')).toBeVisible({ timeout: 10_000 })
  await a.screenshot({ path: 'test-results/rit-prompt.png' })
  await a.getByTestId('rit-yes').click()
  await b.getByTestId('rit-yes').click()

  for (const p of [a, b]) {
    await expect(p.getByTestId('second-board')).toBeVisible({ timeout: 15_000 })
    await expect(p.getByTestId('rit-twice-badge')).toBeVisible()
  }
  await a.waitForTimeout(6000) // 两块都亮完、结算出来
  await a.screenshot({ path: 'test-results/rit-two-boards.png' })

  // 管理员 alice 给 bob 加 300(两手之间 → 立刻上桌)
  const before = await seatPoints(b, 2)
  await a.locator('[data-add-chips="bob"]').click()
  await a.locator('input[aria-label="加筹码数额"]').fill('300')
  await a.locator('input[aria-label="加筹码数额"]').press('Enter')
  await a.screenshot({ path: 'test-results/admin-confirm.png' })
  await a.locator('[data-add-confirm="300"]').click()
  await expect.poll(() => seatPoints(b, 2), { timeout: 10_000 }).toBe(before + 300)
  await expect(b.getByTestId('chips-added')).toBeVisible()
  // bob 不是管理员:看不到加筹码按钮,也没有账本
  await expect(b.locator('[data-add-chips]')).toHaveCount(0)
  await expect(b.getByTestId('chip-ledger-open')).toHaveCount(0)

  // 账本里有这一笔
  await a.getByTestId('chip-ledger-open').click()
  await expect(a.locator('[data-ledger-row="bob:300"]').first()).toBeVisible({ timeout: 10_000 })
  await a.screenshot({ path: 'test-results/admin-ledger.png' })

  expect(errors).toEqual([])
})
