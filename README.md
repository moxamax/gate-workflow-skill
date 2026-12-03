# Kai 的 Orca 工作流程技能包

這個 repository 提供兩個可獨立觸發、也可透過 [`npx skills`](https://github.com/vercel-labs/skills) 一起安裝與更新的 agent skills。

| Skill | 用途 |
| --- | --- |
| `gate-workflow` | 以人工核准編排垂直切片 issue、Gate worktree、開發、獨立驗收、返工與合併／PR 交付。 |
| `orca-clean-orphan-workspace` | 安全清除 Orca 側邊欄的 `Unknown`／孤兒工作區，同時保留底層資料夾與 Git 資料。 |

## 一次安裝兩個 skills

需要 Node.js。以下指令會安裝兩個 skills，並讓 `npx skills` 記錄來源以供後續更新：

```sh
npx skills add moxamax/gate-workflow-skill --skill '*' --global
```

安裝程式會詢問目標 agent；選擇實際使用的 Codex、Claude Code 或其他相容 agent 即可。若只想安裝其中一個：

```sh
npx skills add moxamax/gate-workflow-skill --skill gate-workflow --global
npx skills add moxamax/gate-workflow-skill --skill orca-clean-orphan-workspace --global
```

如果以前已從本 repo 安裝過單一的 `gate-workflow`，請重新執行一次「一次安裝兩個 skills」指令。這會登記新的多技能目錄與第二個 skill；之後即可正常更新。

## 更新與確認

同時更新這個技能包的兩個 skills：

```sh
npx skills update gate-workflow orca-clean-orphan-workspace --global
```

確認安裝狀態：

```sh
npx skills list --global
```

## 使用

可直接描述需求讓 agent 自動選用，或明確指定：

```text
使用 $gate-workflow 實作已核准的 issue；Agent B 使用 Claude。
```

一次開始多張 issue 時依序執行，Agent B 一樣要指定：

```text
開始 issue 22，23；B 用 Codex。
```

收到指令的 session 只當排程者。每張 issue 由一個同類型的新 session 從頭做到收尾，結案後
才為下一張開另一個新 session，避免單一對話的 context 被撐爆。任何一張停下來（例如反駁、
熔斷、驗收受阻，或 PR 交付後待合併），後面的 issue 就不開始，等使用者決定。

Agent B 必須與開發者是不同類型的 agent，且未參與該 Gate 開發；後續 Gates 沿用指定。
每次驗收都從空白對話開始（新 session，或在使用者指定的既有目標開新對話）。B 只收到
定位資料與 `references/reviewer.md`，先依 issue、diff 與自己重跑的結果獨立判讀，再對照
開發者寫在 issue 交接留言的說法。同一 Gate 第三次 `REWORK`，或 `TRIM` 與 `REWORK`
合計第四次退件時，停止自動返工並交由使用者決定。驗收案例有穩定編號，B 的每個問題都註明
編號與證據；開發者逐條分成修正或反駁，有任一條反駁就在修改前停止，交由使用者決定。

Gate 採可獨立展示或驗證的垂直切片，小 issue 可以只有一個 Gate。核准前，issue 草稿一定交給
另一種 agent（另一個 LLM）在新 session 審查，例如 Claude 草擬就由 Codex 或 Gemini 審查，
從零決策、可驗證與精簡三個視角檢查；可指定由哪個 agent 審查，只有使用者明確說略過才略過。核准 issue 時一併約定
測試邊界與驗收環境；適合自動測試的邏輯以一個行為、一個失敗測試、一個最小實作逐段完成，
每個 Gate 同步必要文件後交給獨立驗收者。這沿用 `to-tickets` 的切片與 `tdd` 的測試精神；
Gate 自行編排 commit、審查與交付，不再套用整套 `implement` 流程。

專案規則決定直接合併或 PR 交付，未指定時預設直接合併。開始 issue 包含本機開發、該 issue
進度紀錄，以及最終整合 PASS 後的收尾，不自動授權雲端設定或部署。最終 PASS 後直接收尾，
不另問；只有專案要求另一位決定者核准、使用者說過先不要收尾，或 push 會觸發 issue 沒列的
部署時才停下來問。PR 交付後等待指定的人合併，issue 與 worktree 保留至實際結案；合併後
清除 worktree、本機與遠端 branch 並關閉 issue。issue 內文的「人工確認」checkbox 還沒全部
勾選時，其餘收尾照做，issue 保持開啟等使用者確認。截圖等驗收證據放在 issue worktree 之外，
清理 worktree 後仍保留。

```text
使用 $orca-clean-orphan-workspace 清除 Orca 側邊欄的 Unknown 專案，保留底層資料夾。
```

`orca-clean-orphan-workspace` 只允許 metadata-only 的 `forget-local` 路徑；它不會授權刪除目標 worktree、repository 或其檔案系統內容。

## Repository 結構

```text
skills/
├── gate-workflow/
│   ├── SKILL.md
│   ├── agents/openai.yaml
│   └── references/
│       ├── reviewer.md
│       ├── draft-review.md
│       ├── orca.md
│       ├── queue.md
│       └── delivery.md
└── orca-clean-orphan-workspace/
    ├── SKILL.md
    ├── agents/openai.yaml
    └── references/renderer-forget-local.md
scripts/check_skills.py           # 靜態檢查
tests/gate-workflow-scenarios.md  # 情境測試
TESTING.md                        # 測試方式與實測紀錄
```

修改 skill 後依 [TESTING.md](TESTING.md) 執行靜態檢查與受影響的情境測試。
