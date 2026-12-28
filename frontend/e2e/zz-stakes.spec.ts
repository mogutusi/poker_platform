// 0128:默认 10/20,默认买入 5000,买入限制 2000–10000(房间设置里可改);申请筹码三档 2000 / 5000 / 10000;牌桌页没有聊天栏了。
// 需要后端按 poker.env.example 的默认值跑(不覆盖 DEV_SMALL_BLIND / DEV_BUY_IN / MIN_BUY_IN / MAX_BUY_IN)。
import { expect, test } from '@playwright/test'
import { login, openTable } from './helpers'

test('default stakes 10/20, buy-in 2000–10000, chip request presets, no table chat', async ({ page }) => {
  test.setTimeout(90_000)
  await page.setViewportSize({ width: 1536, height: 730 })
  await login(page, 'bob')
  await openTable(page, `stakes-${Date.now().toString(36)}`)
  await expect(page.getByText(/盲注\s*10\/20/)).toBeVisible({ timeout: 10_000 })
  await expect(page.getByText('牌桌聊天')).toHaveCount(0)

  await page.locator('[data-empty-seat="6"]').click()
  const amount = page.getByLabel('买入额')
  await expect(amount).toHaveValue('5000') // 默认买入 5000(0128)
  await expect(page.getByTestId('buy-in-range')).toHaveText(/2,000.10,000/)
  const buy = page.getByRole('button', { name: '买入', exact: true })
  for (const bad of ['1500', '12000']) {
    await amount.fill(bad)
    await expect(buy).toBeDisabled()
  }
  await amount.fill('5000')
  await expect(buy).toBeEnabled()

  // 申请筹码:三档
  await page.getByTestId('request-chips').click()
  const presets = page.locator('[data-request-preset]')
  await expect(presets).toHaveCount(3)
  expect(await presets.evaluateAll((els) => els.map((e) => e.getAttribute('data-request-preset')))).toEqual(['2000', '5000', '10000'])
  await page.screenshot({ path: 'test-results/stakes.png' })
  await page.getByTestId('request-chips').click() // 收起

  // 限制可以在房间设置里改(0128):改成 6000–20000,默认买入 5000 跟着夹到 6000,15000 也能买了
  await page.getByRole('button', { name: '房间设置' }).click()
  await page.getByLabel('买入下限').fill('6000')
  await page.getByLabel('买入上限').fill('20000')
  await page.getByTestId('cfg-limits-save').click()
  await expect(page.getByTestId('buy-in-range')).toHaveText(/6,000.20,000/, { timeout: 10_000 })
  await page.screenshot({ path: 'test-results/stakes-limits.png' })
  await page.getByRole('button', { name: '关闭房间设置' }).click()
  await amount.fill('')
  await expect(amount).toHaveValue('6000')
  await amount.fill('15000')
  await buy.click()
  await expect(page.locator('[data-seat="6"]')).toHaveAttribute('data-seat-points', '15000', { timeout: 10_000 })
})
