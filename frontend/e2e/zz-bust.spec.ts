// 0125:真人输光 → 「补充筹码 / 观战 / 离开」+ 60 秒倒计时(不选自动观战,倒计时在服务器,单元测试覆盖)。
import { expect, test, type Page } from '@playwright/test'
import { dropGameSocket, gameSockets, installWsProbe, joinTable, seatPoints, whoActs } from './helpers'

/** 两个人一直全下,直到有人输光;返回输光的那一页和他的座位号 */
async function playUntilBust(a: Page, b: Page): Promise<[Page, number]> {
  for (let hand = 0; hand < 30; hand++) {
    // 开局:第一手点 Start,之后两人点「下一手」
    if (await a.getByTestId('next-hand-vote').isVisible().catch(() => false)) {
      await a.getByTestId('next-hand-vote').click()
      await b.getByTestId('next-hand-vote').click()
    } else {
      await a.getByRole('button', { name: /Start Game/i }).click()
    }
    await expect(a.locator('text=/In game/i')).toBeVisible({ timeout: 10_000 })
    const first = await whoActs([a, b])
    await first!.getByRole('button', { name: /^All-in$/ }).click()
    const second = first === a ? b : a
    await expect.poll(async () => (await whoActs([a, b])) === second, { timeout: 10_000 }).toBe(true)
    await second.locator('button:enabled').filter({ hasText: /^(Call|All-in)/ }).first().click()
    await expect(a.getByTestId('rit-prompt')).toBeVisible({ timeout: 10_000 })
    await a.getByTestId('rit-no').click()
    // 0128:跑牌还在一张张发的时候不弹输光提示(河牌亮完再等 1 秒才弹)
    for (const t of [0, 2000]) {
      if (t) await a.waitForTimeout(t)
      await expect(a.getByTestId('busted-prompt')).toBeHidden()
      await expect(b.getByTestId('busted-prompt')).toBeHidden()
    }
    await expect(a.locator('text=/In game/i')).toBeHidden({ timeout: 15_000 })
    await a.waitForTimeout(3000) // 牌面亮完、结算
    if ((await seatPoints(a, 1)) === 0) return [a, 1]
    if ((await seatPoints(a, 2)) === 0) return [b, 2]
  }
  throw new Error('30 手都没人输光')
}

test('busted player: prompt, buy back in; next time spectate', async ({ browser }) => {
  test.setTimeout(360_000)
  const room = `bust-${Date.now().toString(36)}`
  const a = await (await browser.newContext({ viewport: { width: 1500, height: 900 } })).newPage()
  const b = await (await browser.newContext({ viewport: { width: 1500, height: 900 } })).newPage()
  for (const p of [a, b]) await p.addInitScript(installWsProbe)
  await joinTable(a, 'alice', room, 1)
  await joinTable(b, 'bob', room, 2)

  // 第一次输光:补充筹码 → 从账户买入 → 面板收起,筹码回到桌上
  let [loser, seat] = await playUntilBust(a, b)
  const prompt = loser.getByTestId('busted-prompt')
  await expect(prompt).toBeVisible({ timeout: 10_000 })
  const left = Number(await prompt.locator('[data-busted-left]').getAttribute('data-busted-left'))
  expect(left).toBeGreaterThan(50)
  expect(left).toBeLessThanOrEqual(60)
  await loser.screenshot({ path: 'test-results/busted-prompt.png' })
  await loser.getByTestId('busted-add').click()
  const countdown = prompt.locator('[data-busted-left]')
  await expect(countdown).toHaveAttribute('data-busted-left', /^1[67]\d$/, { timeout: 5_000 }) // 3 分钟
  const before = Number(await countdown.getAttribute('data-busted-left'))
  const sockets = await dropGameSocket(loser)
  await expect.poll(async () => (await gameSockets(loser)).length, { timeout: 15_000 }).toBeGreaterThan(sockets)
  await expect(loser.getByTestId('busted-buyin')).toBeEnabled({ timeout: 10_000 })
  await expect(loser.getByTestId('busted-add')).toHaveCount(0)
  const after = Number(await countdown.getAttribute('data-busted-left'))
  expect(after).toBeGreaterThan(120)
  expect(after).toBeLessThanOrEqual(before)
  await loser.getByTestId('busted-buyin').click()
  await expect(prompt).toBeHidden({ timeout: 10_000 })
  await expect.poll(() => seatPoints(loser, seat), { timeout: 10_000 }).toBeGreaterThan(0)

  // 第二次输光:直接观战 → 起身
  ;[loser, seat] = await playUntilBust(a, b)
  await expect(loser.getByTestId('busted-prompt')).toBeVisible({ timeout: 10_000 })
  await loser.getByTestId('busted-watch').click()
  await expect(loser.locator('text=/观战中/')).toBeVisible({ timeout: 10_000 })
  await expect(loser.getByTestId('busted-prompt')).toHaveCount(0)
})
