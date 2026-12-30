// 历史页有真实记录 + 改密真执行(0081·C)。
//
// 为什么单开一个 spec:hub.spec 里那条历史页用例「空态或列表都算过」,空态永远绿。这里补的是真正会失败的那部分。
//
// 账号:eve,**全程不进房**。所以不会踩「局中离房要等手牌打完、下一个用例进不去房」
// 那个坑(0089 的教训),也不给后面的用例留残局。
//
// 前置:后端在跑(见 service/docs/dev.md)。

import { expect, test, type Page } from '@playwright/test'
import { PASSWORD, expectEncryptedDevice, login, savedDevice } from './helpers'

test.describe('数据页的手牌记录(有真实记录时)', () => {
  test('最近手牌一行能点开成整手:底池、公共牌、各家盈亏', async ({ page }) => {
    // eve 是 AI 对手用的 dev 账号之一,跑过冒烟 / AI 用例之后她名下就有手牌。全新库上她一手没打过,
    // 那就只能验空态,并在这里说清楚(而不是悄悄绿掉)。
    await login(page, 'eve')
    // **必须点进去,不能 page.goto**:会话只在内存里(transport/session.ts),整页加载会把它清掉。
    await page.getByTestId('nav-stats').click()

    const empty = page.getByText('还没有打过牌')
    const rows = page.getByTestId('history-row')
    await expect(empty.or(rows.first())).toBeVisible({ timeout: 15_000 })
    if (await empty.count()) {
      test.info().annotations.push({ type: 'note', description: 'eve 还没有手牌记录(全新库),只验了空态' })
      return
    }
    // 统计格子和热力图都在
    await expect(page.locator('[data-stat="VPIP"]')).toBeVisible()
    await expect(page.getByTestId('hand-heatmap')).toBeVisible()

    await rows.first().click()
    const pot = page.getByText(/底池/).first()
    await expect(pot).toBeVisible({ timeout: 10_000 })
    await expect(pot.locator('..')).toContainText(/\d/)  // 真实数字,不是空壳
    await expect(page.getByTestId('hand-player').first()).toBeVisible()
  })
})

test.describe('设置页(改密码真执行)', () => {
  test('改密成功后本机用新密码登录，旧设备用旧密码解锁一次后自动更新', async ({ page, browser }) => {
    test.setTimeout(90_000)
    // 仅用于独立浏览器测试库，使用单独的演示账号，不改其它用例的凭据。
    await login(page, 'smoke3')
    const original = await expectEncryptedDevice(page, 'smoke3')
    // 另一台设备停留在改密前的状态。只复制测试浏览器存储到独立上下文，不落盘。
    const oldStorage = await page.context().storageState()
    await page.getByTestId('profile-card').click()  // 同上:点进去,不 goto

    await page.getByLabel('旧密码').fill(PASSWORD)
    await page.getByLabel('新密码').fill(PASSWORD)
    await page.getByRole('button', { name: '保存密码' }).click()
    await expect(page.getByText(/请选择更难猜的新密码/)).toBeVisible()
    expect(await savedDevice(page, 'smoke3')).toBe(original)
    const password = 'Browser-test-' + Date.now()
    await page.getByLabel('新密码').fill(password)
    await page.getByRole('button', { name: '保存密码' }).click()

    await expect(page.getByText(/密码已更新/)).toBeVisible({ timeout: 10_000 })
    // 0097 起改密会吊销别处会话,成功文案必须如实说出来——否则对面被踢回登录页时对不上因果。
    // 断言落在**成功提示**那条上(表单上方的静态说明里也有「其它设备」,故不能裸匹配)。
    await expect(page.getByText(/密码已更新。你在其它设备上的登录已被退出/)).toBeVisible()
    expect(await expectEncryptedDevice(page, 'smoke3', password)).not.toBe(original)

    const enterCurrentPassword = async (device: Page) => {
      await device.goto('/')
      await device.locator('#username').fill('smoke3')
      await expect(device.locator('#kuser')).toHaveCount(0)
      await device.locator('#password').fill(password)
      await device.locator('button[type="submit"]').click()
    }
    await enterCurrentPassword(page)
    await expect(page).toHaveURL(/\/lobby/, { timeout: 15_000 })

    const other = await browser.newPage({ storageState: oldStorage })
    try {
      let loginRequests = 0
      other.on('request', req => {
        if (req.method() === 'POST' && req.url().endsWith('/user/login')) loginRequests++
      })
      await enterCurrentPassword(other)
      await expect(other.locator('form [role="alert"]')).toContainText('无法解锁本机密钥')
      expect(loginRequests).toBe(0)
      expect(await savedDevice(other, 'smoke3')).toBe(original)
      await other.locator('#toggle-unlock-password').click()
      await other.locator('#unlock-password').fill(PASSWORD)
      await other.locator('button[type="submit"]').click()
      await expect(other).toHaveURL(/\/lobby/, { timeout: 15_000 })
      expect(loginRequests).toBe(1)
      expect(await expectEncryptedDevice(other, 'smoke3', password)).not.toBe(original)
      await enterCurrentPassword(other)
      await expect(other).toHaveURL(/\/lobby/, { timeout: 15_000 })
    } finally {
      await other.close()
    }
  })
})
