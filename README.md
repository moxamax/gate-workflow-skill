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

一次開始多張 issue 時依序執行，每張由一個同類型的新 session 完成：

```text
開始 issue 22，23；B 用 Codex。
```

規則以 [`skills/gate-workflow/SKILL.md`](skills/gate-workflow/SKILL.md) 與其 `references/`
為準。使用者會遇到的事：

- **要指定**：Agent B，以及 issue 草稿的審查者（兩個以上 Gate 的草稿才審；單一 Gate 要審時
  自己說）。兩者都必須是與開發者不同類型的 agent；沒指定時 agent 會問，不會自己選。
- **要核准**：issue 草稿，內容含 Gates、驗收案例、測試邊界、驗收節奏（預設只做最終整合驗收；
  有 Gate 涉及外部操作、資料遷移、安全或核心流程時逐 Gate 驗收）、交付模式與外部操作。
- **專案可以調整**：驗收節奏與草稿審查的預設，寫在專案的 agent instructions 即可。
- **自動進行**：開始 issue 後的開發、獨立驗收、退件修正、下一個 Gate，以及最終整合 PASS
  後的收尾（預設直接合併並 push 預設 branch）。
- **會停下來等你**：開發者反駁驗收意見、返工熔斷、驗收受阻、Agent B 無法取得、收尾的例外
  情況，以及 PR 交付後待合併。多張 issue 時，任何一張停下來，後面的就不開始。
- **只有你能做**：issue 內文「人工確認」的項目。沒勾完時其餘收尾照做，issue 保持開啟。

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
