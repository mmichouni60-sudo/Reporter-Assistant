import {parseDecimal, compareDecimal} from './report-view.js?v=20261218-view1';
export const months = ['فروردین','اردیبهشت','خرداد','تیر','مرداد','شهریور','مهر','آبان','آذر','دی','بهمن','اسفند'];
export const dateLabel = key => String(key).replace(/^(\d{4})(\d{2})(\d{2})$/, '$1/$2/$3');
export function periodTitle(payload) {
    const {current,previous}=payload.periods;
    return dateLabel(current.start)+' تا '+dateLabel(current.end)+' در مقایسه با '+dateLabel(previous.start)+' تا '+dateLabel(previous.end);
}
const amountColumns = ['Previous_Net_Sales_IRR','Current_Net_Sales_IRR','تغییر مبلغ فروش'];
function rowFields(r) {
    return {Previous_Net_Sales_IRR:r.previous.net_sales,Current_Net_Sales_IRR:r.current.net_sales,
        'تغییر مبلغ فروش':r.change_amount,Growth_Percent:r.growth_percent};
}
const metadata = [...amountColumns.map(name=>({name,kind:'amount',unit:'IRR'})),{name:'Growth_Percent',kind:'percentage',unit:'%'}];
function asReport(payload,title,dimension,rows) {
    return {title,columns:[dimension,...amountColumns,'Growth_Percent'],column_metadata:metadata,
        rows,chart:'bar',currency:'IRR',truncated:false,data_freshness:payload.data_freshness};
}
export function monthlyReport(payload,scope) {
    return asReport(payload,'روند ماهانه فروش خالص | '+(scope.name||'همه گروه‌ها')+' | '+periodTitle(payload),'ماه',
        scope.monthly.map(r=>({'ماه':months[r.month-1],...rowFields(r)})));
}
export function sortGroups(groups, key='current', direction='desc') {
    const get = r=> key==='current'||key==='previous' ? r[key].net_sales : r[key];
    return groups.slice().sort((a,b)=>{
        const x=parseDecimal(get(a)),y=parseDecimal(get(b));
        if(!x||!y)return x? -1 : y?1:0;
        return (direction==='asc'?1:-1)*compareDecimal(x,y);
    });
}
export function groupReport(payload,key='current',direction='desc') {
    return asReport(payload,'عملکرد گروه‌های کالا | '+periodTitle(payload),'Product_Group',
        sortGroups(payload.groups,key,direction).map(r=>({Product_Group:r.name,...rowFields(r)})));
}
export function comparisonChart(report, dimension, limit=Infinity) {
    const columns=[dimension,'Previous_Net_Sales_IRR','Current_Net_Sales_IRR'];
    // Missing transaction rows remain null in the table/export. In the chart,
    // a missing amount is represented by an absent/zero-height bar; legend states this.
    return {...report,columns,rows:report.rows.slice(0,limit).map(r=>({
        [dimension]:r[dimension],Previous_Net_Sales_IRR:r.Previous_Net_Sales_IRR??'0',
        Current_Net_Sales_IRR:r.Current_Net_Sales_IRR??'0',
    }))};
}
