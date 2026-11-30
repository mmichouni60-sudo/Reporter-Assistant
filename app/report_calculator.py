"""Deterministic decimal calculations; no database or model calls."""
from decimal import Decimal, localcontext

def growth_percent(current, previous):
    with localcontext() as ctx:
        ctx.prec = 50
        base = Decimal(str(previous))
        return None if base == 0 else (Decimal(str(current)) - base) / base * 100

def share_percent(value, total):
    with localcontext() as ctx:
        ctx.prec = 50
        base = Decimal(str(total))
        return None if base == 0 else Decimal(str(value)) / base * 100

def average(values):
    values = [Decimal(str(v)) for v in values if v is not None]
    with localcontext() as ctx:
        ctx.prec = 50
        return sum(values, Decimal(0)) / len(values) if values else None
