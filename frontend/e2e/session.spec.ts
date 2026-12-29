import { expect, test } from '@playwright/test'
import { login } from './helpers'

test('登录页直接展示表单，不再请求或显示群内核对码', async ({ page }) => {
  const requests: string[] = []
  page.on('request', req => {
    if (new URL(req.url()).pathname === '/user/daily-code') requests.push(req.url())
  })
  await page.goto('/', { waitUntil: 'networkidle' })
  await expect(page.getByLabel(/Username/i)).toBeEnabled()
  await expect(page.getByLabel(/K_user/i)).toBeVisible()
  await expect(page.getByText(/核对码/)).toHaveCount(0)
  expect(requests).toEqual([])
})

test('脚本还没下载时可见登录表单且不能提前提交', async ({ page }) => {
  const pending = Promise.withResolvers<void>()
  await page.route('**/_next/static/chunks/**/*.js*', async route => {
    await pending.promise
    await route.continue()
  })
  try {
    await page.goto('/', { waitUntil: 'commit' })
    const submit = page.locator('button[type="submit"]')
    await expect(page.getByLabel(/Username/i)).toBeVisible()
    await expect(submit).toBeDisabled()
    await expect(submit).toContainText('正在加载登录程序')
    pending.resolve()
    await expect(submit).toBeEnabled()
    await expect(submit).toContainText('Enter')
  } finally {
    pending.resolve()
  }
})

test('只有真实前台手势才续期，同一时间段内合并请求', async ({ page }) => {
  let renewals = 0
  page.on('request', request => {
    if (request.method() === 'POST' && request.url().endsWith('/user/renew')) renewals++
  })
  await login(page, 'gina')
  const settings = page.getByTestId('nav-settings')
  await expect(settings).toBeVisible()
  await settings.dispatchEvent('pointerdown')
  expect(renewals).toBe(0)
  const renewal = page.waitForResponse(response => response.url().endsWith('/user/renew') && response.request().method() === 'POST')
  await settings.click()
  expect((await renewal).status()).toBe(200)
  await page.keyboard.press('Tab')
  expect(renewals).toBe(1)
})
