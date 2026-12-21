# 0117 · 大厅也能申请 / 批筹码、两手之间倒计时、单挑中途亮牌、下注比例、中文牌型

## 加筹码申请搬进库里(取代 0116 的「随房间、只在内存」)
- `chiprequest` 表(迁移 a7e5d0f4b634;启动时也会自动建):pending → approved / rejected / cancelled,只走一次。重启不丢。
- REST(加密信封):`/chips/request {amount}`(一人一张,409)· `/chips/cancel` · `/chips/mine`;
  管理员:`/admin/requests`(待批列表)· `/admin/resolve {id, approve}`(`UPDATE … WHERE status='pending'`,并发只有一个生效,另一个 409)。
- 批准 → 投系统命令 `GrantChips` 进 GameLoop(checkout 按申请人所在的房路由):
  - 人在桌上:0115 的规则(上桌 / 手尾上桌 / 进账户),记账幂等键 `req:<id>`;
  - 不在任何桌(大厅 / 离线):`ChipGrantWrite(credit=True)`,落库时和记账同一个事务 `points += amount`,同一张申请只加一次。
    离桌时的积分快照(状态写)在同一事务里先落,不会把加上的覆盖掉;进房的载入屏障保证先落库再读。
- 推送:`ChipRequestOpened` / `ChipRequestClosed` 私发给申请人和在线管理员(大厅的 ws 也收);界面每 20 秒补拉一次。
- 大厅:积分卡下有「申请筹码」;管理员还有「筹码账本」和待批申请列表(批准 / 拒绝)。

## 两手之间的倒计时
- `NEXT_HAND_DELAY=15`:每手结束,能打的人(坐着、有筹码、没坐出 / 没掉线)≥ 2 就开始倒计时;到点自动准备、开下一手。
- `NextHandVote`(「下一手」):能打的人全点了就立刻开。倒计时中点 Start Game 也算一票。
- `ExtendNextHand`(「+10 秒」,`NEXT_HAND_EXTEND`):坐着的人谁都能点。
- 剩余时间只有 shell 知道:core 产 `NextHandTimer` 事件,dispatch 排 / 加 / 撤 Timer 并广播 `NextHandCountdown(remaining_ms, votes, eligible)`;到点 Timer 投 `NextHandDue(token)`。
- 名单变了(批了筹码、买入、坐出 / 回来、走了、掉线)就重新判断:不够两人收起;打过一手后又够两人(比如筹码刚批下来)自动开始。
- 房间设置「自动开下一手」(`SetAutoNext`,默认开):关掉回到各自 Ready + Start。
- 前端去掉了原来客户端的 5 秒自动开局和「自动下一手」勾选,改成「暂离 / 回来」(坐出)。AI 收到倒计时会点「下一手」。

## 单挑中途亮牌
- 手牌进行中只剩两个人时,还在局的人可以 `ShowCards` 亮一张或两张;亮了就一直亮着,记进手牌历史。

## 其他
- 下注比例按钮:Min / 33% / 50% / 75% / 100% / 150%(底池按跟注后算)。
- 牌型中文:A高、一对9、两对 K和9、三条A、十高顺子、Q高同花、葫芦 A带K、四条6、5高同花顺、皇家同花顺(前端翻译服务器的英文名)。
