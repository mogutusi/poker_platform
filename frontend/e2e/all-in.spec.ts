import { expect, test } from '@playwright/test'
import { dropGameSocket, gameSockets, installWsProbe, joinTable, seatPoints, whoActs } from './helpers'

test('全下二次确认，取消和断线不下注，满额加注与跟注也需确认', async ({ browser }) => {
  test.setTimeout(60_000)
  const pages = [await browser.newPage(), await browser.newPage()]
  try {
    const room = 'allin-' + Date.now().toString(36)
    const sent = [0, 0]
    for (const [i, page] of pages.entries()) {
      await page.addInitScript(installWsProbe)
      page.on('websocket', socket => {
        if (socket.url().includes('/ws?sid=')) socket.on('framesent', () => { sent[i]++ })
      })
      await joinTable(page, i === 0 ? 'alice' : 'bob', room, i + 1)
    }
    await pages[0].getByRole('button', { name: /Start Game/i }).click()
    await expect.poll(async () => !!(await whoActs(pages))).toBe(true)
    const first = (await whoActs(pages))!
    const index = pages.indexOf(first)
    const other = pages[1 - index]
    const allIn = first.getByRole('button', { name: 'All-in', exact: true })
    const dialog = first.getByRole('alertdialog')
    const amount = first.getByLabel('加注到')
    const total = Number(await amount.getAttribute('max'))
    const stack = await seatPoints(first, index + 1)
    const before = sent[index]

    await allIn.click()
    await expect(dialog.getByRole('button', { name: '取消' })).toBeFocused()
    await expect(dialog.locator('strong')).toHaveText(stack.toLocaleString())
    await expect(dialog).toContainText(total.toLocaleString())
    await expect(dialog.locator('[data-turn-clock]')).toBeVisible()
    await first.keyboard.press('Escape')
    await expect(dialog).toBeHidden()
    await amount.fill(String(total))
    await first.getByRole('button', { name: 'Raise' }).click()
    await dialog.getByRole('button', { name: '取消' }).click()
    await expect(allIn).toBeEnabled()
    expect(sent[index]).toBe(before)

    await allIn.click()
    await expect(dialog).toBeVisible()
    const sockets = await dropGameSocket(first)
    await expect(dialog).toBeHidden()
    await expect.poll(async () => (await gameSockets(first)).length).toBeGreaterThan(sockets)
    await expect(allIn).toBeEnabled()
    const reconnected = sent[index]
    await allIn.click()
    await dialog.getByTestId('confirm-all-in').click()
    await expect(other.getByRole('button', { name: /^Call/ })).toBeEnabled()
    expect(sent[index]).toBe(reconnected + 1)

    await other.setViewportSize({ width: 390, height: 844 })
    await other.getByRole('button', { name: /^Call/ }).click()
    const call = other.getByRole('alertdialog', { name: '确认全下跟注？' })
    await expect(call).toBeInViewport({ ratio: 1 })
    await call.getByTestId('confirm-all-in').click()
    await expect(first.getByTestId('rit-prompt')).toBeVisible()
    await first.getByTestId('rit-no').click()
    for (const page of pages) {
      await page.getByRole('button', { name: '离开牌桌', exact: true }).click()
      await expect(page).toHaveURL(/\/lobby/)
    }
  } finally {
    await Promise.all(pages.map(page => page.close()))
  }
})
