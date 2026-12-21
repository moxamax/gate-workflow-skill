# 正式派送

只供已接手的 flow 2 Agent A。依[工作區](development.md)先 bind_work。每個動作用安裝目錄的
`python3 -B "$skill/scripts/gate.py" --root "$root" "$action" < "$request"`，root 是受驗工作區。
私有 JSON、回執、證據與判讀留在本機。任何 pending、失敗或不明結果都先停派，查核原紀錄。
交接留言或 separate 留言是 external 時，review_open、review_prompt 回 pending；
回 pending 時先用 [comment_index](comments.md) 查這些留言是不是 external。
工具不寫留言、不傳訊息、不啟動 B。回合和定位不代表已經派出。

## A 核實下一步

1. 先依[結果處理](results.md)核實授權、身分、證據、全部必要留言及使用者限制。
   先記下自己的判斷，依[比較判斷](comparison.md)回放核對。另呼叫 review_next，
   傳 role 為 A、ticket、request、body、plan、facts、review，定義同該檔。
   另加 origin，填工作區首次綁定的 issue 分支起點完整 SHA。無需 guess。
   沒有本關回合才填 review 為 null，有則用已核實的最新 review_record 原請求。
   只回 gate、step、returns、reworks。只做最終整合時，非末關走 self，自驗並記錄後接續。
   最後一關只派整合，逐 Gate 的最後一關則同時列 Gate 和整合。
2. 舊內文無法解析 Gate 標題時，A 逐項核對原文、進度、案例與核准來源後，用相同輸入
   先呼叫 register_snapshot。保留 body 和其指紋，在 plan.legacy 附 source（核對定位）及
   normalized（按[快照格式](comparison.md)等義整理的內文）。只接受 registered。
   原文、核准、票據或進度改變後重核並重新登記。不允許藉此覆寫標準格式或擴大授權。
   後續判斷、交接及交付都用同一份 plan。
3. 受阻時先停。恢復後另附 restored（恢復依據定位）。若退件仍須分流、分析或修正，
   先完成這些步驟。換 head 時填 impact 為 known 或 unknown，後者一律完整驗收。
   需要根因分析時先按[退件規則](rework.md)完成並留言，另填 analysis（分析紀錄定位）。
   遇 recheck，先釐清差異和變更來源，驗證後填 rechecked（核實依據），impact 填 unknown，
   用新交接完整重驗。redispatch 則要保持原交接與 context，換新 request 開新的 B 對話。
   僅在原 PASS 確實被撤回時，另用 invalidated 填已核實的失效紀錄定位，不沿用原結論。

## 本機裁決

1. flow 2 收到新限制、使用者裁決或續作時，A 先停相關動作。依原始指令核實工作、
   回合、限制與明確解除範圍。未登記的限制仍要遵守。留言、排除受阻、一般續作指令、
   舊回執或工具結果都不算解除。改需求先依使用者核准更新 issue 內文並回讀，
   重新核對快照和受影響驗收，不沿用原 PASS。
2. 在綁定工作區以 role 為 A、ticket、origin 呼叫 ruling_status。核對 round（未開輪為 null）、
   revision（本單裁決版次）、held（仍限制）與 released（本輪已解除）。review_next 會記住
   已觸發的 dispute（反駁）和 fuse（含分析後再發），兩者同時存在時分別處理。
   先查[退件門檻](rework.md)，不可只報第一個停止原因。
3. 只有使用者明確決定才用 review_ruling。沿用上述三欄，填最新 round、revision、
   body（回讀的完整內文）、request（唯一 UUID）、source（使用者決定的非機密唯一定位；上層是調度者時
   用 `<訊息 id>#<scope>`，見 [queue.md](queue.md)「需要使用者決定時」）、
   approved 為 true、action 為 hold 或 release、scope 每次一項。review 限派驗收，
   delivery 限交付，另可對應 dispute 或 fuse。不同範圍分別定位並重查版次。
   工具只保存來源摘要及必要狀態，只核對登記事項，無法判別真實意圖。
4. 回 registered 再查 ruling_status、重跑 review_next。解除熔斷僅准本輪照裁決接續，
   不清計數，不跳過分析或其他限制。過期、重送、寫入失敗或回覆不明都先停，
   查回合、內文、原決定和本機登記，不換代號硬重試。不得把裁決資料交給 B。

## 取得 B 的一句話

1. 只有確認可派時才依[交接](development.md)自寫交接留言。**留言開頭**必須寫明單號、
   實際所屬 Gate 編號、head 和每個驗收範圍的 base。先把 review_next 回傳的 gate
   與原文中宣布完成的 Gate 編號核對，避免誤取上一關自驗編號。即使只驗整合，
   也要先回看受驗 head 所在的完成敘述，逐字取出該 Gate 的數字，才列缺少的資料。
   這是留言首行的歸屬，不因此增列 Gate 增量。核實必要驗證與版本，
   依[回合輸入](reviews.md)增加 context 和 handoff，保留上述其餘資料，使用本輪唯一
   request 呼叫 review_open。請求重送不換代號，已派過不能重派。失聯依原規則核實後，
   只有未收到回報才用新 request 加 replaces，保留原定位與查核資料。
2. Gate 原 base 用上一關 commit，第一關和整合用 origin。合派修正換 head 後，
   兩側均以前次 head 為 base，包含上輪 PASS 的一側。受阻側恢復後用原 base 完整驗收。
   同時有完整和補驗範圍時，先依[驗收範圍](reviewer.md)把補驗側另記為獨立留言，
   保留原結論連結。輸入加 separate，填 scope（gate 或 integration）、該獨立留言的
   id、updated_at、body。A 須核實內容只含補驗側，完整側判讀完 B 才能讀該則。
3. 回 opened 後，在同一請求加 round，呼叫 review_prompt。解碼後須是單一字串。
   逐項核對 reviewer.md 絕對路徑、issue、各範圍與 base、head、worktree 絕對路徑、
   交接連結與「第 3 步才讀」。補驗另有前次結論連結和原 base，整合另有 branch、
   target、tree。前置只列原票據已核實的序號、實際單號與合併 SHA。
   只有該字串可以交給 B。完整驗收獨立判讀前不得讀留言，補驗只可讀指定的前次結論。
   就緒後繼續依[回合](reviews.md)登記 review_ready、review_record。
