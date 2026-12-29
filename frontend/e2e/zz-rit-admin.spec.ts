// 0115 / 0116:全下发两次、7-2 开关、加筹码申请(管理员批准 / 拒绝)、亮牌 / 只亮一张、只开一张桌 —— 真界面走一遍。
// 前置:后端在跑,CHIP_ADMIN_NAME=alice,ONLY_ROOM 留空(用例各开各的房)。

import { expect, test, type Page } from '@playwright/test'
import { checkOrCall, FACE_UP_CARD, goAllIn, joinTable, login, seatPoints, whoActs } from './helpers'

async function requestAndApprove(player: Page, admin: Page, nick: string, amount: number, approve: boolean) {
  await player.getByTestId('request-chips').click()
  await player.locator('input[aria-label="申请数额"]').fill(String(amount))
  await player.locator('input[aria-label="申请数额"]').press('Enter')
  await expect(player.getByTestId('my-chip-request')).toBeVisible({ timeout: 10_000 })
  const row = admin.locator(`[data-chip-request="${nick}"]`)
  await expect(row).toBeVisible({ timeout: 10_000 })
  await expect(player.locator('[data-lobby-seat]').first()).toBeEnabled()
  await row.getByRole('button', { name: approve ? '批准' : '拒绝' }).click({ timeout: 5000 })
  await expect(player.getByTestId('my-chip-request')).toBeHidden({ timeout: 10_000 })
  await expect(player.getByTestId('my-request-result')).toContainText(approve ? '已批准' : '被拒绝', { timeout: 10_000 })
}

test('lobby has one table: no room box, no enter button, pick a seat to sit', async ({ page }) => {
  await login(page, 'frank')
  await expect(page.getByLabel('房间名')).toHaveCount(0)
  await expect(page.getByTestId('enter-room')).toHaveCount(0)
  await expect(page.getByText('点空位直接坐下')).toBeVisible()
  // 桌子还没建(后端刚起、还没人进过)时空位也能点:点了就进桌、坐到那个位置
  const seat = page.locator('[data-lobby-seat]').first()
  await expect(seat).toBeEnabled()
  await seat.click()
  await expect(page).toHaveURL(/\/game\?room=dev&seat=\d/, { timeout: 10_000 })
  await expect(page.getByRole('button', { name: '离开牌桌' })).toBeVisible({ timeout: 10_000 })
  await page.getByRole('button', { name: '离开牌桌' }).click()
})

test('request chips from the lobby, admin approves from the lobby', async ({ browser }) => {
  const a = await (await browser.newContext()).newPage()
  const d = await (await browser.newContext()).newPage()
  await login(a, 'alice') // 管理员
  await login(d, 'frank') // 别的用例不让 frank 坐下:申请批下来一定进账户
  const points = async () => Number((await d.locator('.num.font-condensed.text-3xl').first().innerText()).replace(/,/g, ''))
  await expect.poll(points, { timeout: 10_000 }).toBeGreaterThan(0) // 积分卡加载完
  const before = await points()
  // 申请人待批时仍可入房，也可以撤回。
  await d.getByTestId('request-chips').click()
  const presets = d.locator('[data-request-preset]')
  await expect(presets).toHaveCount(3)
  expect(await presets.evaluateAll((els) => els.map((e) => e.getAttribute('data-request-preset')))).toEqual(['2000', '5000', '10000'])
  await presets.first().click()
  await expect(d.getByTestId('my-chip-request')).toBeVisible()
  await expect(d.locator('[data-lobby-seat]').first()).toBeEnabled()
  await d.getByRole('button', { name: '撤回' }).click()
  await expect(d.locator('[data-lobby-seat]').first()).toBeEnabled()
  await d.getByTestId('request-chips').click()
  await d.locator('input[aria-label="申请数额"]').fill('321')
  await d.locator('input[aria-label="申请数额"]').press('Enter')
  await expect(d.getByTestId('my-chip-request')).toBeVisible({ timeout: 10_000 })
  const row = a.locator('[data-chip-request="frank"]')
  await expect(row).toBeVisible({ timeout: 25_000 }) // 推送或 20 秒补拉
  await a.screenshot({ path: 'test-results/lobby-admin.png' })
  await row.getByRole('button', { name: '批准' }).click()
  await expect(d.getByTestId('my-request-result')).toContainText('已批准', { timeout: 10_000 })
  await expect.poll(points, { timeout: 10_000 }).toBe(before + 321)
  await expect(d.locator('[data-lobby-seat]').first()).toBeEnabled()
  await a.getByTestId('chip-ledger-open').click()
  await expect(a.locator('[data-ledger-row="frank:321"]').first()).toBeVisible({ timeout: 10_000 })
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
  // Alice 视角中，8 号座会转到桌面最右侧。
  const bobSeat = 8
  await joinTable(b, 'bob', room, bobSeat)

  // 两手之间:打开 7-2 奖励,两边都看到
  await a.getByRole('button', { name: '房间设置' }).click()
  await a.getByTestId('seven-deuce-toggle').click()
  await expect(b.getByTestId('seven-deuce-on')).toBeVisible({ timeout: 10_000 })
  await a.getByRole('button', { name: '关闭房间设置' }).click()
  await a.getByRole('button', { name: /^Ready$/ }).click()
  await b.getByRole('button', { name: /^Ready$/ }).click()

  // ── 第一手:全下 → 发两次 ──
  await a.getByRole('button', { name: /Start Game/i }).click()
  await expect(a.locator('text=/In game/i')).toBeVisible({ timeout: 10_000 })
  const clock = a.locator('[data-turn-clock]')
  await expect(clock).toBeVisible({ timeout: 10_000 })
  expect(Number(await clock.getAttribute('data-turn-clock'))).toBeGreaterThan(40)
  const first = await whoActs([a, b])
  await goAllIn(first!)
  const second = first === a ? b : a
  await expect.poll(async () => (await whoActs([a, b])) === second, { timeout: 10_000 }).toBe(true)
  await checkOrCall(second)
  for (const p of [a, b]) await expect(p.getByTestId('rit-prompt')).toBeVisible({ timeout: 10_000 })
  await a.getByTestId('rit-yes').click()
  await b.getByTestId('rit-yes').click()
  for (const p of [a, b]) await expect(p.getByTestId('second-board')).toBeVisible({ timeout: 15_000 })
  await a.waitForTimeout(6000)
  await a.screenshot({ path: 'test-results/rit-two-boards.png' })
  // 翻牌前全下:五张都是全下后才发的 → 五列,每列上半是第一次、下半是第二次;两块都高亮了赢的牌
  await expect(a.locator('[data-run1-card]')).toHaveCount(5)
  await expect(a.locator('[data-run2-card]')).toHaveCount(5)
  await expect(a.locator('[data-run1-card] .ring-amber-300')).not.toHaveCount(0)
  await expect(a.locator('[data-run2-card] .ring-amber-300')).not.toHaveCount(0)
  // 牌型是中文(A高 / 一对9 / 十高顺子 …)
  await expect(a.locator('[data-hand-name]').first()).toHaveText(/高|一对|两对|三条|顺子|同花|葫芦|四条/)
  // 全下:两家的牌都自动翻开,没有「亮牌」可选
  for (const p of [a, b]) await expect(p.getByTestId('show-cards-bar')).toHaveCount(0)
  const rightSeat = a.locator(`[data-seat="${bobSeat}"]`)
  await expect(rightSeat.locator(FACE_UP_CARD)).toHaveCount(2)
  // 比对完整牌框，包含金边所需的间距，避免只验证元素存在却被名牌或牌型遮挡。
  expect(await rightSeat.evaluate((seat) => {
    const [left, right] = Array.from(seat.querySelectorAll('.opponent-hand [data-card-face]'),
      face => face.parentElement!.getBoundingClientRect())
    const plate = seat.querySelector('.player-plate')!.getBoundingClientRect()
    const label = seat.querySelector('[data-hand-name]')!.getBoundingClientRect()
    return left.right + 4 <= right.left && right.right <= innerWidth &&
      [left, right].every(card => card.top >= plate.bottom + 2 && card.bottom + 2 <= label.top)
  })).toBe(true)

  // 输光后只可用账户买入，买入成功后恢复原有的局间倒计时。
  for (const [p, seat] of [[a, 1], [b, bobSeat]] as const) {
    await expect(p.getByTestId('request-chips')).toBeVisible()
    if ((await seatPoints(p, seat)) === 0) {
      await expect(p.getByTestId('busted-request')).toBeVisible()
      await p.getByTestId('busted-add').click()
      await p.getByTestId('busted-buyin').click()
      await expect.poll(() => seatPoints(a, seat), { timeout: 10_000 }).toBeGreaterThan(0)
    }
  }

  // ── 两手之间:服务器倒计时;+10 秒;两人都点「下一手」立刻开 ──
  await expect(a.getByTestId('next-hand-bar')).toBeVisible({ timeout: 10_000 })
  const leftBefore = Number(await a.locator('[data-next-hand-left]').getAttribute('data-next-hand-left'))
  await b.getByTestId('next-hand-extend').click()
  await expect
    .poll(async () => Number(await a.locator('[data-next-hand-left]').getAttribute('data-next-hand-left')), { timeout: 5_000 })
    .toBeGreaterThan(leftBefore)
  await a.screenshot({ path: 'test-results/next-hand.png' })
  await a.getByTestId('next-hand-vote').click()
  await expect(a.getByTestId('next-hand-vote')).toContainText('1/2', { timeout: 5_000 })
  await b.getByTestId('next-hand-vote').click()
  await expect(a.locator('text=/In game/i')).toBeVisible({ timeout: 10_000 })

  // ── 第二手:单挑中途亮一张;先说话的弃牌,赢家再亮另一张 ──
  const firstActor = await whoActs([a, b])
  const other = firstActor === a ? b : a
  const otherSeat = other === a ? 1 : bobSeat
  const mid = other.getByTestId('show-cards-midhand')
  await mid.locator('[data-show-card="0"]').click() // 亮左
  const otherOnFirst = firstActor!.locator(`[data-seat="${otherSeat}"]`)
  await expect(otherOnFirst.locator(FACE_UP_CARD)).toHaveCount(1, { timeout: 10_000 })
  await expect(mid.locator('[data-show-card="1"]')).toBeDisabled() // 只能亮一张:另一张灰
  await mid.locator('[data-show-card="0"]').click() // 收回
  await expect(otherOnFirst.locator(FACE_UP_CARD)).toHaveCount(0, { timeout: 10_000 })
  await expect(mid.locator('[data-show-card="1"]')).toBeDisabled() // 收回后也不能换另一张
  await mid.locator('[data-show-card="0"]').click() // 同一张可以再亮
  await expect(otherOnFirst.locator(FACE_UP_CARD)).toHaveCount(1, { timeout: 10_000 })
  await firstActor!.screenshot({ path: 'test-results/midhand-show.png' })
  const folder = firstActor!
  await folder.getByRole('button', { name: /^Fold$/ }).click()
  // 上一手留在桌上:弃牌的 FOLD 标在两手之间也还在
  await expect(other.locator('[data-fold-tag]')).toHaveCount(1, { timeout: 10_000 })
  // 弃牌的人自己这边:牌还在,只是变灰
  await expect(folder.locator('[data-my-cards-folded]')).toBeVisible()
  const winner = other
  const winnerSeat = otherSeat
  await expect(winner.getByTestId('show-cards-bar')).toBeVisible({ timeout: 10_000 })
  await expect(folder.getByTestId('show-cards-bar')).toBeVisible() // 弃了牌的也可以亮
  await expect(winner.locator('[data-testid="show-cards-bar"] [data-show-card="0"]')).toHaveCount(0) // 左边中途亮过了
  // 手牌结束后只亮一张:点了那张的按钮就没了,另一张还在
  const fbar = folder.getByTestId('show-cards-bar')
  await fbar.locator('[data-show-card="0"]').click()
  await expect(fbar.locator('[data-show-card="0"]')).toHaveCount(0, { timeout: 10_000 })
  await expect(fbar.locator('[data-show-card="1"]')).toBeVisible()
  await winner.locator('[data-testid="show-cards-bar"] [data-show-card="1"]').click()
  const seatOnOther = folder.locator(`[data-seat="${winnerSeat}"]`)
  await expect(seatOnOther.locator(FACE_UP_CARD)).toHaveCount(2, { timeout: 10_000 })
  await expect(winner.getByTestId('show-cards-bar')).toHaveCount(0) // 两张都亮了
  await folder.screenshot({ path: 'test-results/show-after-fold.png' })

  // ── 兔子牌:翻牌前就弃了,看看本来的五张公共牌(两边都看得到) ──
  await folder.getByTestId('rabbit-hunt').click()
  for (const p of [a, b]) await expect(p.locator('[data-rabbit-card]')).toHaveCount(5, { timeout: 10_000 })
  await expect(winner.getByTestId('rabbit-hunt')).toHaveCount(0) // 亮过了,按钮收起
  await a.screenshot({ path: 'test-results/rabbit.png' })

  // ── 暂离:bob 坐出 → 只剩 alice 能打,倒计时收起,不会自己开下一手 ──
  await expect(a.getByTestId('next-hand-bar')).toBeVisible({ timeout: 10_000 })
  await b.getByTestId('sit-out-toggle').click()
  await expect(a.getByTestId('next-hand-bar')).toHaveCount(0, { timeout: 10_000 })
  await expect(b.getByTestId('show-cards-bar')).toHaveCount(0) // 暂离了:亮牌选项没了
  await expect(b.getByTestId('sit-out-toggle')).toHaveText('回来')

  // 坐出仍在房内，管理员可在牌桌审批其他大厅玩家，牌桌筹码保持不变。
  const bobBefore = await seatPoints(a, bobSeat)
  await expect(b.getByTestId('request-chips')).toBeVisible()
  await a.getByTestId('table-grants').click()
  const d = await (await browser.newContext()).newPage()
  await login(d, 'frank')
  await requestAndApprove(d, a, 'frank', 50, true)
  await requestAndApprove(d, a, 'frank', 50, false)
  expect(await seatPoints(a, bobSeat)).toBe(bobBefore)
  await expect(d.locator('[data-lobby-seat]').first()).toBeEnabled()
  await expect(b.getByTestId('chip-ledger-open')).toHaveCount(0)
  await a.getByTestId('chip-ledger-open').click()
  await expect(a.locator('[data-ledger-row]').first()).toBeVisible({ timeout: 10_000 })

  expect(errors).toEqual([])
})
