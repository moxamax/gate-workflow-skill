# Orca 工作流程技能包

這個 repository 提供可透過 [`npx skills`](https://github.com/vercel-labs/skills) 安裝與更新的 agent skill。

| Skill | 用途 |
| --- | --- |
| `gate-workflow` | 從目標探索、示範與核准草稿，到 issue 開發、獨立驗收、返工與合併／PR 交付。 |
| `new-project` | 建立新 repo 的 `AGENTS.md`、`CLAUDE.md` 連結與 `docs/README.md`，或重整既有、剛匯入專案的 agent 指令與文件。只能手動叫用。 |

## 安裝

需要 Node.js。以下指令會安裝 skill，並讓 `npx skills` 記錄來源以供後續更新：

```sh
npx skills add moxamax/gate-workflow-skill --skill gate-workflow --global
```

安裝程式會詢問目標 agent；選擇實際使用的 Codex、Claude Code 或其他相容 agent 即可。

`new-project` 另外安裝：

```sh
npx skills add moxamax/gate-workflow-skill --skill new-project --global --agent claude-code codex --yes
```

`--agent` 要同時列 `codex`，`~/.claude/skills/new-project` 才會是指向 `~/.agents/skills/new-project/` 的連結；只列 `claude-code` 時，檔案會直接複製進 `~/.claude/skills/`。

## 更新與確認

```sh
npx skills update gate-workflow --global
npx skills update new-project --global
```

確認安裝狀態：

```sh
npx skills list --global
```

## 使用

想先看成果時，可以從一句目標開始。

```text
用 $gate-workflow 和我探索首頁方案。我希望一打開就知道有沒有事等我決定。
先用三件工作示範，選定後幫我規劃成 issue。
```

規劃者會用同一個例子比較最多兩種做法，再把選定的行為與示意細節分開記。
只想討論時不寫檔。需要試手感時可明確要求本機原型，使用虛構資料，放在已忽略的
`tmp/`。選定方向後會看到確認摘要和完整草稿。

- 回覆「只建單」即可建立所列 issue，全部核對後停止。
- 指定獨立的 B 並確認交付條件後，可直接回覆「確認這版並派工」。規劃者核對建單後
  會開新的 A，結果帶回原對話。這次確認也包含最終整合 PASS 後依約定交付。

建單結果不明會先查原單。已有 A 執行時會指出原工作位置，避免重複派送。
若清單和延誤影響可各自交付，也可一次確認兩張。兩張都建好才開始第一張。
第一張的 PR 待合併時會等待。確認合併版本與交付狀態後，第二張只帶必要的前置定位接手。
最後回到同一段對話，對照原目標列出已完成、待確認及未完成的部分。

探索後的[確認與建單](skills/gate-workflow/references/confirm.md)使用 Python 3.9 以上、
Git 和已登入 github.com 的 GitHub CLI。需要能在 Git 共用目錄寫入操作紀錄的 Unix 環境。
同一份 repo 的 worktree 共用紀錄，不同 clone 之間沒有共用鎖。

已有 issue 時也能直接開始。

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
- **減少重跑**：逐 Gate 時，最後一段與整體預設交同一位 B 分別驗收。
  若專案另有 [agent 情境測試](skills/gate-workflow/references/scenario-tests.md)，
  一般 Claude 唯讀題用低推理強度，中斷後只補缺題與受影響的題目。
- **[公開前檢查](skills/gate-workflow/references/privacy.md)** 會掃描提交、issue、留言與 PR。
  推送預設查完整歷史和 GitHub 紀錄。已盤點的 repo 可按專案啟用差異檢查，逐筆核對遠端尚未收到的提交。
  自訂稱呼與專案名只放本機。此保護限技能流程內的操作。
- **自動進行**：開始 issue 後的開發、獨立驗收、退件修正、下一個 Gate，以及最終整合 PASS
  後的收尾（預設直接合併並 push 預設 branch）。
- **會停下來等你**：issue 的核准條件互相衝突、開發者反駁驗收意見、返工熔斷、驗收受阻、Agent B 無法取得、收尾的例外
  情況，以及 PR 交付後待合併。多張 issue 時，任何一張停下來，後面的就不開始。
- **只有你能做**：issue 內文「人工確認」的項目。沒勾完時其餘收尾照做，issue 保持開啟。

### new-project

只能由使用者明確叫用：Claude Code 輸入 `/new-project`，Codex 輸入 `$new-project`。新專案與從
GitHub 匯入的專案都用它；它寫的 `AGENTS.md` 把 issue 與 Gate 交給 `gate-workflow`，兩個技能在
同一個 repo 一起改，規則才不會對不上。規則以
[`skills/new-project/SKILL.md`](skills/new-project/SKILL.md) 為準。使用者會遇到的事：

- **會問你**：誰在用、是否對外（例如 SaaS）；`origin` 是別人的 repo 時要用哪個自己的 repo；
  查不到的部署與環境。
- **會列給你**：公開網址的專案，存取規則裡誰不用登入就能讀寫什麼，詳情私下交付，backlog 只留一般摘要。不改規則。
- **會寫**：`AGENTS.md`（含「部署與環境」：push 預設 branch 會部署到哪裡、本機開發連到哪個環境的資料；以及專案現有的自動檢查指令與 CI）、`CLAUDE.md` 連結、
  `docs/README.md`，並確認 `.gitignore` 忽略 `tmp/`。完成後 commit，不 push。
- **PRD**：只寫範圍、不做的事、限制與取捨；行為以 code 與測試為準。還沒有內容時不建。
- **不做**：不搭技術棧、不設定部署、不安裝檢查工具或 design system；這些列為交付時的下一步。

## Repository 結構

```text
skills/
└── gate-workflow/
    ├── SKILL.md
    ├── agents/openai.yaml
    ├── scripts/
    │   ├── gate.py
    │   ├── privacy.py
    │   └── claude_case.py
    └── references/
        ├── draft-issue.md
        ├── explore.md
        ├── confirm.md
        ├── privacy.md
        ├── scenario-tests.md
        ├── draft-review.md
        ├── reviewer.md
        ├── rework.md
        ├── orca.md
        ├── queue.md
        └── delivery.md
└── new-project/
    ├── SKILL.md
    ├── agents/openai.yaml
    ├── references/reorganize-existing.md
    └── templates/
        ├── AGENTS.md
        └── docs-README.md
scripts/check_skills.py           # 靜態檢查
tests/test_claude_case.py         # Claude 唯讀情境工具測試
tests/test_gate.py                # 確認、建單與派工測試
tests/test_privacy.py             # 發布前的隱私與機密檢查
tests/gate-workflow-scenarios.md  # 情境測試
tests/new-project-scenarios.md    # 情境測試
TESTING.md                        # 測試方式與實測紀錄
```

修改 skill 後依 [TESTING.md](TESTING.md) 執行靜態檢查與受影響的情境測試。
