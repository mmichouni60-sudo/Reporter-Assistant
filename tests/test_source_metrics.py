from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from contextlib import closing

from app.data_sources import SourceStore, SourceInput, SourceConflict, SourceNotFound
from app.source_catalog import CatalogStore, RETAIN_VERSIONS
from app.source_semantics import SemanticStore, SemanticEdit
from app.source_relationships import Decision
from app.source_metrics import MetricStore, MetricEdit, MetricDecision, _canonical
from test_source_relationships import obj,col


def metric_data():
    columns=[col("Invoice_ID","bigint",1),col("Net_Price","decimal",2),
             col("Invoice_Status","int",3),col("Is_Return","bit",4),col("Invoice_QTY","int",5),
             col("Unit_Price","decimal",6),col("Currency_Exchange_Rate","float",7),
             col("Customer_Name","nvarchar",8),col("Decimal_Code","decimal",9)]
    columns[7]["max_length_bytes"]=100
    columns[8].update(precision=6,scale=2)
    return {"requested_schemas":["sale"],"resolved_schemas":["sale"],"unresolved_schemas":[],
            "objects":[obj("Fact_Invoice",columns),obj("Dim_Product",[col("Product_ID","int",1)])]}


def signed_spec(**kwargs):
    return MetricEdit(**({"label":"فروش خالص","calculation":"signed_sum","value_column":2,
        "conditions":[{"column":3,"values":["2","11"]}],
        "sign":{"column":4,"positive":["0"],"negative":["1"]},"aggregation_confirmed":True,
        "expected_revision":0}|kwargs))


class MetricTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name)
        self.sources=SourceStore(root/"registry.sqlite3",root/"key")
        self.sources.init_key()
        self.spec=SourceInput(name="Source",server="sql.local",database="DWH",username="reader",password="secret",schemas=["sale"])
        self.source=self.sources.save(self.spec);self.sid=self.source["id"]
        self.catalog=CatalogStore(self.sources)
        self.snap=self.catalog._save(self.source,metric_data())["snapshot"]["id"]
        self.sem=SemanticStore(self.sources);self.store=MetricStore(self.sources)
        self.sem.generate(self.sid,self.snap)

    def saved(self,spec=None):
        return self.store.save(self.sid,self.snap,1,spec or signed_spec())

    def listing(self):
        return self.store.list(self.sid,self.snap,1)

    def decide(self,m,decision="approved"):
        return self.store.decide(self.sid,self.snap,1,m["id"],MetricDecision(decision=decision,
            expected_revision=m["revision"],expected_context=m["review_context"] if decision=="approved" else None))

    def approve_sem(self,ordinal,role,label,**kwargs):
        listing=self.sem.object(self.sid,self.snap,1)
        old=listing["table"] if ordinal==0 else next(c["semantic"] for c in listing["columns"] if c["ordinal"]==ordinal)
        saved=self.sem.edit(self.sid,self.snap,1,ordinal,SemanticEdit(label=label,role=role,
                        expected_revision=old["revision"] if old else 0,**kwargs))
        return self.sem.decide(self.sid,self.snap,1,ordinal,Decision(decision="approved",expected_revision=saved["revision"]))

    def approve_dependencies(self):
        self.approve_sem(0,"fact","فاکتور",grain="هر ردیف یک قلم فاکتور")
        self.approve_sem(2,"amount","مبلغ خالص",unit="ریال")
        self.approve_sem(3,"status","وضعیت")
        self.approve_sem(4,"flag","برگشت")

    def test_signed_draft_requires_review_and_fixed_unit(self):
        with patch("app.data_sources.open_sqlserver") as connect:
            m=self.saved()
            self.assertFalse(m["ready"])
            self.assertEqual(len(m["issues"]),4)
            self.assertIn("منهای",m["preview"]["formula"])
            self.assertIn("2، 11",m["preview"]["filters"][0])
            self.assertFalse(m["usable"])
            with self.assertRaises(SourceConflict): self.decide(m)
            self.approve_dependencies()
            m=self.listing()["metrics"][0]
            self.assertTrue(m["ready"])
            approved=self.decide(m)
            self.assertTrue(approved["usable"])
            self.assertEqual(approved["unit"],"ریال")
        connect.assert_not_called()

    def test_dependency_changes_block_previous_approval_and_stale_review(self):
        self.approve_dependencies();m=self.decide(self.saved())
        self.approve_sem(2,"amount","مبلغ جدید",unit="تومان")
        stale=self.listing()["metrics"][0]
        self.assertTrue(stale["stale_approval"])
        self.assertFalse(stale["usable"])
        self.assertTrue(stale["ready"])
        # Old UI context cannot approve changed knowledge.
        with self.assertRaises(SourceConflict): self.decide(m)
        refreshed=self.decide(stale)
        self.assertTrue(refreshed["usable"])
        self.assertEqual(refreshed["unit"],"تومان")
        s=self.sem.object(self.sid,self.snap,1)["columns"][2]["semantic"]
        self.sem.decide(self.sid,self.snap,1,3,Decision(decision="rejected",expected_revision=s["revision"]))
        current=self.listing()["metrics"][0]
        self.assertFalse(current["usable"]);self.assertFalse(current["ready"])

    def test_edit_resets_approval_and_cas(self):
        self.approve_dependencies();m=self.decide(self.saved())
        edit=signed_spec(label="فروش خالص اصلاح‌شده",expected_revision=m["revision"])
        changed=self.store.save(self.sid,self.snap,1,edit,m["id"])
        self.assertEqual(changed["decision"],"pending")
        self.assertFalse(changed["usable"])
        with self.assertRaises(SourceConflict): self.store.save(self.sid,self.snap,1,edit,m["id"])

    def test_no_amount_unit_or_nonadditive_price_approval(self):
        self.approve_sem(0,"fact","فاکتور",grain="ردیف فاکتور")
        self.approve_sem(2,"amount","مبلغ")
        self.approve_sem(6,"unit_price","قیمت واحد",unit="ریال")
        for label,c,confirmed in (("بدون واحد",2,True),("قیمت واحد",6,True),("بدون تأیید جمع",2,False)):
            m=self.saved(MetricEdit(label=label,calculation="sum",value_column=c,aggregation_confirmed=confirmed,expected_revision=0))
            self.assertFalse(m["ready"])
            with self.assertRaises(SourceConflict): self.decide(m)
        with self.assertRaises(SourceConflict):
            self.saved(MetricEdit(label="شناور",calculation="sum",value_column=7,aggregation_confirmed=True,expected_revision=0))

    def test_counts_require_grain_and_identifier(self):
        self.approve_sem(0,"fact","فاکتور")
        count=self.saved(MetricEdit(label="تعداد ردیف",calculation="count_rows",expected_revision=0))
        self.assertFalse(count["ready"])
        self.approve_sem(0,"fact","فاکتور",grain="هر ردیف یک قلم")
        self.approve_sem(1,"identifier","شناسه فاکتور")
        m=self.saved(MetricEdit(label="تعداد فاکتور",calculation="count_distinct",value_column=1,expected_revision=0))
        self.assertTrue(self.decide(m)["usable"])
        self.assertEqual(m["unit"],"شناسه متمایز")
        self.assertTrue(self.decide(next(x for x in self.listing()["metrics"] if x["id"]==count["id"]))["usable"])

    def test_typed_conditions_and_sign_overlap(self):
        for spec in (signed_spec(conditions=[{"column":3,"values":["2;DROP"]}]),
                     signed_spec(conditions=[{"column":3,"values":["2147483648"]}]),
                     signed_spec(sign={"column":4,"positive":["0"],"negative":["+0"]}),
                     signed_spec(sign={"column":4,"positive":["2"],"negative":["1"]}),
                     signed_spec(sign={"column":8,"positive":["A"],"negative":["B"]}),
                     signed_spec(conditions=[{"column":99,"values":["2"]}])):
            with self.assertRaises(SourceConflict): self.saved(spec)
        m=self.saved(signed_spec(conditions=[{"column":3,"values":["+02","11"]},{"column":9,"values":["0001.20"]}]))
        self.assertEqual(m["conditions"][0]["values"],["2","11"])
        self.assertEqual(m["conditions"][1]["values"],["1.2"])
        with self.assertRaises(SourceConflict):
            self.saved(signed_spec(label="مقدار نامعتبر",conditions=[{"column":9,"values":["12345.12"]}]))
        # Text is a stored literal, not a SQL expression. No execution here.
        m=self.saved(signed_spec(label="متنی",conditions=[{"column":8,"values":["O'Reilly"]}]))
        self.assertEqual(m["conditions"][0]["values"],["O'Reilly"])

    def test_scope_and_names(self):
        m=self.saved(signed_spec(aliases=["Net Sales"]))
        with self.assertRaises(SourceConflict): self.saved(signed_spec(label="net sales"))
        with self.assertRaises(SourceNotFound): self.store.save(self.sid,self.snap,2,signed_spec(expected_revision=1),m["id"])
        other=self.sources.save(self.spec.model_copy(update={"name":"Other","database":"OtherDB"}))
        other_snap=self.catalog._save(other,metric_data())["snapshot"]["id"]
        with self.assertRaises(SourceNotFound): self.store.list(other["id"],self.snap,1)
        self.assertEqual(self.store.list(other["id"],other_snap,1)["metrics"],[])
        changed=metric_data();changed["objects"][0]["columns"].append(col("Extra",ordinal=10))
        new=self.catalog._save(self.source,changed)["snapshot"]["id"]
        self.assertFalse(self.listing()["current"])
        self.assertEqual(self.store.list(self.sid,new,1)["metrics"],[])
        with self.assertRaises(SourceConflict): self.decide(m,"rejected")

    def test_retention_and_cap(self):
        self.saved()
        with patch("app.source_metrics.MAX_METRICS",1):
            with self.assertRaises(SourceConflict): self.saved(signed_spec(label="دیگر"))
        for i in range(RETAIN_VERSIONS):
            changed=metric_data();changed["objects"][0]["columns"].append(col("New"+str(i),ordinal=10))
            self.catalog._save(self.source,changed)
        with closing(self.store._connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM source_metrics").fetchone()[0],0)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_shape_validation(self):
        from pydantic import ValidationError
        for kwargs in ({"calculation":"sql"}, {"value_column":True},{"conditions":[{"column":3,"values":[2]}]},
                       {"conditions":[{"column":4,"values":["1"]}]},{"aggregation_confirmed":"yes"},
                       {"sign":None},{"conditions":[{"column":3,"values":["2"]},{"column":3,"values":["11"]}]},
                       {"aliases":["فروش خالص"]},{"expected_revision":True}):
            with self.assertRaises(ValidationError):signed_spec(**kwargs)
