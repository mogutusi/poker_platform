import { expect, test } from '@playwright/test'
import { login, openTable } from './helpers'

test('试运营支持申请和管理积分，钱包没有提现入口', async ({ page }) => {
  test.skip(process.env.E2E_OPERATION_MODE !== 'trial', '需独立的 OPERATION_MODE=trial 演示服')
  await login(page, 'alice')
  await expect(page.getByTestId('request-chips')).toBeVisible()
  await expect(page.getByTestId('chip-ledger-open')).toBeVisible()
  await expect(page.getByText(/提现/)).toHaveCount(0)
  await page.getByTestId('nav-wallet').click()
  await expect(page.getByRole('combobox', { name: '发放对象' })).toBeVisible()
  await expect(page.getByTestId('request-chips')).toBeVisible()
  await expect(page.getByText(/提现/)).toHaveCount(0)
  await openTable(page, process.env.NEXT_PUBLIC_TABLE || 'dev')
  await expect(page.locator('[data-empty-seat]').first()).toBeVisible()
  await expect(page.getByTestId('request-chips')).toBeVisible()
  await expect(page.getByTestId('table-grants')).toBeVisible()
  await page.getByRole('button', { name: '离开牌桌', exact: true }).click()
  await expect(page).toHaveURL(/\/lobby/)
})
