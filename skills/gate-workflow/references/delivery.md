# 交付與結案

最終整合 PASS 紀錄完成後，Agent A 依本檔交付。版本核對、證據紀錄與補驗沿用
[SKILL.md](../SKILL.md) 第 4 節。

依專案規則與 issue 選定交付模式；未指定時預設「直接合併」。最終整合 PASS、必要文件與
證據備妥後，直接依所選模式收尾：開始或續作該 issue 即已授權該模式的收尾步驟
（SKILL.md 第 2 節），不另問使用者是否結案。只有下列情況在收尾開始前（合併或 push issue
branch 之前）停止，一次列明具體動作及已知 CI／部署效果請使用者決定：

- 專案規則要求另由指定的決定者核准，而該核准尚未取得。只寫「push 要等使用者明確要求」
  的規則已由開始 issue 滿足（SKILL.md 第 2 節），不屬此項。
- 使用者說過這張 issue 先不要收尾，或合併、push 要等他。
- push 會觸發 issue 與專案規則都沒寫到的部署（例如正式環境）。專案規則或 issue 已寫明 push
  後會自動部署的環境（例如 staging）算已授權，不因此停止。

兩種模式都依[公開前檢查](privacy.md)處理。每次由 `privacy.py push` 檢查並送出。
預設查完整歷史和遠端紀錄。專案已啟用差異檢查時，紀錄回傳的基準 SHA 及檢查範圍。
直接合併時用合併結果，PR 模式用受驗 head。
PR、結案與留言同樣核對實際送出的內容。遇到攔阻先保留 issue、branch 和 worktree。

兩種模式都先核對受驗 worktree 乾淨、head 等於最終受驗 SHA，並取得目標分支最新遠端狀態
（例如 fetch 後核對 SHA），不能只憑舊的 remote-tracking ref。將最新目標與最終驗收記錄
比對；若已變動，先完成影響檢查與適用驗證並保存證據。若需依專案規則同步目標分支、補文件
或修改 issue branch，依 SKILL.md 第 4 節使最終 PASS 失效並交由 B 補驗新 head，再更新紀錄。
版本無法確認、驗證受阻或失敗、有衝突時，保留現況並停止交付。

兩種模式共用的清理與結案條件：

- **證據**：移除 issue worktree 前，確認交接與驗收留言引用的證據檔不在其中；在其中的先搬到
  worktree 之外、不進 Git 的位置，另發留言以證據代號標明搬移項目，
  附相對於預設 branch worktree 的新路徑或新代號。更新本機對照表，不重貼舊路徑。
- **人工確認**：issue 內文的「人工確認」checkbox 全部勾選才關閉 issue；內文沒有這組
  checkbox 時，先依測試邊界與驗收紀錄中「只能由人確認」的項目補上。仍有未勾選時，其餘
  收尾照常完成，issue 保持開啟，回報待確認項目；使用者確認後勾選再關閉，或依使用者明確
  要求關閉。
- **合併後驗證**：合併結果與最終受驗 head 內容相同時（`git diff --quiet <最終受驗 SHA>
  <合併結果 SHA>` 成功，例如目標分支在最終 PASS 後沒動），這項核對就是合併後驗證，記入
  issue，不重跑測試；內容不同時，在合併後的預設 branch 執行適用驗證。
- **移除 worktree**：從預設 branch worktree 操作，不在要移除的 worktree 內執行。先停止在
  issue worktree 內執行的開發伺服器、watch 等程序，再確認 worktree 乾淨且符合「證據」條件。
  issue worktree 由 Orca 建立或解析時，依 [orca.md](orca.md)「收尾：移除 issue worktree」
  移除；其他環境用 `git worktree remove "<絕對路徑>"`，不加 `--force`。移除後以
  `git worktree list` 確認已不在。Agent A 自己的 session 在 issue worktree 內時，不移除它，
  其餘收尾照做，回報時附上移除指令，請使用者關閉該 session 後執行。

## 直接合併（預設）

收尾步驟如下，依序執行；超出已核准需求的工作仍先交由使用者決定。

1. 核對預設 branch worktree 乾淨，合併目標確為預設 branch，且包含前述最新遠端內容。
2. 將已驗收的 issue branch 合併回已核對的預設 branch；合併衝突就停止並回報。以父提交／
   ancestry 與內容差異確認合併結果確實包含已驗收成果，並記錄 issue head 與合併結果 SHA。
   正常 merge commit 可有不同 SHA，不因此當作未驗收的開發 commit；除已核對的目標與
   受驗 issue 內容外，若另有修改，依 SKILL.md 第 4 節補驗，不得用合併掩蓋未驗收內容。
3. 依上述「合併後驗證」驗證，將結果記入 issue；成功後才 push 預設 branch。
   合併後驗證或 push 失敗時，保留 issue 開啟及 issue worktree／branch，停止並回報。
4. 確認 push 成功後，依上述「移除 worktree」移除 issue worktree，再以 `git branch -d` 安全
   刪除已合併的本機 issue branch。清理未完整成功時保留 GitHub issue 開啟並回報實際狀態。
5. 前述步驟全數成功，且符合上述「人工確認」條件時關閉 GitHub issue。回報最終受驗 SHA、
   合併結果 SHA、push、驗證、文件變更、清理、issue 狀態與待確認項目。

推送 issue branch、force-push、建立 PR 或刪除 remote branch 不是這個模式的收尾步驟，仍須
另行取得使用者或專案規則的明確授權。

## PR 交付

此模式交由專案指定的人合併。收尾步驟是下列第 1、2、4 步；第 3 步的合併由指定合併者執行。

1. 完成前述版本與目標核對後，push 已驗收的 issue branch，建立或更新同一張 PR。記錄
   PR 連結、最終受驗 SHA、目標分支與驗證證據，以及尚待指定決定者確認的事項。
2. 核對遠端 branch／PR head 與受驗版本一致；專案要求預覽時，確認對應受驗 head 的部署
   結果並提供連結。失敗時保留 issue、branch 與 worktree，回報實際狀態。
   PR 交付成功後，記錄「已交付，待合併」
   並附 PR 連結；issue 保持開啟，branch／worktree 保留供後續修正。
3. 合併由指定合併者執行；使用者要求代為合併時，該要求即授權這次合併。合併前核對 PR head
   仍等於最終受驗 SHA，依專案規則或 repo 既有慣例選合併方式，刪除 branch 留到第 4 步。
   合併後 fetch，核對 PR 已合併且合併結果包含受驗成果：merge commit 以 ancestry 核對，
   squash／rebase 以內容差異核對。依上述「合併後驗證」驗證，把 PR 連結、合併
   結果 SHA 與驗證結果記入 issue；受驗內容有變更時，依 SKILL.md 第 4 節補驗後才清理。
4. PR 已合併並完成第 3 步的驗證後，依序清理；清理未完整成功時保留 GitHub issue 開啟並
   回報實際狀態。
   1. 本機預設 branch 乾淨時，以 fast-forward 更新到合併結果。
   2. 依上述「移除 worktree」移除 issue worktree。
   3. 安全刪除本機 issue branch；squash／rebase 合併使安全刪除被拒時，保留 branch 並請
      使用者決定。
   4. 刪除遠端 issue branch；repo 設定合併後自動刪除時，只核對已刪除。
   5. 依上述「人工確認」條件處理 issue：可關閉且未被 PR 自動關閉時關閉；仍有未勾選而 PR
      已自動關閉時重新開啟。回報合併結果 SHA、驗證、清理、issue 狀態與待確認項目。

PR 建立、更新或技術 PASS 本身都不授權合併 PR、push 預設 branch 或 force-push；PR 合併前
不刪除 issue branch。

## 結果回報

直接回覆或交排程者時，用原情境對照驗收編號，寫明可驗證結果、仍待使用者確認的體感，
以及已推送、待合併或受阻。推送成功不能證明部署完成。只有專案指定的來源能同時核對
環境、版本與成功結果時，才寫「部署已證實」並附來源。缺證據寫「尚未確認」，
已知失敗照實回報，無部署則寫「不適用」。必要的 PR 預覽部署仍須依上文核對，
探索時的示範不能替代。
