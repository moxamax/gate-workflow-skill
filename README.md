# Orca 工作流程技能包

`gate-workflow` 讓其他專案依 GitHub issue **開發 → 獨立驗收 → 自動交付**。需求清楚就直接開始，還在比較方案才探索。另有 `new-project` 協助整理專案指引。

**維護這份 repo** 直接依 [AGENTS.md](AGENTS.md) 開發與[測試](TESTING.md)。本專案不啟動 Gate。每階段保留可供另一位 agent 獨立複查的版本與證據。公開前使用[專案專用檢查](docs/maintenance.md)。

## 怎麼用

| 你說的話 | 接著會發生什麼 |
| --- | --- |
| 「首頁有點亂，先看看兩種改法」 | 示範差異，等你選定，不自動建單 |
| 「把這版需求建成 issue，先別開工」 | 只建立核准的單，核對後停止 |
| 「用 $gate-workflow 開始 #41，B 用 Claude，直接合併，推送只跑測試」 | 核對原始授權後開新對話，在隔離工作區開發，原對話只派工並轉達結果。環境開不了新對話時才由原對話開發。若 A 是 Codex，交 Claude 驗收。確認有效 PASS 和人工項目後自動快轉、推送並結案。推送會觸發自動檢查或部署時，等結果成功才回報完成 |
| 「依序做 #41、#42，交付用 PR」 | 先完成 #41。PR 等指定的人合併，核對後才輪到 #42 |
| 「依序做 #41、#42，直接合併」，途中 #41 要等你回應 | 暫停 #41，先做已核准且不依賴它的 #42。你回應後，等 #42 完成或暫停再接回 #41，合入最新版並重驗 |
| 「續作 #41」 | 先查持有者、版本與遠端操作。只在原工作者確實結束時換人 |
| 「只查 #41」 | 回報上次紀錄和目前可核實的狀態，不接手或修改 |
| 「這個小修改不走 Gate，直接推上 main」 | 確認沒有推進中的工作（已暫停且沒有 PR 或待查遠端結果的不算），通過隱私檢查後推送這個 commit |
| 「#41 不做了，關掉就好」 | 確認 #41 沒有進行中的工作，只關閉，不留言也不改內容 |
| 「#41 處理好了，把結果留言在上面再關掉」 | 同樣先確認 #41 沒有進行中的工作，留言通過隱私檢查並確認送出後才關閉 |
| 「#41 還沒開工，需求改成這樣，幫我留言」 | 先給你看全文，同意後代為留言並回讀，不改內文。已開工的單要先暫停才能留言，續作時重新核准和驗收 |

agent 代發的留言開頭會自動加上「🤖 由 agent 代發」標記。這只方便辨認，沒有標記不代表一定是你本人所寫。

每張工作只保留一份本機紀錄。驗收結果綁定需求和受驗版本，換人會撤銷舊執行權。版本改變重新驗收，只勾選 `## 人工確認` 的方塊則沿用原結果。結果不明先查帳。提到 issue 的訊息最後附狀態卡，🔴 才需要你回應。沒有背景服務，等待外部合併或使用者決策後須在對話中接續。實際授權、派送來源與證據可信度仍由執行者核實。

個人 repo 只受理擁有者撰寫、編輯的 issue 與留言。組織 repo 則須在原始對話指定一個 GitHub 個人帳號。其他人的留言不交給 AI，也不影響需求版本。即使用擁有者帳號發言，也不能靠留言核准推送或驗收。

## 版本與限制

- 新版使用一般 Markdown issue，適用同一 clone 的循序工作。詳見[技能入口](skills/gate-workflow/SKILL.md)、[操作手冊](skills/gate-workflow/references/operations.md)及[後續功能清單](docs/advanced-features.md)。
- 新舊 CLI 和紀錄格式不相容。開始前先核對既有工作。新版不匯入舊票據，不自動改舊帳本或清理工作區。已直接合併且推送、只缺交付登記的舊單，經使用者明確授權可依[補登步驟](skills/gate-workflow/references/legacy.md)處理。舊版有在途工作時先用原版處理，不並行混用。
- 改寫前基準 `14819318aed4ca7daa986fb205cc2b0f99f33d16`。原始碼、舊指令與測試可從該提交查閱，例如 `git show 14819318aed4ca7daa986fb205cc2b0f99f33d16:README.md`。保留[歷史實測紀錄](docs/testing-history.md)。
- 執行需要 Python 3.9 以上、Git、gh、GitHub.com origin 與 Unix 檔案鎖。私人 repo 只擋機密，公開 repo 另擋個資。推送只查新提交，第一次推到公開 repo 時會完整檢查一次，舊內容也可能擋下，詳見[檢查範圍](skills/gate-workflow/references/privacy.md)。
- 程式檢查驗收回合、證據和版本是否相符。使用者授權由原始對話核對，驗收者身分由實際派送和回報紀錄核對。能任意改寫本機紀錄或直接發布的帳號仍可繞過這些檢查。

## 安裝與更新

下列指令取得遠端已發布的版本，本機修改不會自動同步。先安裝 Node.js，再用 [`npx skills`](https://github.com/vercel-labs/skills) 安裝需要的技能。安裝程式會記錄來源，供日後更新。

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

## new-project

新建或匯入專案時，在 Claude Code 輸入 `/new-project`，或在 Codex 輸入 `$new-project`。這個技能只在你明確叫用時執行。它會盤點現況，建立或整理專案指令，並把 issue 與 Gate 流程交給 `gate-workflow`。

- 先確認誰會使用、是否對外，以及查不到的環境與部署資訊。若 `origin` 屬於別人，先確認要改用哪個 repo。
- 對外專案會盤點存取規則，私下說明誰能讀寫哪些資料。待辦清單只留摘要，不改存取規則。
- 整理 `AGENTS.md`、`CLAUDE.md` 連結與 `docs/README.md`，記下部署條件、本機連線環境、自動檢查和 CI，確認 `.gitignore` 忽略 `tmp/`。完成後 commit，不推送。
- 產品需求文件（PRD）只記範圍、限制與取捨，有內容才建立。技術棧、部署、檢查工具及設計系統的安裝另列為後續工作。

詳見 [new-project 使用指引](skills/new-project/SKILL.md)與[既有專案重整流程](skills/new-project/references/reorganize-existing.md)。
