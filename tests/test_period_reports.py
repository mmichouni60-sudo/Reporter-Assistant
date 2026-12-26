import unittest
from unittest.mock import patch
from app.period_reports import relative_intent, build_period_report
from app.assistant_engine import validate_sql

class PeriodTemplateTests(unittest.TestCase):
    def test_intent(self):
        self.assertEqual(relative_intent("فروش ۳۰ روز گذشته چقدر است؟"), ("rolling",30))
        self.assertEqual(relative_intent("فروش امسال نسبت به مدت مشابه سال قبل چند درصد رشد داشته است؟"), ("ytd",None))
        self.assertIsNone(relative_intent("فروش ۳۰ روز گذشته به تفکیک کالا"))

    @patch("app.period_reports.comparable_ytd")
    def test_ytd_sql(self, resolve):
        resolve.return_value = {"current":{"start":14050101,"end":14050922},"previous":{"start":14040101,"end":14040922},"equal_days":True}
        plan, periods = build_period_report(None,20261213,("ytd",None))
        sql = validate_sql(plan["sql"])
        self.assertIn("14040922",sql)
        self.assertIn("14050922",sql)
        self.assertIn("NULLIF",sql)
        self.assertIn("1404/09/22",plan["title"])

    @patch("app.period_reports.rolling_days")
    def test_rolling_sql(self, resolve):
        from app.report_period import Period
        resolve.return_value = Period(14041220,14050119,20260311,20260408,29)
        plan, _ = build_period_report(None,20260408,("rolling",30))
        sql = validate_sql(plan["sql"])
        self.assertIn("14041220",sql)
        self.assertIn("14050119",sql)

    @patch("app.period_reports.comparable_ytd")
    def test_grouped_comparison(self, resolve):
        resolve.return_value = {"current":{"start":14050101,"end":14050922},"previous":{"start":14040101,"end":14040922},"equal_days":True}
        for dimension, column in (("گروه کالا","Hierarch1"),("کالا","Product_Code")):
            with self.subTest(dimension=dimension):
                intent = relative_intent("فروش امسال نسبت به مدت مشابه سال قبل به تفکیک " + dimension + " مقایسه شود")
                self.assertEqual(intent, ("ytd",None,dimension))
                plan, _ = build_period_report(None,20261213,intent)
                sql = validate_sql(plan["sql"])
                self.assertIn(column,sql)
                self.assertIn("GROUP BY",sql)
                self.assertIn("HAVING",sql)
                self.assertIn("14040922",sql)
                self.assertIn("14050922",sql)

    @patch("app.period_reports.comparable_ytd")
    def test_rankings(self, resolve):
        resolve.return_value = {"current":{"start":14050101,"end":14050922},"previous":{"start":14040101,"end":14040922},"equal_days":True}
        for kind, direction in (("رشد","DESC"),("افت","ASC")):
            intent = relative_intent("بیشترین " + kind + " فروش کالا نسبت به دوره مشابه سال قبل")
            plan, _ = build_period_report(None,20261213,intent)
            sql = validate_sql(plan["sql"])
            self.assertIn("Growth_Percent " + direction, sql)
            self.assertIn(" > 0", sql)

    @patch("app.period_reports.consecutive_days")
    def test_consecutive_templates(self, resolve):
        resolve.return_value = {"current":{"start":14050823,"end":14050922},"previous":{"start":14050723,"end":14050822},"equal_days":True}
        for suffix in ("", " به تفکیک گروه کالا", " به تفکیک کالا"):
            intent = relative_intent("فروش ۳۰ روز اخیر با ۳۰ روز قبل" + suffix + " مقایسه شود")
            plan, _ = build_period_report(None,20261213,intent)
            sql = validate_sql(plan["sql"])
            self.assertIn("Previous_Net_Sales_IRR",sql)
            self.assertIn("Current_Net_Sales_IRR",sql)
            self.assertIn("14050822",sql)
            self.assertIn("14050823",sql)
    def test_consecutive_intent(self):
        for days in (30,90,365):
            self.assertEqual(relative_intent(f"فروش {days} روز اخیر با {days} روز قبل مقایسه شود"),("consecutive",days,None))
        self.assertIsNone(relative_intent("فروش ۳۰ روز اخیر با ۹۰ روز قبل مقایسه شود"))


    @patch("app.period_reports.explicit_comparison")
    def test_explicit_comparison(self, resolve):
        resolve.return_value = {"previous":{"start":14050101,"end":14050331},"current":{"start":14050401,"end":14050631},"equal_days":True,"overlap":False}
        for suffix in ("", " به تفکیک گروه کالا", " به تفکیک کالا"):
            intent = relative_intent("فروش از ۱۴۰۵/۰۱/۰۱ تا ۱۴۰۵/۰۳/۳۱ با فروش از ۱۴۰۵/۰۴/۰۱ تا ۱۴۰۵/۰۶/۳۱"+suffix+" مقایسه شود")
            self.assertEqual(intent[1],(14050101,14050331,14050401,14050631))
            plan, _ = build_period_report(None,20261213,intent)
            sql = validate_sql(plan["sql"])
            self.assertIn("14050331",sql)
            self.assertIn("14050401",sql)
            self.assertIn("Current_Net_Sales_IRR",sql)

    def test_explicit_validation(self):
        from app.report_period import explicit_comparison
        from unittest.mock import patch
        from app.report_period import Period
        a = Period(14050101,14050102,20260321,20260322,2)
        b = Period(14050102,14050104,20260322,20260324,3)
        with patch("app.report_period._period",side_effect=[a,b]):
            result = explicit_comparison(None,20261213,(a.start,a.end,b.start,b.end))
            self.assertTrue(result["overlap"])
            self.assertFalse(result["equal_days"])
        with patch("app.report_period._period",side_effect=[a,b]):
            with self.assertRaises(ValueError):
                explicit_comparison(None,20260323,(a.start,a.end,b.start,b.end))
