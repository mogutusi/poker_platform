import { expect, test } from '@playwright/test'
import { login, openTable, whoActs } from './helpers'

test('busted AI leaves the table; volume slider', async ({ page }) => {
  test.setTimeout(180_000)
  await login(page, 'gina')
  await openTable(page, `bust-ai-${Date.now().toString(36)}`)
  await expect(page.locator('text=/观战中/')).toBeVisible({ timeout: 15_000 })
  await page.locator('[data-empty-seat="1"]').click()
  await expect(page.locator('text=/观战中/')).toBeHidden({ timeout: 10_000 })
  // 买得比 AI 深(800 对 AI 的 100):AI 一输全下就输光,不会因为我反复补码把它越喂越多
  await page.getByLabel('买入额').fill('800')
  await page.getByRole('button', { name: '买入' }).click()
  await page.getByRole('button', { name: /^Ready$/ }).click()

  // 音量:滑到 30%,记住;静音再取消
  await page.getByTestId('sound-button').click()
  await page.getByTestId('sound-volume').fill('30')
  expect(await page.evaluate(() => localStorage.getItem('poker.volume'))).toBe('0.3')
  await page.getByTestId('sound-mute').click()
  expect(await page.evaluate(() => localStorage.getItem('poker.sound'))).toBe('0')
  await page.getByTestId('sound-mute').click()
  await page.getByTestId('sound-button').click()

  // 房间默认买入改成 2(1 个大盲):AI 按房间默认买入,一下大盲就全下了、弃不了,输一手就输光
  await page.getByRole('button', { name: '房间设置' }).click()
  await page.locator('#cfg-bi').fill('2')
  await page.locator('#cfg-bi').locator('xpath=following-sibling::button').click()
  await expect(page.getByText(/买入 2\b/)).toBeVisible({ timeout: 10_000 })
  await page.getByRole('button', { name: '关闭房间设置' }).click()

  await page.getByRole('button', { name: /AI 对手/ }).click()
  await page.getByRole('button', { name: '1', exact: true }).click()
  await page.getByRole('button', { name: '松' }).click()
  await page.getByRole('button', { name: /加入 1 个 AI/ }).click()
  await expect(page.getByText(/在座 2\/9/)).toBeVisible({ timeout: 30_000 })
  await page.getByRole('button', { name: /Start Game/ }).click()

  // 每手都全下,直到 AI 输光离桌(或打满 25 手)
  for (let i = 0; i < 400; i++) {
    if ((await page.getByText(/在座 1\/9/).count()) > 0) break
    if (await page.getByTestId('rit-no').isVisible().catch(() => false)) {
      await page.getByTestId('rit-no').click().catch(() => {}) // 全下了:只发一次,省掉 12 秒等待
    } else if (await page.getByTestId('busted-add').isVisible().catch(() => false)) {
      // 我先输光了(800 也会被打光的话):补筹码 → 再买 800
      await page.getByTestId('busted-add').click()
      await page.getByLabel('买入额').fill('800')
      await page.getByRole('button', { name: '买入', exact: true }).click()
    } else if ((await whoActs([page])) === page) {
      const allin = page.locator('button:enabled').filter({ hasText: /^All-in$/ })
      if (await allin.count()) await allin.first().click()
      else await page.locator('button:enabled').filter({ hasText: /^(Call|Check)/ }).first().click()
    } else if (await page.getByTestId('next-hand-vote').isVisible().catch(() => false)) {
      await page.getByTestId('next-hand-vote').click().catch(() => {})
    } else if (await page.getByRole('button', { name: '买入' }).isVisible().catch(() => false)) {
      await page.getByRole('button', { name: '买入' }).click() // 我输光了:再买
      await page.getByRole('button', { name: /^Ready$/ }).click().catch(() => {})
    }
    await page.waitForTimeout(500)
  }
  await expect(page.getByText(/在座 1\/9/)).toBeVisible({ timeout: 10_000 })
  // AI 进程跟着退出:按钮回到「AI 对手」
  await expect(page.getByRole('button', { name: /^AI 对手$/ })).toBeVisible({ timeout: 15_000 })
})
