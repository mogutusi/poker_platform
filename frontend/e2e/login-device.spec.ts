// 只使用浏览器测试环境的演示账号。不会进房或改动账号凭据。
import { expect, test, type Page } from '@playwright/test'
import { K_USER, PASSWORD, login } from './helpers'

const submit = (page: Page) => page.locator('button[type="submit"]')
const savedKey = (page: Page, name: string) =>
  page.evaluate(n => window.localStorage.getItem('poker.k_user.v2:' + n), name)

test('登录自动记住密钥，退出保留，换账号隔离，输错新密钥不覆盖', async ({ page }) => {
  test.setTimeout(60_000)
  await login(page, 'smoke1')
  expect(await savedKey(page, 'smoke1')).toBe(K_USER)
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain(PASSWORD)
  await page.getByRole('button', { name: '退出登录' }).click()
  await expect(page).toHaveURL('/')
  await page.reload()
  await page.locator('#username').fill('smoke1')
  await expect(page.getByText('已记住此账号的密钥')).toBeVisible()
  await expect(page.locator('#password')).toHaveValue('')
  await page.locator('#username').fill('smoke2')
  await expect(page.locator('#kuser')).toHaveValue('')
  await page.locator('#username').fill('smoke1')
  await page.getByRole('button', { name: /换一把/ }).click()
  await page.locator('#kuser').fill('bb'.repeat(16))
  await page.locator('#password').fill(PASSWORD)
  await submit(page).click()
  await expect(page.getByText(/账号、密码或密钥不对/)).toBeVisible()
  expect(await savedKey(page, 'smoke1')).toBe(K_USER)
  await page.reload()
  await page.locator('#username').fill('smoke1')
  await page.locator('#password').fill(PASSWORD)
  await submit(page).click()
  await expect(page).toHaveURL(/\/lobby/, { timeout: 15_000 })
  await page.getByRole('button', { name: '退出登录' }).click()
  await page.locator('#username').fill('smoke1')
  await page.getByRole('button', { name: '忘记此设备' }).click()
  await expect(page.locator('#kuser')).toHaveValue('')
  expect(await savedKey(page, 'smoke1')).toBeNull()
})

test('旧版缓存成功登录后迁到对应账号', async ({ page }) => {
  await page.goto('/')
  await page.evaluate(key => localStorage.setItem('poker.k_user', key), K_USER)
  await page.reload()
  await page.locator('#username').fill('smoke2')
  await page.getByRole('button', { name: '使用本机原有密钥' }).click()
  await page.locator('#password').fill(PASSWORD)
  await submit(page).click()
  await expect(page).toHaveURL(/\/lobby/, { timeout: 15_000 })
  expect(await savedKey(page, 'smoke2')).toBe(K_USER)
  expect(await page.evaluate(() => localStorage.getItem('poker.k_user'))).toBeNull()
})

test('429 按 Retry-After 倒计时，期间不保存提交的密钥', async ({ page }) => {
  await page.route('**/user/login', route => route.fulfill({
    status: 429,
    headers: { 'Retry-After': '3', 'Access-Control-Allow-Origin': '*', 'Access-Control-Expose-Headers': 'Retry-After' },
    json: { detail: 'login busy' },
  }))
  await page.goto('/')
  await page.locator('#username').fill('smoke1')
  await page.locator('#password').fill(PASSWORD)
  await page.locator('#kuser').fill(K_USER)
  await submit(page).click()
  await expect(page.getByText(/3 秒后重试/)).toBeVisible()
  await expect(submit(page)).toBeDisabled()
  expect(await savedKey(page, 'smoke1')).toBeNull()
  await page.locator('#username').fill('smoke2')
  await expect(submit(page)).toBeEnabled()
  await page.locator('#username').fill('smoke1')
  await expect(submit(page)).toBeDisabled()
  await expect(submit(page)).toBeEnabled({ timeout: 5_000 })
})
