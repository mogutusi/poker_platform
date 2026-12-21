# 0116 · 加筹码改成申请制、只开一张桌、亮牌 / 盖牌

## 加筹码申请(取代 0115 的「管理员直接加」)
- 玩家 `RequestChips(amount)` 开一张申请(在别处付了钱)。一人同时一张(`CHIP_REQUEST_PENDING`),可 `CancelChipRequest` 撤回。
- 管理员(`ADMIN_NICKNAMES`)只有两颗按钮:`ResolveChipRequest(request_id, approve)`。身份在 shell 收端校验,非管理员 `NOT_ADMIN`。
- 批准 → 0115 的加法:在座不在手 → 立刻上桌;在手 → 手尾上桌(不算赢的);没坐下 → 进账户。照旧记 `chipgrant` 账、广播 `ChipsAdded`。
- 广播 `ChipRequestOpened` / `ChipRequestClosed(outcome=approved|rejected|cancelled)`;快照带 `chip_requests`。
- 申请只在内存里(随房间):后端重启或申请人离开房间就作废(离开时广播 cancelled)。钱是线下给的,以批准那一刻为准。
- 申请额上限同 0115(1,000,000,shell 防护)。

## 只开一张桌
- `ONLY_ROOM=dev`(poker.env.example):`join_room` 别的房名回 `TABLE_CLOSED`,不建房。留空 = 任意房名。
- 大厅去掉房名输入框和房间页签,只有「进入牌桌」。前端桌名 `TABLE_ROOM`(`NEXT_PUBLIC_TABLE`,默认 dev)。
- 浏览器测试各开各的房做隔离:跑 e2e 时后端要 `ONLY_ROOM=`(留空)。pytest 的 conftest 已自动放开。

## 亮牌 / 盖牌
- 摊牌:有人全下 → 全部翻开;否则**只亮赢家**,输家自动盖牌。`HandShowDown.reveals` 只含亮出来的人。
- 手牌结束到下一手开始之间,上一手发到牌的人(弃了牌的也行)可以 `ShowCards(cards)`:`[0]` 左、`[1]` 右、`[0,1]` 全亮;不发就是盖牌。广播 `CardsShown(left, right)`,没亮的那张为 null。
- 7-2 领奖照旧亮牌(记作「亮了」,不再记作「打到摊牌」)。
- 记录:`showed` 仍是「打到了摊牌」(统计 WTSD / 摊牌盈亏不变);别人看得到的牌另记 `handshown` 表(`AsKd` / `As??` / `??Kd`,迁移 f6d4c9e3a523,启动时也会自动建)。手牌历史按它给牌,只亮一张时另一张为 null;更早的手沿用旧口径。
