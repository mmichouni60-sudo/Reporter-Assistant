from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app
from app.auth_store import account_store
from app.data_sources import source_store
from app.audit_log import audit_store
from app.security import RateLimiter

PASSWORD="test-password-long"
SECRET="database-secret-no-log"
HEADERS={"x-reporter-request":"1"}
BODY={"name":"Test","server":"sql.local","database":"Sales","username":"reader","password":SECRET,"schemas":["dbo"]}

class SourceApiTests(TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup);root=Path(temp.name)
        env={"APP_AUTH_MODE":"users","APP_SESSION_SECURE":"no","APP_ALLOWED_HOSTS":"testserver",
             "REPORT_LICENSE_MODE":"development","REPORT_LICENSE_FILE":"",
             "REPORT_HISTORY_DB":str(root/"history.sqlite3"),"REPORT_USERS_DB":str(root/"users.sqlite3"),"REPORT_AUDIT_DB":str(root/"audit.sqlite3"),
             "REPORT_SOURCES_DB":str(root/"sources.sqlite3"),"REPORT_SOURCES_KEY_FILE":str(root/"sources.key"),
             "REPORT_SOURCE_ALLOW_UNTRUSTED_TLS":"no"}
        for ctx in (patch.dict("os.environ",env),patch("app.licensing.PUBLIC_KEY_PATH",root/"absent.pem"),
                    patch("app.security.rate_limiter",RateLimiter()),patch("app.auth_store.PASSWORD_ROUNDS",1000)):
            ctx.start();self.addCleanup(ctx.stop)
        self.client=TestClient(app)
        account_store().create("admin","Admin",PASSWORD,"admin",bootstrap=True)
        account_store().create("viewer","Viewer",PASSWORD,"viewer")
        source_store().init_key()

    def login(self,username="admin"):
        self.assertEqual(self.client.post("/api/auth/login",json={"username":username,"password":PASSWORD},headers=HEADERS).status_code,200)

    def test_permission_and_csrf(self):
        self.assertEqual(self.client.get("/api/data-sources").status_code,401)
        self.login("viewer")
        self.assertEqual(self.client.get("/api/data-sources").status_code,403)
        self.assertEqual(self.client.post("/api/data-sources",headers=HEADERS,json=BODY).status_code,403)
        self.assertEqual(self.client.get("/sources",follow_redirects=False).headers["location"],"/dashboard")
        self.login()
        self.assertEqual(self.client.get("/sources").status_code,200)
        self.assertEqual(self.client.post("/api/data-sources",json=BODY).status_code,403)

    def test_source_registration_and_audit_redaction(self):
        self.login()
        response=self.client.post("/api/data-sources",headers=HEADERS,json=BODY)
        self.assertEqual(response.status_code,201,response.text)
        item=response.json()
        self.assertEqual(item["engine"],"sqlserver")
        self.assertNotIn(SECRET,response.text)
        listing=self.client.get("/api/data-sources")
        self.assertNotIn(SECRET,listing.text)
        self.assertTrue(listing.json()["key_initialized"])
        with patch("app.data_sources.probe",return_value=False):
            response=self.client.post("/api/data-sources/"+item["id"]+"/test",headers=HEADERS)
        self.assertEqual(response.json()["last_test_status"],"failed")
        events=audit_store().list()["events"]
        self.assertEqual(events[0]["action"],"source_test")
        self.assertEqual(events[0]["outcome"],"error")
        self.assertEqual(events[0]["target_id"],item["id"])
        self.assertNotIn(SECRET,str(events))

    def test_reject_invalid_secret_and_untrusted_certificate(self):
        self.login()
        for body in (BODY|{"password":SECRET+"\x00"}, BODY|{"trust_server_certificate":True}, BODY|{"oops":SECRET}):
            response=self.client.post("/api/data-sources",headers=HEADERS,json=body)
            self.assertEqual(response.status_code,422,response.text)
            self.assertNotIn(SECRET,response.text)
        self.assertEqual(self.client.get("/api/data-sources").json()["sources"],[])

    def test_edit_test_and_disable(self):
        self.login()
        item=self.client.post("/api/data-sources",headers=HEADERS,json=BODY).json()
        uri="/api/data-sources/"+item["id"]
        with patch("app.data_sources.probe",return_value=True):
            result=self.client.post(uri+"/test",headers=HEADERS)
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()["last_test_status"],"connected")
        changed=self.client.put(uri,headers=HEADERS,json=BODY|{"password":None,"enabled":False})
        self.assertEqual(changed.status_code,200,changed.text)
        self.assertIsNone(changed.json()["last_test_status"])
        self.assertEqual(self.client.post(uri+"/test",headers=HEADERS).status_code,409)
        self.assertEqual(self.client.put(uri,headers=HEADERS,json=BODY|{"password":None,"server":"other.local"}).status_code,409)

    def test_catalog_permissions_versions_pagination_and_audit(self):
        from test_source_catalog import example
        self.login()
        item=self.client.post("/api/data-sources",headers=HEADERS,json=BODY).json()
        uri="/api/data-sources/"+item["id"]
        catalog=uri+"/catalog"
        self.assertEqual(self.client.get(catalog).json()["snapshots"],[])
        self.assertEqual(self.client.post(catalog+"/scan",headers=HEADERS).status_code,409)
        with patch("app.data_sources.probe",return_value=True):
            self.assertEqual(self.client.post(uri+"/test",headers=HEADERS).status_code,200)
        self.assertEqual(self.client.post(catalog+"/scan").status_code,403)
        with patch("app.source_catalog.read_catalog",return_value=example()) as read:
            response=self.client.post(catalog+"/scan",headers=HEADERS)
            self.assertEqual(response.status_code,200,response.text)
            self.assertEqual(read.call_args.args[1],SECRET)
        snapshot=response.json()["snapshot"]
        path=catalog+"/"+snapshot["id"]+"/objects"
        result=self.client.get(path+"?limit=1&kind=view")
        self.assertEqual(result.status_code,200)
        self.assertEqual(result.json()["total"],1)
        detail=self.client.get(path+"/"+str(result.json()["objects"][0]["object_no"]))
        self.assertEqual(detail.json()["object"]["kind"],"view")
        self.assertNotIn(SECRET,detail.text)
        self.assertEqual(self.client.get(path+"?limit=101").status_code,422)
        self.assertEqual(self.client.get(path+"/0").status_code,422)
        self.assertTrue(any(e["action"]=="catalog_scan" and e["outcome"]=="success" and e["target_id"]==item["id"] for e in audit_store().list()["events"]))
        self.login("viewer")
        for endpoint in (catalog,path):
            self.assertEqual(self.client.get(endpoint).status_code,403)
        self.assertEqual(self.client.post(catalog+"/scan",headers=HEADERS).status_code,403)

    def test_failed_catalog_scan_no_sensitive_error(self):
        from app.source_catalog import CatalogReadError
        self.login()
        item=self.client.post("/api/data-sources",headers=HEADERS,json=BODY).json()
        uri="/api/data-sources/"+item["id"]
        with patch("app.data_sources.probe",return_value=True):
            self.client.post(uri+"/test",headers=HEADERS)
        with patch("app.source_catalog.read_catalog",side_effect=CatalogReadError("خطای اسکن")):
            result=self.client.post(uri+"/catalog/scan",headers=HEADERS)
        self.assertEqual(result.status_code,503)
        self.assertNotIn(SECRET,result.text)
        self.assertEqual(self.client.get(uri+"/catalog").json()["snapshots"],[])

    def test_relationship_admin_generate_validate_decide(self):
        from test_source_relationships import fixture,good
        self.login()
        item=self.client.post("/api/data-sources",headers=HEADERS,json=BODY|{"schemas":["sale"]}).json()
        uri="/api/data-sources/"+item["id"]
        with patch("app.data_sources.probe",return_value=True):
            self.client.post(uri+"/test",headers=HEADERS)
        with patch("app.source_catalog.read_catalog",return_value=fixture()):
            snap=self.client.post(uri+"/catalog/scan",headers=HEADERS).json()["snapshot"]["id"]
        path=uri+"/catalog/"+snap+"/relationships"
        self.assertEqual(self.client.post(path+"/generate").status_code,403)
        self.assertEqual(self.client.post(path+"/generate",headers=HEADERS).status_code,200)
        items=self.client.get(path+"?query=sale.Fact_Invoice").json()["relationships"]
        self.assertTrue(items)
        relation=items[0];rid=relation["id"]
        endpoint=path+"/"+rid
        self.assertEqual(self.client.put(endpoint+"/decision",headers=HEADERS,json={"decision":"approved","expected_revision":1}).status_code,409)
        with patch("app.source_relationships.validate_live",return_value=good()):
            self.assertEqual(self.client.post(endpoint+"/validate",headers=HEADERS).status_code,200)
        self.assertEqual(self.client.put(endpoint+"/decision",headers=HEADERS,json={"decision":"approved","expected_revision":2}).status_code,200)
        self.assertEqual(self.client.get(path+"?decision=approved").json()["total"],1)
        self.assertTrue(any(e["action"]=="relationship_decide" and e["target_id"]==rid for e in audit_store().list()["events"]))
        self.login("viewer")
        self.assertEqual(self.client.get(path).status_code,403)
        self.assertEqual(self.client.post(endpoint+"/validate",headers=HEADERS).status_code,403)

    def test_semantics_admin_review_edit_and_audit(self):
        from test_source_semantics import data
        self.login()
        item=self.client.post("/api/data-sources",headers=HEADERS,json=BODY|{"schemas":["sale","other"]}).json()
        uri="/api/data-sources/"+item["id"]
        with patch("app.data_sources.probe",return_value=True):
            self.client.post(uri+"/test",headers=HEADERS)
        with patch("app.source_catalog.read_catalog",return_value=data()):
            snap=self.client.post(uri+"/catalog/scan",headers=HEADERS).json()["snapshot"]["id"]
        path=uri+"/catalog/"+snap
        generate=path+"/semantics/generate";obj=path+"/objects/1/semantics";column=obj+"/3"
        self.assertEqual(self.client.post(generate).status_code,403)
        self.assertEqual(self.client.post(generate,headers=HEADERS).status_code,200)
        result=self.client.get(obj).json()
        self.assertEqual(result["columns"][2]["semantic"]["role"],"amount")
        spec={"label":"مبلغ خالص","role":"amount","unit":"ریال","expected_revision":1}
        self.assertEqual(self.client.put(column,json=spec).status_code,403)
        saved=self.client.put(column,json=spec,headers=HEADERS)
        self.assertEqual(saved.status_code,200,saved.text)
        self.assertEqual(self.client.put(column+"/decision",headers=HEADERS,json={"decision":"approved","expected_revision":2}).status_code,200)
        self.assertEqual(self.client.put(column,json=spec,headers=HEADERS).status_code,409)
        self.assertTrue(any(e["action"]=="semantic_decide" and e["target_id"]==saved.json()["id"] for e in audit_store().list()["events"]))
        self.assertNotIn("مبلغ خالص",str(audit_store().list()))
        self.login("viewer")
        self.assertEqual(self.client.get(obj).status_code,403)
        self.assertEqual(self.client.post(generate,headers=HEADERS).status_code,403)

    def test_metric_api_permissions_review_and_redaction(self):
        from test_source_metrics import metric_data,signed_spec
        self.login()
        item=self.client.post("/api/data-sources",headers=HEADERS,json=BODY|{"schemas":["sale"]}).json()
        uri="/api/data-sources/"+item["id"]
        with patch("app.data_sources.probe",return_value=True):
            self.client.post(uri+"/test",headers=HEADERS)
        with patch("app.source_catalog.read_catalog",return_value=metric_data()):
            snap=self.client.post(uri+"/catalog/scan",headers=HEADERS).json()["snapshot"]["id"]
        base=uri+"/catalog/"+snap+"/objects/1";path=base+"/metrics"
        self.assertEqual(self.client.post(path,json=signed_spec().model_dump()).status_code,403)
        saved=self.client.post(path,headers=HEADERS,json=signed_spec().model_dump())
        self.assertEqual(saved.status_code,201,saved.text)
        m=saved.json();self.assertFalse(m["ready"])
        decision={"decision":"approved","expected_revision":m["revision"],"expected_context":m["review_context"]}
        self.assertEqual(self.client.put(path+"/"+m["id"]+"/decision",headers=HEADERS,json=decision).status_code,409)
        for ordinal,role,label,kwargs in [(0,"fact","فاکتور",{"grain":"قلم فاکتور"}),(2,"amount","مبلغ",{"unit":"ریال"}),
            (3,"status","وضعیت",{}),(4,"flag","برگشت",{})]:
            endpoint=base+"/semantics/"+str(ordinal)
            r=self.client.put(endpoint,headers=HEADERS,json={"label":label,"role":role,"expected_revision":0}|kwargs)
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(self.client.put(endpoint+"/decision",headers=HEADERS,json={"decision":"approved","expected_revision":1}).status_code,200)
        m=self.client.get(path).json()["metrics"][0]
        self.assertTrue(m["ready"])
        response=self.client.put(path+"/"+m["id"]+"/decision",headers=HEADERS,json={"decision":"approved","expected_revision":m["revision"],"expected_context":m["review_context"]})
        self.assertEqual(response.status_code,200,response.text)
        self.assertTrue(response.json()["usable"])
        events=audit_store().list()["events"]
        self.assertTrue(any(e["action"]=="metric_decide" and e["target_id"]==m["id"] for e in events))
        self.assertNotIn("فروش خالص",str(events))
        self.login("viewer")
        self.assertEqual(self.client.get(path).status_code,403)
        self.assertEqual(self.client.post(path,headers=HEADERS,json=signed_spec().model_dump()).status_code,403)

    def test_metric_preview_api_requires_admin_csrf_and_audit_no_data(self):
        account_store().create("analyst","Analyst",PASSWORD,"analyst")
        path="/api/data-sources/"+"a"*32+"/catalog/"+"b"*32+"/objects/1/metrics/"+"c"*32+"/preview"
        body={"expected_revision":2,"expected_context":"d"*64}
        with patch("app.source_api.SourcePreview.run",return_value={"rows":[{"value":"98765432123456789"}]}) as run:
            self.assertEqual(self.client.post(path,json=body,headers=HEADERS).status_code,401)
            for role in ("viewer","analyst"):
                self.login(role)
                self.assertEqual(self.client.post(path,json=body,headers=HEADERS).status_code,403)
            self.login()
            self.assertEqual(self.client.post(path,json=body).status_code,403)
            self.assertEqual(self.client.post(path,json=body|{"sql":"not allowed"},headers=HEADERS).status_code,422)
            run.assert_not_called()
            self.assertEqual(self.client.post(path,json=body,headers=HEADERS).json()["rows"][0]["value"],"98765432123456789")
            run.assert_called_once()
        events=audit_store().list()["events"]
        self.assertTrue(any(e["action"]=="metric_preview" and e["target_id"]=="c"*32 and e["outcome"]=="success" for e in events))
        self.assertNotIn("98765432123456789",str(events))

    def test_related_metric_preview_contract(self):
        from app.data_sources import SourceConflict
        self.login()
        path="/api/data-sources/"+"a"*32+"/catalog/"+"b"*32+"/objects/1/metrics/"+"c"*32+"/preview"
        body={"expected_revision":2,"expected_context":"d"*64,
              "related_group":{"relation_id":"e"*32,"column":3,"expected_context":"f"*64}}
        with patch("app.source_api.SourcePreview.run",return_value={"rows":[{"group":"ابزار","relation_status":"matched","value":"123"}]}) as run:
            bad=body|{"group_column":1,"group_revision":1}
            self.assertEqual(self.client.post(path,json=bad,headers=HEADERS).status_code,422)
            self.assertEqual(self.client.post(path,json=body|{"related_group":body["related_group"]|{"sql":"SELECT 1"}},headers=HEADERS).status_code,422)
            run.assert_not_called()
            res=self.client.post(path,json=body,headers=HEADERS)
            self.assertEqual(res.status_code,200,res.text)
            self.assertEqual(run.call_args.args[-1].related_group.column,3)
            self.assertEqual(run.call_args.args[-1].related_group.relation_id,"e"*32)
            run.side_effect=SourceConflict("رابطه تأییدشده دیگر معتبر نیست.")
            res=self.client.post(path,json=body,headers=HEADERS)
            self.assertEqual(res.status_code,409,res.text)
        self.login("viewer")
        self.assertEqual(self.client.post(path,json=body,headers=HEADERS).status_code,403)

    def test_related_diagnostic_query_admin_only_and_bounded(self):
        from test_source_dimensions import dataset
        self.login()
        item=self.client.post("/api/data-sources",headers=HEADERS,json=BODY|{"schemas":["sale"]}).json()
        uri="/api/data-sources/"+item["id"]
        with patch("app.data_sources.probe",return_value=True):
            self.client.post(uri+"/test",headers=HEADERS)
        with patch("app.source_catalog.read_catalog",return_value=dataset()):
            snap=self.client.post(uri+"/catalog/scan",headers=HEADERS).json()["snapshot"]["id"]
        endpoint=uri+"/catalog/"+snap+"/objects/1/metrics"
        query="?related_target=sale.Dim_Product&related_column=Group_Name"
        with patch("app.source_reports.open_sqlserver") as connect:
            r=self.client.get(endpoint+query)
            self.assertEqual(r.status_code,200,r.text)
            item=r.json()["related_diagnostics"]["items"][0]
            self.assertEqual(item["direction"],"missing")
            self.assertEqual(item["columns"][0]["name"],"Group_Name")
            self.assertFalse(item["columns"][0]["eligible"])
            connect.assert_not_called()
        self.assertEqual(self.client.get(endpoint+"?related_target="+"a"*258).status_code,422)
        self.login("viewer")
        self.assertEqual(self.client.get(endpoint+query).status_code,403)

    def test_calendar_preview_api_normalizes_bound_dates_and_rejects_sql(self):
        self.login()
        path="/api/data-sources/"+"a"*32+"/catalog/"+"b"*32+"/objects/1/metrics/"+"c"*32+"/preview"
        body={"expected_revision":2,"expected_context":"d"*64,
              "date_range":{"relation_id":"e"*32,"column":3,"expected_context":"f"*64,
                            "start":"۱۴۰۵/۰۱/۰۱","end":"14050922"}}
        with patch("app.source_api.SourcePreview.run",return_value={"rows":[]}) as run:
            bad=body|{"date_range":body["date_range"]|{"sql":"SELECT 1"}}
            self.assertEqual(self.client.post(path,json=bad,headers=HEADERS).status_code,422)
            self.assertEqual(self.client.post(path,json=body).status_code,403)
            run.assert_not_called()
            res=self.client.post(path,json=body,headers=HEADERS)
            self.assertEqual(res.status_code,200,res.text)
            self.assertEqual(run.call_args.args[-1].date_range.start,"1405/01/01")
            self.assertEqual(run.call_args.args[-1].date_range.end,"1405/09/22")
            self.login("viewer")
            self.assertEqual(self.client.post(path,json=body,headers=HEADERS).status_code,403)
        events=audit_store().list()["events"]
        self.assertNotIn("1405/01/01",str(events))

    def test_calendar_month_and_compare_contract(self):
        self.login()
        path="/api/data-sources/"+"a"*32+"/catalog/"+"b"*32+"/objects/1/metrics/"+"c"*32+"/preview"
        body={"expected_revision":2,"expected_context":"d"*64,
              "date_range":{"relation_id":"e"*32,"column":3,"expected_context":"f"*64,
                            "start":"1404/01/01","end":"1404/09/22"}}
        compare={"start":"۱۴۰۵/۰۱/۰۱","end":"14050922"}
        with patch("app.source_api.SourcePreview.run",return_value={"rows":[]}) as run:
            self.assertEqual(self.client.post(path,json=body|{"time_group":"month","comparison_range":compare},headers=HEADERS).status_code,422)
            self.assertEqual(self.client.post(path,json=body|{"comparison_range":compare|{"sql":"SELECT 1"}},headers=HEADERS).status_code,422)
            run.assert_not_called()
            self.assertEqual(self.client.post(path,json=body|{"time_group":"month"},headers=HEADERS).status_code,200)
            self.assertEqual(run.call_args.args[-1].time_group,"month")
            self.assertEqual(self.client.post(path,json=body|{"comparison_range":compare},headers=HEADERS).status_code,200)
            self.assertEqual(run.call_args.args[-1].comparison_range.start,"1405/01/01")
            self.login("viewer")
            self.assertEqual(self.client.post(path,json=body|{"comparison_range":compare},headers=HEADERS).status_code,403)
        self.assertNotIn("1405/01/01",str(audit_store().list()["events"]))

    def test_multi_preview_contract(self):
        self.login()
        path="/api/data-sources/"+"a"*32+"/catalog/"+"b"*32+"/objects/1/metrics/"+"c"*32+"/preview"
        local={"kind":"column","column":3,"revision":4}
        related={"kind":"related","relation_id":"e"*32,"column":2,"expected_context":"f"*64}
        body={"expected_revision":2,"expected_context":"d"*64,"groupings":[local,related]}
        with patch("app.source_api.SourcePreview.run",return_value={"rows":[]}) as run:
            for bad in (body|{"groupings":[local,local]},body|{"group_column":3,"group_revision":4},
                        body|{"groupings":[local,related|{"sql":"SELECT 1"}]}):
                self.assertEqual(self.client.post(path,json=bad,headers=HEADERS).status_code,422)
            self.assertEqual(self.client.post(path,json=body).status_code,403)
            run.assert_not_called()
            res=self.client.post(path,json=body,headers=HEADERS)
            self.assertEqual(res.status_code,200,res.text)
            self.assertEqual([g.kind for g in run.call_args.args[-1].groupings],["column","related"])
            self.login("viewer")
            self.assertEqual(self.client.post(path,json=body,headers=HEADERS).status_code,403)
        self.assertNotIn("f"*64,str(audit_store().list()["events"]))

    def test_learned_admin_plan_and_single_use_run(self):
        from app.learned_reports import Prepared, PendingPlans
        from types import SimpleNamespace
        q="فروش خالص از 1405/01/01 تا 1405/09/22"
        path="/api/assistant/learned"
        body={"source_id":"a"*32,"question":q}
        account_store().create("analyst","Analyst",PASSWORD,"analyst")
        account_store().create("admin2","Admin2",PASSWORD,"admin")
        shared=PendingPlans()
        p=Prepared(SimpleNamespace(),SimpleNamespace(metric={"id":"b"*32}),None,{"metric":"فروش خالص"})
        with patch("app.learned_api.pending",shared),patch("app.learned_api.prepare",return_value=p) as plan,patch.object(Prepared,"run",return_value={"rows":[{"value":"SECRET_RESULT"}]}) as run:
            self.assertEqual(self.client.get(path+"/sources").status_code,401)
            for role in ("viewer","analyst"):
                self.login(role)
                self.assertEqual(self.client.get(path+"/sources").status_code,403)
                self.assertEqual(self.client.post(path+"/plan",headers=HEADERS,json=body).status_code,403)
            self.login()
            self.assertEqual(self.client.get(path+"/sources").json(),{"sources":[]})
            self.assertEqual(self.client.post(path+"/plan",json=body).status_code,403)
            bad=self.client.post(path+"/plan",headers=HEADERS,json=body|{"sql":"SELECT SECRET"})
            self.assertEqual(bad.status_code,422);self.assertNotIn("SECRET",bad.text)
            plan.assert_not_called()
            result=self.client.post(path+"/plan",headers=HEADERS,json=body)
            self.assertEqual(result.status_code,200,result.text)
            data=result.json();self.assertEqual(data["status"],"needs_confirmation")
            self.assertEqual(plan.call_args.args[0],q)
            run.assert_not_called()
            token={"token":data["token"]}
            self.login("admin2")
            self.assertEqual(self.client.post(path+"/run",headers=HEADERS,json=token).status_code,409)
            self.login("admin")
            self.assertEqual(self.client.post(path+"/run",json=token).status_code,403)
            self.assertEqual(self.client.post(path+"/run",headers=HEADERS,json=token|{"source_id":"a"*32}).status_code,422)
            run.assert_not_called()
            result=self.client.post(path+"/run",headers=HEADERS,json=token)
            self.assertEqual(result.status_code,200,result.text)
            self.assertEqual(result.json()["report"]["rows"][0]["value"],"SECRET_RESULT")
            self.assertEqual(result.json()["history_storage"]["status"],"unavailable")
            self.assertEqual(self.client.post(path+"/run",headers=HEADERS,json=token).status_code,409)
            run.assert_called_once()
        events=audit_store().list()["events"]
        self.assertTrue(any(e["action"]=="learned_plan" and e["target_id"]=="a"*32 and e["outcome"]=="success" for e in events))
        self.assertTrue(any(e["action"]=="learned_run" and e["target_id"]=="b"*32 and e["outcome"]=="success" for e in events))
        for secret in (q,token["token"],"SECRET_RESULT","SELECT SECRET"):
            self.assertNotIn(secret,str(events))

    def test_learned_history_is_owner_private_and_replan_requires_confirmation(self):
        from app.learned_history import learned_history
        from app.learned_reports import Prepared, PendingPlans
        from types import SimpleNamespace
        from unittest.mock import patch
        path="/api/assistant/learned"
        account_store().create("admin2","Admin2",PASSWORD,"admin")
        self.login()
        # Create an archive through the same storage used by successful runs.
        owner=next(x["id"] for x in self.client.get("/api/users").json()["users"] if x["username"]=="admin")
        h=learned_history(owner)
        record=h.save("فروش خالص",{"status":"ok","title":"فروش خالص","rows":[{"value":"123"}],"report_state":{"private":"server only"}})
        rid=record["id"]
        self.assertEqual(self.client.get(path+"/history").json()["items"][0]["id"],rid)
        self.assertEqual(self.client.get("/api/reports/history").json()["items"],[])
        self.assertEqual(self.client.post(f"{path}/history/{rid}/open").status_code,403)
        opened=self.client.post(f"{path}/history/{rid}/open",headers=HEADERS)
        self.assertEqual(opened.status_code,200,opened.text)
        self.assertNotIn("server only",opened.text)
        for user,status in (("admin2",404),("viewer",403)):
            self.login(user)
            for action in ("open","replan"):
                self.assertEqual(self.client.post(f"{path}/history/{rid}/{action}",headers=HEADERS).status_code,status)
            self.assertEqual(self.client.delete(f"{path}/history/{rid}",headers=HEADERS).status_code,status)
        self.login()
        plan=Prepared(SimpleNamespace(),SimpleNamespace(metric={"id":"b"*32}),None,{"metric":"فروش خالص"})
        with patch("app.learned_api.pending",PendingPlans()),patch("app.learned_api.restore_plan",return_value=plan),patch.object(Prepared,"run") as execute:
            replay=self.client.post(f"{path}/history/{rid}/replan",headers=HEADERS)
            self.assertEqual(replay.status_code,200,replay.text)
            self.assertEqual(replay.json()["status"],"needs_confirmation")
            execute.assert_not_called()
        self.assertEqual(self.client.delete(f"{path}/history/{rid}",headers=HEADERS).status_code,204)

    def test_learned_export_supports_500_rows_and_preserves_exact_amount(self):
        from io import BytesIO
        from openpyxl import load_workbook
        path="/api/assistant/learned/export/xlsx"
        body={"title":"فروش خالص","columns":["مبلغ"],"rows":[{"مبلغ":"9007199254740993.000001"}]*500,
              "column_metadata":[{"name":"مبلغ","kind":"quantity","unit":"ریال"}],
              "source_context":"DWH | 1405/01/01","data_freshness":{"warning":"تازگی نامشخص"}}
        self.login("viewer")
        self.assertEqual(self.client.post(path,headers=HEADERS,json=body).status_code,403)
        self.login()
        response=self.client.post(path,headers=HEADERS,json=body)
        self.assertEqual(response.status_code,200,response.text[:100])
        workbook=load_workbook(BytesIO(response.content))
        self.assertEqual(workbook["گزارش"].max_row,501)
        self.assertEqual(workbook["گزارش"]["A501"].value,"9007199254740993.000001")
        self.assertIn("DWH | 1405/01/01",[r[1] for r in workbook["مشخصات"].values])
        self.assertEqual(self.client.post(path,headers=HEADERS,json=body|{"rows":body["rows"]+[body["rows"][0]]}).status_code,422)

    def test_successful_learned_run_archives_server_owned_result(self):
        from app.learned_reports import Prepared, PendingPlans
        from app.learned_history import RAW_FIELDS
        from types import SimpleNamespace
        from unittest.mock import MagicMock
        self.login()
        path="/api/assistant/learned"
        q="فروش خالص از 1405/01/01 تا 1405/09/22"
        spec=MagicMock()
        spec.model_dump.return_value={"expected_revision":1}
        plan=Prepared(SimpleNamespace(source_id="a"*32,snapshot_id="c"*32),
                      SimpleNamespace(metric={"id":"b"*32},object_no=1),spec,{"metric":"فروش خالص"},q)
        raw=dict.fromkeys(RAW_FIELDS,None)
        raw.update(label="فروش خالص",rows=[{"value":"123"}])
        with patch("app.learned_api.pending",PendingPlans()),patch("app.learned_api.prepare",return_value=plan),patch.object(Prepared,"run",return_value=raw):
            response=self.client.post(path+"/plan",headers=HEADERS,json={"source_id":"a"*32,"question":q})
            response=self.client.post(path+"/run",headers=HEADERS,json={"token":response.json()["token"]})
            self.assertEqual(response.status_code,200,response.text)
            saved=response.json()["history_storage"]
            self.assertEqual(saved["status"],"saved")
            self.assertEqual(self.client.get(path+"/history").json()["items"][0]["question"],q)
            opened=self.client.post(path+"/history/"+str(saved["id"])+"/open",headers=HEADERS)
            self.assertEqual(opened.json()["report"]["rows"],raw["rows"])
