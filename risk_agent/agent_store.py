"""兩模式共用SQLite本地記憶；MySQL為選用轉接。模型不接收SQL權限。"""
from contextlib import contextmanager
import json
from sqlalchemy import (Column, Integer, MetaData, String, Table, Text, UniqueConstraint,
                        create_engine, insert, select, update)
from sqlalchemy.engine import make_url
from sqlalchemy.dialects.mysql import LONGTEXT

PAYLOAD = Text().with_variant(LONGTEXT(), "mysql")

from .contracts import digest
from .v3_utils import risk_path, stamp, utc_now


class AgentStore:
    """同一個Risk資料庫保存金融狀態、法規原文索引與Agent工具軌跡。"""

    def __init__(self, database_url):
        """預設SQLite檔案限Risk內；明確選MySQL時使用獨立risk資料庫，不做連線fallback。"""
        url = make_url(database_url)
        if url.get_backend_name() == "sqlite":
            if url.database and url.database != ":memory:":
                path = risk_path(url.database)
                path.parent.mkdir(parents=True, exist_ok=True)
                url = url.set(database=str(path))
        elif url.get_backend_name() != "mysql" or url.database in {None, "", "erp_demo"}:
            raise ValueError("AI記憶需專用MySQL資料庫；禁止使用ERP資料庫名稱")
        self.engine = create_engine(url, pool_pre_ping=True)
        self.metadata = MetaData()
        self.definitions = Table("risk_policy_definitions", self.metadata, Column("version", String(191), primary_key=True), Column("definition_hash", String(64), nullable=False))
        self.packages = Table("risk_policy_packages", self.metadata, Column("bundle_id", String(100), primary_key=True), Column("payload", PAYLOAD, nullable=False))
        self.cases = Table("risk_cases", self.metadata, Column("case_id", String(101), primary_key=True), Column("context_hash", String(64), nullable=False), Column("proposal_id", String(101), nullable=False))
        self.reviews = Table("risk_reviews", self.metadata, Column("seq", Integer, primary_key=True, autoincrement=True),
                            Column("review_id", String(100), nullable=False, unique=True), Column("case_id", String(101), nullable=False, index=True),
                            Column("proposal_id", String(101), nullable=False), Column("version", Integer, nullable=False),
                            Column("request_hash", String(64), nullable=False, unique=True), Column("request", PAYLOAD, nullable=False),
                            Column("result", PAYLOAD, nullable=False), UniqueConstraint("case_id", "proposal_id", "version"))
        self.deliveries = Table("risk_deliveries", self.metadata, Column("review_id", String(100), primary_key=True), Column("payload", PAYLOAD, nullable=False))
        self.records = Table("risk_agent_records", self.metadata, Column("kind", String(40), primary_key=True), Column("record_key", String(150), primary_key=True), Column("payload", PAYLOAD, nullable=False))
        self.events = Table("risk_agent_events", self.metadata, Column("seq", Integer, primary_key=True, autoincrement=True),
                            Column("run_id", String(100), nullable=False, index=True), Column("tool", String(100), nullable=False),
                            Column("args_hash", String(64), nullable=False), Column("result", PAYLOAD, nullable=False), Column("at", String(50), nullable=False))
        self.connection = None
        self.metadata.create_all(self.engine)

    @contextmanager
    def transaction(self):
        """同一工作流程共用交易；不隱含切換其他DB或後端。"""
        if self.connection is not None:
            yield
            return
        with self.engine.begin() as connection:
            self.connection = connection
            try:
                yield
            finally:
                self.connection = None

    def _execute(self, statement):
        """執行參數化Core statement並立即取得資料，避免回傳已關閉的游標。"""
        if self.connection is not None:
            result = self.connection.execute(statement)
            return result.mappings().all() if result.returns_rows else []
        with self.engine.begin() as connection:
            result = connection.execute(statement)
            return result.mappings().all() if result.returns_rows else []

    def close(self):
        """釋放Risk自己的SQLAlchemy連線池。"""
        self.engine.dispose()

    def save_package(self, package, definition_hash):
        """保存政策定義與發布包；同版本不同內容拒絕。"""
        rows = self._execute(select(self.definitions).where(self.definitions.c.version == package["policy_version"]))
        if rows and rows[0]["definition_hash"] != definition_hash:
            raise ValueError("同政策版本不能更改定義")
        if not rows:
            self._execute(insert(self.definitions).values(version=package["policy_version"], definition_hash=definition_hash))
        self._execute(insert(self.packages).values(bundle_id=package["policy_bundle_id"], payload=json.dumps(package, ensure_ascii=False)))

    def package(self, bundle_id):
        """取得Risk已發布包。"""
        rows = self._execute(select(self.packages.c.payload).where(self.packages.c.bundle_id == bundle_id))
        return json.loads(rows[0]["payload"]) if rows else None

    def case(self, case_id):
        """交易中鎖定案件；目前為單機服務，唯一鍵另防止競爭重複寫入。"""
        statement = select(self.cases).where(self.cases.c.case_id == case_id)
        if self.connection is not None:
            statement = statement.with_for_update()
        rows = self._execute(statement)
        return (rows[0]["context_hash"], rows[0]["proposal_id"]) if rows else None

    def bind_case(self, request):
        """首次送審才建立固定上下文。"""
        if self.case(request["case_id"]) is None:
            self._execute(insert(self.cases).values(case_id=request["case_id"], context_hash=request["context_hash"], proposal_id=request["proposal"]["proposal_id"]))

    def history(self, case_id):
        """依實際寫入順序取得完整審查歷史。"""
        statement = select(self.reviews).where(self.reviews.c.case_id == case_id).order_by(self.reviews.c.seq)
        if self.connection is not None:
            # MySQL locking read看到最新已提交結果，防止兩個送審用同一舊歷史繞過次數／封案。
            statement = statement.with_for_update()
        rows = self._execute(statement)
        return [(json.loads(row["request"]), json.loads(row["result"])) for row in rows]

    def save_review(self, request_hash, request, result):
        """儲存核准或拒絕及原始輸入，唯一鍵限制同版修改。"""
        self._execute(insert(self.reviews).values(review_id=result["review_id"], case_id=request["case_id"],
                      proposal_id=request["proposal"]["proposal_id"], version=request["proposal"]["version"],
                      request_hash=request_hash, request=json.dumps(request, ensure_ascii=False), result=json.dumps(result, ensure_ascii=False)))

    def saved_review(self, review_id):
        """取回控制器保存的結果，不接受模型自製核准。"""
        rows = self._execute(select(self.reviews).where(self.reviews.c.review_id == review_id))
        return (json.loads(rows[0]["request"]), json.loads(rows[0]["result"])) if rows else None

    def delivery(self, review_id):
        """讀取已送測收據。"""
        rows = self._execute(select(self.deliveries.c.payload).where(self.deliveries.c.review_id == review_id))
        return json.loads(rows[0]["payload"]) if rows else None

    def save_delivery(self, review_id, receipt):
        """保留第一次送測結果，不默默覆蓋稽核資料。"""
        if self.delivery(review_id) is None:
            self._execute(insert(self.deliveries).values(review_id=review_id, payload=json.dumps(receipt, ensure_ascii=False)))

    def get_record(self, kind, key):
        """具名讀取研究／Agent任務／發布位置，不提供任意SQL。"""
        rows = self._execute(select(self.records.c.payload).where(self.records.c.kind == kind, self.records.c.record_key == key))
        return json.loads(rows[0]["payload"]) if rows else None

    def put_record(self, kind, key, payload):
        """同一具名紀錄可更新；重要版本／金融結果另使用不可覆寫表。"""
        values = {"payload": json.dumps(payload, ensure_ascii=False)}
        with self.transaction():
            if self.get_record(kind, key) is None:
                self._execute(insert(self.records).values(kind=kind, record_key=key, **values))
            else:
                self._execute(update(self.records).where(self.records.c.kind == kind, self.records.c.record_key == key).values(**values))

    def list_records(self, kind):
        """列出某一類已保存研究紀錄，供具名檢索工具使用。"""
        rows = self._execute(select(self.records.c.payload).where(self.records.c.kind == kind))
        return [json.loads(row["payload"]) for row in rows]

    def log_event(self, run_id, tool, args, result):
        """保存工具名稱、參數hash與受控結果；不保存API key／連線字串。"""
        self._execute(insert(self.events).values(run_id=run_id, tool=tool, args_hash=digest(args),
                      result=json.dumps(result, ensure_ascii=False), at=stamp(utc_now())))

    def events_for(self, run_id):
        """依順序返回可檢視工具軌跡。"""
        return [dict(row) for row in self._execute(select(self.events).where(self.events.c.run_id == run_id).order_by(self.events.c.seq))]

