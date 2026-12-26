"""Conservative output metadata; preserve raw values."""
import re
from sqlglot import parse_one, exp

def column_metadata(sql):
    tree = parse_one(sql, read="tsql")
    result = []
    for projection in tree.expressions:
        name = projection.alias_or_name
        source = {c.name.lower() for c in projection.find_all(exp.Column)}
        label = name.lower()
        label = re.sub(r"^(net|gross)sales(?=14\d{2}$)", r"\1_sales_", label)
        if label == "growthpercent":
            label = "growth_percent"
        unit = None
        kind = "unknown"
        if label.endswith(("_percent", "_pct")):
            kind, unit = "percentage", "%"
        elif source & {"net_price"} and (label.endswith("_irr") or re.fullmatch(r"(?:net_sales|gross_sales|returns)_14\d{2}", label)):
            kind, unit = "amount", "IRR"
        elif "invoice_qty" in source and label.endswith(("_qty", "_quantity")):
            kind, unit = "quantity", "Product_Unit"
        elif source == {"product_unit"}:
            kind = "unit"
        result.append({"name": name, "kind": kind, "unit": unit})
    return result
