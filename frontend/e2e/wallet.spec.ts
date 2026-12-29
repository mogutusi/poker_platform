// 仅用于独立开发测试库。见 docs/dev.md 的 DEV_SEED_USERS、CHIP_ADMIN_NAME 和 CHIP_HOLDING_LIMIT。
import { expect, test, type Page } from '@playwright/test'
import { login, PASSWORD } from './helpers'

async function wallet(page: Page) {
  await page.getByTestId('nav-wallet').click()
  await expect(page.getByText('账户余额', { exact: true })).toBeVisible()
}

async function refresh(page: Page) {
  const button = page.getByRole('button', { name: '刷新钱包' })
  await button.click()
  await expect(button).toBeEnabled()
}

async function withdraw(page: Page, amount: number) {
  await page.getByLabel('提现金额', { exact: true }).fill(String(amount))
  const submit = page.getByRole('button', { name: '提交提现申请' })
  await expect(submit).toBeDisabled()
  await page.getByRole('checkbox', { name: /我确认提现/ }).check()
  await submit.click()
  await expect(page.getByTestId('active-withdrawal')).toContainText('等待管理员付款')
}

test('管理员自批、直接发放、提现冻结与扣账、本人确认和拒绝', async ({ browser }) => {
  test.setTimeout(120_000)
  const admin = await browser.newPage()
  const player = await browser.newPage({ viewport: { width: 390, height: 844 } })
  try {
    await login(admin, 'alice')
    await login(player, 'frank')
    await wallet(admin)
    await wallet(player)
    await expect(player.getByLabel('发放对象')).toHaveCount(0)
    const balance = async () => Number((await player.locator('dd').first().innerText()).replace(/,/g, ''))
    const before = await balance()

    await admin.getByTestId('request-chips').click()
    await admin.getByLabel('申请数额').fill('11')
    await admin.getByLabel('申请数额').press('Enter')
    await admin.locator('[data-chip-request="alice"] [data-approve]').click()
    await expect(admin.getByTestId('my-chip-request')).toHaveCount(0)

    const players = admin.getByRole('combobox', { name: '发放对象' })
    await expect(players.locator('option', { hasText: 'alice' })).toHaveCount(0)
    const uid = await players.locator('option', { hasText: 'frank' }).getAttribute('value')
    await players.selectOption(uid!)
    await admin.getByLabel('发放数额').fill('32')
    await expect(admin.getByRole('button', { name: '确认发放' })).toBeDisabled()
    await admin.getByLabel('发放原因').fill('测试补发')
    await admin.getByRole('checkbox', { name: /确认给 frank/ }).check()
    await admin.getByRole('button', { name: '确认发放' }).click()
    await expect(admin.getByRole('status')).toContainText('发放单')
    await expect.poll(async () => { await refresh(player); return balance() }).toBe(before + 32)
    await expect(player.locator('[data-wallet-kind=direct_grant]').first()).toContainText('+32')
    await admin.getByTestId('chip-ledger-open').click()
    await expect(admin.locator('[data-ledger-row="frank:32"]').first()).toContainText('测试补发')
    await admin.getByLabel('关闭账本').click()

    await withdraw(player, 21)
    expect(await balance()).toBe(before + 32)
    await player.getByTestId('nav-lobby').click()
    await expect(player.getByText(/提现期间暂停入桌/)).toBeVisible()
    await expect(player.locator('[data-lobby-seat]').first()).toBeDisabled()
    await expect(player.getByTestId('request-chips')).toHaveCount(0)
    await refresh(admin)
    const row = admin.locator(`[data-withdrawal="${uid}"]`)
    await row.getByRole('button', { name: '已线下付款' }).click()
    await row.getByLabel('线下凭证编号').fill('test-' + Date.now())
    await row.getByRole('button', { name: '确认已付款并扣款' }).click()
    await expect(row).toContainText('等待玩家确认')
    await wallet(player)
    expect(await balance()).toBe(before + 11)
    await expect(player.locator('[data-wallet-kind=withdrawal]').first()).toContainText('-21')
    const confirm = player.getByRole('button', { name: '确认到账', exact: true })
    await expect(confirm).toBeDisabled()
    await player.getByLabel('我已实际收到这笔款项').check()
    await confirm.click()
    await expect(player.getByTestId('active-withdrawal')).toHaveCount(0)
    await expect(player.getByTestId('request-chips')).toBeVisible()

    await withdraw(player, 12)
    await refresh(admin)
    await row.getByRole('button', { name: '拒绝提现' }).click()
    await row.getByLabel('拒绝原因').fill('请核实金额')
    await row.getByRole('button', { name: '确认拒绝' }).click()
    await expect(row).toHaveCount(0)
    await refresh(player)
    await expect(player.getByText(/请核实金额/)).toBeVisible()
    expect(await balance()).toBe(before + 11)
    await player.getByTestId('nav-lobby').click()
    await expect(player.locator('[data-lobby-seat]').first()).toBeEnabled()
  } finally {
    await admin.close()
    await player.close()
  }
})

test('新密码长度与字母数字限制在本地生效', async ({ page }) => {
  await login(page, 'frank')
  await page.getByTestId('profile-card').click()
  let posts = 0
  page.on('request', (req) => { if (req.url().endsWith('/user/password')) ++posts })
  await page.getByLabel('旧密码').fill(PASSWORD)
  for (const value of ['abc12345', 'a'.repeat(64) + '8', '123456789', 'abcdefghij']) {
    await page.getByLabel('新密码').fill(value)
    await page.getByRole('button', { name: '保存密码' }).click()
    await expect(page.getByText(/新密码需为 9/)).toHaveCount(2)
  }
  expect(posts).toBe(0)
})
