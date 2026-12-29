import { expect, test } from '@playwright/test'
import { joinTable, whoActs } from './helpers'

test('两端座位与准备人数同步，开局后清除准备标记', async ({ browser, page: host }) => {
  const guest = await browser.newPage()
  const pages = [host, guest]
  const room = 'ready-' + Date.now().toString(36)

  async function checkSeats(first: 'ready' | 'waiting', second: 'ready' | 'waiting') {
    const count = [first, second].filter(status => status === 'ready').length
    for (const page of pages) {
      await expect(page.locator(`[data-seat="1"] [data-seat-status="${first}"]`)).toBeVisible()
      await expect(page.locator(`[data-seat="2"] [data-seat-status="${second}"]`)).toBeVisible()
      await expect(page.getByTestId('ready-count')).toHaveText(String(count))
    }
  }

  async function checkPlaying() {
    for (const page of pages) {
      await expect(page.getByTestId('pot-amount')).toBeVisible()
      await expect(page.locator('[data-seat-status]')).toHaveCount(0)
    }
  }

  try {
    await joinTable(host, 'dave', room, 1)
    await joinTable(guest, 'eve', room, 2)
    await checkSeats('ready', 'ready')
    await guest.getByTestId('ready-toggle').click()
    await checkSeats('ready', 'waiting')
    await guest.getByTestId('ready-toggle').click()
    await checkSeats('ready', 'ready')

    await host.getByRole('button', { name: /Start Game/i }).click()
    await checkPlaying()
    await expect.poll(async () => !!(await whoActs(pages))).toBe(true)
    const actor = (await whoActs(pages))!
    await actor.getByRole('button', { name: 'Fold', exact: true }).click()
    await expect(host.getByTestId('next-hand-vote')).toBeEnabled()
    await checkSeats('waiting', 'waiting')
    await guest.getByTestId('next-hand-vote').click()
    await checkSeats('waiting', 'ready')
    await host.getByTestId('next-hand-vote').click()
    await checkPlaying()

    for (const page of pages) {
      await page.getByRole('button', { name: '离开牌桌', exact: true }).click()
      await expect(page).toHaveURL(/\/lobby/)
    }
  } finally {
    await guest.close()
  }
})
