# 本專案的公開前檢查

從 repo 根目錄執行。這支入口只接受本 repo 的 GitHub origin 和它所在的工作區。共用技能的內容掃描，保留 Git 共用目錄的私人詞庫、舊提交清單和稽核設定。它不需要安裝技能、啟動 Gate 或讀寫工作帳本。

```sh
python3 -B scripts/project_privacy.py --root "$PWD" check < tmp/text.json
python3 -B scripts/project_privacy.py --root "$PWD" staged < tmp/message.json
```

兩者的輸入都是完整 JSON 字串。前者檢查待公開文字。後者在只暫存本次明確路徑後，檢查提交訊息、身分和暫存內容。只提交原樣通過的版本。檢查結果不能取代使用者授權。

下列動作沿用[公開前檢查的掃描範圍](../skills/gate-workflow/references/privacy.md)。本專案 issue 採一般 Markdown。只有使用者明確授權的寫入才能執行。從 Git 取回實際分支和完整 SHA，逐項核對待送內容。

```sh
python3 -B scripts/project_privacy.py --root "$PWD" history < tmp/head.json
python3 -B scripts/project_privacy.py --root "$PWD" audit < tmp/head.json
python3 -B scripts/project_privacy.py --root "$PWD" github < tmp/github.json
python3 -B scripts/project_privacy.py --root "$PWD" push < tmp/push.json
python3 -B scripts/project_privacy.py --root "$PWD" tag < tmp/tag.json
```

`history` 和 `audit` 接受完整 commit SHA 的 JSON 字串，後者會唯讀查 GitHub。推送輸入只有 `branch`、`head`，標籤輸入只有 `tag`、`head`。舊版 `issue/*` 分支保留，禁止經此入口推送或開 PR。若推送會帶出這些分支尚未進遠端 main 的提交，先停下核對。操作受阻或結果不明，查明前不重送、不改用裸 Git 或 gh 繞過。

本專案的 `github` 入口接受一份 JSON 物件。每次只送一筆。

| action | 其餘欄位 |
| --- | --- |
| `issue` | title、body |
| `edit` | number 和需要修改的 title、body 或 state（open／closed） |
| `comment` | issue 或 PR 的 number、body |
| `edit-comment` | number 為留言 ID，另給 body |
| `pr` | title、body、head、base |
| `edit-pr` | number 和需要修改的 title 或 body |

審查採用原始檔、測試和差異。只交付檢查所需的資料。紀錄裡用角色、相對路徑和虛構案例，省略機密、個人資訊、機器路徑與工作識別碼。

修改掃描器或本入口時，公開前先跑完整的 `test_privacy.py`，請審查者核對本次改動有沒有削弱既有保護。若本機缺遠端 main 的提交，先執行 `git fetch origin main` 再查。遇 `unreleased_issue`，以 `git log origin/main..HEAD` 和未交付分支核對重疊。保留原分支，在乾淨的遠端基準上只帶入獲准的維護修改並重驗，不發布舊 issue 的工作。日後若要處理舊工作，先由使用者決定範圍。
