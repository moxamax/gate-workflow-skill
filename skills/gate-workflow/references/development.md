# Agent A 開發流程

## 工作區

開始前先確認預設 branch、既有 worktree、同名 branch／路徑與未提交變更，保留使用者或來源
不明的變更，不帶入 issue。

專案未指定命名時，預設使用：

```sh
git worktree add "../<repo 名稱>-issue-<編號>" \
  -b "issue/<編號>-<英文簡稱>" "<預設 branch>"
git -C "../<repo 名稱>-issue-<編號>" submodule update --init --recursive
```

新 worktree 缺少 runtime 時，依專案文件建立。

terminal 在 Orca 內時（即使 Orca CLI 回報 runtime 未執行或無法連線），先依
[references/orca.md](orca.md) 核對 runtime 並解析 issue worktree；完成後才算
開始 Gate。

Agent A 的對話／terminal 可以留在原 worktree；實作、驗證、stage 與 commit 的目標都必須
是 issue worktree。每次開發與驗證命令明確指定工具的工作目錄，或先 `cd` 到該路徑；Git 操作
可用 `git -C`，檔案編輯使用該 worktree 內的絕對路徑。從原位置這樣操作已包含在開始 Gate 的
授權內。Gate 開發期間，主要 worktree 保持在預設 branch 且不承接本 Gate 的修改。若無法確認
或指定正確的操作目標，在修改檔案前停止並回報。

flow 2 在核對 issue worktree 後、開發前，從該根目錄執行
`python3 -B "$skill/scripts/gate.py" --root "$root" bind_work < "$request"`。
私有 JSON 放 role 為 A、完整 ticket 和 origin（建立 issue 分支的起點完整 SHA）。
省略 origin 時採 HEAD 與遠端預設分支的 merge-base，只有已核實為同一起點時才省略。只接受 bound。首次固定 repo、工作區與 issue 分支，
重送及續作不得另綁。每次驗收都依[回合](reviews.md)留存資料，交付時要核對最後有效回合。

開始驗證前，A 和 B 都先讀[共用測試資源](resources.md)，隔離各單環境。
使用共用資源前一次取得該步全部名額，用完釋放並通知。等待時保留原工作。
指定既有 B 時，A 在操作該對話前也要先取得 reviewer 名額。

## 開發與驗證

1. 讀取目前 Gate 的目標與核准的測試邊界，只實作目前 Gate，不預做後續 Gate；最終整合
   返工的範圍依[結果處理](results.md)「最終整合驗收」。既有 issue 未約定必要的測試邊界時，先依
   `references/draft-issue.md` 第 3 步補提並取得核准，再寫測試。
   發現兩條核准條件無法同時滿足時，先停止，列出衝突與選項請使用者決定，決定寫回內文後
   才繼續；交接時每條驗收條件都要依內文成立。上層是調度者時，補提測試邊界與這類衝突都依
   [queue.md](queue.md)「需要使用者決定時」`ask` 上層。
   驗收案例尚未編號時，依 Gate 內順序補上編號並寫回 issue 內文，不改內容。
2. 適合自動測試的新增或修改邏輯採 red → green；可用時讀取 `$tdd`，只採其實作與測試指引。
   每次先寫一個公開介面的行為測試，確認它因預期的行為缺少或錯誤而失敗，再寫最小實作
   讓它通過，逐段前進。預期值來自需求或獨立已知案例，避免重述實作或 mock 內部協作者。
   文案、樣式與單純設定等依適用方式驗證，不為套 TDD 製造測試；分支、commit 與驗收一律
   依本技能。
3. 執行 issue 所列且與改動相稱的測試。若要另開 agent 做情境測試，先讀
   [情境測試](scenario-tests.md)，先跑可判定對錯的程式測試，固定輸入後再跑必要情境。
   開發中只跑和修改相關的測試；issue 列的整批回歸
   在交接前、程式改完後跑一次，不在改動前整批跑當基準，也不為確認穩定連跑多輪。改到可
   執行行為且有適用的真實環境 E2E 時，E2E 必須成功；已證實的行為錯誤或測試失敗就找出
   根因、修正，並重跑失敗的測試與受修正影響的測試。要判斷失敗是否原本就有，只在 base 上
   跑那些測試；base 上也失敗的是既有問題，不在本 Gate 修，附 base 的結果寫進交接留言，它
   擋住本 Gate 的必要驗證時照下述「驗收受阻」處理；疑似偶發（如外部連線逾時）時單獨重跑一次，通過即算通過，兩次結果都寫進
   交接留言，仍失敗則照測試失敗處理。必要驗證無法完成或證據不足時，依[結果處理](results.md)「記錄結論與接續 Gate」記錄
   「驗收受阻」並停止；不適用的驗證則記錄理由，完成其餘適用檢查。
4. 每個 Gate 交接前，同步該 Gate 真正影響的必要文件並完成適用驗證；沒有影響就不製造文件變更。
   只 stage 本 Gate 的明確路徑並 commit。Gate 可以有多個 commits；交接前 worktree 必須乾淨。
   專案要求同步最新目標分支時，在交接前完成同步與受影響的驗證。

## 交接

5. flow 2 先依[正式派送](routing.md)取得 A 的下一步。A 自寫以下交接留言，
   回讀後才取回合及專給 B 的一句話。用該句核對下列定位，只送該句，不附工具輸入或 A 的結果。
   交接含最終整合時，先依 [交付與結案](delivery.md)「隔離試合併」產生候選並驗證，
   並依下方「驗證 branch」核對宣告的驗證 branch 在遠端都已刪除。
   要派 B 的 Gate（逐 Gate 驗收時是每個 Gate，只做最終整合驗收時是最後 Gate）建立驗收交接；
   其餘 Gate 依「獨立驗收」末段自驗後開始下一個 Gate。
   **指定既有 B 時，發布交接留言前**依「獨立驗收」取得名額、重核並在原目標開新對話。
   以上完成後才寫留言，再派送。交接分成兩處，讓 B 先獨立判讀再對照說法：
   - **issue 交接留言開頭**與 prompt 共用同一份定位。先寫單號、所屬 Gate 和受驗 head，
     再逐一列出實際驗收範圍及其 base，所有 SHA 寫全。合派列兩個範圍，各用自己的 base。
     只驗最終整合時，Gate 編號只表示歸屬，唯一範圍是最終整合，base 只用 issue branch 起點。
     每個補驗範圍都以前次受驗 head 為 base，另列該範圍原 base。留言開頭與 prompt
     逐項核對相同後才交接。自驗留言只列當前 Gate 的增量範圍。
     接著列改動檔案、
     依驗收條件編號列出的驗證（執行方式、結果與源頭位置）、`REWORK` 的原因判定與其他開發者
     說明；最後 Gate 另附[結果處理](results.md)「最終整合驗收」的證據。issue 沒列、但完成本 Gate 必須的改動
     （例如設定、忽略規則、受牽連的註解）另立一節，逐項附理由，交 B 判斷。
     內文有「驗收前推送」且本 Gate 在宣告範圍內時，依驗收條件編號的驗證另列：CI 執行紀錄的
     ID 或連結、它的 head SHA（必須等於受驗 head）與結論；預覽網址，以及能證明這個網址對應這個
     commit 的源頭位置（例如 job summary 的哪一段）；A 從外部服務匯出的紀錄，路徑寫法同下段。
     驗證 branch 的執行紀錄 head 不會等於受驗 head：改列它的 head SHA、受驗 head 是它的祖先
     （`git merge-base --is-ancestor <受驗 head> <該 SHA>`），以及該 branch 在遠端已刪除的核對結果。
     這些只放交接留言，不放進一句話 prompt。
     截圖、紀錄等證據檔放在 issue worktree 之外、被 Git 忽略的固定位置（專案未規定時用預設
     branch worktree 的 `tmp/issue-<編號>/`；該路徑未被忽略時，把它加進
     `git rev-parse --git-path info/exclude` 指到的檔案，不為證據改 `.gitignore`）。留言只寫相對於預設 branch worktree 的
     路徑。外部位置或檔名含個資時只寫證據代號，在同一受忽略目錄留本機對照表。
   - **交給驗收者的一句話 prompt**：只含定位資料，即本技能 `references/reviewer.md` 的
     絕對路徑、issue 編號、驗收範圍及其 base 完整 SHA（範圍種類見 reviewer.md）、受驗
     head 完整 SHA、worktree id／絕對路徑，以及交接留言連結（註明「第 3 步才讀」）；補驗另附
     前次結論留言連結。有直接前置時只增列各前置的固定序號、同 repo 實際單號及
     合併結果完整 SHA。用接手時核對過的 ticket.requires，不傳受驗 head 代替合併版本，
     不附前置結論。最終整合另附目標分支、目標 commit 與候選 tree 完整 SHA。缺少或無法核對時先依 confirm.md 恢復映射，停止派送，不猜號碼。

   派送時記下 B 的 agent 類型與 session／terminal，以便收到結論時核對識別。驗收
   方法由 B 依 `references/reviewer.md` 決定，交接只提供證據線索。
6. 立即依「獨立驗收」把 prompt 交給獨立驗收者並等待結論，不需使用者下達驗收指示。

Gate 增量的原 base 在 Gate 1 是 issue branch 起點，後續 Gate 是上一個 PASS（或自驗）commit。
最終整合的原 base 一律是 issue branch 起點。將起點解析為
固定 SHA，不以會移動的 branch 名稱代替。交接後至結論核對完成，A 暫停修改受驗 worktree。

## 獨立驗收

每次開發或返工交接完成後，自動啟動使用者指定的 Agent B 驗收。每次驗收都從空白對話開始：
指定 agent 類型時，建立該類型的新 session；指定既有 session／terminal 時，使用該唯一目標，
並在交接前於其中開新對話（例如 Claude 的 `/clear`、Codex 的 `/new`），不帶先前 Gate 或
前次驗收的脈絡。若 B 不是另一種 agent、曾參與目前 Gate 開發、無法取得、無法開新對話、
目標不再唯一，或指定的既有目標不在該 issue worktree，回報後停止並請使用者重新指定，
不自行替換。上層是調度者時改依 [queue.md](queue.md)「需要使用者決定時」`ask` 上層。

terminal 在 Orca 內時，依 [references/orca.md](orca.md) 派送 Agent B。其他環境使用
可用的獨立 agent／session 機制，確認 B 已開始處理交接後才等待結論。無法取得獨立
驗收者時回報後停止，不得由開發者切換身份驗收自己。

B 依 [references/reviewer.md](reviewer.md) 驗收；該檔是驗收步驟、證據源頭與
四種結論（`PASS`、`TRIM`、`REWORK`、`驗收受阻`）的唯一來源，Agent A 準備交接與核對結論
前也讀它。B 收到的只有一句話 prompt 與 issue 上的紀錄；開發過程的對話與推論留在 Agent A。
B 回報結論後停止，由 Agent A 依[結果處理](results.md)「記錄結論與接續 Gate」記錄並接續或停止。

驗收節奏是「只做最終整合驗收」時（issue 內文沒寫「逐 Gate 驗收」就是；使用者開始時才指定
節奏，先寫回內文），最後 Gate 之前的 Gate 不派 B：A 完成「開發與驗證」第 1 到 4 步後，把「交接」第 5 步交接留言的內容記為自驗留言，勾選該 Gate、
把 commit 標為「自驗」，直接開始下一個 Gate。最後 Gate 照常交接，prompt 只列最終整合一種範圍。

## 驗證 branch

內文「驗收前推送」一節宣告了驗證 branch（格式見 [草擬規則](draft-issue.md) 第 4 步）時，
只在宣告的 Gate 範圍內使用：

1. 開在**獨立的臨時 worktree**：放在 issue worktree 之外，不用預設 branch worktree，也不用任何
   進行中 issue 的 worktree。例如 `git -C "<issue worktree>" worktree add -b ci-fail-check
   "../<repo 名稱>-issue-<編號>-ci-fail-check" <issue head>`。在 issue worktree 裡切過去推會被
   `wrong_branch` 擋下。
2. 在臨時 worktree 提交需要的 commit，用 `privacy.py push`（root 是臨時 worktree）推送。被擋下時
   依[公開前檢查](privacy.md)的代碼處理，不改用一般 `git push`。
3. 照內文寫的時機刪除：`git push origin --delete <名稱>`，再用
   `git ls-remote origin refs/heads/<名稱>` 核對已刪除，接著移除臨時 worktree 和本機驗證 branch。
4. 最終整合交接前，逐一核對宣告的驗證 branch 在遠端都已刪除，沒刪的照第 3 步刪；刪不掉就停止
   並回報。
