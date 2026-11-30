"""Regression tests for bounded Persian year predicates."""
import unittest
from app.assistant_engine import validate_sql

BASE = (
    "SELECT d.jyear, SUM(CASE WHEN f.Is_Return = 0 THEN f.Net_Price "
    "ELSE -f.Net_Price END) AS Net_Sales "
    "FROM sale.Fact_Invoice f JOIN sale.Dim_Date d "
    "ON f.Creation_Date_ID = d.MiladiDateKey "
    "WHERE f.Invoice_Status IN (2, 11) AND {predicate} "
    "GROUP BY d.jyear ORDER BY d.jyear"
)

class PeriodTests(unittest.TestCase):
    def test_two_years(self):
        self.assertIn("IN ('1404', '1405')", validate_sql(BASE.format(predicate="d.jyear IN ('1404','1405') AND d.jmonthN BETWEEN 1 AND 6")))

    def test_single_year(self):
        self.assertIn("'1405'", validate_sql(BASE.format(predicate="d.jyear = '1405'")))

    def test_six_years_rejected(self):
        with self.assertRaisesRegex(ValueError, "year filter"):
            validate_sql(BASE.format(predicate="d.jyear IN ('1400','1401','1402','1403','1404','1405')"))

    def test_invalid_year_rejected(self):
        with self.assertRaisesRegex(ValueError, "year filter"):
            validate_sql(BASE.format(predicate="d.jyear = 'all'"))

    def test_unbounded_year_rejected(self):
        with self.assertRaisesRegex(ValueError, "year filter"):
            validate_sql(BASE.format(predicate="d.jyear >= '1404'"))

    def test_nested_year_not_a_filter(self):
        with self.assertRaisesRegex(ValueError, "year filter"):
            validate_sql(BASE.format(predicate="CASE WHEN d.jyear = '1405' THEN 1 ELSE 1 END = 1"))

if __name__ == "__main__":
    unittest.main()
