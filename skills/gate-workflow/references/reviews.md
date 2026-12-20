# A 本機比對驗收回合

只供 A 私下核對。flow 2 的[交付](delivery.md)須有可回讀的有效回合，缺失不能交付。GitHub issue 仍是唯一正式進度。按[開發流程](development.md)派送、
[結果處理](results.md)核實和留言，再依[退件規則](rework.md)接續。
下列三個動作不派工、不寫 GitHub、不放行。不把資料帶入 B 的 prompt、留言或提交。
flow 1 的影子比對缺失、失敗、回傳 pending 或結果不明，只在本機標「待核對」，不推定為零，
不重派、不停單。原本必要的工具、回執、留言或證據缺失仍依原規則停止。

flow 2 依[正式派送](routing.md)增加 review_open 輸入。只做影子比較的失敗不改動判斷，
正式動作缺資料就不能發回合、取得派送文字、勾選或交付。flow 1 沿用原流程。

## 時機與輸入

依[工具契約](confirm.md)保留私有請求。從安裝目錄呼叫，root 指向受驗 worktree。
每次一份 JSON，action 按下列時機替換。

```sh
python3 -B "$skill/scripts/gate.py" --root "$root" "$action" < "$request"
```

共同欄位為 role（A）、ticket（完整認領票據）、handoff（已回讀交接留言的 id、
updated_at、body）和 context。context 含 issue、gate（正整數）、worktree（核實的
絕對路徑）、handoff（同一留言的整數 id）、head 和 bases。bases 以 gate、
integration 作鍵，只列本輪受驗範圍，各填實際 base，補驗填補驗起點。
含 integration 時 context 另帶 branch、target、tree。版本皆用小寫完整 SHA。

1. 寫完交接、派 B 前用 `review_open`，另帶 request（本次新 UUID）。
   opened 回 round。同一請求重試沿用 request 和回合。確實重新派送才換 request。
   取得代號不代表可重新啟動 worker。
   只有未派出或失聯、沒有收到任何回報，才考慮 replaces。先核實上一輪確定結束、
   沒有回報紀錄，且原流程允許重派時，在新請求首次呼叫另加 replaces。
   填上一輪的 round、原 receipt
   （確認從未就緒才填 null）和 source（本次核查來源定位）。重試原樣保留。
   已核實無回報的回合不列入 history，不補空值。
   B 有回報「判讀不獨立，未給結論」時禁止用 replaces。這是有回報的一輪，
   依第 3 步記錄，history 包含這則原因留言的 id，不計退件。重派只換 request。
   逾時不代表結束，狀態未明不能自行重派或排除。
2. B 就緒後用 `review_ready`，另帶 round 及 receipt。成功為 ready。
   receipt 含 environment（orca 或 local）、dispatch、ready、worker、targets。
   Orca 分別取 B 的完整 ctx_ 派送代號、該次就緒回執的唯一定位、實際 session。
   其他環境填可查證的啟動代號、就緒紀錄定位和執行者。不能用 A 的派工或接手回執。
   targets 依 [開始與接手](confirm.md) 填實際雙方 roles、families。
3. A 核對並依原流程寫完結論、回讀成功後用 `review_record`。沿用第二步欄位，
   加 body（最新完整 issue 內文）、comment（結論留言，格式同 handoff）、current
   （收到時版本、工作區與候選仍有效的布林值）、history 和 report。
   history 依[讀取留言](comments.md)及原回執逐輪查核，列本 Gate 歷次含本次的
   結論留言 id，按派送先後，不列分析引用或重送。無法還原填 null，不可略去舊輪。
   report 從實際回報及其環境取 context、dispatch、worker、targets，
   另列 independent（有獨立聲明且已核實為 true，否則 false）及 scopes。
   scopes 鍵同 bases，每側各有 verdict（PASS、TRIM、REWORK 或驗收受阻）、
   cases（案例編號對 pass、fail、blocked 或 na）和 evidence（非空證據定位）。
   判讀不獨立且未給結論時用空 scopes。只在本機關聯核實過的結論和證據。
   缺聲明時即使漏填 independent 也視為不獨立。拒收已取代或已有結果回合的遲到回執。
   flow 2 逐側核對案例編號。版本或內文變動時重做交接，不把原回報當成新版本結論。
   recorded 的 returns、reworks 為本關累計退件和 REWORK，合派一次只加一輪。
   修正換 head 保留前輪，收到時已失效或不獨立不加次。重送原資料不重計。
   首次寫入時交接或結論留言是 external 就回 pending，不寫入。回 pending 時先用
   [comment_index](comments.md) 查交接、結論留言是不是 external。

工具在共用 Git 目錄的 gate-workflow/reviews.sqlite3 只留定位、摘要和計數所需分類。
flow 2 的正式動作也核對此檔及[本機裁決](routing.md)。回讀使用留言索引相同的分頁與指紋方法，在鎖外查 GitHub，
再核對票據與本機輪次。工具能查出登記資料間的矛盾、原文變動和漏輪，
不能證明環境回執真偽、A 是否如實登記所有輪次、B 的原意或證據充分性。
這些仍由 A 回查環境、原文與源頭。
