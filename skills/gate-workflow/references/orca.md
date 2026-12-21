# Orca 環境的 Gate 操作

terminal 在 Orca 內時，Agent A 與排程者依本檔完成 runtime 核對、issue worktree 解析、
Agent B 與 issue session 的啟動，以及收尾時移除 issue worktree。其餘規則仍依 [SKILL.md](../SKILL.md)。

## 核對 Orca runtime

若 terminal 本身已在 Orca 內，但第一次 `orca status`／RPC 回報 `not_running`、
`stale_bootstrap` 或 `runtime_unavailable`，先把它視為執行環境權限或連線未通，不足以證明
Orca 沒開。依目前 sandbox／GUI 規則，以可連到桌面 runtime 的權限重跑同一個已選定的 Orca
CLI；只有這次核對仍確認沒開，才依 `$orca-cli` 指引啟動 Orca。啟動後也用相同權限再確認；
仍連不上時，回報試過的指令與錯誤訊息，請使用者檢查 Orca 後停止，不改用非 Orca 的機制。
核對完成前不要求使用者手動開啟或重開 Orca，也不改用另一個 Orca executable。

## 開始 Gate：解析 issue worktree

建立或沿用 worktree 後必須完成以下動作，才算開始 Gate：

1. 使用 `$orca-cli` 的即時指引，以專案規定的 branch 與路徑建立或解析 Orca 管理的
   issue worktree，取得其完整 id 與絕對路徑。當 Orca 的建立介面無法同時滿足專案指定的
   branch 與路徑時，先依專案命名規則以 `git worktree add` 建立，再讓 Orca 以 branch 或
   絕對路徑解析它；這是同一次自動流程，不另外請使用者操作。
2. 開始開發前，以該絕對路徑核對 Git worktree 根目錄與 branch，確認與 Orca 解析的
   issue worktree 一致。

## 派送 Agent B

開發交接完成後，依 `$orchestration` 的即時指引啟動一個 worker 擔任 Agent B：agent 是使用者
指定的類型；worktree 是開發時核對的 issue worktree，以完整 id／絕對路徑明確指定，不以原
session 的 `active`／`current` 推測；spec 是 [開發流程](development.md)「交接」第 5 步的一句話 prompt。使用者指定
既有 terminal 時，先依[共用測試資源](resources.md)取得 reviewer 名額，核對它屬於該 issue worktree，依 `$orca-cli` 的即時指引在其中開新對話，
再以該 terminal 啟動。

啟動回執顯示 worker 已就緒，才算派送成功；接著結束回合等 `worker_done`。回執顯示失敗或
狀態不明時，依即時指引處理，不自行重送。要看 B 的進度時用即時指引的 orchestration 指令，
B 的 terminal 留給 B。指定的既有 terminal 無法使用時（例如已被使用者接管），回報後停止並
請使用者重新指定 Agent B；上層是調度者時改依 [queue.md](queue.md)「需要使用者決定時」`ask` 上層。

`worker_done` 的 outcome 為 `succeeded` 只表示審查工作完成，不等於 Gate PASS；結論從訊息
主旨或內文讀取。不得用非 Orca 的協作工具冒充 Orca orchestration。

## 開 issue session

依 [queue.md](queue.md) 排程（含確認並派工的單張）時，排程者先依上文「核對 Orca runtime」，
每張按 [confirm.md](confirm.md) 取得當次新登記才送出。再依
`$orchestration` 的即時指引為目前這一張啟動一個 worker：agent 是排程者自己的類型，
worktree 用排程者所在的主要 worktree（issue worktree 由 issue session 依上文建立），
spec 是 queue.md 的一句話 prompt。每張都把就緒回執綁回原嘗試。worker 使用 Orca 前言的完整 Dispatch ID（含 ctx_，不加前綴）。
回執不明或失敗時照即時指引查原工作，不自行重派。就緒後依 queue 派完本輪就緒單再結束回合，等 `worker_done`。

issue session 自己也是 worker，照上文派送 Agent B；它的回報寫在 `worker_done` 內文。
outcome 為 `succeeded` 只表示它已停下來回報，結果從內文讀取。要把使用者的決定送回
同一個 issue session 時，用即時指引的 `send` 指向該 dispatch。

## 收尾：移除 issue worktree

delivery.md 的「移除 worktree」遇到 Orca 管理的 issue worktree 時，依 `$orca-cli` 的即時
指引，用 Orca 移除，讓 Orca 一併移除工作區紀錄與其中的 session，側邊欄不留下舊項目。以
開始 Gate 時記錄的完整 id 明確指定（例如 `orca worktree rm --worktree "id:<完整 id>" --json`），
不用 `current`／`active`，不加 `--force`。移除後以 `orca worktree list --json` 與
`git worktree list` 確認兩邊都已不在。Orca 移除失敗時保留現況並回報錯誤，不改用
`git worktree remove` 繞過。本機 issue branch 仍依 delivery.md 另行安全刪除。
