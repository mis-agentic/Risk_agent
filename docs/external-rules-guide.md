# 外部法規怎麼進來、怎麼提供給最佳化、怎麼檢查

本文件說明offline預整理素材；AI主線預設檢索、閱讀本地官方原文及提取條件，請見[AI與離線流程](ai-agent-guide.md)。
不需要MySQL或MCP；來源不足則回報。只有明確選live才提供線上擷取，cache不宣稱已上網查最新修法。
AI已編譯的規範可直接用offline審查及沿用，不必每次花token重新研究。
以下「目前4組規則」專指固定DEMO，不代表AI主線只會套這4組規則。AI以允許的斷言工具比對，不執行任意Python。

## 一、目前保存三層資料

### 第一層：官方原文

data/regulatory_sources內的.raw是下載當下的原始bytes，可能包含HTML導覽列，不是整理好的條文資料庫。
旁邊的.json保存網址、擷取時間、大小及SHA-256。下載後的初始狀態一律UNVERIFIED。
人員比對時可直接開原文、查看來源網址及條次；原始文件不因改寫解釋而被覆蓋。

### 第二層：整理後的規則卡片

config/v3_external_rules.json把需要使用的法規整理成規則。
下面是第20條卡片的中文重點示例；實際檔案另有擷取時間、原文hash及確認狀態等欄位。

~~~json
{
  "rule_id": "TW_FSC_20_ROLE_AND_REVIEW",
  "classification": "EXTERNAL_LAW_CONDITIONAL",
  "source": {
    "authority": "金融監督管理委員會",
    "title": "公開發行公司取得或處分資產處理準則",
    "article": "20",
    "source_url": "https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL021987&FLNO=20",
    "law_revision_date": "2025-07-24",
    "snapshot_path": "data/regulatory_sources/fsc_20-fcabbba1fe029958.raw"
  },
  "applicability": "臺灣非金融業公開發行公司從事衍生性商品交易",
  "enforcement_stage": "PRE_TEST_PROPOSAL",
  "required_evidence": [
    "personnel",
    "valuation_schedule_ref",
    "hedging_reviews_per_month"
  ],
  "automated_check": "比對職務分工、風控獨立性及避險評估安排",
  "coverage_limit": "欄位檢查不能證明文件真偽或實務已履行"
}
~~~

這張卡片回答：哪個主管機關、哪條法規、何種公司適用、何時檢查、要提供哪些資料、程式能查到哪裡。
[第20條官方對照頁](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL021987&FLNO=20)供人工核對。
原文保存與規則卡片是不同步驟；下載成功不會自動得到卡片或新的檢查程式。

### 第三層：交給Optimization的規範包

policy_publisher.py把卡片整份放進policy_package.external_rules；
內規公式與理由則在policy_package.internal_rules及limits。
原文網址、條次、快照路徑與hash都跟著規則走，回傳失敗原因時也會附來源。

## 二、目前到底有沒有「檢索」？

目前只有4組整理好的外規，發布器直接讀取全部4組，沒有依自然語言或相關性分數挑選。
程式還會核對這4個已實作的rule_id，避免不認識的規則被當成已支援。
因此目前取用方式是「讀已確認的規則目錄」，不是「從整個網路搜尋相關法律」。

| 外規卡片 | 本版怎麼處理 |
|---|---|
| FSC第19條 | 檢查程序與政策參照；數字額度由模擬內規另給 |
| FSC第20條 | 檢查角色分離、風控部門與避險評估安排 |
| FSC第21–22條 | 檢查監督、報告、備查與稽核安排的參照 |
| 央行結匯相關義務 | 本階段沒有實際結匯資料，列為待執行階段檢查 |

knowledge.py雖留有LocalTextRetriever，但只查.txt/.md，未接入主流程，也不會自動解析.raw；不能稱為已建好RAG。

## 三、Opt如何使用，Risk如何檢查？

Opt直接讀規範包，不必再次請Risk搜尋同一批法規：

1. 讀external_rules，確認要提供哪些證據及哪些義務屬後續執行階段。
2. 讀internal_rules與limits，把金額／比例公式寫進最佳化模型。
3. 一次回傳完整提案及governance_evidence。
4. Risk依rule_id呼叫已實作的檢查，並重新計算內規。

例如：若trader與confirmer使用同一actor_id，Risk會退回；
若公司治理設定要求的valuation_schedule_ref缺漏，也會退回。
目前主要核對程序參照、角色與安排，沒有查核真實文件或證明人員已實際執行職務。
automated_check欄位是給人讀的描述，程式不會把其中的自然語言自動當成可執行邏輯。

檢查結果分三種：
- PASS：已實作的這一項欄位／數值檢查通過，不代表整部法規全面合規。
- FAIL：本階段必要條件不符合，整份提案REJECT。
- DEFERRED：明確屬後續執行階段，本次尚未判斷，不可以寫成已通過。

DEFERRED不給銀行執行許可，execution_allowed仍為false。
遇到未支援的檢查階段則退回人工，不默認通過。
新增外規可能需要新增檢查器；只改JSON的敘述不能讓程式理解一種全新的法律要求。

## 四、規則變多時，應怎麼做檢索？（設計方向，尚未接入）

先用結構化條件取出所有必要規則，再用文字檢索協助找原文：
- 法域：臺灣。
- 公司身分：公開發行、非金融業。
- 商品：遠期外匯。
- 時間：法規已生效且未失效。
- 階段：提案審查或實際執行。
- 狀態：規則已確認，且有可核對的原文來源。

目前applicability還是描述文字；要做這種自動篩選，須先改成可判斷的條件欄位並處理未知值。
如果公司身分或適用日期不明，應轉人工，不能直接當成不適用而排除。
這個篩選可以用本地JSON或SQLite完成，不需要先建向量資料庫。

若日後條文很多，再清除網頁導覽、按條次分段，將來源、版本、有效日期附在每一段後建立RAG。
RAG可用來回答「哪段文字支持這個要求」；強制檢查仍要跑完整的適用規則，不能只查相似度最高幾段。
目前沒有實作這條全文索引／RAG管線。

## 五、外規與內規的分界

外規要求公司建立適用的風控與內控機制；公司自行定義的風險額度另列內規。
80%避險上限、40%剩餘額度及動態集中度係數都是本專案模擬選擇，
不能說成法規直接規定的數字。詳見internal-policy-guide.md。

