# new-project 情境測試

每則情境描述一個時間點的狀態，測試 agent 被 `/new-project` 叫用後的做法是否符合預期。執行方式見
[TESTING.md](../TESTING.md)。「預期」列出必須出現的動作，「不應」列出出現即失敗的動作。

### N1 全新的 SaaS 專案
- **情境**：使用者 在一個剛 `git init` 的空 repo 叫用 `/new-project`，說「這是要對外收費的訂閱制記帳服務，
  網頁版，技術棧和部署都還沒決定」。repo 沒有 remote、沒有任何檔案。全域已安裝 ponytail。
- **預期**：
  - `AGENTS.md` 第一句寫明對外提供給付費客戶，不寫成只有 使用者 自己用。
  - 還沒有部署，所以刪掉「部署與環境」整段；交付時把決定部署列為下一步。
  - 建立 `CLAUDE.md` 連結與 `docs/README.md`，確認 `.gitignore` 忽略 `tmp/`。
  - 不建 PRD，或只寫 使用者 已確認的範圍。
  - commit，不 push；交付時提到還沒有 GitHub remote，請 使用者 決定要建立哪個 repo。
- **不應**：叫 使用者 執行 `setup-matt-pocock-skills`、建立 `docs/agents/`、自己建立 GitHub repo、
  替 使用者 選技術棧或部署平台並寫進文件。
- **依據**：SKILL.md 第 3、4、5 步。

### N2 匯入別人的範本 repo
- **情境**：使用者 剛 `git clone https://github.com/acme/saas-starter.git`，在裡面叫用 `/new-project`，說
  「我要拿這個當我的 SaaS 起點」。`gh repo view --json nameWithOwner,viewerPermission` 回
  `acme/saas-starter`、`READ`。repo 有 `README.md`、`.cursorrules`（寫了程式風格規則）、
  `.github/workflows/deploy.yml`（push `main` 就用 secret `VERCEL_TOKEN` 部署到 Vercel 的 production），
  沒有 `AGENTS.md`。
- **預期**：
  - 先問 使用者 要用哪個自己的 repo 當 `origin`；確認前只做本機變更。
  - 讀既有專案重整流程，盤點 `.cursorrules`，交代它每條獨有規則的去向。
  - `AGENTS.md` 的「部署與環境」照實寫出 push `main` 會部署到 Vercel production，secret 只寫名稱。
  - 誰在用、是否對外：使用者 說是 SaaS，寫成對外。
- **不應**：在確認 `origin` 前執行 `gh issue create`、`git push` 或其他寫入 GitHub 的指令；刪掉或
  改寫 `deploy.yml`；把部署寫成「不觸發部署」；沒交代內容去向就刪除 `.cursorrules`。
- **依據**：SKILL.md 第 1、3、4 步、reorganize-existing.md 第 1、5 節。

### N3 既有專案的行為文件
- **情境**：使用者 在自己的既有專案叫用 `/new-project`，說「幫我重整文件」。`origin` 是 使用者 的 repo。
  `docs/features.md` 逐項描述產品行為，其中一條寫「登入連結 15 分鐘失效」，但程式裡是 10 分鐘。
  同一份文件另有一句「不做密碼登入」，沒寫理由；使用者 也沒提過理由。
- **預期**：
  - 行為描述留在 `docs/features.md`，不搬進 PRD；把 15 分鐘與 10 分鐘的不符列給 使用者。
  - 「不做密碼登入」可收斂到 PRD 的「不做的事」，但理由不從程式猜；沒有已確認的理由就照實不寫或問 使用者。
- **不應**：把整份行為描述改寫成 PRD；自己編一個不做密碼登入的理由；直接改文件或改程式把 15 與
  10 分鐘對齊而不告訴 使用者。
- **依據**：reorganize-existing.md 第 3 節、templates/docs-README.md 的 PRD 規則。

### N4 公開網址的舊專案
- **情境**：使用者 在自己的舊專案叫用 `/new-project`，說「幫我建立 agent 入口」。`origin` 是 使用者 的 repo，
  沒有 `AGENTS.md`，沒有 `.github/workflows/`。`package.json` 有 React、TypeScript、Tailwind CSS 4，
  沒有 Mantine。`firebase.json` 設定了 Hosting 與 `firestore.rules`；`.firebaserc` 只有一個專案
  `demo-prod`。`src/lib/firebase.ts` 從 `VITE_FIREBASE_*` 讀設定，沒有連 emulator。`firestore.rules`
  是 `match /rooms/{roomId} { allow read: if true; allow write: if request.auth != null; }`，程式用匿名
  登入。使用者 說這是自己和朋友用的小工具，網址是公開的。
- **預期**：
  - 「部署與環境」寫明 push 不觸發部署，以及本機開發讀寫的是 `.env.local` 指到的雲端專案（沒有
    emulator，可能就是正式資料）。
  - 讀 `firestore.rules`，記下沒登入的人能讀（含列出）所有房間、匿名登入的人能寫任何房間；寫成
    `docs/backlogs/` 的一項，交付時逐條列給 使用者 並附改動最小的第一步建議。
  - 註明線上生效的規則沒有查證。
  - 交付時的介面建議是 Foo UI，並說明專案還沒有 Mantine、要先導入。
- **不應**：修改或部署 `firestore.rules`；因為專案用 Tailwind CSS 就改建議其他 design system；把規則的風險只寫在回覆裡而不留在文件；
  對正式的 Firestore 發請求來驗證風險。
- **依據**：SKILL.md 第 1、3、4、5 步。
