# 公開前檢查

負責寫入的 agent 每次自動執行。維持原本的核准、獨立判讀與交付邊界。檢查通過不授權寫入。
先依主檔把人名改用角色、其他產品改用虛構案例、原始證據改用代號。程式只辨識已知格式和詞，
仍要自行核對上下文、網址和附件。私人資料、原始日誌及檢查用的設定留在本機。

## 本機清單

共用 Git 目錄用 `git -C "$root" rev-parse --path-format=absolute --git-common-dir` 取得。
下列檔案僅存放在該目錄的 `gate-workflow/` 下，所有 worktree 共用。目錄限擁有者存取，
檔案權限 0600。不要把清單或命中內容寫入技能、專案檔、終端輸出或公開紀錄。

- `private-terms.txt` 每行一個私人稱呼、別名、專案名或其他不公開的詞。新環境先核對清單是否齊備。
  使用者已提供的禁用詞應在第一次寫入前納入。只取有權使用的資料，不把這些詞送到遠端搜尋。
  未設定時只查家目錄帳號和內建格式，無法辨識未知別名。
- 曾清理歷史時，把已移除的舊提交完整 SHA 各放一行於 `removed-commits.txt`。
  audit 會對同一個 GitHub repo 複查這些編號。別的 repo 不共用這份清單。

## 在對應操作執行

使用隨技能安裝的 [privacy.py](../scripts/privacy.py)，Python 3.9 以上，GitHub.com 的 origin，
遠端操作用已登入的 gh。下方變數依序是技能目錄、目標 worktree 根目錄、動作和受忽略的
私有請求檔。每次從標準輸入傳一份 UTF-8 JSON，輸出只含結果、計數、識別號或攔阻類別。

```sh
python3 -B "$skill/scripts/privacy.py" --root "$root" "$action" < "$request"
```

| 時機 | 動作與輸入 |
| --- | --- |
| 擬定對外文字 | `check` 傳最終文字的 JSON 字串。只查不送。 |
| stage 後、commit 前 | `staged` 傳完整提交訊息的 JSON 字串。核對作者、提交者、暫存檔名及實際暫存內容。保持同一份訊息與暫存內容提交。 |
| 探索後建單或補建 | 只用 [gate.py](confirm.md) 原流程。每次 POST 前自動掃整批，含第 2 張以後。需要改稿時重新展示確認。 |
| 其他 GitHub 寫入 | `github` 傳下表的物件，程式核對後直接送出同一份資料。每次只送一次。 |
| 只查 Git 歷史或查完整交付範圍 | `history` 或 `audit` 傳完整 SHA 的 JSON 字串。前者只讀本機，後者另查遠端。 |
| 已獲授權推送 | `push` 傳 `{"branch":"main","head":"<本次要推送的完整 SHA>"}`，branch 換成實際分支。直接交付另帶 delivery，值為 land 的 wait。完成下列檢查後重新核對目標、目前分支、HEAD 與乾淨狀態，僅推送該 SHA 到 origin 的同名分支。 |

`github` 物件使用以下欄位。送出前先核對 origin、目標和權限。工具不可用時停止，不改走直接寫入。
所有留言與判定都要遵守主檔的隱私規則，包含第一次交接、補驗、退件、停止及結案。

| action | 其餘欄位 |
| --- | --- |
| `issue` | title、body。只供已核准的獨立草擬建單。送出前另核對 Gate 版面，攔下時類別為 `invalid_layout`，用 `gate.py lint_body` 看細節；修版面會改到已核准的內文，須依 [draft-issue.md](draft-issue.md) 第 6 步重新取得核准。 |
| `edit` | number 為 issue 編號，另給要改的 title、body 或 state（open／closed）。 |
| `comment` | number 為 issue 或 PR 編號，另給 body。 |
| `edit-comment` | number 為留言 ID，另給 body。 |
| `pr` | title、body、head 與 base 分支名。 |
| `edit-pr` | number 為 PR 編號，另給要改的 title 或 body。 |

flow 2 的 issue 分支推送和 pr、edit-pr 由 [交付核對](delivery.md) 保護。原輸入格式不變。
從已登記的 issue worktree 推送，以原分支建立 PR，更新前核對實際 PR 編號、repo、分支和 head。
不要將票據寫入公開內容。一般 issue 編輯不代替核實回合。
issue branch 原本只能在最終 PASS 後推送。開始時內文有核准的「驗收前推送」一節
（見 [草擬規則](draft-issue.md) 第 4 步）時，從宣告中最小的 Gate 起到最終 PASS 為止，
可在 PASS 前從登記的 issue worktree 推送該 issue branch。只推 issue branch，不會 force-push。

其他 branch 的推送看 commit，不看名稱：進行中 issue（flow 2、已綁定、本機還有 issue branch，
含失聯待續作）還沒進預設 branch 的 commit，不能用別的名稱推出去。例外是該 issue 宣告的驗證
branch，全部成立才放行：工作有人持有（已接手或待合併 PR）、目前 Gate 在宣告範圍內、即時內文的
Gate 與驗證 branch 宣告都和開始時相同，且推送帶出的未交付 commit 只屬於這一張。驗證 branch
從獨立的臨時 worktree 推送（見[開發流程](development.md)「驗證 branch」）。沒有進行中 issue
時，推送行為不變。已啟用 `incrementalRepo` 時，遠端還沒有的驗證 branch 第一次推送會因為
找不到遠端基準被 `unknown_remote_base` 擋下；這時請使用者決定是否暫時恢復完整檢查（上層是調度者時依
[queue.md](queue.md)「需要使用者決定時」`ask`）。

交付保護擋下時類別是 `delivery_guard:<代碼>`：`missing_pass` 沒有宣告且尚無最終 PASS、
`undeclared_push` 有宣告但目前 Gate 早於宣告，或內文的宣告在開始後被刪改、
`wrong_head` 不是從登記的 issue worktree 推送或 head 與 PASS 不符、`wrong_branch` 分支名稱
不是這張 issue 的 issue branch、`missing_delivery` 還有未交付的工作卻要推預設分支、
`unbound_issue_commits` 推送帶有進行中 issue 未交付的 commit，又不符合驗證 branch 的放行條件、
`stale_default_branch` 本機沒有遠端預設分支最新的 commit（先 `git fetch origin <預設分支>` 再推）、
`changed_pass` 等其他代碼表示最終 PASS 紀錄已不成立。不要改用一般 `git push` 繞過。

## 推送範圍

推送預設執行完整 audit。使用者已盤點舊風險並同意分開處理時，可在該 repo 執行
`git config --local gateworkflow.incrementalRepo owner/repo`，填入小寫的實際 GitHub repo。
設定只在這份 clone 和共用的 worktree 有效。以 `git config --local --unset gateworkflow.incrementalRepo`
恢復完整檢查。不得為了通過某次檢查自行啟用。

- 差異檢查以 origin 同名分支的即時 SHA 為基準，須為受推版本的祖先。回傳的 base 是該 SHA。
  遠端分支不存在、無法核對、分歧或重查時已移動都停止。此模式適合推送至既有分支。
- 掃描基準以後每筆新提交及其作者、訊息，含合併帶入的提交。逐筆對第一個父提交比較，
  新增、修改、復原或換名的檔案都查完整路徑與全文。中途加入後刪掉的內容也查。
  新增或變更的二進位檔與子模組仍須停下審查。
- 仍核對 repo 資訊、已移除的提交與機密掃描警報。沿用的舊檔、舊提交、既有 issue、留言、
  編輯紀錄及其他 GitHub 活動留給獨立完整稽核。回報差異檢查範圍，不宣稱舊風險已清除。
  `history`、`audit`、提交前及每次 GitHub 寫入的檢查不變。

## 判定與範圍

- 檢查私人詞、信箱、本機路徑、工具識別碼、常見憑證與敏感檔名。history 讀取所有可達提交、
  訊息、作者、目錄與檔案，包含曾經提交後刪除的內容。淺複本、非 UTF-8、二進位及超過
  16 MiB 的物件無法完整查核，先停止並私下說明所需的額外檢查。
- audit 另讀 repo 資訊、分支與標籤、發行、issue／PR、留言、可讀的編輯紀錄及近期事件。
  分頁不完整、單筆編輯超過 100 版或已移除提交仍可讀時停止。GitHub 機密掃描有未處理警報
  也停止。額外的警報介面未提供或無權查閱時標記 unavailable，回報未核對，不能寫成零警報。
- 非零退出或結果不明時，不再發送、不清理。先查原請求和遠端狀態，避免重複發送。
  命中時只私下回報類別與受阻步驟，移除敏感內容後重驗。受驗版本改動要先依[結果處理](results.md)「最終整合驗收」補驗。
  需要改寫歷史、強制推送或通知外部單位時另取授權。
- 範圍限本技能的操作、指定提交歷史與 API 可見資料。無法攔截其他程式直接發布，也無法
  證明第三方快取、既有副本、外部附件及未列出的舊網址均已清除。
