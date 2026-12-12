# v3 來源與適用邊界

機器目錄config/v3_external_rules.json，原文data/regulatory_sources。
完整source隨每條規則及核准包輸出，不只給source_id。
資料範例與取用流程見[外規白話版](external-rules-guide.md)。本頁列預整理測試素材；AI主線預設檢索及閱讀同一批本地原文，不讀這4組整理結果作答案。
cache不連網站、不刷新下載時間；live才啟用線上擷取。offline可沿用AI已編譯規範，兩模式皆附原來源。

- [金管會原法規](https://law.fsc.gov.tw/LawContent.aspx?id=FL021987)：主要法規識別。
- [證交所第19條](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL021987&FLNO=19)：商品／總額／損失等程序要求。
- [第20條](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL021987&FLNO=20)：職務分離及評估。
- [第21條](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL021987&FLNO=21)：監督與報告。
- [第22條](https://twse-regulation.twse.com.tw/TW/law/DOC01.aspx?FLCODE=FL021987&FLNO=22)：備查與稽核。
- [申報辦法全文](https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=G0450009)：本次未成功下載，不冒充有全文快照。
- [央行年度額度公告](https://www.cbc.gov.tw/tw/cp-432-178539-47467-1.html)：後續公告已保存，不能取代年度紀錄或原法全文。
- [財政部入口](https://law-out.mof.gov.tw/LawCategoryMain.aspx?CategoryID=0115)：稅務待確認。
- [FX Global Code](https://www.newyorkfed.org/fxc/fx-global-code)：自願實務參考，未當成全球強制法律。

第19–22條頁顯示2025-07-24修正，原文bytes已實際下載；修法日不等於每條生效日。
snapshot_path／SHA-256對應原始bytes，fetched_url與canonical_law_url分開保留。
原始下載metadata一律UNVERIFIED，curated目錄另記VERIFIED_REFERENCE_DEMO及實作核對者；
human_company_approval=false，不宣稱真實公司法律核准。央行source另註原文是公告。

capture-source只接受允許清單HTTPS，限制大小；下載不自動啟用。
revise-rule保存before／after／理由；replace-rule-source才允許明確換來源並要求HUMAN_CONFIRMED與正確hash。
這是本地自陳維護記錄，尚無編輯者認證或完整法律適用性判斷。

內規不依賴ERP沒有的淨值、年度結匯額或國家別資料；資料不足不硬設公式。
現金融資、稅額、避險會計、跨國法律與銀行委託未涵蓋；legal_coverage.complete=false。
