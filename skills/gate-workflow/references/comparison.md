# A 比較判斷

本頁的 review_compare 只供已接手的 A 私下執行。flow 2 的正式交付另見[交付核對](delivery.md)。每個判斷點可以單獨比較，不必等上一輪先比較。
正式流程仍依 [開發](development.md)、[驗收結果](results.md)、[退件](rework.md)
與[交付](delivery.md)。比較不會寫 GitHub、啟動 B、變更名額或授權操作。
程式只能核對 A 登記的資料，不能證明 B 的原意、證據充分性或授權意圖。

flow 2 的[正式派送](routing.md)與交付沿用此快照、facts 及原回合。舊格式登記也見該檔。
review_compare 的 guess、差異與 basis 只留在 A。

## 先登記再看結果

先讀核准內文、專案規則與後續明確裁決。A 自己核實同一問題、風險、反駁、
獨立性及證據，先在私有請求填完 guess 和理由，再執行。不要把比對資料或結果給 B。
只用安裝目錄的 CLI。root 為受驗工作區，request 指向私有 JSON 檔案。

```sh
python3 -B "$skill/scripts/gate.py" --root "$root" review_compare < "$request"
```

- role 填 A，ticket 用原認領票據。request 欄填這次的新 UUID。重試保留整份請求。
  本機先固定內文、快照、判斷和請求的指紋，才回讀並比較。修改判斷要另取 UUID。
- guess 含 step（下節代碼）、returns、reworks（本關累計非負整數）、deliver
  （可否開始交付的布林值）及 reason（非空理由）。理由供 A 回查，不由程式評語意。
- body 是最新已核實的完整內文。plan 是下節的結構化快照。編輯後重新核准或核實
  合法進度，重取指紋。程式不從留言猜測授權。
- review 在本關尚無驗收時填 null。比較已記錄的回報時，填本關最新一輪
  [review_record](reviews.md) 完整原請求。沿用當時 body，外層 body 則用最新內文。
  必須先完成正式紀錄及回合核對。若舊輪無法核實，只能待核對。
- facts 的布林欄位全部明填。started 是有開始指令，prepared 是開發與必要驗證已完成，
  verified 是案例、證據及適用性已逐項核實，authorized 是交付授權齊備，manual 是有
  未勾人工項。disputed 是仍有反駁，recurring 是根因分析後同一問題再發，
  risk 是本次 REWORK 另須做根因分析。另填 bases（依正式流程獨立核對的各範圍
  實際起點，格式同 context.bases，尚未驗收填空物件）、pr（待合併 PR 整數編號，
  沒有填 null）。人工待辦只影響結案，不替代必要驗證。

## 快照和結果

plan 的 approved 填 A 核實的核准來源定位。fingerprint 為核准內文的指紋，
沿用 [留言核對](comments.md) 的 CRLF 轉 LF 和 JSON 字串雜湊。以下從已核實、
含 body 欄位的 JSON 取得，不要用終端輸出重打原文。

```sh
python3 -c 'import hashlib,json,sys; b=json.load(sys.stdin)["body"].replace("\r\n","\n"); print(hashlib.sha256(json.dumps(b,ensure_ascii=False).encode()).hexdigest())' < "$approved"
```

- cadence 為 each（逐 Gate 驗收）或 final（只做最終整合驗收，未指定時預設）。
  method 為 merge（直接合併，預設）或 pr（PR 交付）。overrides 預設空物件。
  已核准的專案規定或使用者變更優先，在 overrides 下以 cadence 或 method 為鍵，
  值含 value（同上述代碼）及 source（實際核准定位）。主欄位和覆寫值都填生效值。
  例如內文未寫節奏、專案要求逐關時，plan.cadence 和 overrides.cadence.value
  都填 each，兩者不同會回 pending。不能自行推測。
- gates 從 1 依序列出全部 Gate。每項含 number、checked、kind、commit、cases。
  Gate 與案例依 [draft-issue.md](draft-issue.md) 第 6 步的版面讀取，可先用該檔第 5 步的
  `lint_body` 取得每關的編號、勾選與案例。完成時 kind 填 PASS 或自驗，commit 填對應完整
  小寫 SHA，未完成兩者都填 null。cases 按內文列出該關的 G1-AC1 等編號。
  不支援的格式、欄位缺漏、編號矛盾或與來源不符均待核對，不為比對改寫 issue。
- 回傳 gate 是首個未完成關，全勾時仍查最後關的整合 PASS。step、returns、
  reworks、deliver 是程式判斷。basis 列依據，differences 列與 guess 不同的欄位。
  state 為 same 或 different。pending、失敗或工具缺失只標待核對，不停單、
  不推定零次。必要的正式查核失敗仍照原規則停。

| step | 建議 |
| --- | --- |
| wait_start、develop、self、handoff | 等開始、開發、自驗、首次交接 |
| recheck、redispatch、candidate | 核實識別、另開空白對話重驗、重做試合併 |
| fix、analyze、supplement | 分流修正、修改前做根因分析、換版補驗 |
| fuse、dispute、blocked | 觸發熔斷、等待裁決、必要條件未滿足 |
| next、mark_pass、integration | 記下本關通過接下一關、同步最後關通過、尚缺整合驗收 |
| deliver、open_pr、wait_merge | 可直接交付、可建立 PR、已開 PR 待合併 |

只有 deliver 和 open_pr 建議可以開始交付。wait_merge 沒有合併證明。
多個停止原因仍須逐項核實和回報。逐項查清差異，保留去識別的固定輸入、
獨立預期與實際結果，補回歸測試。分開統計一致、差異、待核對，
另按預期查程式的誤放和錯停。A 認為能交付、程式擋下且確實缺證據時，
這是差異，程式沒有誤放或錯停。每一個查明的差異都要加一個去識別的固定回歸測試。
不從固定題推論實際誤判率。
