// 0128:默认 10/20,默认买入 5000,买入限制 2000–10000(房间设置里可改);牌桌页没有聊天栏或申请筹码入口。
// 需要后端按 poker.env.example 的默认值跑(不覆盖 DEV_SMALL_BLIND / DEV_BUY_IN / MIN_BUY_IN / MAX_BUY_IN)。
import { expect, test } from '@playwright/test'
import { login, openTable } from './helpers'

test('主持人只把下限调至 5000，默认额与上限保持不变，全桌按新下限买入', async ({ page: host, browser }) => {
  test.setTimeout(90_000)
  const room = `minimum-${Date.now().toString(36)}`
  const guest = await browser.newPage()
  try {
    await login(host, 'bob')
    await openTable(host, room)
    await expect(host.getByTestId('room-host')).toContainText('我')
    await host.locator('[data-empty-seat="6"]').click()
    await login(guest, 'alice')
    await openTable(guest, room)
    await guest.locator('[data-empty-seat="5"]').click()
    for (const page of [host, guest]) {
      await expect(page.getByTestId('buy-in-range')).toHaveText('2,000–10,000')
      await page.getByRole('button', { name: '房间设置', exact: true }).click()
      await expect(page.getByTestId('cfg-active-range')).toContainText('2,000–10,000')
    }
    await expect(guest.getByTestId('cfg-limits-save')).toHaveCount(0)
    const minimum = host.getByLabel('买入下限', { exact: true })
    const save = host.getByTestId('cfg-limits-save')
    await expect(save).toBeDisabled()
    await minimum.fill('2000')
    await expect(save).toBeDisabled()
    await minimum.fill('10001')
    await expect(save).toBeDisabled()
    await minimum.fill('5000')
    await expect(host.getByLabel('买入上限')).toHaveValue('')
    await expect(host.getByText('待保存 5,000–10,000')).toBeVisible()
    await expect(host.getByTestId('cfg-active-range')).toContainText('2,000–10,000')
    await save.click()
    await expect(minimum).toHaveAttribute('placeholder', '5000')
    await expect(minimum).toHaveValue('')
    await expect(save).toBeDisabled()
    await expect(host.locator('#cfg-bi')).toHaveAttribute('placeholder', '5000')
    for (const page of [host, guest]) {
      await expect(page.getByTestId('cfg-active-range')).toHaveText('已生效买入范围 5,000–10,000')
      await expect(page.getByTestId('buy-in-range')).toHaveText('5,000–10,000')
      await page.getByRole('button', { name: '关闭房间设置' }).click()
      const amount = page.getByLabel('买入额', { exact: true })
      await expect(amount).toHaveAttribute('min', '5000')
      await expect(amount).toHaveAttribute('max', '10000')
      await expect(amount).toHaveValue('5000')
    }
    const buy = guest.getByRole('button', { name: '买入', exact: true })
    await guest.getByLabel('买入额', { exact: true }).fill('4999')
    await expect(buy).toBeDisabled()
    await guest.getByLabel('买入额', { exact: true }).fill('5000')
    await buy.click()
    for (const page of [host, guest]) {
      await expect(page.locator('[data-seat="5"]')).toHaveAttribute('data-seat-points', '5000')
    }
    for (const page of [guest, host]) {
      await page.getByRole('button', { name: /离开牌桌/ }).click()
      await expect(page).toHaveURL(/\/lobby/)
    }
  } finally {
    await guest.close()
  }
})

test('default stakes 10/20, buy-in 2000–10000, no in-room chip requests, no table chat', async ({ page }) => {
  test.setTimeout(90_000)
  await page.setViewportSize({ width: 1536, height: 730 })
  await login(page, 'bob')
  await openTable(page, `stakes-${Date.now().toString(36)}`)
  await expect(page.getByText(/盲注\s*10\/20/)).toBeVisible({ timeout: 10_000 })
  await expect(page.getByText('牌桌聊天')).toHaveCount(0)

  await page.locator('[data-empty-seat="6"]').click()
  const amount = page.getByLabel('买入额', { exact: true })
  await expect(amount).toHaveValue('5000') // 默认买入 5000(0128)
  await expect(page.getByTestId('buy-in-range')).toHaveText(/2,000.10,000/)
  const buy = page.getByRole('button', { name: '买入', exact: true })
  await expect(buy).toBeEnabled()

  await expect(page.getByTestId('request-chips')).toHaveCount(0)
  await page.screenshot({ path: 'test-results/stakes.png' })

  // 限制可以在房间设置里改(0128):改成 6000–20000,默认买入 5000 跟着夹到 6000,15000 也能买了
  await page.getByRole('button', { name: '房间设置' }).click()
  await page.getByLabel('买入下限').fill('6000')
  await page.getByLabel('买入上限').fill('20000')
  await page.getByTestId('cfg-limits-save').click()
  await expect(page.getByTestId('buy-in-range')).toHaveText(/6,000.20,000/, { timeout: 10_000 })
  await page.screenshot({ path: 'test-results/stakes-limits.png' })
  await page.getByRole('button', { name: '关闭房间设置' }).click()
  await expect(amount).toHaveValue('6000')
  for (const bad of ['', '0', '1500', '20001']) {
    await amount.fill(bad)
    await expect(amount).toHaveValue(bad)
    await expect(buy).toBeDisabled()
  }
  await amount.fill('15000')
  await buy.click()
  await expect(page.locator('[data-seat="6"]')).toHaveAttribute('data-seat-points', '15000', { timeout: 10_000 })
})
