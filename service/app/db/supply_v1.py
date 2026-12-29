"""57d30a86bd32 的历史基线。已发布的迁移依赖这份 SQL，后续变更请保留此版本。"""

# 旧版并非从第一笔积分就有钱包流水。每人的第一条前值作为期初，无流水才取当前值。
# 全部游标使用同一条 SQL 的快照，积分相加之前先提升到 BIGINT。
HISTORY = """
WITH history AS (
    SELECT uid, kind, points_before, table_before, points, table_points,
           CAST(points AS BIGINT) - points_before + table_points - table_before AS delta,
           LAG(points) OVER w AS previous_points,
           LAG(table_points) OVER w AS previous_table,
           LEAD(id) OVER w AS next_id
    FROM walletentry
    WINDOW w AS (PARTITION BY uid ORDER BY id)
), movement AS (
    SELECT COALESCE(SUM(CASE WHEN kind IN ('initial_credit','grant','direct_grant') THEN delta ELSE 0 END), 0) AS issued,
           COALESCE(SUM(CASE WHEN kind = 'withdrawal' THEN -delta ELSE 0 END), 0) AS withdrawn,
           COUNT(CASE WHEN previous_points <> points_before OR previous_table <> table_before
                        OR points < 0 OR table_points < 0 OR points_before < 0 OR table_before < 0
                        OR (kind IN ('initial_credit','grant','direct_grant') AND delta <= 0)
                        OR (kind = 'withdrawal' AND delta >= 0)
                      THEN 1 END) AS broken
    FROM history
), balances AS (
    SELECT COALESCE(SUM(CAST(COALESCE(first_entry.points_before, u.points) AS BIGINT)
                          + COALESCE(first_entry.table_before, t.points, 0)), 0) AS opening,
           COALESCE(SUM(CAST(u.points AS BIGINT) + COALESCE(t.points, 0)), 0) AS actual,
           COUNT(CASE WHEN u.points < 0 OR t.points < 0 OR last_entry.points <> u.points
                        OR last_entry.table_points <> COALESCE(t.points, 0) THEN 1 END) AS mismatched
    FROM "user" u
    LEFT JOIN tablebalance t ON t.uid = u.id
    LEFT JOIN history first_entry ON first_entry.uid = u.id AND first_entry.previous_points IS NULL
    LEFT JOIN history last_entry ON last_entry.uid = u.id AND last_entry.next_id IS NULL
), audit AS (
    SELECT opening, issued, withdrawn,
           CASE WHEN broken > 0 THEN 'wallet_history_mismatch'
                WHEN mismatched > 0 THEN 'wallet_balance_mismatch'
                WHEN opening + issued - withdrawn <> actual THEN 'supply_mismatch' END AS issue
    FROM movement CROSS JOIN balances
)
"""

INITIALIZE = HISTORY + """
INSERT INTO chipsupply (id, opening, issued, withdrawn, legacy, baseline_at, frozen_at, frozen_reason)
SELECT 1, opening, issued, withdrawn, opening <> 0, CURRENT_TIMESTAMP,
       CASE WHEN issue IS NOT NULL THEN CURRENT_TIMESTAMP END, issue
FROM audit WHERE NOT EXISTS (SELECT 1 FROM chipsupply)
"""
