"""產生 v2 臺灣介面、政策與純合成範例；不讀寫其他組員專案，也不上網。"""
import json
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BASE = "https://risk-agent.local/schemas/tw_common.json#/$defs/"


def save(path, value):
    """以 UTF-8 保存生成檔案；此工具會覆寫指定的 v2 格式及範例。"""
    target = ROOT / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(value,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")


def obj(properties, required=None, extra=False):
    """建立物件契約；預設欄位全部必填，只有 ERP 原生封套允許保留擴充欄位。"""
    return dict(type="object",properties=properties,required=list(properties) if required is None else required,additionalProperties=extra)


def arr(items, **kw):
    """建立陣列契約，可附加數量上限，避免無界組合與大量合約計算。"""
    return dict(type="array",items=items,**kw)


def enum(*values):
    """建立有限允許值，讓商品與匯出目的不能任意擴張。"""
    return {"enum":list(values)}


def ref(name):
    """引用本地註冊的 v2 共用 Schema，不發出 HTTP 請求。"""
    return {"$ref":BASE+name}


def schema(name, value):
    """補上 Schema 草案版本與唯一 ID 後寫入 v2 檔案。"""
    save("schemas/"+name+".json",{"$schema":"https://json-schema.org/draft/2020-12/schema","$id":"https://risk-agent.local/schemas/"+name+".json",**value})


# 這是開發期生成器，不是服務啟動流程；執行會覆寫下方指定的政策及樣本。
# JSON Schema 本身不放 // 註解，以免破壞其他 Agent 的 JSON 解析。
text = {"type":"string","minLength":1}
nullable_text = {"anyOf":[text,{"type":"null"}]}
stamp = {"type":"string","format":"date-time","pattern":"(Z|[+-][0-9]{2}:[0-9]{2})$"}
day = {"type":"string","format":"date"}
period = {"type":"string","pattern":"^[0-9]{4}-(0[1-9]|1[0-2])$"}
currency = {"type":"string","pattern":"^[A-Z]{3}$"}
hash_value = {"type":"string","pattern":"^[0-9a-f]{64}$"}
cash = {"type":"string","pattern":r"^-?(0|[1-9][0-9]{0,15})\.[0-9]{4}$"}
unsigned = {"type":"string","pattern":r"^(0|[1-9][0-9]{0,15})\.[0-9]{4}$"}
positive = {**unsigned,"not":{"const":"0.0000"}}
rate = {"type":"string","pattern":r"^(0|[1-9][0-9]{0,7})\.[0-9]{1,8}$","not":{"pattern":r"^0\.0+$"}}
ratio = {"type":"string","pattern":r"^0\.[0-9]{1,4}$"}
integer = {"type":"integer","minimum":1}
leg = obj({"trade_id":text,"exposure_key":text,"product":enum("deliverable_forward"),"currency":currency,
           "period":period,"direction":enum("BUY_FOREIGN","SELL_FOREIGN"),"notional":positive,
           "forward_rate_twd":rate,"fee_twd":unsigned,"counterparty_id":text})
check = obj({"code":text,"status":enum("PASS","REVISE","NEEDS_DATA","HUMAN_REVIEW"),"owner":text,
             "message":text,"actual":nullable_text,"limit":nullable_text,"source_ids":arr(text)})
bucket = obj({"exposure_key":text,"entity_id":text,"period":period,"currency":currency,"net_exposure":cash,
              "existing_notional":unsigned,"max_new_notional":unsigned,"required_direction":enum("BUY_FOREIGN","SELL_FOREIGN")})
obligation = obj({"rule_id":text,"source_id":text,"classification":enum("LAW_CONDITIONAL","INTERNAL_POLICY","GOOD_PRACTICE"),
                  "applies_when":text,"requirement":text,"stage":enum("PRE_EXPORT","SETTLEMENT_OR_ONGOING"),"automated_scope":text})
erp_row = obj({"entity_id":text,"functional_currency":currency,"currency":currency,"period":period,
               "ar_open":unsigned,"ap_open":unsigned,"net_exposure":cash,"direction":enum("NET_INFLOW","NET_OUTFLOW","BALANCED")},extra=True)
# 允許 ERP 封套及來源保留額外欄位；Risk 仍只使用其契約內的核心欄位計算。
erp = obj({"schema_version":{"const":"1.0.0"},"run_id":{"type":"string","format":"uuid"},
           "status":enum("COMPLETED","PARTIAL","FAILED"),"validation_status":enum("PASSED","WARNINGS","FAILED"),
           "as_of_date":day,"generated_at":stamp,"horizon_months":{"type":"integer","minimum":3,"maximum":6},
           "existing_hedges_included":{"type":"boolean"},"exposures":arr(erp_row,maxItems=18),
           "overdue_summary":arr({"type":"object"}),
           "data_quality_issues":arr(obj({"severity":enum("INFO","WARNING","ERROR"),"code":text,"message":text},extra=True)),
           "provenance":obj({"source_system":text,"data_version":text,"input_hash":{"type":"string","pattern":"^sha256:[0-9a-f]{64}$"}},extra=True)},extra=True)
proposal = obj({"proposal_id":text,"version":integer,"market_snapshot_id":text,"legs":arr(ref("leg"),maxItems=200)})
person = obj({"actor_id":text,"department":text})
# null 表示證據未知，不是自動豁免；是否能通過由 governance_checks 判斷。
evidence = obj({**{k:nullable_text for k in ("policy_approval_ref","procedure_ref","liquidity_review_ref","reporting_plan_ref","register_ref","valuation_schedule_ref")},
                "hedging_reviews_per_month":{"type":"integer","minimum":0},
                "personnel":obj({k:person for k in ("trader","confirmer","settler","risk_reviewer")})})
currency_amounts = obj({c:unsigned for c in ("USD","EUR","JPY")})
constraints = obj({"valuation_currency":{"const":"TWD"},"denominator_basis":{"const":"SUM_ABS_NET_BUCKETS_AT_FROZEN_SPOT"},
                   "baseline_exposure_twd":positive,"bucket_constraints":arr(bucket,maxItems=18),
                   "currency_residual_limits_twd":currency_amounts,
                   **{k:unsigned for k in ("total_residual_limit_twd","stress_loss_limit_twd","single_contract_limit_twd","contract_loss_limit_twd","derivative_book_loss_limit_twd","fee_limit_twd")},
                   "max_counterparty_share":ratio,"approved_counterparties":arr(text,minItems=2,uniqueItems=True),
                   "spot_shocks":{"const":["-0.10","0.10"]},"scenario_method":{"const":"ALL_CURRENCY_SIGN_COMBINATIONS"},
                   "allowed_products":{"const":["deliverable_forward"]},"maturity_basis":{"const":"ERP_MONTH_BUCKET_NOT_BANK_ORDER"}})
schema("tw_common",{"$defs":{"leg":leg,"check":check,"proposal":proposal,"obligation":obligation,"erp_report":erp,"evidence":evidence,"constraints":constraints}})
schema("tw_phase1_input",obj({"schema_version":{"const":"2.0"},"case_id":text,"mode":enum("DEMO","LIVE"),
    "entity":obj({"entity_id":text,"name":text,"jurisdiction":text,"functional_currency":currency,"is_public_company":{"type":"boolean"}}),
    "erp_report":ref("erp_report"),
    "inventory":obj({"as_of":stamp,"completeness":enum("CONFIRMED_COMPLETE","UNKNOWN"),"cash_scope":{"const":"EXCLUDED"},"existing_hedges":arr(ref("leg"),maxItems=200)}),
    "market":obj({"snapshot_id":text,"as_of":stamp,"quote_convention":{"const":"TWD_PER_FOREIGN"},
                  "quotes":arr(obj({"currency":currency,"spot_twd":rate,"forward_rates":arr(obj({"period":period,"rate_twd":rate}),minItems=1,maxItems=6)}),minItems=1,maxItems=3)})}))
schema("tw_phase1_output",obj({"schema_version":{"const":"2.0"},"case_id":text,"status":enum("PREPARED","NEEDS_DATA","HUMAN_REVIEW"),
    "constraint_bundle_id":text,"context_hash":hash_value,"policy_version":text,"policy_hash":hash_value,
    "created_at":stamp,"valid_until":stamp,"constraints":{"anyOf":[ref("constraints"),{"type":"null"}]},
    "optimization_inputs":{"anyOf":[obj({"market":{"$ref":"https://risk-agent.local/schemas/tw_phase1_input.json#/properties/market"},"existing_hedges":arr(ref("leg")),"erp_provenance":{"type":"object"}}),{"type":"null"}]},
    "checks":arr(ref("check")),"source_run_id":{"type":"string","format":"uuid"},"regulatory_obligations":arr(ref("obligation")),
    "next_action":enum("OPTIMIZE","REFRESH_INPUT","ESCALATE"),"execution_allowed":{"const":False}}))
schema("tw_phase2_input",obj({"schema_version":{"const":"2.0"},"case_id":text,"constraint_bundle_id":text,
    "context_hash":hash_value,"export_request":obj({"intent":{"const":"HEDGING_PROPOSAL_FILE"},"format":{"const":"JSON"}}),
    "proposal":ref("proposal"),"governance_evidence":ref("evidence")}))
metrics = obj({"baseline_exposure_twd":unsigned,"residual_by_currency_twd":{"type":"object","additionalProperties":unsigned},
               "total_residual_twd":unsigned,"worst_stress_loss_twd":unsigned,
               "scenarios":arr(obj({"shocks":{"type":"object","additionalProperties":{"type":"string"}},"loss_twd":unsigned}),maxItems=8)})
payload = obj({"schema_version":{"const":"2.0"},"case_id":text,"constraint_bundle_id":text,"context_hash":hash_value,
               "policy_version":text,"source_run_id":{"type":"string","format":"uuid"},
               "scope":{"const":"DEMO_HEDGING_PROPOSAL_NOT_BANK_ORDER"},"proposal":ref("proposal")})
schema("tw_export_payload",payload)
schema("tw_phase2_output",obj({"schema_version":{"const":"2.0"},"case_id":text,"review_id":text,
    "proposal_id":text,"proposal_version":integer,"decision":enum("APPROVE","REVISE","NEEDS_DATA","HUMAN_REVIEW"),
    "evaluated_at":stamp,"valid_until":stamp,"review_attempt":integer,"policy_version":text,"proposal_hash":hash_value,
    "export_allowed":{"type":"boolean"},"execution_allowed":{"const":False},"authorization_scope":{"const":"DEMO_PROPOSAL_FILE_ONLY"},
    "evidence_level":{"const":"SELF_ATTESTED_DEMO"},"approved_payload_sha256":{"anyOf":[hash_value,{"type":"null"}]},
    "export_payload":{"anyOf":[payload,{"type":"null"}]},"metrics":{"anyOf":[metrics,{"type":"null"}]},
    "checks":arr(ref("check")),"regulatory_obligations":arr(ref("obligation")),
    "next_action":enum("EXPORT_APPROVED_PAYLOAD","REOPTIMIZE","REFRESH_INPUT","ESCALATE")}))
policy_fields = {"version":text,"status":{"const":"APPROVED_DEMO"},"jurisdiction":{"const":"TW"},"functional_currency":{"const":"TWD"},
                 "effective_from":day,"effective_to":day,
                 **{k:ratio for k in ("max_hedge_ratio","max_total_residual_ratio","max_stress_loss_ratio","max_single_contract_ratio","max_counterparty_share","max_contract_loss_ratio","max_derivative_loss_ratio","max_fee_ratio")},
                 "currency_residual_caps":obj({c:ratio for c in ("USD","EUR","JPY")}),
                 "approved_counterparties":arr(text,minItems=2,uniqueItems=True),"spot_shocks":{"const":["-0.10","0.10"]},
                 **{k:integer for k in ("max_erp_age_days","max_market_age_seconds","max_context_age_seconds","bundle_ttl_seconds","max_review_attempts")},
                 "regulatory_obligations":arr(ref("obligation")),"calibration":obj({"method":text,"limitations":text,"source_ids":arr(text)})}
schema("tw_policy",obj(policy_fields))
obligations = [
    dict(rule_id="TW_FSC_DERIVATIVE_CONTROLS",source_id="tw_fsc_derivatives",classification="LAW_CONDITIONAL",applies_when="臺灣公開發行公司從事衍生性商品交易",requirement="訂定商品、契約總額及損失限額；職務分離、獨立監督、定期評估與備查紀錄",stage="PRE_EXPORT",automated_scope="僅檢查模擬內控參照與職務配置，不能證明真實董事會核准或全面合規"),
    dict(rule_id="TW_CBC_DECLARATION",source_id="tw_cbc_declaration",classification="LAW_CONDITIONAL",applies_when="實際外匯收支／交易觸發申報範圍",requirement="新臺幣五十萬元以上等值的適用交易須依規定申報；實際交易分類與文件交銀行確認",stage="SETTLEMENT_OR_ONGOING",automated_scope="本次只是方案檔案匯出，不申報、不以遠期名目本金自動判定結匯義務"),
    dict(rule_id="TW_CBC_ANNUAL_REVIEW",source_id="tw_cbc_annual",classification="LAW_CONDITIONAL",applies_when="屬公司年度累積結匯額度計入項目的實際結購或結售",requirement="公司行號年度額度為一億美元，超過須依適用規定申請；貿易等另有規則，不是禁止持有外幣上限",stage="SETTLEMENT_OR_ONGOING",automated_scope="未取得分類、年度結購／結售紀錄與銀行確認前不自動計算；非本匯出閘門的硬性名目本金上限"),
    dict(rule_id="TW_TAX_ACCOUNTING",source_id="tw_mof",classification="LAW_CONDITIONAL",applies_when="實際交易的稅務與財報處理",requirement="依公司身分與會計框架另行確認外幣與衍生品處理",stage="SETTLEMENT_OR_ONGOING",automated_scope="未實作稅額與避險會計判斷，不沿用美國 IRS／US GAAP 規則"),
]
save("config/tw_policy.json",dict(version="TW-DEMO-2026-12-v2",status="APPROVED_DEMO",jurisdiction="TW",functional_currency="TWD",
    effective_from="2026-12-01",effective_to="2027-12-01",max_hedge_ratio="0.90",max_total_residual_ratio="0.40",
    max_stress_loss_ratio="0.05",max_single_contract_ratio="0.30",max_counterparty_share="0.60",
    max_contract_loss_ratio="0.04",max_derivative_loss_ratio="0.12",max_fee_ratio="0.01",
    currency_residual_caps={"USD":"0.35","EUR":"0.25","JPY":"0.15"},approved_counterparties=["BANK_TW_A_DEMO","BANK_TW_B_DEMO"],
    spot_shocks=["-0.10","0.10"],max_erp_age_days=1,max_market_age_seconds=900,max_context_age_seconds=3600,bundle_ttl_seconds=900,max_review_attempts=3,
    regulatory_obligations=obligations,calibration={"method":"ERP 三外幣月份結構＋固定 TWD 原始曝險分母的教學風險預算；40% 殘餘×10% 壓力＋1% 費用緩衝＝5% 損失預算",
    "limitations":"USD35/EUR25/JPY15、避險90%、銀行60%等均為內部模擬假設；無歷史波動率回測，無法宣稱實證最適或法定比例。應在取得實際 ERP 與 FX 歷史後重新校準。",
    "source_ids":["erp_local_scenario","tw_fsc_derivatives","tw_bot_rates"]}))
rows = []
for c, ar, ap in [("USD","1200000.0000","800000.0000"),("EUR","100000.0000","300000.0000"),("JPY","9000000.0000","4000000.0000")]:
    net = Decimal(ar)-Decimal(ap)
    rows.append(dict(entity_id="TW01",functional_currency="TWD",currency=c,period="2027-01",ar_open=ar,ap_open=ap,net_exposure=format(net,".4f"),direction="NET_INFLOW" if net>0 else "NET_OUTFLOW",source_ar_count=8,source_ap_count=8))
context = dict(schema_version="2.0",case_id="ASTER-TW-001",mode="DEMO",
    entity=dict(entity_id="TW01",name="Aster Electronics 模擬公司",jurisdiction="TW",functional_currency="TWD",is_public_company=True),
    erp_report=dict(schema_version="1.0.0",run_id="7d9a9ec8-5961-44c7-9891-396b3837d7b5",status="COMPLETED",validation_status="PASSED",as_of_date="2026-12-01",generated_at="2026-12-01T02:00:00Z",horizon_months=6,existing_hedges_included=False,exposures=rows,overdue_summary=[],data_quality_issues=[],
        provenance=dict(source_system="DEMO_SYNTHETIC_TW_V2_NOT_ACTUAL_ERP_RUN",data_version="tw-fixture-v2",input_hash="sha256:"+"a"*64)),
    inventory=dict(as_of="2026-12-01T02:00:00Z",completeness="CONFIRMED_COMPLETE",cash_scope="EXCLUDED",existing_hedges=[]),
    market=dict(snapshot_id="SIM-TWD-20261201",as_of="2026-12-01T02:00:00Z",quote_convention="TWD_PER_FOREIGN",
        quotes=[dict(currency=c,spot_twd=s,forward_rates=[dict(period="2027-01",rate_twd=s)]) for c,s in [("USD","32.0000"),("EUR","35.0000"),("JPY","0.2200")]]))
save("examples/tw/phase1_input.json",context)
evidence = {k:"DEMO-"+k for k in ("policy_approval_ref","procedure_ref","liquidity_review_ref","reporting_plan_ref","register_ref","valuation_schedule_ref")}
evidence.update(hedging_reviews_per_month=2,personnel={k:dict(actor_id=k+"-demo",department="RISK" if k=="risk_reviewer" else "TREASURY") for k in ("trader","confirmer","settler","risk_reviewer")})
save("examples/tw/governance_evidence.json",evidence)
