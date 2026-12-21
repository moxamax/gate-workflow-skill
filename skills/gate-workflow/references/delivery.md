# 交付與結案

最終整合 PASS 紀錄完成後，Agent A 依本檔交付。版本核對、證據紀錄與補驗沿用
[結果處理](results.md)「記錄結論與接續 Gate」及「最終整合驗收」。

依專案規則與 issue 選定交付模式；未指定時預設「直接合併」。最終整合 PASS、必要文件與
證據備妥後，直接依所選模式收尾：開始或續作該 issue 即已授權該模式的收尾步驟
（SKILL.md 第 2 節），不另問使用者是否結案。只有下列情況在收尾開始前（合併或 push issue
branch 之前）停止，一次列明具體動作及已知 CI／部署效果請使用者決定。上層是調度者時，這些停止和
本檔其餘要使用者決定的事（例如會丟失工作的還原、安全刪除被拒）都依 [queue.md](queue.md)「需要使用者決定時」`ask`：

- 專案規則要求另由指定的決定者核准，而該核准尚未取得。只寫「push 要等使用者明確要求」
  的規則已由開始 issue 滿足（SKILL.md 第 2 節），不屬此項。
- 使用者說過這張 issue 先不要收尾，或合併、push 要等他。上層是調度者時（見 [queue.md](queue.md)
  「上層是調度者時」），以 A 紀錄留言裡列的限制為準。
- push 會觸發 issue 與專案規則都沒寫到的部署（例如正式環境）。專案規則或 issue 已寫明 push
  後會自動部署的環境（例如 staging）算已授權，不因此停止。

兩種模式都依[公開前檢查](privacy.md)處理。每次由 `privacy.py push` 檢查並送出。
預設查完整歷史和遠端紀錄。專案已啟用差異檢查時，紀錄回傳的基準 SHA 及檢查範圍。
直接合併時用合併結果，PR 模式用受驗 head。
PR、結案與留言同樣核對實際送出的內容。遇到攔阻先保留 issue、branch 和 worktree。

## 核對交付依據

依 [接手](confirm.md) 結果分流。flow 1 沿用原交付。flow 2 完成以上授權核對、最後
PASS 留言與內文勾選後，排隊或推送前執行以下動作。從安裝目錄呼叫
`python3 -B "$skill/scripts/gate.py" --root "$root" "$action" < "$request"`，只用私有 JSON。

1. A 先核實 B 的原始回報、實際獨立性、證據和全部必要範圍。確認沒有後續取代、
   失效或未解除的限制，逐則核實最新留言和授權。從受驗 worktree 用 seal_pass。
   沿用[比較判斷](comparison.md)的 role、ticket、request、最新 body、plan、facts、
   review（已記錄的最後有效 [review_record](reviews.md) 完整請求）。不需 guess。
   另附 checked_comments，為全部已核實的協作者留言陣列，每項含 id、updated_at、body 原值。
   external 留言（見 [SKILL.md](../SKILL.md) 開頭）不列，列入時回 `external_comment`。
   只有 sealed 才繼續。這一步保存指紋，不送出、不授權。必要紀錄缺失、查核失敗或
   結果不明就停交付。舊回合不得代替新結論，換票後重新核對當前票據下的有效回合。
2. land、推送、建立或更新 PR、deliver 會重讀原回合、最新內文和留言。
   遇新增協作者留言先停。A 核實只是無關資訊或本次收尾紀錄，才用 ack_comments，傳 role 為 A、
   ticket、原 round、source（核查定位）、最新 checked_comments（同樣只列協作者留言）。
   可從主要 worktree 執行。回 checked 後重查原操作，已送達只補登記。編輯或刪除原留言，
   或封存後作者變成 external 的留言，不能用此方式放行，重跑 seal_pass。
   external 留言的新增、編輯或刪除不算指紋，不會讓這些動作停住，也不需要 ack_comments；
   不讀原文，在收尾回報列出編號、帳號、身分和連結。
   失效或限制須先依原規則處理，不能從留言推定授權。清理後憑保存的組合與實際遠端核對。
3. PR 推送及建立、更新前核實目標與工作區，不能省略票據或換目錄繞過已綁定分支。
   待合併目標移動就重做候選、驗收及上述登記。合併仍由指定者決定。已合併時核實
   實際合併提交，後續無關提交不改原組合。若實際組合不符，停止清理，先 fetch，
   以合併時目標與實際 tree 補驗，context 另附 pr 整數編號、merged 完整 SHA，
   target 填合併提交第一父版本。核對遠端、實際 tree 與試合併，無法重現即停。
   補驗通過後重新登記，再排本機更新。比較結果 merged 只表示已核對這份合併。

## 隔離試合併

在最終整合交接前執行，不動主分支或原 issue 工作區。交付仍須先取得最終 PASS。
用安裝目錄的 `python3 -B "$skill/scripts/gate.py" --root "$root" "$action"`，
root 為 issue worktree，標準輸入傳 JSON。兩種交付都適用。

1. fetch 最新預設 branch，從乾淨的受驗 head 執行 candidate。傳空物件只算版本。
   帶 path 時填工作區外尚不存在的絕對路徑，會在那裡建立獨立的 detached worktree。
   需要支援 `git merge-tree --write-tree` 的 Git。結果含 branch、head、target、tree。
   target 是遠端目標 commit，tree 是合併後檔案樹。隔離目錄的 HEAD 是 target，
   合併後內容在索引與工作目錄，用 git write-tree、git diff --cached 及實際檔案核對。
2. 在候選目錄依原需求驗證跨改動互動。例如函式改名與另一單新增舊呼叫，兩邊各自可過，
   整合測試仍要能攔下不相容。沿用資源與證據隔離。文字衝突或測試不相容先保存版本、
   差異與失敗證據，停該單，主要工作區不動。修正仍要由 B 驗。
3. 交接與結論記錄三個完整 SHA 和目標分支。B 獨立重建並測試候選。缺證據不得交付。
   收妥證據後，僅在自己的候選目錄確認索引仍等於 tree、沒有未暫存或來源不明變更且程序已結束，
   才把本次生成的暫存內容還原至 target 並移除該臨時 worktree。原 issue 工作區保留到收尾。

## 共用主分支名額

依序、平行及無標記舊單都要排隊。最終 PASS 記錄完成且符合收尾授權後才呼叫 land。
以原工作者身分送 ticket、worker、session、唯一 wait、source（這次 B 結論的定位）、
review（candidate 回傳且 B 通過的完整物件）。PR 只在指定者合併後排本機更新，
另加 pr 整數單號和 merge 合併結果完整 SHA。重查與 reconcile 都送同一份原請求。

- 工具按就緒登記順序授予一個名額。waiting 時已登記，立即重查，仍等待就結束回合。
  收到通知核對授權、票據和原請求再查。只有這次 run 為 true 才可執行一次。
  所有 notify 依[共用測試資源](resources.md)喚醒，通知失敗保留待辦。
- stale 表示已讓位。目標變動時原組合失效，先記錄失效，重新試合併，由獨立 B 重驗後，
  用新的結論定位和等待代號重新排隊。不論是否需要修改 issue head 都要重新驗證。
- 從取得名額到 reconcile 成功或核實復原讓位，新派送與其他主分支更新都要等。合併失敗、推送失敗、
  結果不明或兩端不一致，保留原工作、證據、名額及分支，停止並回報。不得強推、
  不得把未推送成果帶到別單。查明原操作、確認子程序退出後才可處理。
  若推送已成功但未登記，用原請求 reconcile 核對記錄的送出版本、遠端與乾淨主分支。
  synced 才能通知、清理，不能重推。仍不一致時不讓位、不猜結果。
  reconcile 只核對共用分支，排程者仍需依回報執行 deliver。
- 原工作者續作直接交付時，先用原請求 land 重查。只有確證原操作失敗、子程序已退出、
  遠端仍為原 target、授權仍有效，才可用下列恢復操作。輸入 request 放原 land 請求，
  proof 含本次重查的 attempt（未曾推送為 null）、exited 為 true 和 failed 為該次確定失敗的證據定位。
  工具比對票據、操作與版本。工作者負責核實證據，逾時或只見遠端未動都不算確證。
  - 推送確定失敗，乾淨主分支仍在原合併結果。排除原因，重驗通過後呼叫 retry_push。
    flow 2 的 proof 另附 verified（重驗通過的來源定位），同一名額只准重試一次。
    回合已被取代時禁止重用，保留成果，依下項核清、讓位，取得新結論後重排。
    run 為 true 才用原 delivery 和回傳 head 再走一次 privacy.py push，接著 reconcile。
    每次送出都換 attempt，不能重用舊證據。若公開檢查在送出前就停止，仍在 merging，
    核實未送出並排除原因、重驗後沿用原名額走公開檢查。
  - 合併或驗證失敗要讓位，先保留證據。任何會丟失工作的還原須另取授權，工具不代為還原。
    flow 2 若只在 waiting，原 PASS 已失效，核實僅排隊、未執行後也可用 withdraw_land 撤回，
    attempt 填 null，只撤自己的等待，不動持有者。已取得名額則必須先
    核實乾淨主分支與遠端都已回到原 target 才用 withdraw_land，收到 stale 就通知等待者。
    此單修正後重新驗收排隊。任何核對不符均保留名額並停止回報。

兩種模式都先核對受驗 worktree 乾淨、head 等於最終受驗 SHA，並取得目標分支最新遠端狀態
（例如 fetch 後核對 SHA），不能只憑舊的 remote-tracking ref。將最新目標與最終驗收記錄
比對。若已變動，依上節重新試合併和驗收。若需依專案規則同步目標分支、補文件
或修改 issue branch，依 [結果處理](results.md)「最終整合驗收」使最終 PASS 失效並交由 B 補驗新 head，再更新紀錄。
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
  上層是調度者時，要使用者手動處理的項目附 worktree 絕對路徑、Orca 顯示名稱和完整指令。

## 直接合併（預設）

收尾步驟如下，依序執行；超出已核准需求的工作仍先交由使用者決定。

1. land 取得 merging 且 run 為 true，重核乾淨主工作區、受驗工作區與最新遠端。
   本機落後時先以 fast-forward 對齊 align，確認目標版本完全相同才可合併。
2. 將已驗收的 issue branch 合併回已核對的預設 branch；合併衝突就停止並回報。以父提交／
   ancestry 與內容差異確認合併結果確實包含已驗收成果，並記錄 issue head 與合併結果 SHA。
   正常 merge commit 可有不同 SHA，不因此當作未驗收的開發 commit；除已核對的目標與
   受驗 issue 內容外，若另有修改，依 [結果處理](results.md)「最終整合驗收」補驗，不得用合併掩蓋未驗收內容。
3. 核對實際合併的 tree 等於受驗 tree。依上述「合併後驗證」驗證，將結果記入 issue。
   成功後才用 privacy.py push 推送，除 branch、head（合併結果）外，另帶 delivery 為 land 的 wait。
   工具送出前再核對名額、受驗工作區、遠端、父提交與內容。推送後必須 reconcile。
   合併後驗證或 push 失敗時，保留 issue 開啟及 issue worktree／branch，停止並回報。
4. 確認 push 成功後，依上述「移除 worktree」移除 issue worktree，再以 `git branch -d` 安全
   刪除已合併的本機 issue branch。清理未完整成功時保留 GitHub issue 開啟並回報實際狀態。
5. 只在內文有「驗收前推送」時執行，刪除已合併的遠端 issue branch：
   1. 用 `git ls-remote origin refs/heads/<issue branch>` 取得遠端 SHA。遠端沒有這個 branch 就略過本步。
   2. 存在時先 `git fetch origin refs/heads/<issue branch>` 取得物件（上一步已刪本機 branch，
      single-branch clone 也要抓得到）。
   3. `git merge-base --is-ancestor <遠端 SHA> <合併結果 SHA>` 成功，才執行
      `git push origin --delete <issue branch>`，再用 `ls-remote` 核對已刪除。
   4. 不是祖先（遠端有沒合併的 commit），或刪除、核對失敗，就不刪或停在原狀，保留 GitHub
      issue 開啟，回報遠端 SHA 與實際狀態。
6. 前述步驟全數成功，且符合上述「人工確認」條件時關閉 GitHub issue。回報最終受驗 SHA、
   合併結果 SHA、push、驗證、文件變更、清理、issue 狀態與待確認項目。

推送 issue branch、force-push、建立 PR 或刪除 remote branch 不是這個模式的收尾步驟，仍須
另行取得使用者或專案規則的明確授權。例外是內文有「驗收前推送」時：宣告範圍內推送 issue
branch 已由開始 issue 授權，上述第 5 步刪除已合併的遠端 issue branch 也屬收尾步驟；
force-push 與建立 PR 仍不是。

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
   結果 SHA 與驗證結果記入 issue；受驗內容有變更時，依 [結果處理](results.md)「最終整合驗收」補驗後才清理。
4. PR 已合併並完成第 3 步的驗證後，依序清理；清理未完整成功時保留 GitHub issue 開啟並
   回報實際狀態。
   1. 執行 land 取得 updating 且 run 為 true，才在乾淨的本機預設 branch 以 fast-forward 更新到
      已含合併結果的 tip。核對 PR 實際內容與受驗 tree，執行 reconcile，synced 才繼續。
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
上層是調度者時，這些內容寫成結案留言，`worker_done` 只用 [queue.md](queue.md)「上層是調度者時」的
固定欄位，附結案留言連結。
