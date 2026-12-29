import { expect, test } from '@playwright/test'
import { dropGameSocket, gameSockets, installWsProbe, joinTable, login, openTable, seatPoints, whoActs } from './helpers'

test('局中补码不影响本手，断线保留预约，手尾到账后只能补至最高筹码', async ({ browser }) => {
  test.setTimeout(60_000)
  const host = await browser.newPage()
  const guest = await browser.newPage({ viewport: { width: 390, height: 844 } })
  const pages = [host, guest]
  const room = 'topup-' + Date.now().toString(36)
  const toggle = guest.getByTestId('top-up-toggle')
  const input = guest.getByTestId('top-up-amount')
  const submit = guest.getByTestId('top-up-submit')
  try {
    await guest.addInitScript(installWsProbe)
    await joinTable(host, 'dave', room, 1)
    await login(guest, 'eve')
    await openTable(guest, room)
    await guest.locator('[data-empty-seat="2"]').click()
    await guest.getByLabel('买入额').fill('3000')
    await guest.getByRole('button', { name: '买入', exact: true }).click()
    await guest.getByTestId('ready-toggle').click()
    await host.getByRole('button', { name: /Start Game/i }).click()
    await expect(guest.getByTestId('pot-amount')).toBeVisible()
    // 暂停自动开局，避免读数跨到下一手。
    await host.getByTestId('table-pause-toggle').click()
    await expect(host.getByTestId('table-pause-toggle')).toHaveText('取消暂停')
    const stack = await seatPoints(guest, 2)
    const highest = await seatPoints(guest, 1)
    const limit = highest - stack
    await toggle.click()
    await expect(guest.getByTestId('top-up-max')).toHaveText(limit.toLocaleString())
    await expect(guest.getByTestId('top-up-panel')).toBeInViewport({ ratio: 1 })
    await input.fill(String(limit + 1))
    await expect(submit).toBeDisabled()
    await input.fill('600')
    await submit.click()
    await expect(toggle).toContainText('600')
    await toggle.click()
    await guest.getByTestId('top-up-cancel').click()
    await expect(guest.getByTestId('top-up-result')).toContainText('已取消')
    await toggle.click()
    await input.fill('700')
    await submit.click()
    await expect(toggle).toContainText('700')
    await toggle.click()
    await input.fill('800')
    await submit.click()
    await expect(toggle).toContainText('800')
    await expect(host.getByTestId('top-up-toggle')).toHaveText('补码')
    const before = await dropGameSocket(guest)
    await expect.poll(async () => (await gameSockets(guest)).length).toBeGreaterThan(before)
    await expect(toggle).toContainText('800')
    for (const page of pages) expect(await seatPoints(page, 2)).toBe(stack)
    await expect.poll(async () => !!(await whoActs(pages))).toBe(true)
    const actor = (await whoActs(pages))!
    await actor.getByRole('button', { name: 'Fold', exact: true }).click()
    await expect(guest.getByTestId('top-up-result')).toContainText('已补码 800')
    const final = 3000 + (actor === guest ? -10 : 10) + 800
    for (const page of pages) await expect.poll(() => seatPoints(page, 2)).toBe(final)

    const leader = await seatPoints(guest, 1)
    await toggle.click()
    await guest.getByRole('button', { name: '补满' }).click()
    await expect(input).toHaveValue(String(leader - final))
    await submit.click()
    for (const page of pages) await expect.poll(() => seatPoints(page, 2)).toBe(leader)
    await toggle.click()
    await expect(guest.getByTestId('top-up-max')).toHaveText('0')
    await expect(submit).toBeDisabled()
    await guest.getByLabel('关闭补码').click()
    for (const page of pages) {
      await page.getByRole('button', { name: '离开牌桌', exact: true }).click()
      await expect(page).toHaveURL(/\/lobby/)
    }
  } finally {
    await Promise.all(pages.map(p => p.close()))
  }
})
