# 2ndstreet-tracker（精品包爬蟲）— 專案規則

版本：2026-12-20。開工前先讀全域偏好，再讀本檔；衝突時本檔優先。

## 專案
- 公開 repo：playhere888-cat/2ndstreet-tracker；核心在私人 repo。
- 監測 2nd STREET／ECO 等二手精品上架，撿漏評分＋Telegram／Discord 通知，往訂閱變現走。

## 鐵則
- 速度與撿漏評分是付費差距：免費／付費分層（付費即時、圖鑑延遲、免費再延遲）不可隨意拿掉。
- 公開邀請連結先維持公開招募，正式收費前才堵，不要提前封鎖。
- 收費前先確認穩定運作滿一週；付款方式未定前不自行串接收款。
- 排程存在不等于有執行：用實際 commit／通知時間戳判斷健康，間隔異常先查根源。
- 設計觸發與輪詢先算免費額度；秘密（PAT、bot token）只放服務端 secret，不進 repo、不進聊天。
- 標題缺型號導致評分覆蓋低是已知限制，改善先驗證再宣稱。

## 驗證
- 改完看連續多次實際執行與通知送達才回報恢復；分清備好／已推送／已上線。

## 共通 skills（2026-12-20）
- `skills/verify-before-claim/SKILL.md`：宣稱完成前附證據，分清備好／推送／上線。
- `skills/systematic-debugging/SKILL.md`：先找根源附數字，不從查不到推論。
- `skills/plan-first/SKILL.md`：多步驟先列計畫、驗證方式與紅線。
