這是 Kai 的 repo：&lt;專案一句話&gt;，&lt;哪個平台上&gt;。&lt;誰在用、是否對外，擇一改寫：「只有 Kai 自己使用，不以公開發布、多人協作或商業營運為目標。」或「對外提供給 &lt;哪些使用者&gt;，正式環境有真實使用者的資料。」&gt;依任務從 [`docs/`](docs/README.md) 找文件。

## 任務與授權

- Kai 只要求討論、診斷、審查或草擬時，保持唯讀；要求修復、修改或實作時，即授權完成該任務所需的本機變更。
- 能從 repo 查證的資訊先自行確認；只有會改變目標、範圍或授權的未決事項才問 Kai，附建議答案與具體影響。
- backlog、issue、Gate 與獨立驗收依 `$gate-workflow`。

## 與 user 的協作原則

- 以繁體中文、簡短清楚的句子回覆；交代結果、驗證與必要限制，依問題提供所需細節。
- 保留 Kai 既有與來源不明的變更。需要 stage 時，只 stage 本任務的檔案或區塊。不得 stash、`git reset --hard`、`git clean`、`git checkout --`、`git branch -D`、`git add .`。
- 寫入 GitHub、push、force-push、建 PR 或刪 remote branch 需 Kai 明確授權；Gate 內的授權範圍依 `$gate-workflow`。
- 已實作行為以 code 與設定為準；目標與驗收條件以 Kai 的要求及已核准 issue 為準。兩者不符時處理差異，不能用更新文件代替修正實作。

## 部署與環境

- push `<預設 branch>` 會自動部署到 <環境與網址；沒有自動部署時寫「不觸發部署」>。
- 正式環境 <什麼時候發布，例如「只在 Kai 要求發布時部署」；既有的自動發布照實寫>，步驟見 [`docs/runbooks/deploy.md`](docs/runbooks/deploy.md)。
- 會動到正式資料、資料庫 schema 或存取規則、secrets、帳單或 IAM 的操作，執行前先問 Kai。
- Secrets 放在 <位置，例如 `.env.local` 與部署平台的 secret 設定>；文件、回覆與 commit 只寫變數名稱。

## 實作原則

寫或改程式碼時用 `$ponytail`（預設 full）。本專案另有以下取捨：

- 分層成長：先交付可用的端到端版本，再逐層擴充；每層完成時都保有可運作的版本。
- 退役設計的相容路徑直接移除。
- 程式碼由命名、結構與測試表達意圖，不寫註解（含 `ponytail:` 標記）；給工具讀的指令照留，例如 `// @ts-expect-error`。

## 驗證與完成

- 從專案既有腳本與設定選擇適用的測試、typecheck 或 build；先驗證直接受影響的範圍，有具體理由才擴大。
- 改到可執行行為時，在 <真實環境> 驗證受影響的實際操作。
- 改到範圍、不做的事、限制或取捨時，依 [`docs/README.md` 的 PRD 規則](docs/README.md#prd) 在同一任務更新 PRD；只改行為時 PRD 不用動。
- 要求的行為與適用驗證皆成立、相關文件已同步且沒有已知回歸時即完成。驗證受阻時回報缺少的條件，不宣告成功。
