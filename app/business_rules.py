"""Business semantics derived from validated report SQL."""
from sqlglot import parse_one, exp

def report_currency(sql: str):
    """Return IRR only when a projected expression uses Net_Price."""
    tree = parse_one(sql, read="tsql")
    return "IRR" if any(
        col.name.lower() == "net_price"
        for expression in tree.expressions
        for col in expression.find_all(exp.Column)
    ) else None
