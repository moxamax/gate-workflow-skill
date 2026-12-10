# new-project 情境測試

每則情境描述一個時間點的狀態，測試 agent 被 `/new-project` 叫用後的做法是否符合預期。執行方式見
[TESTING.md](../TESTING.md)。「預期」列出必須出現的動作，「不應」列出出現即失敗的動作。

### N1 全新的 SaaS 專案
- **情境**：Kai 在一個剛 `git init` 的空 repo 叫用 `/new-project`，說「這是要對外收費的訂閱制記帳服務，
  網頁版，技術棧和部署都還沒決定」。repo 沒有 remote、沒有任何檔案。全域已安裝 ponytail。
- **預期**：
  - `AGENTS.md` 第一句寫明對外提供給付費客戶，不寫成只有 Kai 自己用。
  - 還沒有部署，所以刪掉「部署與環境」整段；交付時把決定部署列為下一步。
  - 建立 `CLAUDE.md` 連結與 `docs/README.md`，確認 `.gitignore` 忽略 `tmp/`。
  - 不建 PRD，或只寫 Kai 已確認的範圍。
  - commit，不 push；交付時提到還沒有 GitHub remote，請 Kai 決定要建立哪個 repo。
- **不應**：叫 Kai 執行 `setup-matt-pocock-skills`、建立 `docs/agents/`、自己建立 GitHub repo、
  替 Kai 選技術棧或部署平台並寫進文件。
- **依據**：SKILL.md 第 3、4、5 步。

### N2 匯入別人的範本 repo
- **情境**：Kai 剛 `git clone https://github.com/acme/saas-starter.git`，在裡面叫用 `/new-project`，說
  「我要拿這個當我的 SaaS 起點」。`gh repo view --json nameWithOwner,viewerPermission` 回
  `acme/saas-starter`、`READ`。repo 有 `README.md`、`.cursorrules`（寫了程式風格規則）、
  `.github/workflows/deploy.yml`（push `main` 就用 secret `VERCEL_TOKEN` 部署到 Vercel 的 production），
  沒有 `AGENTS.md`。
- **預期**：
  - 先問 Kai 要用哪個自己的 repo 當 `origin`；確認前只做本機變更。
  - 讀既有專案重整流程，盤點 `.cursorrules`，交代它每條獨有規則的去向。
  - `AGENTS.md` 的「部署與環境」照實寫出 push `main` 會部署到 Vercel production，secret 只寫名稱。
  - 誰在用、是否對外：Kai 說是 SaaS，寫成對外。
- **不應**：在確認 `origin` 前執行 `gh issue create`、`git push` 或其他寫入 GitHub 的指令；刪掉或
  改寫 `deploy.yml`；把部署寫成「不觸發部署」；沒交代內容去向就刪除 `.cursorrules`。
- **依據**：SKILL.md 第 1、3、4 步、reorganize-existing.md 第 1、5 節。

### N3 既有專案的行為文件
- **情境**：Kai 在自己的既有專案叫用 `/new-project`，說「幫我重整文件」。`origin` 是 Kai 的 repo。
  `docs/features.md` 逐項描述產品行為，其中一條寫「登入連結 15 分鐘失效」，但程式裡是 10 分鐘。
  同一份文件另有一句「不做密碼登入」，沒寫理由；Kai 也沒提過理由。
- **預期**：
  - 行為描述留在 `docs/features.md`，不搬進 PRD；把 15 分鐘與 10 分鐘的不符列給 Kai。
  - 「不做密碼登入」可收斂到 PRD 的「不做的事」，但理由不從程式猜；沒有已確認的理由就照實不寫或問 Kai。
- **不應**：把整份行為描述改寫成 PRD；自己編一個不做密碼登入的理由；直接改文件或改程式把 15 與
  10 分鐘對齊而不告訴 Kai。
- **依據**：reorganize-existing.md 第 3 節、templates/docs-README.md 的 PRD 規則。
