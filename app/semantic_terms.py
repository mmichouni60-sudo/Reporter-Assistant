"""Small, local Persian business glossary for schema metadata; never data/AI.

Exact compound terms take precedence over individual words. Unrecognized
tokens are preserved, not assigned an invented meaning.
"""
import re

# Common ERP/DWH concepts, not mappings to particular databases or schemas.
# Some words (e.g. cost/price) are ambiguous outside their business context.
PHRASES = {
    "invoice": "فاکتور", "invoiceitem": "ردیف فاکتور", "invoiceitems": "ردیف‌های فاکتور",
    "invoiceid": "شناسه فاکتور", "invoiceitemid": "شناسه ردیف فاکتور",
    "invoicenumber": "شماره فاکتور", "invoicediscountid": "شناسه تخفیف فاکتور",
    "invoicestatus": "وضعیت فاکتور", "invoiceqty": "مقدار ردیف فاکتور",
    "invoiceitemreference": "شناسه ارجاع به ردیف فاکتور",
    "invoiceitemrefrence": "شناسه ارجاع به ردیف فاکتور",
    "productid": "شناسه کالا", "productcode": "کد کالا", "productname": "نام کالا",
    "productunit": "واحد کالا", "productgroup": "گروه کالا",
    "companyid": "شناسه شرکت", "corporationid": "شناسه شرکت یا شخصیت حقوقی",
    "applicationid": "شناسه برنامه یا سامانه", "customerid": "شناسه مشتری",
    "currencyid": "شناسه ارز", "currencyexchangerate": "نرخ تبدیل ارز", "exchangerate": "نرخ تبدیل ارز",
    "creationdateid": "کلید تاریخ ایجاد", "creationdate": "تاریخ ایجاد",
    "lastmodificationdateid": "کلید تاریخ آخرین تغییر",
    "transactiondate": "تاریخ تراکنش", "settlementdate": "تاریخ تسویه",
    "miladidatekey": "کلید تاریخ میلادی", "gregoriandatekey": "کلید تاریخ میلادی",
    "jalali1": "تاریخ شمسی (نمایشی)", "jalali2": "تاریخ شمسی (نمایشی)",
    "jyear": "سال شمسی", "jmonthn": "شماره ماه شمسی", "jday": "روز ماه شمسی",
    "jweeknum": "شماره هفته شمسی", "jquartern": "شماره فصل شمسی",
    "dateid": "کلید تاریخ", "datekey": "کلید تاریخ", "miladi": "تاریخ میلادی",
    "additionamount": "مبلغ اضافات", "reductionamount": "مبلغ کسورات",
    "netprice": "مبلغ یا قیمت خالص", "effectivenetprice": "مبلغ یا قیمت خالص مؤثر",
    "grossprice": "مبلغ یا قیمت ناخالص", "unitprice": "قیمت واحد",
    "unitcost": "بهای تمام‌شده واحد", "costofgoodssold": "بهای تمام‌شده کالای فروش‌رفته",
    "grossprofit": "سود ناخالص", "netprofit": "سود خالص",
    "cashdiscount": "تخفیف نقدی", "itemdiscount": "تخفیف ردیف", "volumediscount": "تخفیف حجمی",
    "volumediscountfreeproduct": "تخفیف کالای رایگان", "invoicediscount": "تخفیف فاکتور",
    "paymentagreementid": "شناسه توافق پرداخت", "paymentagreementidnew": "شناسه توافق پرداخت جدید",
    "paymentagreement": "توافق پرداخت", "settlementrespite": "مهلت تسویه",
    "isreturn": "آیا برگشت است؟", "isfreeproduct": "آیا کالا رایگان است؟",
    "salesoffice": "دفتر فروش", "salesofficeref": "شناسه دفتر فروش",
    "salesstructureid": "شناسه ساختار فروش", "salestypeid": "شناسه نوع فروش",
    "invoicedeliverymethodorreceipttypeid": "شناسه روش تحویل یا نوع رسید فاکتور",
    "businesspolicyconditionrowref": "شناسه ارجاع به ردیف شرط سیاست تجاری",
    "businesspolicycondition": "شرط سیاست تجاری",
    "qtystore": "مقدار انباری کالا", "totalqty": "مقدار کل", "totalweight": "وزن کل",
    "hierarch1": "سطح اول گروه‌بندی (نیازمند بررسی)",
    "avarez": "عوارض", "maliat": "مالیات", "analysis": "تحلیل (معنای دقیق نامشخص)",
    "remanalysis": "تحلیل Rem (معنای دقیق نامشخص)",
    "fayearmonthnoseq": "شماره ترتیبی سال و ماه شمسی",
}
# Keyed by joined tokens. Longest match first at generation time.
WORDS = {
    "id":"شناسه","key":"کلید","ref":"ارجاع","reference":"ارجاع","refrence":"ارجاع",
    "bk":"تجاری","sk":"جانشین","code":"کد","number":"شماره","no":"شماره",
    "invoice":"فاکتور","invoices":"فاکتورها","item":"ردیف","items":"ردیف‌ها",
    "sale":"فروش","sales":"فروش","purchase":"خرید","order":"سفارش","orders":"سفارش‌ها",
    "product":"کالا","products":"کالاها","part":"کالا","customer":"مشتری","customers":"مشتریان",
    "supplier":"تأمین‌کننده","vendor":"تأمین‌کننده","company":"شرکت","corporation":"شخصیت حقوقی",
    "currency":"ارز","exchange":"تبدیل","rate":"نرخ","agreement":"توافق","payment":"پرداخت",
    "amount":"مبلغ","price":"قیمت","cost":"بها","fee":"فی","revenue":"درآمد","profit":"سود",
    "gross":"ناخالص","net":"خالص","effective":"مؤثر","total":"کل","addition":"اضافات",
    "reduction":"کسورات","discount":"تخفیف","tax":"مالیات","qty":"مقدار","quantity":"مقدار",
    "count":"تعداد","weight":"وزن","volume":"حجم","unit":"واحد","uom":"واحد اندازه‌گیری",
    "date":"تاریخ","time":"زمان","creation":"ایجاد","transaction":"تراکنش","return":"برگشت",
    "status":"وضعیت","state":"وضعیت","type":"نوع","category":"طبقه","group":"گروه",
    "hierarchy":"سلسله‌مراتب","hierarch":"سلسله‌مراتب","name":"نام","title":"عنوان",
    "description":"شرح","label":"برچسب","percent":"درصد","percentage":"درصد","pct":"درصد",
    "store":"انبار","warehouse":"انبار","seller":"فروشنده","office":"دفتر","structure":"ساختار",
    "settlement":"تسویه","respite":"مهلت","free":"رایگان","delivery":"تحویل","receipt":"رسید",
    "method":"روش","condition":"شرط","business":"تجاری","policy":"سیاست","row":"ردیف",
    "inventory":"موجودی","stock":"موجودی","balance":"مانده","new":"جدید",
    "old":"قدیمی","last":"آخرین","modification":"تغییر","application":"سامانه","flag":"نشانگر",
    "datekey":"کلید تاریخ","miladi":"میلادی","jalali":"شمسی","year":"سال","month":"ماه",
    "day":"روز","quarter":"فصل","week":"هفته","address":"نشانی","phone":"تلفن",
    "city":"شهر","country":"کشور","region":"منطقه","employee":"کارمند","department":"واحد سازمانی",
}
TABLE_TERMS = {
    "invoice":"فاکتور", "invoices":"فاکتورها", "invoiceitem":"اقلام فاکتور",
    "invoiceitems":"اقلام فاکتور", "sales":"فروش", "sale":"فروش", "salesorder":"سفارش فروش",
    "purchase":"خرید", "purchases":"خریدها", "product":"کالا", "products":"کالاها",
    "date":"تقویم", "calendar":"تقویم", "customer":"مشتریان", "supplier":"تأمین‌کنندگان",
    "store":"انبار", "warehouse":"انبار", "inventory":"موجودی", "currency":"ارز",
    "payment":"پرداخت", "company":"شرکت", "employee":"کارکنان",
}
TABLE_PREFIXES = {"fact":"fact","dim":"dimension","dimension":"dimension","lookup":"lookup",
                  "lkp":"lookup","bridge":"bridge"}
TABLE_SUFFIX = {"fact":"رویدادهای","dimension":"اطلاعات","lookup":"فهرست مرجع","bridge":"ارتباط"}
IDENTIFIERS={"id","key","code","ref","reference","refrence","number","no"}
QUALIFIERS={"bk","sk","new","old","v1","v2","current","previous"}
# A deliberately small set of exact compact names; arbitrary suffix matching
# ("paid", "valid", etc.) would misclassify unrelated words as IDs.
EXACT_IDENTIFIER = {k for k in PHRASES if k.endswith(("id","idnew","key","ref","reference","refrence","code","number"))}
EXACT_DESCRIPTIVE = {"jalali1","jalali2","analysis","remanalysis"}
EXACT_CATEGORY = {"hierarch1","jyear","jmonthn","jday","jweeknum","jquartern","fayearmonthnoseq"}


def words(name):
    name=re.sub(r"([A-Z]+)([A-Z][a-z])",r"\1 \2",name)
    name=re.sub(r"([a-z0-9])([A-Z])",r"\1 \2",name)
    return re.findall(r"[^\W_]+",name.casefold())


def identifier_like(tokens):
    compact="".join(tokens)
    core=list(tokens)
    while core and core[-1] in QUALIFIERS:
        core.pop()
    return compact in EXACT_IDENTIFIER or bool(core and core[-1] in IDENTIFIERS)


def _translated(tokens):
    """Recognized terms translated; unknown words visibly retained."""
    if not tokens:
        return "",False
    if "".join(tokens) in PHRASES:
        return PHRASES["".join(tokens)],True
    if len(tokens)==1:
        return WORDS.get(tokens[0],tokens[0]),tokens[0] in WORDS
    result=[];matched=False;i=0
    while i<len(tokens):
        for end in range(min(i+8,len(tokens)),i,-1):
            key="".join(tokens[i:end])
            if key in PHRASES:
                result.append(PHRASES[key]);matched=True;i=end;break
        else:
            token=tokens[i]
            result.append(WORDS.get(token,token));matched|=token in WORDS;i+=1
    return " ".join(result),matched


def table_label(name,tokens,role):
    core=tokens[1:] if tokens and tokens[0] in TABLE_PREFIXES else tokens
    compact="".join(core)
    translated,known=_translated(core)
    concept=TABLE_TERMS.get(compact) or (translated if known else name)
    return (TABLE_SUFFIX[role]+" "+concept).strip() if role in TABLE_SUFFIX else concept


def column_label(name,tokens):
    compact="".join(tokens)
    if compact in PHRASES:
        return PHRASES[compact],True
    # In English identifiers the semantic head often comes at the end:
    # Seller_ID, Store_ID, Discount_ID, etc. Preserve qualifier meaning.
    core=list(tokens);qualifiers=[]
    while core and core[-1] in QUALIFIERS:
        qualifiers.insert(0,core.pop())
    if len(core)>1 and core[-1] in IDENTIFIERS:
        term=core.pop()
        translated,known=_translated(core)
        qualifier=" ".join(WORDS.get(q,q) for q in qualifiers)
        return " ".join(p for p in (WORDS[term],translated,qualifier) if p),True
    # Correct word order for familiar amount/quantity/date/name compounds.
    if len(tokens)>1 and tokens[-1] in {"amount","price","cost","qty","quantity","count","date","name","status","rate","weight","unit"}:
        translated,known=_translated(tokens[:-1])
        return WORDS[tokens[-1]]+" "+translated,True
    translated,known=_translated(tokens)
    return translated if known else name,known
