import { expect, test } from '@playwright/test'
import { login, openTable } from './helpers'

test('试运营仅显示初始积分和提现，管理员也没有加码入口', async ({ page }) => {
  test.skip(process.env.E2E_OPERATION_MODE !== 'trial', '需独立的 OPERATION_MODE=trial 演示服')
  const grants: string[] = []
  page.on('request', req => {
    if (/\/admin\/(players|requests|grant|resolve|grants)$/.test(req.url())) grants.push(req.url())
  })
  await login(page, 'alice')
  await expect(page.getByText(/试运营期间仅发放初始积分/)).toBeVisible()
  await expect(page.getByTestId('request-chips')).toHaveCount(0)
  await expect(page.getByTestId('chip-ledger-open')).toHaveCount(0)
  await page.getByTestId('nav-wallet').click()
  await expect(page.getByText('申请提现', { exact: true })).toBeVisible()
  await expect(page.getByText(/提现管理 ·/)).toBeVisible()
  await expect(page.getByText('直接发放筹码')).toHaveCount(0)
  await expect(page.getByTestId('request-chips')).toHaveCount(0)
  await expect(page.getByTestId('chip-requests')).toHaveCount(0)
  await openTable(page, process.env.NEXT_PUBLIC_TABLE || 'dev')
  await expect(page.locator('[data-empty-seat]').first()).toBeVisible()
  await expect(page.getByTestId('chip-ledger-open')).toHaveCount(0)
  await page.getByRole('button', { name: '离开牌桌', exact: true }).click()
  await expect(page).toHaveURL(/\/lobby/)
  expect(grants).toEqual([])
})
