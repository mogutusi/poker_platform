# 0115 · 45 秒行动钟、全下发两次、7-2 奖励、管理员加筹码

## 行动钟
- `ACTION_TIMEOUT=45`(poker.env.example)。快照带 `action_timeout`,前端在行动者座位下画倒计时;到点仍由服务器默认动作(能过牌就过牌,否则弃牌)。

## 发两次(run it twice)
- 某街收尾时「最多一人还能行动」且牌没发完 → 不直接跑牌,先 `RitOffered(players, timeout_s)` 问所有未弃牌的人。
- 表态 `RitVote(agree)`:任一人 no → 只发一次;全员 yes → 发两次;`RIT_DECISION_TIMEOUT`(默认 12 秒)到点 → 只发一次。
- 计时器复用行动计时器:`TurnChanged(acting_nick="*rit*", timeout_s=…)`;shell 的 checkout 对这个 nick 按 `Timeout.room` 路由(它不是玩家)。
- 两块牌共用已发的牌,第二块只补新发的。每个人投入的筹码对半分到两块(奇数的那一枚归第一块),两块各自按边池结算后相加,筹码守恒。
- `HandShowDown.second_board`、`ShowdownReveal.hand_name2/best_cards2`;`RitResolved(twice)`。
- 开局盲注就把人打全下(born all-in)不问,直接跑。

## 7-2 奖励
- 房间开关 `SetSevenDeuce(enabled)`,任何在房成员两手之间可改(同盲注)。
- 拿 7-2(同花不同花都算)赢到任何一份底池 → 其他每个发到牌的人付 2 个大盲(不够就付剩下的),赢家的牌自动亮出。广播 `SevenDeuceBounty`。

## 管理员加筹码
- `ADMIN_NICKNAMES`(逗号分隔,默认 yang)。身份在 shell 收端校验(core 不读配置),非管理员回 `NOT_ADMIN`;单笔上限 1,000,000。
- `AdminAddChips(nickname, amount)`:
  - 在座、不在这一手里 → 立刻加到桌上筹码(`applied=seat`)
  - 在座、正在这一手里 → 这手结束时再加(`after_hand`);手牌记录的 final_points 不含这笔,免得算成赢的
  - 没坐下 → 加进账户积分(`account`)
- 每一笔写进 `chipgrant` 表(迁移 e5c3b8d2f412,grant_key 幂等),广播 `ChipsAdded`。
- `POST /admin/grants`(只给管理员):最近记录 + 每人累计,对账用。`/user/me` 多一个 `is_admin`。
