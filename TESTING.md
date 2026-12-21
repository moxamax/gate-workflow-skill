# 維護與測試

本專案以一般修改方式維護。不要用 Gate 管理 Gate。從 repo 根目錄執行以下檢查。

```sh
python3 -B scripts/check_skills.py
python3 -B -m unittest discover -s tests
```

Python 3.9 以上，Git 需支援 worktree，使用一般使用者權限。開發時可選用 `python3 -B -m unittest discover -s tests -p 'test_gate.py'` 或 `python3 -B -m unittest discover -s tests -p 'test_privacy.py'`。變更交付或公開檢查要跑全套。

| 檢查 | 能證明什麼 | 限制 |
| --- | --- | --- |
| 靜態檢查 | skill 名稱、說明、主檔大小和相對連結 | 不判斷規則含義 |
| [工作流程](tests/test_gate.py) | 從外部目錄呼叫安裝副本，測試授權紀錄、派送與回報重用、來源過濾、人工確認、版本、回執遺失和寫入次數 | 假 gh、攔截 push，不連實際驗收者。無法證明上線後的權限隔離 |
| [隱私](tests/test_privacy.py) | 提交前內容、歷史與遠端檢查、錯誤遮蔽及專案獨立入口。專案測試只複製掃描器，不含 gate.py | 只用虛構資料，不能涵蓋未知敏感詞 |
| [情境工具](tests/test_claude_case.py) | 本機替身檢查提示指紋、費用重送與中斷 | 不連 Claude，不代表實際答對 |

## 分階段交接

每個階段完成時，把目標、基準 commit、改動範圍、檔案雜湊、指令、觀察結果與限制留在已忽略的 `tmp/`。預留一份不含原作者結論的版本給審查者。刪除檔案也列入清單。不要把使用者的原始資料、機密或完整私人日誌交給其他服務。

另一個 agent 可先查檔案、執行適用檢查、給出可重現反例，再對照原結論。若只能檢查文字，明記唯讀靜態審查。變更後重查受影響項目。結果留在交接資料和回覆，不再把每次實測附加到同一張表。

需要判讀語意時，從 [Gate 情境](tests/gate-workflow-scenarios.md) 或 [new-project 情境](tests/new-project-scenarios.md) 選受影響題目。在乾淨對話只給角色、必要指引和題目，逐項對照預期。不要把舊版測試筆數當新版的通過率。舊版測試保留在 README 列出的 Git 基準。
