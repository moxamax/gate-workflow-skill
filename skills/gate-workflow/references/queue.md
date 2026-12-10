# 依序執行多張 issue

使用者一次要求開始或續作兩張以上 issue（例如「開始 issue 22，23；B 用 Codex」）時依本檔執行。
只有一張時不適用，由目前 session 依 [SKILL.md](../SKILL.md) 擔任 Agent A。

收到指令的 session 是**排程者**：排順序、開 issue session、收結果，並轉達使用者的決定。
每張 issue 由一個與排程者同類型、從空白對話開始的 **issue session** 擔任該 issue 的 Agent A，
依 SKILL.md 第 2 到 5 節做到收尾完成或停止條件。一個 issue session 只做一張 issue；issue 的
內文、diff、開發與驗收都留在 issue session。排程者只讀 repo 的 agent instructions、各張
issue 是否存在與開啟、留言中的 Agent B 紀錄，以及各張的回報。

## 開工前

1. 順序依使用者列出的順序；同一時間只有一張 issue 在進行。
2. Agent B 由使用者指定，可一次指定整批或逐張指定，類型必須與排程者不同。使用者沒指定時，
   只有每一張都已有 SKILL.md 第 2 節的 B 紀錄才開工；否則只請使用者指定 B 並停止，
   這時還沒有任何 issue session。
3. 確認每張 issue 存在且未關閉，主要 worktree 在預設 branch 且沒有未提交變更（每張的收尾
   都要合併回這裡）；不符時列出並停止。

## 每張 issue

1. 開一個同類型的新 session，交給它一句話 prompt，只含：使用 `gate-workflow` 技能開始
   （或續作）issue #<編號>、Agent B 的指定、「你是這張 issue 的 Agent A，只做這一張；做到收尾完成或
   停止條件後，依 queue.md 的回報格式回報並停止」，以及本檔的絕對路徑。
2. 等它回報。這段期間排程者結束回合，由環境的通知叫醒。
3. issue session 的回報只含：issue 編號、結果（`已結案`、`已交付待合併` 或 `停止`）、最終受驗
   SHA、合併結果 SHA、issue 狀態、未勾選的人工確認項目，以及停止原因與需要使用者決定的事
   （因反駁停止時，逐條附 B 的證據與 A 的反證）。
   這份回報取代 delivery.md 收尾最後一步的回報內容，其餘細節留在 issue 紀錄。
4. 結果為 `已結案` 時，排程者核對合併結果 SHA 已在預設 branch、主要 worktree 乾淨，再回到
   第 1 步，為下一張開另一個新 session。人工確認未勾而 issue 保持開啟仍算 `已結案`，待確認
   項目留到最後一併回報。

## 佇列停止

出現下列任一情況，佇列停在這一張，其後的 issue 保持未開始：

- issue session 回報 `停止`：SKILL.md、rework.md 與 delivery.md 的任一停止條件，例如反駁、返工熔斷、
  驗收受阻、Agent B 無法取得、合併衝突、合併後驗證或 push 失敗。
- 回報 `已交付待合併`（PR 交付）：下一張會從還沒有這張成果的預設 branch 開始。
- issue session 沒有回報就結束，或狀態無法確認：同一張 issue 只能有一個 Agent A，確認原
  session 已結束之前維持現狀。
- 第 4 步的核對不符。

停止時向使用者回報：已結案的 issue、停在哪一張、回報中的停止原因與待決定事項原文，以及
尚未開始的 issue。使用者決定後，
把決定送回同一個 issue session 讓它續作（方式見「開 issue session 的方式」）；該 session
已無法使用時，另開新 session 續作該 issue，它從 issue 紀錄接續。這一張結案後，佇列從
下一張繼續。

全部結案後，逐張回報結果、合併結果 SHA、issue 狀態與待人工確認項目。

## 開 issue session 的方式

- **Orca 內**：開 session 與送回決定都依 [orca.md](orca.md)「開 issue session」。
- **其他環境**：用能開同類型空白對話並取回其回報的機制。沒有這種機制時，目前 session 擔任
  第一張的 Agent A，結案後停止，請使用者另開 session 做下一張。
