import { expect, test } from '@playwright/test'
import { joinTable, login } from './helpers'

test('暂离后重新登录，大厅可返回原座位，须主动回来才恢复参与', async ({ browser }) => {
  test.setTimeout(60_000)
  const original = await browser.newPage()
  const next = await browser.newPage()
  const room = 'retained-' + Date.now()
  try {
    await joinTable(original, 'gina', room, 3)
    await original.getByTestId('sit-out-toggle').click()
    await expect(original.getByTestId('sit-out-toggle')).toHaveText('回来')
    await original.close()
    await login(next, 'gina')
    await expect(next.getByTestId('retained-seat')).toContainText(room)
    await expect(next.getByTestId('retained-seat')).toContainText('3 号位')
    await next.getByTestId('return-to-table').click()
    await expect(next.getByTestId('sit-out-toggle')).toHaveText('回来')
    await expect(next.locator('[data-seat="3"]')).toContainText('gina')
    await next.getByTestId('sit-out-toggle').click()
    await expect(next.getByTestId('sit-out-toggle')).toHaveText('暂离')
    await next.getByRole('button', { name: '离开牌桌', exact: true }).click()
    await expect(next).toHaveURL(/\/lobby/)
    await expect(next.getByTestId('retained-seat')).toHaveCount(0)
  } finally {
    if (!original.isClosed()) await original.close()
    await next.close()
  }
})
