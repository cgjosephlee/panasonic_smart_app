# 開發原則

本專案開發與重構一律遵循以下高層次原則：

- **KISS（Keep It Simple, Stupid）**：保持架構、流程與介面簡單直覺，避免不必要的抽象與複雜度。
- **YAGNI（You Aren't Gonna Need It）**：只實作目前明確需要的功能與設定，不預先設計推測性的擴充。
- **Fail-Fast**：設定缺漏、驗證失敗或前置條件不符時立即中斷並清楚暴露錯誤，不在錯誤狀態下繼續執行。
- **Let It Crash**：遇到非預期的執行異常時直接崩潰暴露問題，不靜默吞錯、不寫猜測性補救或隱藏式重試。
- **Principle of Least Astonishment**：介面、指令與系統行為須符合使用者的直覺與預期，避免令人意外的副作用。
- **Explicit is Better than Implicit**：設定、行為與狀態轉換須明確宣告，避免隱藏預設值與暗箱邏輯。
- **WYSIWYG（What You See Is What You Get）**：設定內容、操作流程與輸出結果應直接對應實際狀態，保持透明可預期。
- **最小依賴（Native-First）**：優先使用作業系統與語言內建的原生能力，盡可能減少外部套件依賴。
- **Avoid Test-Induced Design Damage**：不為了測試便利而扭曲正式程式的介面或流程（如加入僅供測試用的注入參數與控制旗標），測試隔離由測試端處理。