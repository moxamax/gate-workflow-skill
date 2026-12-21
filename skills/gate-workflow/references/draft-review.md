# Issue 草稿審查

草擬者依 [draft-issue.md](draft-issue.md) 第 5 步，把 issue 草稿交給另一種 agent 審查時讀本檔。
要不要審查、誰能審查、何時停止，以該步為準。

## 交給審查者的資料

只給以下五項，不附草擬時的討論過程：

1. 草稿：寫成 repo 外的暫存檔（或經 stdin 傳入），不寫進 repo。
2. repo 絕對路徑。
3. 下節的三個視角。
4. 草擬時最沒把握、要它查證的具體疑點（若有）。
5. 最新一次 `lint_body` 的結果（見 [draft-issue.md](draft-issue.md) 第 5 步）。

審查以這些為範圍，不要求重做草擬時已做過的實驗。prompt 寫明審查者可以讀 repo 檔案、執行
唯讀檢查，不修改任何檔案；結果逐條列出發現與源頭證據（file:line、指令輸出或文件位置），
某個視角沒有發現時，寫明查了哪些地方。

## 三個視角

- **零決策**：新 session 只靠草稿與 repo 能否完成每個 Gate，不必自行做會改變外部行為的
  設計選擇。
- **可驗證**：每個驗收案例能否從核准的測試邊界觀察，哪些只能由人確認。驗收節奏不是「逐 Gate
  驗收」時，有沒有 Gate 涉及外部操作、資料遷移、安全或核心流程。
- **精簡**：有無多餘的 Gate、可重用的既有代碼、偽裝成縱切的橫切、預做的未來需求、
  超出改動影響的驗證範圍，或各 Gate 小且低風險卻逐 Gate 驗收。

## 啟動審查者

依序選第一個適用的方式：

1. **使用者指定既有 session**：先在其中開新對話（例如 Claude 的 `/clear`、Codex 的 `/new`），
   再送出上節的資料。
2. **Orca 內**：依 `$orchestration` 的即時指引，以審查者的 agent 類型開 worker；Task spec
   就是上節的資料。結束回合等它回報。
3. **其他環境**：用該 agent 的 CLI 開一次性 session，工作目錄設為 repo 根目錄：

   ```sh
   codex exec -s read-only -C "<repo 絕對路徑>" - < "<prompt 檔>"
   agy --mode plan --sandbox --settings "<設定檔>" -p "$(cat "<prompt 檔>")"   # Antigravity；設定檔見下文；-p 放最後；在 repo 根目錄執行
   gemini -p "$(cat "<prompt 檔>")"                          # 在 repo 根目錄執行
   claude -p --permission-mode plan "$(cat "<prompt 檔>")"   # 在 repo 根目錄執行
   ```

   Gemini 不加 `--approval-mode`：非互動時預設拒絕寫檔與 shell 工具；`plan` 模式在非互動
   時可能自動離開並切到 YOLO。

   agy 無人值守（`-p`）時不能詢問權限：要求不在 allow 清單的 shell 指令、讀 repo 外的檔案或讀
   `.git`，任一項都會讓整次審查失敗。用 agy 審查時照下列做：

   - 草稿一律寫成 repo 外的暫存檔。送審前在 repo 外的暫存位置另寫一份一次性設定檔，用
     `--settings` 傳入，審查結束後刪除。`read_file` 填草稿的實際絕對路徑：

     ```json
     {"permissions": {"allow": ["command(grep)", "command(cat)", "command(head)", "command(tail)", "command(wc)", "command(ls)", "read_file(<草稿絕對路徑>)"]}}
     ```

   - `permissions.allow` 只放這六個指令與草稿的 `read_file`。允許的指令可以繞過沙箱執行，所以
     清單只能放無法靠參數寫檔或執行其他程式的指令：git（`git log`、`git show`、`git diff` 有
     `--output=<檔>`）、`sed`（`w`）、`rg`（`--pre`）、`find`（`-exec`、`-delete`）、`python3`
     都不放。
   - 這份設定檔用來擋寫檔與清單外的指令，不限制讀取範圍：`cat`、`ls` 繞過沙箱時仍可讀 repo 外
     的檔案。不要宣稱它能擋讀取。
   - `--settings` 只在這次執行有效、不寫回，而且會取代全域的 allow 清單，不是合併。
   - agy 審查者不能跑 git，也不能讀 `.git`。疑點需要歷史 commit 或 Git 狀態時，草擬者先把相關
     輸出摘要附在疑點裡，或請使用者改選能唯讀執行 git 的審查者。
   - prompt 列出允許的指令，請審查者只用這些指令和讀檔工具，不讀 `.git` 和草稿以外的 repo 外
     檔案，不跑 git。
   - 送審前的短 prompt 可用性檢查也帶同一份 `--settings`。
   - agy 結束時 stdout 是空的、stderr 有 `no output produced … auto-denied` 那一行，即使 exit
     code 是 0，也算審查未完成，依本節最後一段處理：同一審查者重派一次，仍未完成就照「無法取得」
     處理。

   不論哪一種 CLI，都先用一則短 prompt 確認可用；未登入、缺少 CLI 或逾時都算無法取得。

回覆看得出沒讀到 repo（例如只給一般建議、沒有任何源頭位置），視為審查未完成：同一審查者
重派一次，仍未完成就照「無法取得」處理。附查核範圍的「沒有發現」是有效結論。

## 複審

修正後若再送審，複審只給上一輪採納的發現、對應的修改與修正後的草稿，請審查者確認那些發現
是否已處理、修改有沒有帶進新問題，不重新全查；未採納的發現不送複審，連同反證交給使用者。
因使用者改變需求方向而重寫的草稿照首次審查處理。
