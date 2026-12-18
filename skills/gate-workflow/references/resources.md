# 共用測試資源

A 和 B 各自在使用前執行。先依專案現有設定讓各 issue 使用不同的 port、測試資料庫、瀏覽器設定檔
與測試資料。worktree、證據目錄與每次驗收的空白對話各自獨立。已隔離且無共用宣告的步驟直接做。

## 找出這一步的全部共用項目

從該單 worktree 根目錄的 AGENTS.md 讀取逐行宣告。例如：

```text
gate-resource simulator=ios-local
gate-resource database=demo-db
```

左側只接受 port、database、browser、simulator、reviewer。名稱只用小寫英數和連字號。
同名互斥，即使左側不同。格式錯誤或同一類宣告不同名稱時停該步，請專案釐清。
只列本步實際需要的類別。無法隔離又沒有名稱時，排整類，包含該類所有具名資源。
類別不明用 unknown，獨占全部共用測試環境。reviewer 是驗收對話名額，獨立於測試環境，
reviewer 單獨登記，不能和測試資源一起排，避免 A 持有對話期間 B 無法驗證。

指定既有 B 時，A 在清空、重開或派送前取得 reviewer，另以 reviewer 欄帶同一目標的唯一識別，
避免不同宣告共用同一個 terminal。等到取得才重核原指定、工作區、類型與家族，照原流程開空白對話。
其他單使用中就等待，不能清空或換人。結論回來且 B 確認結束使用後才釋放。B 自己取得驗證資源。
新開的獨立 B 沒有共用名額就不用排 reviewer。

## 操作

執行安裝目錄的 `python3 -B "$skill/scripts/gate.py" --root "$root" "$action"`。
root 指向該單 worktree。每次由標準輸入傳 JSON，讀標準輸出。只在本機保存原請求與回執。
用 lookup 傳 issue 整數單號取票據，核對本次授權與 claimed 狀態。B 只讀本機票據，
不要為此看交接或其他留言，不把票據、驗證結果或資源資訊加進交接 prompt。

- acquire 和 release 使用完全相同的物件。ticket 是完整票據，role 為 A 或 B，
  needs 為這一步全部共用類別的陣列，指定既有目標另加 reviewer。session 為自己的
  `orca_session_id:<id>`，其他環境用穩定的本機執行者識別。wait 是本步唯一隨機代號，
  可用 UUID，限 1 至 80 個英數、底線或連字號。重查、重試及釋放沿用原值，下一步換新代號。
- 一次 acquire 全部，按同一資源先到先用。只有本次 run 為 true 才可執行一次。
  waiting 已登記等待，未占任何一項。先用原請求重查一次，仍需等才結束回合。
  等待期間可另做無關驗證。held 或 released 且 run 為 false 時核對原工作，不再執行。
- 取消尚未執行的 waiting 也用原請求 release。完成使用並確認子程序退出後 release。即使測試失敗也要釋放。回 released 才能通知。
  acquire、release 和 watch 遇鎖由工具隔 1、2、4 秒重查帳本並重試原操作。
  仍 busy 時保留原請求和待辦，回報原工作、受阻原因與重試方式。未確認釋放不能轉授。
  持有者失聯、版本或票據矛盾時保留現況，不能推定資源可用。通知原排程者依 [confirm.md](confirm.md)「持有者失聯」查核。
  登記交付前須核實該單所有測試及驗收名額已釋放或撤回。
- 排程者等前置時，對每個未交付且已派送的直接前置用 watch，帶前置的 ticket、自己的
  session 和唯一 wait。重查同一請求。若 delivered 就回到原排程核對，否則等候。
  未派出的前置先查原排程，不擴派。只有 deliver 核實合併才會通知，收到通知仍要核對。

## 喚醒

release 或 deliver 成功後，逐一對 notify 中的 session 和 wait 操作。Orca 依即時指引使用
選定的 CLI，僅向本機已核實的原等待對話發送，主旨與內文只放該代號。

```sh
orca orchestration send --to "$session" --type handoff --subject "$wait" --body "$wait" --json
```

不用 status。收件者核對本機原請求、代號、自己的身分、授權與帳本，再以原請求重查。
通知本身沒有執行權。重送不重做，未匹配就停止。依賴與交付等待也沿用登記後重查和這套喚醒方式。
環境無通知能力、送出失敗或結果不明時，保留原工作與通知待辦，明示誰在等什麼、
原操作的確認狀態與恢復方式。下次從該對話重查原請求，不宣稱已喚醒，不另裝常駐服務。
