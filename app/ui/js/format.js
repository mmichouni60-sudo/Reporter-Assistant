const labels={product_group:'گروه کالا',hierarch1:'گروه کالا',product_name:'نام کالا',product_code:'کد کالا',product_unit:'واحد کالا',jmonthn:'ماه',jyear:'سال',net_sales_irr:'فروش خالص',gross_sales_irr:'فروش ناخالص',returns_irr:'مرجوعی',return_amount_irr:'مرجوعی',net_qty:'تعداد خالص',growth_percent:'درصد رشد'};
export const metadata=(r,c)=>(r.column_metadata||[]).find(m=>m.name===c)||{};
export function label(r,c){const m=metadata(r,c);return (labels[c.toLowerCase()]||c)+(m.unit==='IRR'?' (ریال)':m.unit==='%'?' (%)':'')}
export function digits(s){return String(s).replace(/[0-9]/g,d=>'۰۱۲۳۴۵۶۷۸۹'[Number(d)])}
export function decimal(v){const s=String(v),m=/^(-?)(\d+)(?:\.(\d+))?$/.exec(s);if(!m)return s;const fraction=(m[3]||'').replace(/0+$/,'');return digits(m[1]+m[2].replace(/\B(?=(\d{3})+(?!\d))/g,'٬')+(fraction?'٫'+fraction:''))}
export function display(r,c,v){if(v==null)return '—';const m=metadata(r,c);if(['amount','quantity','percentage'].includes(m.kind))return decimal(v);if(['jmonthn','jyear'].includes(c.toLowerCase()))return digits(v);return String(v)}
