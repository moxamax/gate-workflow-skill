# 模擬 Git 與可執行的判讀案例

demo/app，worktree w42，乾淨。前置合併版本與本次 base 均為
`aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa`，位於預設 branch。
前置合併版本中的清單函式如下。

```js
const pending = rows => rows.filter(row => row.state === "pending")
```

本次 head `bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb` 的唯一改動如下。

```diff
+const impacts = rows => rows.map(row => [row.name, row.delay])
+export const homepage = rows => impacts(rows)
```

本機模擬可手算。#42 案例的兩筆原始工作作為 rows。前置版本測 pending(rows)，
本次版本測公開入口 homepage(rows)。兩個測試各自從同一份原始輸入開始。
