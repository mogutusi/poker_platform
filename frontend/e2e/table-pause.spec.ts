import { expect, test as base, type Page } from '@playwright/test'
import { dropGameSocket, gameSockets, installWsProbe, joinTable, whoActs } from './helpers'

type Table = { host: Page; guest: Page }

const test = base.extend<{ table: Table }>({
  table: async ({ browser, page: host }, use) => {
    const guest = await browser.newPage()
    const room = 'pause-' + Date.now().toString(36)
    try {
      await Promise.all([host, guest].map(p => p.addInitScript(installWsProbe)))
      await joinTable(host, 'dave', room, 1)
      await joinTable(guest, 'eve', room, 2)
      await host.getByRole('button', { name: /Start Game/i }).click()
      for (const page of [host, guest]) await expect(page.getByTestId('pot-amount')).toBeVisible()
      await use({ host, guest })
      for (const page of [host, guest]) {
        await page.getByRole('button', { name: '离开牌桌', exact: true }).click()
        await expect(page).toHaveURL(/\/lobby/)
      }
    } finally {
      await guest.close()
    }
  },
})

test.setTimeout(60_000)

async function currentActor({ host, guest }: Table) {
  await expect.poll(async () => !!(await whoActs([host, guest]))).toBe(true)
  return (await whoActs([host, guest]))!
}

test('局中预约暂离，重连后可取消并再次预约，结算后可回来', async ({ table }) => {
  const actor = await currentActor(table)
  const waiting = actor === table.host ? table.guest : table.host
  const fold = actor.getByRole('button', { name: 'Fold', exact: true })
  const toggle = (page: Page) => page.getByTestId('sit-out-toggle')
  const confirmed = async (page: Page) => {
    await expect(toggle(page)).toContainText('本手后暂离')
    await expect(toggle(page)).toContainText('取消暂离')
    await expect(toggle(page)).toBeEnabled()
  }

  await toggle(waiting).click()
  await confirmed(waiting)
  await expect(toggle(actor)).toHaveText('暂离')
  const before = await dropGameSocket(waiting)
  await expect.poll(async () => (await gameSockets(waiting)).length).toBeGreaterThan(before)
  await expect(waiting.getByText(/正在重连|连接已断开/)).toBeHidden()
  await confirmed(waiting)

  // 重连后可在同一手撤销预约，行动权仍在对手。
  await toggle(waiting).click()
  await expect(toggle(waiting)).toHaveText('暂离')
  await expect(toggle(waiting)).toBeEnabled()
  await expect(waiting.getByTestId('action-error')).toBeHidden()
  await expect(fold).toBeEnabled()
  await toggle(waiting).click()
  await confirmed(waiting)

  // 轮到自己也能预约，仍要完成本手行动。
  await toggle(actor).click()
  await confirmed(actor)
  await fold.click()
  for (const page of [waiting, actor]) {
    await expect(toggle(page)).toHaveText('回来')
    await expect(page.getByText('已暂离', { exact: true })).toBeVisible()
    await expect(page.getByTestId('next-hand-bar')).toHaveCount(0)
    await toggle(page).click()
    await expect(toggle(page)).toHaveText('暂离')
    await expect(page.getByText('已暂离', { exact: true })).toBeHidden()
    await expect(page.getByTestId('action-error')).toBeHidden()
  }
})

test('仅主持人可暂停和恢复开局，倒计时中玩家可暂离再回来', async ({ table }) => {
  const { host, guest } = table
  const pause = host.getByTestId('table-pause-toggle')
  const guestPause = guest.getByTestId('table-pause-toggle')
  const guestStatus = guest.getByTestId('table-pause-status')
  await expect(host.getByTestId('room-host')).toContainText('主持 · 我')
  await expect(guest.getByTestId('room-host')).toContainText('主持 · dave')
  await expect(guestPause).toHaveCount(0)
  await expect(pause).toHaveText('本手后暂停')
  await pause.click()
  await expect(pause).toHaveText('取消暂停')
  await expect(guestStatus).toBeVisible()
  await expect(guestStatus).toHaveText('本手后暂停')
  await pause.click()
  await expect(guestStatus).toBeHidden()
  await expect(pause).toHaveText('本手后暂停')
  await pause.click()
  await expect(guestStatus).toHaveText('本手后暂停')

  // 暂停不打断本手，手尾也不会进入自动发牌倒计时。
  const actor = await currentActor(table)
  await actor.getByRole('button', { name: 'Fold', exact: true }).click()
  await expect(pause).toHaveText('恢复开局')
  await expect(guestStatus).toHaveText('已暂停')
  await expect(guestPause).toHaveCount(0)
  for (const page of [host, guest]) {
    await expect(page.getByTestId('next-hand-bar')).toHaveCount(0)
    await expect(page.getByRole('button', { name: /Start Game/i })).toHaveCount(0)
  }

  await pause.click()
  await expect(guestStatus).toBeHidden()
  await expect(pause).toHaveText('暂停开局')
  for (const page of [host, guest]) await page.getByTestId('next-hand-vote').click()
  await expect(pause).toHaveText('本手后暂停')
  const nextActor = await currentActor(table)
  await nextActor.getByRole('button', { name: 'Fold', exact: true }).click()
  for (const page of [host, guest]) await expect(page.getByTestId('next-hand-bar')).toBeVisible()

  // 双人桌只剩一人时取消倒计时，回来后双方可直接投票开下一手。
  const toggle = guest.getByTestId('sit-out-toggle')
  await toggle.click()
  await expect(toggle).toHaveText('回来')
  for (const page of [host, guest]) await expect(page.getByTestId('next-hand-bar')).toHaveCount(0)
  await toggle.click()
  await expect(toggle).toHaveText('暂离')
  for (const page of [host, guest]) {
    await expect(page.getByTestId('next-hand-bar')).toBeVisible()
    await expect(page.getByTestId('next-hand-vote')).toBeEnabled()
    await expect(page.getByTestId('action-error')).toBeHidden()
  }
  await expect(pause).toHaveText('暂停开局')
})
