// 浏览器用例共用的脚手架:登录、进房入座、推进手牌。
//
// 抽出来的理由与 scripts/smoke-client.mjs 同款(0085):同一套 30 行已经在 4 个 spec 里各抄一份,
// 界面一改就得改四处,漏一处就是一个静默失效的用例。更实在的教训在 `advanceHand` 上——
// 各 spec 自己写的推进循环**先点 Check 再点 Call**,而按钮并不按规则灰(合法与否由服务器裁定,
// 见 docs/architecture.md 前端不变量 1),于是 heads-up preflop 里小盲那一下 Check 必被
// ILLEGAL_ACTION 拒,循环空转到 ACTION_TIMEOUT 才靠「超时自动弃牌」收场——用例照样绿,
// 但它自称验过的摊牌一次都没走到(0087 实测)。推进逻辑只留这一份,并且**认服务器的拒绝**。

import { expect, type Page } from '@playwright/test'

/** dev 种子凭据,仅限本地(见 service/app/poker.env.example)。 */
export const K_USER = '00112233445566778899aabbccddeeff'
export const PASSWORD = 'devpass123'

export function savedDevice(page: Page, name: string) {
  return page.evaluate(n => localStorage.getItem('poker.k_user.v3:' + n), name)
}

/** 同时检查遗留明文和改密期间的临时记录，防止另存一份明文。 */
export async function expectEncryptedDevice(page: Page, name: string, ...additionalPasswords: string[]) {
  const record = await savedDevice(page, name)
  if (!record) throw new Error('登录后没有找到加密的本机密钥')
  const hex16 = expect.stringMatching(/^[a-f\d]{32}$/)
  expect(JSON.parse(record)).toEqual({
    version: 3,
    active: { salt: hex16, nonce: expect.stringMatching(/^[a-f\d]{24}$/), ciphertext: hex16, tag: hex16 },
  })
  const stored = await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]))
  for (const secret of [K_USER, PASSWORD, ...additionalPasswords]) expect(stored).not.toContain(secret)
  return record
}

/** 正面朝上的牌，包括对手亮出的点数和花色。牌背不带此标记。 */
export const FACE_UP_CARD = '[data-card-face]'

export async function login(page: Page, user: string): Promise<void> {
  await page.goto('/')
  await page.getByLabel(/Username/i).fill(user)
  await page.getByLabel(/Password/i).fill(PASSWORD)
  await page.getByLabel(/K_user/i).fill(K_USER)
  await page.locator('button[type="submit"]').click()
  await expect(page).toHaveURL(/\/lobby/, { timeout: 15_000 })
}

/**
 * 直接打开某一桌。只开一张桌之后(0116)大厅没有房名输入框了,用例为了互不干扰仍各开各的房:
 * 跑浏览器测试时后端要把 ONLY_ROOM 留空(见 docs/dev.md)。
 */
export async function openTable(page: Page, room: string): Promise<void> {
  // 会话只活在内存里,整页跳转(page.goto)会丢会话回到登录页;所以走 Next 的客户端路由,和大厅里点按钮一样。
  const url = `/game?room=${encodeURIComponent(room)}`
  await page.waitForFunction(() => Boolean((window as unknown as { next?: { router?: unknown } }).next?.router))
  await page.evaluate((u) => (window as unknown as { next: { router: { push: (x: string) => void } } }).next.router.push(u), url)
  await expect(page).toHaveURL(/\/game/, { timeout: 10_000 })
}

/** 登录 → 进房 → 入座 → 买入 → 准备。座位号是界面上的 1 起编号。 */
export async function joinTable(page: Page, user: string, room: string, seat: number): Promise<void> {
  await login(page, user)
  await openTable(page, room)
  await page.locator(`[data-empty-seat="${seat}"]`).click()
  await expect(page.locator('text=/观战中/')).toBeHidden({ timeout: 10_000 })
  await page.getByRole('button', { name: '买入' }).click()
  const ready = page.getByRole('button', { name: /^Ready$/ })
  try {
    await expect(ready).toBeEnabled({ timeout: 10_000 })
  } catch (e) {
    // Ready 一直不可点的头号原因不是界面坏了,是**买入被服务器拒了**——dev 账号的全局积分被
    // 之前的测试轮次输光到买入额以下(BUG-21:积分只出不进,输家单调下滑)。裸抛 expect 超时
    // 的话,失败读起来像入座/买入的界面回归,0106 就为这个查了一圈界面。先看服务器怎么说。
    const err = page.getByTestId('action-error')
    if (await err.isVisible().catch(() => false)) {
      const detail = await err.getAttribute('title')
      throw new Error(
        `joinTable(${user}) 买入被服务器拒绝:${detail}\n` +
          `多半是这个 dev 账号的全局积分低于买入额(BUG-21,见 service/docs/refactor/BUGS.md)。\n` +
          `恢复法:把 dev sqlite 里 user 表的 points 拉回 DEV_START_POINTS(该账号不在房时改 DB 即可,下次进房会重新载入)。`,
      )
    }
    throw e
  }
  await ready.click()
}

/** 某个座位上现在有多少筹码(服务器给的值,经 data-seat-points 暴露)。座位号是界面上的 1 起编号。 */
export async function seatPoints(page: Page, seat: number): Promise<number> {
  const raw = await page.locator(`[data-seat="${seat}"]`).getAttribute('data-seat-points')
  return Number(raw)
}

/**
 * 现在轮到哪一页行动。按钮只在自己回合可用,所以「谁能点谁就是行动者」。
 * 0112 起没注可跟时 Fold 是灰的(只能 Check),有注要跟时 Check 是灰的,所以两个都看:任一可点即是行动者。
 */
export async function whoActs(pages: Page[]): Promise<Page | null> {
  for (const p of pages) {
    for (const name of [/^Fold$/, /^Check$/]) {
      const btn = p.getByRole('button', { name })
      if ((await btn.isVisible().catch(() => false)) && (await btn.isEnabled().catch(() => false))) return p
    }
  }
  return null
}

/** 把界面上挂着的服务器错误提示点掉(它是一个按钮,点一下就消)。没有就什么都不做。 */
export async function dismissError(page: Page): Promise<void> {
  const err = page.getByTestId('action-error')
  if (await err.isVisible().catch(() => false)) {
    await err.click()
    await expect(err).toBeHidden({ timeout: 5_000 })
  }
}

/**
 * 桌面指纹:行动权在不在我这、正面朝上的牌几张、底池多少。用来判断「我点的这一下服务器收了没」。
 *
 * 为什么不能只看「行动权是不是移走了」:heads-up 里同一个人可以连着行动两次——preflop 最后
 * 一下 check 关掉本街,翻牌圈又轮到同一个人(postflop 由非庄先说话)。那时行动权没变,变的是牌。
 */
async function fingerprint(page: Page): Promise<string> {
  // 一次 evaluate 取完,**不用 locator 的 isEnabled/textContent**:那些会自动等元素出现,
  // 而手牌一结束整条行动栏和底池就从 DOM 上消失,于是它们不是「返回没有」而是**一直等到超时**,
  // 指纹永远算不出来,轮询只好判成 pending(0087 在这上面卡过一轮)。
  return page.evaluate((faceUpCard) => {
    // 「轮到我」= Fold / Check / Call 里任一可点(0112 起没注可跟时 Fold 是灰的,有注要跟时 Check 是灰的,
    // 只看 Fold 会把「我 check 了、行动权移走」当成没变化)
    const acts = Array.from(document.querySelectorAll('button')).filter((b) =>
      /^(Fold|Check|Call\b)/.test((b.textContent || '').trim()),
    ) as HTMLButtonElement[]
    return JSON.stringify([
      acts.length ? acts.some((b) => !b.disabled) : null,
      document.querySelectorAll(faceUpCard).length,
      document.querySelector('[data-testid="pot-amount"]')?.textContent ?? null,
    ])
  }, FACE_UP_CARD)
}

/** 主动全下必须经过确认。跟注则只在用尽筹码时出现确认框。 */
export async function goAllIn(page: Page): Promise<void> {
  await page.getByRole('button', { name: 'All-in', exact: true }).click()
  await page.getByTestId('confirm-all-in').click()
}

/**
 * 点一个行动按钮,并**等服务器表态**:要么接受(桌面动了),要么拒绝(界面弹出 ErrorCode 提示)。
 * 返回哪一种。
 *
 * 必须等到表态才能返回:早期的用例点完就往下走,于是「点了但被拒」和「点了且生效」分不出来,
 * 循环空转到 ACTION_TIMEOUT 才由服务器替人默认行动收场,用例照样绿(0087 实测)。
 */
export async function actAndWait(page: Page, name: RegExp): Promise<'accepted' | 'rejected'> {
  const err = page.getByTestId('action-error')
  const before = await fingerprint(page)
  await page.getByRole('button', { name }).click()
  const confirm = page.getByTestId('confirm-all-in')
  if (await confirm.isVisible()) await confirm.click()
  await expect
    .poll(
      async () => {
        if (await err.isVisible().catch(() => false)) return 'rejected'
        // 点击后会先禁用按钮，仍要等服务器确认，才能把界面变化当作动作成功。
        if (await page.locator('[data-action-pending]').count()) return 'pending'
        return (await fingerprint(page)) === before ? 'pending' : 'accepted'
      },
      { timeout: 10_000 },
    )
    .not.toBe('pending')
  return (await err.isVisible().catch(() => false)) ? 'rejected' : 'accepted'
}

/**
 * 让 page 走一步「不加注地跟上」:能 Check 就 Check,服务器拒了(或 Check 是灰的)再 Call。
 *
 * 0112 起行动面板会把显然不可用的按钮置灰(有注要跟时 Check 是灰的),灰按钮点不了,所以先看它是否可点。
 * 合法与否最终仍以服务器的回答为准:两个都被拒就直接抛——那说明用例的假设错了,应当红,不该继续空转。
 */
export async function checkOrCall(page: Page): Promise<void> {
  await dismissError(page)
  const check = page.getByRole('button', { name: /^Check$/ })
  if ((await check.isEnabled().catch(() => false)) && (await actAndWait(page, /^Check$/)) === 'accepted') return
  await dismissError(page)
  if ((await actAndWait(page, /^Call/)) === 'rejected') {
    const detail = await page.getByTestId('action-error').getAttribute('title')
    throw new Error(`Check 与 Call 都被服务器拒了:${detail}`)
  }
}

/** 一直让别人 check/call,直到轮到 target。返回是否等到了。 */
export async function waitForTurn(target: Page, others: Page[], steps = 6): Promise<boolean> {
  for (let i = 0; i < steps; i++) {
    const actor = await whoActs([target, ...others])
    if (actor === target) return true
    if (actor === null) {
      await target.waitForTimeout(300)
      continue
    }
    await checkOrCall(actor)
  }
  return (await whoActs([target, ...others])) === target
}

/**
 * 一直让能行动的人 check/call,直到 `until` 为真或步数用完。返回是否等到了。
 *
 * 每一步都真的推进了牌局(见 checkOrCall),所以「步数用完」是真的走不动,不是空转。
 */
export async function advanceHand(
  pages: Page[],
  until: () => Promise<boolean>,
  steps = 30,
): Promise<boolean> {
  for (let i = 0; i < steps; i++) {
    if (await until()) return true
    const actor = await whoActs(pages)
    if (actor === null) {
      await pages[0].waitForTimeout(200)
      continue
    }
    await checkOrCall(actor)
  }
  return until()
}

/**
 * 记录本页每一条 ws 的开合与**关闭码**。
 *
 * 为什么要自己包一层:Playwright 的 `page.on('websocket')` 只给「关了」,不给关闭码,而本篇
 * 要断言的恰恰是关闭码(4400 = 服务器判 seq 回退;4401 = 鉴权/会话;1005 = 没带码的普通关闭)。
 * 这是**测试侧**的仪器,包的是浏览器自己的 WebSocket API,不往生产代码里塞测试钩子。
 */
export function installWsProbe(): void {
  const w = window as unknown as {
    WebSocket: typeof WebSocket
    __wsLog: { url: string; closeCode: number | null }[]
    __wsSockets: WebSocket[]
  }
  w.__wsLog = []
  w.__wsSockets = []
  const Native = w.WebSocket
  class Probed extends Native {
    constructor(url: string | URL, protocols?: string | string[]) {
      super(url, protocols)
      const entry = { url: String(url), closeCode: null as number | null }
      w.__wsLog.push(entry)
      w.__wsSockets.push(this)
      this.addEventListener('close', (ev) => {
        entry.closeCode = (ev as CloseEvent).code
      })
    }
  }
  w.WebSocket = Probed as unknown as typeof WebSocket
}

/**
 * 只看牌局那条 ws。两处噪声必须滤掉:`next dev` 自己的 HMR ws,以及 React 严格模式下
 * 开发期 effect 跑两遍带来的**第一条随即被关掉的连接**——所以这里数的是「累计开过几条」,
 * 断言一律用**增量**,不用绝对值。
 */
export async function gameSockets(page: Page): Promise<{ url: string; closeCode: number | null }[]> {
  const log = await page.evaluate(
    () => (window as unknown as { __wsLog?: { url: string; closeCode: number | null }[] }).__wsLog ?? [],
  )
  return log.filter((s) => s.url.includes('/ws?sid='))
}

/**
 * 把牌局那条 ws 从**客户端**掐掉,模拟掉线;返回掐之前已经开过几条(用来判断重连真的发生了)。
 *
 * 不用 `context.setOffline(true)`:实测它只挡新请求,**已建立的 WebSocket 照常活着**
 * (2026-08-24 在 chromium 上验过,断线横幅根本不出现)。所以改成直接关那条 socket ——
 * 前端看到的是「不是我要求的关闭」,与真掉线走同一条重连分支(见 transport/ws.ts onclose)。
 */
export async function dropGameSocket(page: Page): Promise<number> {
  const before = (await gameSockets(page)).length
  await page.evaluate(() => {
    const list = (window as unknown as { __wsSockets: WebSocket[] }).__wsSockets
    for (const s of list) {
      if (s.url.includes('/ws?sid=') && s.readyState === WebSocket.OPEN) s.close()
    }
  })
  return before
}
