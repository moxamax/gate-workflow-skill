# Orca 工作流程技能包

用 `gate-workflow` 從一句目標開始，先試看成果，再決定要不要開工。你可以一次核准整批 GitHub issue，讓 agent 依核准順序開發、獨立驗收、修正和交付。進度記在各張 issue，結果回到原對話。

| 你想做的事 | 從這裡開始 |
| --- | --- |
| 還在想方案，想先看原型 | [從目標到交付](#從目標到交付) |
| 已有 issue，想查進度、開始或續作 | [操作既有 issue](#操作既有-issue) |
| 整理新專案或匯入專案的 agent 指令與文件 | [new-project](#new-project) |

## 安裝與更新

先安裝 Node.js，再用 [`npx skills`](https://github.com/vercel-labs/skills) 安裝需要的技能。安裝程式會記錄來源，供日後更新。

```sh
npx skills add moxamax/gate-workflow-skill --skill gate-workflow --global
```

依提示選擇要使用的 agent。開發者（A）和獨立驗收者（B）都要能使用這個技能。角色可以對調。例如 A 用 Claude Code 時，B 可以指定 Codex，不能再用 Claude Code。

<details>
<summary>安裝選用的 new-project，或更新已安裝的技能</summary>

`new-project` 可獨立安裝。以下指令同時選擇 Codex 和 Claude Code，讓兩者共用 `~/.agents/skills/new-project/`。只選 Claude Code 時，檔案會直接複製到 `~/.claude/skills/`。

```sh
npx skills add moxamax/gate-workflow-skill --skill new-project --global --agent claude-code codex --yes
```

要更新時，執行已安裝技能對應的那一行，再用最後一行確認安裝狀態。

```sh
npx skills update gate-workflow --global
npx skills update new-project --global
npx skills list --global
```

</details>

## 從目標到交付

以下用虛構的首頁示範，假設由 Codex 開發、Claude Code 驗收。完整規則見 [gate-workflow 使用指引](skills/gate-workflow/SKILL.md)。

### 1. 用一句話開始

在目標專案的 Codex 對話貼上這段。

```text
用 $gate-workflow 和我探索首頁方案。我希望一打開就知道有沒有事等我決定。
先用三件工作做一個可點的本機原型，讓我比較兩種排法。選定後再規劃成 issue。
```

規劃者會先看專案現況，再用同一組資料比較最多兩種方案。只想討論時可以說「只在對話示範，不寫檔」。本機原型使用虛構資料，放在 Git 已忽略的 `tmp/`，不改產品、不建單。

| 同樣三件工作 | 打開首頁時看到什麼 |
| --- | --- |
| 只列待決定（推薦） | 顯示「確認型錄封面」和「展開其他工作（2）」，一眼就能找到要決定的事。 |
| 全部列出，待決定置頂 | 依序顯示「確認型錄封面」「整理商品照片」「寄出校稿單」，方便同時看進度。 |

### 2. 試用後直接說要改什麼

```text
選收合版。也讓我知道不決定會怎樣。B 用 Claude，驗收通過後直接合併。
```

規劃者調整示範，讓你試看幾個容易混淆的狀態。

| 情境 | 示範第 2 版的首頁 |
| --- | --- |
| 有一件待決定 | **確認型錄封面** · 今天 15:00 前未確認，印刷會順延一天。 |
| 有待決定事項，但缺少影響資料 | 影響尚未提供。 |
| 正在載入或讀取失敗 | 顯示讀取進度，失敗時提供重試。 |
| 讀取成功，沒有待決定事項 | 目前沒有待決定的事。 |

### 3. 看完整草稿，一次選定整批的動作

規劃者把能單獨交付的成果拆成不同 issue。同一張 issue 內，每個可獨立驗證的階段稱為 **Gate**。這次清單本身就能用，延誤影響可以稍後加，因此分兩張。

| 順序 | Issue 草稿 | 驗收案例節選 |
| --- | --- | --- |
| 1 | 首頁先列出等我決定的工作 | G1-AC1 三件中只有一件待決定時，預設列出該件，展開後能看到其餘兩件。G1-AC2 載入中不顯示空清單。 |
| 2 | 在待決定事項下顯示延誤影響 | 依賴第 1 張的清單。G1-AC1 顯示截止時間和延誤影響。G1-AC2 缺資料時不推斷成沒有影響。 |

上表只摘錄案例。實際對話會附上**最新確認摘要和每張完整草稿**，列出目標、範圍、依賴、測試方式、人工項目、開發者 A、驗收者 B、交付方式與推送效果。

**「喜歡這版」只表示選定方向。** 看到完整摘要後，再明確回覆其中一句。方案改版後要確認最新版。

| 你的回覆 | 接下來會發生什麼 |
| --- | --- |
| `只建單` | 建立並核對兩張 issue，回傳連結後停止。日後可另下開始指令。 |
| `確認這版並派工` | 建立並核對兩張 issue，再依序開發、驗收與交付。這次確認也授權通過後按約定合併與推送。 |

### 4. 回到原對話追進度

假設建單後取得 `#41` 和 `#42`，選擇直接合併，推送只跑自動測試。以下示範一次驗收退件。

1. **規劃者轉為排程者。** 兩張單都建好且核對完成後，才開新的 Codex 對話擔任 `#41` 的 A。A 在專用分支和工作目錄開發，把進度和驗證結果記到 issue。
2. **Claude 擔任 B。** 從空白對話先讀 issue 內文與程式差異，自己驗證，再對照交接留言。發現慢速載入時閃過「沒有待辦」，依 G1-AC2 退回修正（`REWORK`）。
3. **A 修正，B 補驗。** A 補上慢速載入測試。B 重新驗證變更和影響範圍。最終整合通過（`PASS`）後，A 合併、核對內容、執行公開前檢查、推送並結案。
4. **下一張接手。** 排程者核對 `#41` 的實際合併版本，才派新的 A 做 `#42`。新的 A 從自己的 issue 和前置單號、合併版本取得必要背景，不必重讀探索對話。
5. **回報結果。** 排程者對照原目標，列出各張的驗收結果、交付版本、推送與部署狀態、未完成及待人工確認項目。

> **本例的交付回報**　首頁預設只列待決定事項，其他工作可展開。已驗證載入中不誤報空清單，缺少影響資料時有明確提示。`#41`、`#42` 都已合併、推送並結案。沒有待人工確認項目，未部署。

## 平行開發

最終驗收先在隔離位置試合併，記錄受驗版本、目標與候選內容。直接合併與 PR 的本機更新共用一個名額。
目標變動就重新試合併並交給 B 重驗。推送結果不明時，新派送和主分支交付都會暫停，
直到原操作與兩端版本核實。需要支援 `git merge-tree --write-tree` 的 Git。

新批次全都直接合併時，可在核准前選「平行」。例如登入和報表各自開工，權限只等登入合併。
舊批次、沒選平行或有 PR 時仍依序。另開對話只點名報表，就只處理報表。
同機共用 Git 目錄的對話都要用新版，先核清舊工作。無標記的舊單也要用工具認領和排交付名額。

## 共用測試環境

各單優先分開連接埠、資料庫和瀏覽器設定檔。專案可在根目錄 AGENTS.md 用
`gate-resource simulator=ios-local` 指定共用模擬器。A 和 B 都依[共用測試資源](skills/gate-workflow/references/resources.md)
一次排齊該步需要的資源。Orca 收到通知會重查，沒有通知能力時會說明等待原因與續作方式。

工作者失聯不會自動讓位。先核實原工作不能續用、子程序已退出、資源與版本及遠端操作都已查清，
再依原授權續作。各對話只回報自己的交付、進度、等待原因和待決定事項。

## 操作既有 issue

下列指令各自獨立，請換成實際單號。範例假設目前使用 Codex，若改用 Claude Code 開發，可把「B 用 Claude」換成「B 用 Codex」。只查進度不會開工。

```text
用 $gate-workflow 查 issue #41 的進度，只回報目前卡在哪裡。
```

```text
用 $gate-workflow 開始 issue #41，B 用 Claude。
```

```text
用 $gate-workflow 依序開始 issue #41、#42，B 用 Claude。
```

```text
用 $gate-workflow 續作 issue #41，從第一個尚未完成的 Gate 接著做。
```

開始指令不論單張或多張，都由目前對話排程，每張交給一個新對話開發，前後 issue 的脈絡不會混在一起。續作沿用已記錄的 B。若原開發者仍在執行，會回報原工作位置，避免重複派工。建單逾時會先查原單，結果不明時不自動重送。

### 用 bot 調度

在 Orca 也可以每個專案開一個 bot 當調度者，你只跟 bot 說話，bot 不讀 repo。你說「開始 issue 22，B 用 Codex」，bot 只開一個 worker，它自己認領、當開發者（A）、再開 B，做到收尾後自己登記交付。路徑是 你→bot→A→B，你的原話只被轉一次。

bot 開 worker 時照抄 [排程規則](skills/gate-workflow/references/queue.md)「上層是調度者時」的派送句，填入四個欄位：repo 主要 worktree 的絕對路徑、B、你的原話全文、該則 Orca 訊息 id。worker 回報時依序寫 `repo`、`issue`、`結果`、`停止原因`、`最終受驗 SHA`、`合併 SHA`、`deliver`、`next`、`人工確認`、`結案留言`。一次開始多張時依序做，bot 依 `next` 開下一張。

## 驗收與交付規則

- **誰來審。** 由你指定 B。自動派工會核對 A、B 的 agent 類型與模型家族，兩者都必須不同。只換同一工具的模型或對話不符合獨立驗收要求。一張草稿有兩個以上 Gate 時，預設也要指定與草擬者不同類型的 agent [審查草稿](skills/gate-workflow/references/draft-issue.md)。本例每張只有一個 Gate，略過草審，仍保留獨立驗收。
- **何時驗。** 預設每張只做[最終整合驗收](skills/gate-workflow/references/reviewer.md)。涉及外部操作、資料遷移、安全或核心流程時逐 Gate 驗收。最後一個 Gate 和整體預設由同一位 B 分別判定，共用重疊驗證。專案可在 agent 指令中調整驗收節奏與草審規則。
- **如何減少重跑。** [一般唯讀情境測試](skills/gate-workflow/references/scenario-tests.md)只開必要工具。無論使用哪種 agent，只要支援就優先採低推理強度。中斷後按角色和 agent 類型核對紀錄，只補缺題與受影響的題目。B 本身仍依原定要求獨立驗收。
- **如何交付。** 預設在最終整合通過後合併並推送預設分支。[PR 交付](skills/gate-workflow/references/delivery.md)會建立或更新 PR，等待指定的人合併。尚未核准的外部操作或未說明的部署會先停下來詢問。
- **何時暫停。** 核准條件衝突、B 無法取得、驗收受阻、A 反駁退件或[返工達停止條件](skills/gate-workflow/references/rework.md)時，排程者會說明卡在哪裡，依序時暫停後續單，平行時暫停受影響的單。
- **哪些要你確認。** 「人工確認」由你判斷，agent 不代勾。若只剩主觀體感待確認，其餘交付照常完成，issue 保持開啟。

## 執行環境與隱私

開工及探索後的[確認與建單](skills/gate-workflow/references/confirm.md)需要 Python 3.9 以上、Git、已登入 GitHub.com 的 GitHub CLI，以及可寫入 Git 共用目錄、支援 Unix 檔案鎖的環境。同一份 repo 的工作目錄共用操作紀錄，不同 clone 之間沒有共用鎖。

[多張接力](skills/gate-workflow/references/queue.md)需要能開啟獨立對話並取回結果。在 Orca 內使用 [Orca 編排](skills/gate-workflow/references/orca.md)。其他環境若無法自動開新對話，完成第一張後會請你另開對話接續。

[公開前檢查](skills/gate-workflow/references/privacy.md)會在提交、建單、更新 issue、留言、建立或更新 PR、推送前執行。自訂的私人稱呼與專案名只存放在本機。遇到敏感內容或必要檢查無法完成時，停止該操作。

推送預設查完整提交歷史與 GitHub 可讀紀錄。已盤點舊風險並同意分開處理的專案，可啟用差異檢查，逐筆查遠端尚未收到的提交。保護範圍限技能內的操作，無法涵蓋其他工具直接發布的內容或第三方快取。

## new-project

新建或匯入專案時，在 Claude Code 輸入 `/new-project`，或在 Codex 輸入 `$new-project`。這個技能只在你明確叫用時執行。它會盤點現況，建立或整理專案指令，並把 issue 與 Gate 流程交給 `gate-workflow`。

- 先確認誰會使用、是否對外，以及查不到的環境與部署資訊。若 `origin` 屬於別人，先確認要改用哪個 repo。
- 對外專案會盤點存取規則，私下說明誰能讀寫哪些資料。待辦清單只留摘要，不改存取規則。
- 整理 `AGENTS.md`、`CLAUDE.md` 連結與 `docs/README.md`，記下部署條件、本機連線環境、自動檢查和 CI，確認 `.gitignore` 忽略 `tmp/`。完成後 commit，不推送。
- 產品需求文件（PRD）只記範圍、限制與取捨，有內容才建立。技術棧、部署、檢查工具及設計系統的安裝另列為後續工作。

詳見 [new-project 使用指引](skills/new-project/SKILL.md)與[既有專案重整流程](skills/new-project/references/reorganize-existing.md)。

## 維護與測試

| 位置 | 內容 |
| --- | --- |
| [gate-workflow](skills/gate-workflow/) | 主指引、各階段規則及確認派工、隱私檢查、情境測試工具 |
| [new-project](skills/new-project/) | 專案盤點流程與文件模板 |
| [tests](tests/) | 兩個技能的情境案例、交接範例和程式測試 |

修改後執行靜態檢查，再依 [TESTING.md](TESTING.md) 選擇受影響的測試。

```sh
python3 scripts/check_skills.py
```
