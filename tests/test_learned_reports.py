"""Learned reports: reviewed dictionary only, actor-bound confirmation, real compiler path."""
from contextlib import closing
from decimal import Decimal
import json
from unittest import TestCase
from unittest.mock import MagicMock, patch
import sys
import types

from pydantic import ValidationError
from fastapi import HTTPException
from app.data_sources import SourceConflict
from app.learned_reports import (Selection, Prepared, PendingPlans, available_sources, load_knowledge,
                                 explicit_ranges, prepare, select_with_ai)
import test_source_time_reports as fixtures


QUESTION="فروش خالص از ۱۴۰۵/۰۱/۰۱ تا ۱۴۰۵/۰۱/۰۲ به تفکیک ماه و گروه کالا"
COMPARE="مقایسه فروش از ۱۴۰۵/۰۱/۰۱ تا ۱۴۰۵/۰۱/۰۲ با ۱۴۰۵/۰۱/۰۲ تا ۱۴۰۵/۰۱/۰۳"


class LearnedReportTests(TestCase):
    setUp=fixtures.TimePreviewTests.setUp
    saved=fixtures.TimePreviewTests.saved
    listing=fixtures.TimePreviewTests.listing
    decide=fixtures.TimePreviewTests.decide
    approve_sem=fixtures.TimePreviewTests.approve_sem
    approve_dependencies=fixtures.TimePreviewTests.approve_dependencies
    confirm_relation=fixtures.TimePreviewTests.confirm_relation
    sem_entry=fixtures.TimePreviewTests.sem_entry
    confirm=fixtures.TimePreviewTests.confirm
    product_option=fixtures.TimePreviewTests.product_option
    driver=fixtures.TimePreviewTests.driver

    def ready(self):
        self.confirm();self.product_option()
        return load_knowledge(self.sources,self.sid)

    def select(self,k,labels):
        c=k.candidates["m1"]
        return Selection(status="ready",metric="m1",groupings=[next(id for id,g in c.groups.items() if g["label"]==label) for label in labels],
                         calendar=next(iter(c.calendars)),clarification="")

    def test_dictionary_current_approved_only_and_no_technical_information(self):
        self.assertEqual(available_sources(self.sources),[{"id":self.sid,"name":"Source"}])
        with self.assertRaises(SourceConflict):load_knowledge(self.sources,self.sid)
        k=self.ready()
        text=json.dumps(k.vocabulary(),ensure_ascii=False)
        self.assertIn("فروش خالص",text);self.assertIn("گروه کالا",text)
        for forbidden in ("Fact_Invoice","Dim_Product","Product_ID","Net_Price","expected_context",
                          "relation_id","sql.local","secret","reader",self.sid,self.snap,self.metric["id"]):
            self.assertNotIn(forbidden,text)
        self.assertNotIn("Unit_Price",text)
        with patch("app.learned_reports.MAX_METRICS",0):
            with self.assertRaises(SourceConflict):load_knowledge(self.sources,self.sid)

    def test_month_product_plan_review_then_live_preview(self):
        k=self.ready()
        selection=self.select(k,["ماه تقویم","گروه کالا"])
        with patch("app.learned_reports.select_with_ai",return_value=(selection,"mock-model")),patch("app.source_reports.open_sqlserver") as connect:
            p=prepare(QUESTION,self.sources,self.sid)
            connect.assert_not_called()
        self.assertIsInstance(p,Prepared)
        self.assertEqual(p.review["ranges"],[{"start":"1405/01/01","end":"1405/01/02"}])
        self.assertIn("Net_Price",p.review["formula"])
        self.assertEqual([g.kind for g in p.spec.groupings],["month","related"])
        conn,cursor=self.driver([(140501,"ابزار",Decimal("12.34"),3,2,1,1)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            result=p.run(self.sources)
        self.assertEqual(result["rows"][0]["value"],"12.34")
        self.assertIn("TOP (501)",cursor.execute.call_args.args[0])

    def test_two_period_grouping_and_date_authority(self):
        k=self.ready()
        selection=self.select(k,["گروه کالا"])
        with patch("app.learned_reports.select_with_ai",return_value=(selection,"mock")):
            p=prepare(COMPARE,self.sources,self.sid)
        self.assertEqual(p.spec.date_range.start,"1405/01/01")
        self.assertEqual(p.spec.comparison_range.end,"1405/01/03")
        self.assertIsNotNone(p.spec.related_group)
        selection=self.select(k,["ماه تقویم"])
        with patch("app.learned_reports.select_with_ai",return_value=(selection,"mock")):
            self.assertEqual(prepare(COMPARE,self.sources,self.sid)["status"],"needs_clarification")

    def test_missing_exact_dates_no_ai_or_database(self):
        for question in ("فروش خالص سال ۱۴۰۵","فروش از 1405/01/02 تا 1405/01/01","فروش 1405/01/01"):
            with patch("app.learned_reports.load_knowledge") as read,patch("app.learned_reports.select_with_ai") as ai:
                self.assertEqual(prepare(question,self.sources,self.sid)["status"],"needs_clarification")
                read.assert_not_called();ai.assert_not_called()
        self.assertEqual(explicit_ranges(QUESTION)[0].start,"1405/01/01")

    def test_invalid_model_choices_no_plan_and_no_sql(self):
        k=self.ready();selection=self.select(k,["گروه کالا"])
        for invalid in (selection.model_copy(update={"metric":"m999"}),
                        selection.model_copy(update={"calendar":"c999"}),
                        selection.model_copy(update={"groupings":["g999"]}),
                        selection.model_copy(update={"groupings":selection.groupings*2}),
                        Selection(status="clarification",metric="",groupings=[],calendar="",clarification="untrusted")):
            with patch("app.learned_reports._local_selection",return_value=None),patch("app.learned_reports.select_with_ai",return_value=(invalid,"mock")),patch("app.source_reports.open_sqlserver") as connect:
                result=prepare(QUESTION,self.sources,self.sid)
                self.assertEqual(result["status"],"needs_clarification")
                self.assertNotIn("untrusted",str(result))
                connect.assert_not_called()
        with self.assertRaises(ValidationError):
            Selection.model_validate(selection.model_dump()|{"sql":"SELECT 1"})

    def test_four_live_question_forms_resolve_lexical_hierarchy_without_ai(self):
        self.ready()
        self.sem_entry(2,2,"category","سطح اول گروه‌بندی کالا")
        queries=[
            ("فروش خالص از ۱۴۰۵/۰۱/۰۱ تا ۱۴۰۵/۰۹/۲۲ چقدر است؟",[],False),
            ("فروش خالص از ۱۴۰۵/۰۱/۰۱ تا ۱۴۰۵/۰۹/۲۲ به تفکیک گروه کالا چقدر است؟",["سطح اول گروه‌بندی کالا"],False),
            ("فروش خالص از ۱۴۰۵/۰۱/۰۱ تا ۱۴۰۵/۰۹/۲۲ به تفکیک ماه شمسی و گروه کالا چقدر است؟",["ماه تقویم","سطح اول گروه‌بندی کالا"],False),
            ("فروش خالص به تفکیک گروه کالا در بازه ۱۴۰۴/۰۱/۰۱ تا ۱۴۰۴/۰۹/۲۲ را با بازه ۱۴۰۵/۰۱/۰۱ تا ۱۴۰۵/۰۹/۲۲ مقایسه کن.",["سطح اول گروه‌بندی کالا"],True),
        ]
        with patch("app.learned_reports.select_with_ai") as ai,patch("app.source_reports.open_sqlserver") as connect:
            for q,labels,compare in queries:
                p=prepare(q,self.sources,self.sid)
                self.assertIsInstance(p,Prepared,q)
                self.assertEqual([g["label"] for g in p.review["groupings"]],labels)
                self.assertEqual(p.spec.comparison_range is not None,compare)
                self.assertEqual(p.review["planning_model"],"local_dictionary")
            ai.assert_not_called();connect.assert_not_called()

    def test_approved_related_aliases_preserved_and_resolved(self):
        self.ready()
        self.sem_entry(2,2,"category","طبقه تجاری محصول",aliases=["گروه كالا"])
        k=load_knowledge(self.sources,self.sid)
        entry=next(g for g in k.candidates["m1"].vocabulary()["groupings"] if g["label"]=="طبقه تجاری محصول")
        self.assertEqual(entry["aliases"],["گروه كالا"])
        with patch("app.learned_reports.select_with_ai") as ai:
            p=prepare(QUESTION,self.sources,self.sid)
            self.assertIsInstance(p,Prepared)
            self.assertEqual(p.review["groupings"][1]["label"],"طبقه تجاری محصول")
            ai.assert_not_called()

    def test_two_hierarchy_levels_require_explicit_choice(self):
        self.ready()
        self.sem_entry(2,2,"category","سطح اول گروه‌بندی کالا")
        self.sem_entry(2,3,"category","سطح دوم گروه‌بندی کالا")
        with patch("app.learned_reports.select_with_ai") as ai:
            result=prepare(QUESTION,self.sources,self.sid)
            self.assertEqual(result["status"],"needs_clarification")
            self.assertIn("سطح دوم گروه‌بندی کالا",result["options"][0]["groupings"])
            precise=prepare(QUESTION.replace("گروه کالا","سطح اول گروه‌بندی کالا"),self.sources,self.sid)
            self.assertIsInstance(precise,Prepared)
            ai.assert_not_called()

    def test_local_does_not_discard_filter_or_unsupported_group(self):
        self.ready()
        with patch("app.learned_reports.select_with_ai") as ai:
            for suffix in (" فقط ابزار"," و برند"," و گروه کالا"," با بیشترین رشد"," و ۱۰ مورد برتر"):
                r=prepare(QUESTION+suffix,self.sources,self.sid)
                self.assertEqual(r["status"],"needs_clarification",suffix)
            ai.assert_not_called()

    def test_local_calendar_ambiguity_and_explicit_month(self):
        self.ready();self.sem_entry(3,3,"gregorian_day","روز میلادی")
        with patch("app.learned_reports.select_with_ai") as ai:
            r=prepare(QUESTION,self.sources,self.sid)
            self.assertEqual(r["status"],"needs_clarification")
            p=prepare(QUESTION.replace("ماه و","ماه شمسی و"),self.sources,self.sid)
            self.assertIsInstance(p,Prepared)
            self.assertEqual(p.review["calendar"]["encoding"],"jalali_yyyymmdd")
            ai.assert_not_called()

    def test_stale_metric_or_source_block_before_sql(self):
        k=self.ready()
        with patch("app.learned_reports.select_with_ai",return_value=(self.select(k,["گروه کالا"]),"mock")):
            p=prepare(QUESTION,self.sources,self.sid)
        self.approve_sem(2,"amount","مبلغ اصلاح شده",unit="ریال")
        with patch("app.source_reports.open_sqlserver") as connect:
            with self.assertRaises(SourceConflict):p.run(self.sources)
            connect.assert_not_called()
        with self.assertRaises(SourceConflict):load_knowledge(self.sources,self.sid)
        self.sources.save(self.spec.model_copy(update={"enabled":False,"password":None}),self.sid)
        self.assertEqual(available_sources(self.sources),[])
        with self.assertRaises(SourceConflict):load_knowledge(self.sources,self.sid)

    def test_new_catalog_and_tls_policy(self):
        self.ready()
        with closing(self.sources._connect()) as db, db:
            db.execute("UPDATE data_sources SET trust_tls=1 WHERE id=?",(self.sid,))
        self.assertEqual(available_sources(self.sources),[])
        with self.assertRaises(SourceConflict):load_knowledge(self.sources,self.sid)
        self.assertTrue(load_knowledge(self.sources,self.sid,allow_untrusted=True).local_tls)
        self.sources.save(self.spec,self.sid)
        with patch("app.data_sources.probe",return_value=True):self.sources.test(self.sid)
        with self.assertRaises(SourceConflict):load_knowledge(self.sources,self.sid)

    def test_selected_source_never_uses_another_sources_dictionary(self):
        k=self.ready()
        other=self.sources.save(self.spec.model_copy(update={"name":"Other"}))["id"]
        with patch("app.data_sources.probe",return_value=True):
            self.sources.test(other)
        self.assertEqual([r["id"] for r in available_sources(self.sources)],[self.sid])
        with patch("app.learned_reports.select_with_ai") as ai:
            with self.assertRaises(SourceConflict):prepare(QUESTION,self.sources,other)
            ai.assert_not_called()
        self.assertEqual(load_knowledge(self.sources,self.sid).snapshot_id,k.snapshot_id)

    def test_provider_payload_and_failover_validator(self):
        k=self.ready();selected=self.select(k,["گروه کالا"])
        module=types.ModuleType("openai");module.OpenAI=MagicMock()
        client=module.OpenAI.return_value
        client.responses.create.return_value=MagicMock(output_text=selected.model_dump_json())
        with patch.dict(sys.modules,{"openai":module}),patch.dict("os.environ",{"OPENAI_API_KEY":"fake","OPENAI_MODEL":"mock","OPENAI_FALLBACK_MODEL":""}):
            plan,model=select_with_ai(QUESTION,k,explicit_ranges(QUESTION))
            self.assertEqual(plan,selected);self.assertEqual(model,"mock")
            args=client.responses.create.call_args.kwargs
            self.assertFalse(args["store"])
            payload=json.loads(args["input"])
            self.assertEqual(payload["question"],QUESTION)
            self.assertEqual(payload["dictionary"],k.vocabulary())
            self.assertNotIn("Net_Price",args["input"])
            client.responses.create.return_value=MagicMock(output_text=json.dumps(selected.model_dump()|{"sql":"SELECT 1"}))
            with self.assertRaises(HTTPException):select_with_ai(QUESTION,k,explicit_ranges(QUESTION))


    def test_existing_provider_contract_unchanged(self):
        from app.ai_provider import request_plan
        client=MagicMock()
        legacy={"sql":"SELECT 1","title":"title","chart":"table","clarification":""}
        with patch.dict("os.environ",{"OPENAI_MODEL":"mock","OPENAI_FALLBACK_MODEL":""}):
            client.responses.create.return_value=MagicMock(output_text=json.dumps(legacy))
            self.assertEqual(request_plan(client,input="question"),(legacy,"mock"))
            client.responses.create.return_value=MagicMock(output_text=json.dumps(legacy|{"chart":"invalid"}))
            with self.assertRaises(HTTPException):request_plan(client,input="question")


    def test_history_archive_and_replay_preserve_exact_plan(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from app.learned_history import LearnedHistory, restore_plan
        self.ready()
        p=prepare(QUESTION,self.sources,self.sid)
        conn,_=self.driver([(140501,"ابزار",Decimal("12.34"),3,2,1,1)])
        with patch("app.source_reports.open_sqlserver",return_value=conn):
            raw=p.run(self.sources)
        with TemporaryDirectory() as root:
            h=LearnedHistory(Path(root)/"history.db","admin1")
            saved=h.save_run(p,raw)
            entry=h.get(saved["id"])
            self.assertEqual(entry["report"]["rows"],raw["rows"])
            self.assertEqual(entry["question"],QUESTION)
            self.assertTrue(entry["can_rerun"])
            with patch("app.learned_reports.select_with_ai") as ai,patch("app.source_reports.open_sqlserver") as sql:
                restored=restore_plan(self.sources,entry)
                self.assertEqual(restored.spec,p.spec)
                self.assertEqual(restored.review["planning_model"],"saved_plan")
                self.assertEqual(restored.replay_id,saved["id"])
                ai.assert_not_called();sql.assert_not_called()
                self.sem_entry(2,2,"category","عنوان تازه")
                with self.assertRaises(SourceConflict):
                    restore_plan(self.sources,entry)
                sql.assert_not_called()
            other=LearnedHistory(h.path,"admin2")
            self.assertEqual(other.list()["items"],[])
            self.assertIsNone(other.open(saved["id"]))
            self.assertFalse(other.delete(saved["id"]))
            self.assertEqual(h.open(saved["id"])["opened"],1)
            self.assertTrue(h.record_rerun(saved["id"]))
            self.assertEqual(h.get(saved["id"])["rerun"],1)
            self.assertTrue(h.delete(saved["id"]))

    def test_history_stores_full_500_rows_without_legacy_or_sql_fields(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from app.learned_history import LearnedHistory, RAW_FIELDS
        from app.report_history import ReportHistory
        self.ready()
        p=prepare(QUESTION,self.sources,self.sid)
        row={"groups":[{"value":"1405/01"},{"value":"ابزار"}],"value":"9007199254740993.000001"}
        raw=dict.fromkeys(RAW_FIELDS,None)
        raw.update(label="فروش خالص",group_label="ماه و کالا",rows=[row]*500,sql="SELECT SECRET")
        with TemporaryDirectory() as root:
            h=LearnedHistory(Path(root)/"learned.db","a")
            legacy=ReportHistory(Path(root)/"legacy.db","a")
            saved=h.save_run(p,raw)
            entry=h.get(saved["id"])
            self.assertEqual(entry["row_count"],500)
            self.assertEqual(entry["report"]["rows"][-1],row)
            self.assertNotIn("SELECT SECRET",str(entry))
            self.assertEqual(legacy.list()["items"],[])
            with self.assertRaises(ValueError):
                h.save_run(p,dict(raw,rows=[row]*501))



class PendingTests(TestCase):
    def test_token_actor_expiry_single_use_and_replacement(self):
        clock=[0]
        store=PendingPlans(lambda:clock[0])
        p=object();first=store.issue("a",p);second=store.issue("a",p)
        with self.assertRaises(SourceConflict):store.take("a",first)
        with self.assertRaises(SourceConflict):store.take("b",second)
        self.assertIs(store.take("a",second),p)
        with self.assertRaises(SourceConflict):store.take("a",second)
        third=store.issue("a",p)
        clock[0]=300
        with self.assertRaises(SourceConflict):store.take("a",third)

    def test_pending_capacity(self):
        bucket=PendingPlans()
        with patch("app.learned_reports.MAX_PENDING",1):
            bucket.issue("a",object())
            with self.assertRaises(SourceConflict):bucket.issue("b",object())
            bucket.issue("a",object())

