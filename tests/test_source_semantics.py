from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from contextlib import closing

from app.data_sources import SourceStore, SourceInput, SourceConflict, SourceNotFound
from app.source_catalog import CatalogStore, RETAIN_VERSIONS
from app.source_relationships import Decision
from app.source_semantics import SemanticStore, SemanticEdit, table_hint, column_hint
from test_source_relationships import obj,col


def data():
    objects=[
        obj("Fact_Invoice",[col("Creation_Date_ID"),col("Product_ID",ordinal=2),
            col("Effective_Net_Price","decimal",3),col("Invoice_QTY","int",4),
            col("Invoice_Status","int",5),col("Is_Return","bit",6),col("Mystery","varchar",7)]),
        obj("Dim_Date",[col("MiladiDateKey"),col("Jalali_1","nvarchar",2)],keys=[["MiladiDateKey"]]),
        obj("CompletelyDifferent",[col("PaymentAmount","money"),col("Description","nvarchar",2)],schema="other"),
        obj("Dim_Product",[col("Product_ID_BK")],keys=[["Product_ID_BK"]])
    ]
    return {"requested_schemas":["sale","other"],"resolved_schemas":["sale","other"],"unresolved_schemas":[],"objects":objects}


class SemanticTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name)
        self.sources=SourceStore(root/"registry.sqlite3",root/"key")
        self.sources.init_key()
        self.spec=SourceInput(name="Source",server="sql.local",database="DWH",username="reader",password="secret",schemas=["sale","other"])
        self.source=self.sources.save(self.spec);self.sid=self.source["id"]
        self.catalog=CatalogStore(self.sources)
        self.snap=self.catalog._save(self.source,data())["snapshot"]["id"]
        self.store=SemanticStore(self.sources)

    def get(self,no=1):
        return self.store.object(self.sid,self.snap,no)

    def generate(self):
        return self.store.generate(self.sid,self.snap)

    def test_metadata_hints_are_generic_and_do_not_assume_currency(self):
        self.assertEqual(table_hint(data()["objects"][0])["role"],"fact")
        self.assertEqual(table_hint(data()["objects"][1])["role"],"dimension")
        self.assertIsNone(table_hint(data()["objects"][2]))
        invoice=data()["objects"][0]
        self.assertEqual([column_hint(invoice,c)["role"] if column_hint(invoice,c) else None for c in invoice["columns"]],
            ["date_key","identifier","amount","quantity","status","flag",None])
        self.assertEqual(column_hint(invoice,invoice["columns"][2])["unit"],"")
        self.assertEqual(column_hint(data()["objects"][2],data()["objects"][2]["columns"][0])["role"],"amount")

    def test_generate_only_metadata_idempotent_and_pending(self):
        with patch("app.data_sources.open_sqlserver") as connect:
            first=self.generate();second=self.generate()
        connect.assert_not_called()
        self.assertGreater(first["added"],0)
        self.assertEqual(second["added"],0)
        result=self.get()
        self.assertEqual(result["table"]["role"],"fact")
        self.assertEqual(result["counts"],{"pending":first["total"]})
        self.assertIsNone(result["columns"][-1]["semantic"])

    def test_review_and_manual_edit_invalidates_approval(self):
        self.generate()
        old=self.get()["columns"][2]["semantic"]
        saved=self.store.edit(self.sid,self.snap,1,3,SemanticEdit(label="مبلغ خالص",role="amount",unit="ریال",
                            aliases=["فروش خالص"],expected_revision=old["revision"]))
        approved=self.store.decide(self.sid,self.snap,1,3,Decision(decision="approved",expected_revision=saved["revision"]))
        self.assertEqual(approved["decision"],"approved")
        self.generate()
        self.assertEqual(self.get()["columns"][2]["semantic"],approved)
        changed=self.store.edit(self.sid,self.snap,1,3,SemanticEdit(label="مبلغ فروش",role="amount",expected_revision=approved["revision"]))
        self.assertEqual(changed["decision"],"pending")
        self.assertIsNone(changed["decided_at"])
        with self.assertRaises(SourceConflict):
            self.store.decide(self.sid,self.snap,1,3,Decision(decision="approved",expected_revision=approved["revision"]))

    def test_manual_unknown_column_and_scope_validation(self):
        manual=self.store.edit(self.sid,self.snap,1,7,SemanticEdit(label="توضیحات",role="description",expected_revision=0))
        self.assertEqual(manual["origin"],"manual")
        self.generate()
        self.assertEqual(self.get()["columns"][-1]["semantic"],manual)
        with self.assertRaises(SourceNotFound):
            self.store.edit(self.sid,self.snap,1,99,SemanticEdit(label="x",role="other",expected_revision=0))
        with self.assertRaises(SourceConflict):
            self.store.edit(self.sid,self.snap,1,7,SemanticEdit(label="x",role="amount",expected_revision=1))
        with self.assertRaises(SourceConflict):
            self.store.edit(self.sid,self.snap,1,0,SemanticEdit(label="x",role="amount",expected_revision=1))
        with self.assertRaises(SourceConflict):
            self.store.edit(self.sid,self.snap,1,1,SemanticEdit(label="x",role="date_key",grain="row",expected_revision=1))

    def test_grain_and_aliases_saved_explicitly(self):
        saved=self.store.edit(self.sid,self.snap,1,0,SemanticEdit(label="ردیف فاکتور",role="fact",
            grain="هر ردیف یک قلم فاکتور",aliases=["فاکتور","فروش"],description="توضیح مدیر",expected_revision=0))
        self.assertEqual(saved["grain"],"هر ردیف یک قلم فاکتور")
        self.assertEqual(saved["aliases"],["فاکتور","فروش"])
        self.assertEqual(self.get()["table"],saved)

    def test_generation_bounded_and_manual_still_possible(self):
        with patch("app.source_semantics.MAX_PROPOSALS",2):
            result=self.generate()
            self.assertEqual(result["added"],2);self.assertTrue(result["truncated"])
            self.store.edit(self.sid,self.snap,1,7,SemanticEdit(label="x",role="other",expected_revision=0))
            self.assertEqual(self.generate()["added"],0)

    def test_source_isolation_and_old_snapshot_read_only(self):
        self.generate()
        self.store.decide(self.sid,self.snap,1,0,Decision(decision="approved",expected_revision=1))
        other=self.sources.save(self.spec.model_copy(update={"name":"Other","database":"OtherDB"}))
        other_snap=self.catalog._save(other,data())["snapshot"]["id"]
        with self.assertRaises(SourceNotFound): self.store.object(other["id"],self.snap,1)
        self.assertIsNone(self.store.object(other["id"],other_snap,1)["table"])
        changed=data();changed["objects"][0]["columns"].append(col("Extra",ordinal=8))
        new=self.catalog._save(self.source,changed)["snapshot"]["id"]
        self.assertFalse(self.get()["current"])
        self.assertIsNone(self.store.object(self.sid,new,1)["table"])
        with self.assertRaises(SourceConflict): self.generate()
        with self.assertRaises(SourceConflict):
            self.store.decide(self.sid,self.snap,1,0,Decision(decision="rejected",expected_revision=2))

    def test_retention_cascades_semantics(self):
        self.generate()
        for i in range(RETAIN_VERSIONS):
            changed=data();changed["objects"][0]["columns"].append(col("New"+str(i),ordinal=8))
            self.catalog._save(self.source,changed)
        with closing(self.store._connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM source_semantics").fetchone()[0],0)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_invalid_aliases_and_fields(self):
        from pydantic import ValidationError
        for kwargs in ({"aliases":["a","A"]},{"role":"sql"},{"expected_revision":True},{"label":"\x00"}):
            with self.assertRaises(ValidationError):
                SemanticEdit(**({"label":"x","role":"other","expected_revision":0}|kwargs))

    def test_approved_relationship_is_a_hint_not_semantic_approval(self):
        from app.source_relationships import RelationshipStore, ManualRelation
        from test_source_relationships import good
        rels=RelationshipStore(self.sources)
        r=rels.manual(self.sid,self.snap,ManualRelation(source_name="sale.Fact_Invoice",target_name="sale.Dim_Product",
                     pairs=[{"source":"Product_ID","target":"Product_ID_BK"}]))
        with patch("app.data_sources.probe",return_value=True):
            self.sources.test(self.sid)
        with patch("app.source_relationships.validate_live",return_value=good()):
            rels.validate(self.sid,self.snap,r["id"])
        rels.decide(self.sid,self.snap,r["id"],Decision(decision="approved",expected_revision=2))
        self.generate()
        result=self.get()["columns"][1]["semantic"]
        self.assertEqual(result["role"],"reference")
        self.assertEqual(result["decision"],"pending")

    def test_persian_glossary_and_identifier_precedence(self):
        cases=[
            ("Addition_Amount","decimal","مبلغ اضافات","amount"),
            ("Company_ID","int","شناسه شرکت","identifier"),
            ("Corporation_ID","smallint","شناسه شرکت یا شخصیت حقوقی","identifier"),
            ("Application_ID","smallint","شناسه برنامه یا سامانه","identifier"),
            ("Currency_Exchange_Rate","int","نرخ تبدیل ارز","rate"),
            ("Invoice_Discount_ID","decimal","شناسه تخفیف فاکتور","identifier"),
            ("Payment_Agreement_ID_New","int","شناسه توافق پرداخت جدید","identifier"),
            ("Cost_Of_Goods_Sold","decimal","بهای تمام‌شده کالای فروش‌رفته","amount"),
            ("Gross_Profit","decimal","سود ناخالص","amount"),
            ("Sales_Type_ID","int","شناسه نوع فروش","identifier"),
            ("QTY_Store","decimal","مقدار انباری کالا","quantity"),
            ("Invoice_Item_Refrence","decimal","شناسه ارجاع به ردیف فاکتور","identifier"),
            ("BusinessPolicyConditionRowRef","bigint","شناسه ارجاع به ردیف شرط سیاست تجاری","identifier"),
            ("UnitPrice","decimal","قیمت واحد","unit_price"),
            ("PaymentAmount","money","مبلغ پرداخت","amount"),
            ("Seller_ID","int","شناسه فروشنده","identifier"),
            ("Analysis","decimal","تحلیل (معنای دقیق نامشخص)","other"),
            ("RemAnalysis","decimal","تحلیل Rem (معنای دقیق نامشخص)","other"),
        ]
        for name,typ,label,role in cases:
            with self.subTest(name=name):
                c=col(name,typ)
                hint=column_hint(obj("DifferentSchema", [c]),c)
                self.assertEqual((hint["label"],hint["role"]),(label,role))
                self.assertEqual(hint["unit"],"")
        self.assertEqual(table_hint(data()["objects"][0])["label"],"رویدادهای فاکتور")
        self.assertEqual(table_hint(data()["objects"][1])["label"],"اطلاعات تقویم")
        self.assertIsNone(column_hint(obj("X",[col("Paid")]),col("Paid")))
        self.assertIsNone(column_hint(obj("X",[col("Valid")]),col("Valid")))

    def test_refresh_legacy_pending_preserves_manual_reviewed_and_cas(self):
        import json
        self.generate()
        old=self.get()["columns"][1]["semantic"]
        # Simulate the legacy (pre-update) saved suggestion shown in the UI.
        legacy={k:old[k] for k in ("label","role","description","aliases","unit","grain","reason")}
        legacy.update(label="Product_ID",role="amount")
        with closing(self.store._connect()) as db,db:
            db.execute("UPDATE source_semantics SET payload_json=? WHERE id=?",(json.dumps(legacy),old["id"]))
        manual=self.store.edit(self.sid,self.snap,1,1,SemanticEdit(label="کلید ثبت",role="date_key",expected_revision=1))
        approved=self.store.decide(self.sid,self.snap,1,3,Decision(decision="approved",expected_revision=1))
        rejected=self.store.decide(self.sid,self.snap,1,4,Decision(decision="rejected",expected_revision=1))
        with patch("app.source_semantics.MAX_PROPOSALS",1):
            result=self.generate()
        self.assertEqual(result["added"],0)
        self.assertEqual(result["updated"],1)
        self.assertEqual(result["preserved"],3)
        rows=[c["semantic"] for c in self.get()["columns"]]
        self.assertEqual(rows[0],manual)
        self.assertEqual(rows[1]["label"],"شناسه کالا")
        self.assertEqual(rows[1]["role"],"identifier")
        self.assertEqual(rows[1]["revision"],old["revision"]+1)
        self.assertEqual(rows[1]["decision"],"pending")
        self.assertEqual(rows[2],approved)
        self.assertEqual(rows[3],rejected)
        with self.assertRaises(SourceConflict):
            self.store.decide(self.sid,self.snap,1,2,Decision(decision="approved",expected_revision=old["revision"]))
        self.assertEqual(self.generate()["updated"],0)

    def test_rate_and_unit_price_require_numeric_physical_type(self):
        self.generate()
        for role in ("rate","unit_price"):
            with self.assertRaises(SourceConflict):
                self.store.edit(self.sid,self.snap,1,7,SemanticEdit(label="نرخ",role=role,expected_revision=0))
        result=self.store.edit(self.sid,self.snap,1,3,SemanticEdit(label="قیمت واحد",role="unit_price",expected_revision=1))
        self.assertEqual(result["role"],"unit_price")
