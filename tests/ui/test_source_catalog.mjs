import assert from 'node:assert/strict';
import {test} from 'node:test';
class Element {
    constructor(){this.value='';this.textContent='';this.disabled=false;this.hidden=false;this.children=[];this.listeners={};this.checked=false}
    append(...children){this.children.push(...children)}
    replaceChildren(...children){this.children=children}
    addEventListener(name,fn){this.listeners[name]=fn}
    scrollIntoView(){}
    async fire(name){return this.listeners[name]?.({preventDefault(){}})}
}
test('administrator opens catalog, scans, searches and sees columns',async()=>{
    const ids=['name','server','port','database','username','schemas','password','enabled','trust','source-form','form-title','save','cancel','current-source','source-key','tls-option','source-list','source-status','refresh','account-label','account-logout','catalog-section','catalog-source-name','catalog-content','catalog-detail','catalog-scan','catalog-scan-hint','catalog-status','catalog-version','catalog-summary','catalog-warning','catalog-schema','catalog-kind','catalog-query','catalog-filter','catalog-filter-submit','catalog-pagination','catalog-prev','catalog-next','catalog-objects','catalog-object-name','catalog-columns','catalog-keys','catalog-fks','relation-section','relation-title','relation-open','relation-generate','relation-status','relation-summary','relation-warning','relation-manual-form','relation-manual-from','relation-manual-source-cols','relation-manual-to','relation-manual-target-cols','relation-manual-submit','relation-filter','relation-origin','relation-decision','relation-query','relation-filter-submit','relation-pagination','relation-prev','relation-next','relation-rows','semantic-section','semantic-title','semantic-metrics','semantic-status','semantic-summary','semantic-warning','semantic-form','semantic-edit-title','semantic-label','semantic-role','semantic-role-help','semantic-aliases','semantic-unit-label','semantic-unit','semantic-grain-label','semantic-grain','semantic-description','semantic-save','semantic-cancel','semantic-rows','semantic-generate','semantic-generation-status','metric-section','metric-title','metric-status','metric-table-status','metric-semantic','metric-new','metric-form','metric-form-title','metric-label','metric-aliases','metric-calculation','metric-value-label','metric-value','metric-sign-fields','metric-sign-column','metric-positive','metric-negative','metric-confirm-label','metric-confirm','metric-confirm-text','metric-description','metric-save','metric-cancel','metric-rows','metric-condition-1','metric-values-1','metric-condition-2','metric-values-2','metric-condition-3','metric-values-3','metric-condition-4','metric-values-4'];
    const elements=Object.fromEntries(ids.map(id=>[id,new Element()]));
    globalThis.document={body:{dataset:{authMode:'users',role:'admin',displayName:'Admin'}},getElementById:id=>elements[id],createElement:()=>new Element()};
    globalThis.window={addEventListener(){},location:{replace(){},reload(){}}};
    const requests=[],source={id:'src1',name:'DWH',server:'sql',port:1433,database:'DWH',schemas:['sale'],enabled:true,trust_server_certificate:false,last_test_status:'connected',last_test_at:1760000000};
    const snapshot={id:'snap1',version:1,source_revision:1,stale:false,checked_at:1760000000,object_count:1,table_count:1,view_count:0,column_count:1,primary_key_count:0,unique_key_count:0,foreign_key_count:0,resolved_schemas:['sale'],unresolved_schemas:[]};
    let scanned=false,generated=false,validated=false,decision='pending',hasSemantics=false,semantic=null,metric=null;
    const hint={label:'مبلغ',role:'amount',unit:'',grain:'',description:'',aliases:[],reason:'نوع داده',origin:'suggested',decision:'pending',revision:1};
    const relation={id:'r1',origin:'suggested',score:85,source_name:'sale.Invoice',target_name:'sale.Product',
        source_kind:'table',target_kind:'table',pairs:[{source:'Product_ID',target:'ID'}],reasons:['نوع داده سازگار']};
    const evidence={status:'sample_passed',sampled_rows:200,null_rows:10,missing_rows:0,matched_once_rows:190,multiple_rows:0};
    globalThis.fetch=async (url,options)=>{
        requests.push({url,method:options.method});
        assert.equal(options.headers['x-reporter-request'],'1');
        let data;
        if(url==='/api/data-sources')data={sources:[source],key_initialized:true,allow_untrusted_tls:false,current:{configured:true,server:'sql',database:'DWH'}};
        else if(url.endsWith('/catalog/scan')){assert.equal(options.method,'POST');scanned=true;data={snapshot,unchanged:false}}
        else if(url.endsWith('/catalog'))data={snapshots:scanned?[snapshot]:[]};
        else if(url.endsWith('/relationships/generate')){generated=true;data={added:1,total:1,truncated:false}}
        else if(url.endsWith('/r1/validate')){validated=true;data=evidence}
        else if(url.endsWith('/r1/decision')){const b=JSON.parse(options.body);assert.equal(b.expected_revision,2);decision=b.decision;data={decision,revision:3}}
        else if(url.includes('/relationships?'))data={current:true,generation:generated?{truncated:false}:null,counts:generated?{suggested:1}:{},
            decisions:generated?{[decision]:1}:{},total:generated?1:0,relationships:generated?[{...relation,decision,revision:validated?2:1,validation:validated?evidence:null,validated_at:1760000000}]:[]};
        else if(url.endsWith('/semantics/generate')){hasSemantics=true;semantic={...hint};data={added:1,updated:2,preserved:3,total:1,truncated:false}}
        else if(url.endsWith('/objects/1/semantics/1/decision')){const b=JSON.parse(options.body);assert.equal(b.expected_revision,2);semantic={...semantic,decision:b.decision,revision:3};data=semantic}
        else if(url.endsWith('/objects/1/semantics/1')){const b=JSON.parse(options.body);assert.equal(b.expected_revision,1);semantic={...semantic,...b,origin:'manual',decision:'pending',revision:2};data=semantic}
        else if(url.endsWith('/objects/1/semantics'))data={snapshot,current:true,name:'sale.Invoice',kind:'table',counts:semantic?{[semantic.decision]:1}:{},table:null,columns:[{ordinal:1,name:'Amount',type:'sys.decimal',semantic}]};
        else if(url.endsWith('/objects/1/metrics/m1/preview')){
            const body=JSON.parse(options.body);
            if(body.groupings){
                assert.deepEqual(body,{expected_revision:2,expected_context:'review-token',
                    groupings:[{kind:'month'},{kind:'related',relation_id:'r1',column:2,expected_context:'dimension-token'},
                               {kind:'column',column:3,revision:4}],
                    date_range:{relation_id:'r2',column:2,expected_context:'calendar-token',start:'۱۴۰۵/۰۱/۰۱',end:'1405/09/22'}});
                data={label:'فروش خالص',unit:'ریال',source_name:'DWH',table:'sale.Invoice',catalog_version:1,group_label:'ماه شمسی، گروه کالا، وضعیت',calculation:'signed_sum',
                    executed_at:1760000000,local_tls_test:false,time_group:'month',
                    date_range:{start:'1405/01/01',end:'1405/09/22',days:268,encoding:'jalali_yyyymmdd',table:'sale.Calendar',column_name:'PersianDay',pairs:[{source:'Date_ID',target:'ID'}]},
                    group_columns:[{kind:'month',label:'ماه شمسی',table:'sale.Calendar',column_name:'PersianDay'},
                                   {kind:'related',label:'گروه کالا',table:'sale.Product',column_name:'Group_Name',pairs:[{source:'Product_ID',target:'ID'}]},
                                   {kind:'column',label:'وضعیت',table:'sale.Invoice',column_name:'Status'}],
                    rows:[{groups:[{value:'1405/01'},{value:'ابزار',relation_status:'matched'},{value:'2'}],
                           calendar_days:31,value:'30',matched_rows:'1',non_null_rows:'1'},
                          {groups:[{value:'1405/01'},{value:null,relation_status:'unmatched'},{value:'11'}],
                           calendar_days:31,value:'10',matched_rows:'1',non_null_rows:'1'}]};
            }else if(body.related_group){
                const expected={expected_revision:2,expected_context:'review-token',group_column:null,group_revision:null,
                    related_group:{relation_id:'r1',column:2,expected_context:'dimension-token'}};
                if(body.date_range)expected.date_range={relation_id:'r2',column:2,expected_context:'calendar-token',start:'۱۴۰۵/۰۱/۰۱',end:'1405/09/22'};
                if(body.comparison_range)expected.comparison_range={start:'۱۴۰۴/۰۱/۰۱',end:'1404/09/21'};
                assert.deepEqual(body,expected);
                data={label:'فروش خالص',unit:'ریال',source_name:'DWH',table:'sale.Invoice',catalog_version:1,group_label:'گروه کالا',calculation:'signed_sum',
                    related_table:'sale.Product',related_pairs:[{source:'Product_ID',target:'ID'}],executed_at:1760000000,local_tls_test:false,
                    rows:[{group:null,value:'10',matched_rows:'1',non_null_rows:'1',relation_status:'unmatched'},
                          {group:null,value:'20',matched_rows:'1',non_null_rows:'1',relation_status:'matched'},
                          {group:'ابزار',value:'30',matched_rows:'1',non_null_rows:'1',relation_status:'matched'}]};
                if(body.date_range)data.date_range={start:'1405/01/01',end:'1405/09/22',days:268,encoding:'jalali_yyyymmdd',
                    table:'sale.Calendar',column_name:'PersianDay',pairs:[{source:'Date_ID',target:'ID'}]};
                if(body.comparison_range){
                    data.comparison_range={start:'1404/01/01',end:'1404/09/21',days:267,equal_days:false,overlap:false};
                    for(const r of data.rows)Object.assign(r,{comparison_value:'60',comparison_matched_rows:'2',comparison_non_null_rows:'2',change:'30',growth_percent:'100.00'});
                }
            }else if(body.time_group==='month'){
                assert.deepEqual(body,{expected_revision:2,expected_context:'review-token',group_column:null,group_revision:null,time_group:'month',
                    date_range:{relation_id:'r2',column:2,expected_context:'calendar-token',start:'۱۴۰۵/۰۱/۰۱',end:'1405/09/22'}});
                data={label:'فروش خالص',unit:'ریال',source_name:'DWH',table:'sale.Invoice',catalog_version:1,group_label:'ماه شمسی',calculation:'signed_sum',
                    executed_at:1760000000,local_tls_test:false,time_group:'month',
                    date_range:{start:'1405/01/01',end:'1405/09/22',days:268,encoding:'jalali_yyyymmdd',table:'sale.Calendar',column_name:'PersianDay',pairs:[{source:'Date_ID',target:'ID'}]},
                    rows:[{group:'1405/01',calendar_days:31,value:null,matched_rows:'0',non_null_rows:'0'}]};
            }else{
                assert.deepEqual(body,{expected_revision:2,expected_context:'review-token',group_column:3,group_revision:4});
                data={label:'فروش خالص',unit:'ریال',source_name:'DWH',table:'sale.Invoice',catalog_version:1,group_label:'وضعیت',calculation:'signed_sum',
                    executed_at:1760000000,local_tls_test:false,rows:[{group:'2',value:'1234567890123456789.1200',matched_rows:'42',non_null_rows:'40'}]};
            }
        }
        else if(url.endsWith('/objects/1/metrics/m1/decision')){
            const body=JSON.parse(options.body);assert.equal(body.decision,'approved');assert.equal(body.expected_context,'review-token');
            metric={...metric,decision:'approved',usable:true,revision:2};data=metric;
        }
        else if(url.endsWith('/objects/1/metrics')&&options.method==='POST'){
            const body=JSON.parse(options.body);
            assert.equal(body.calculation,'signed_sum');assert.equal(body.value_column,1);
            assert.deepEqual(body.conditions,[{column:3,values:['2','11']}]);
            assert.deepEqual(body.sign,{column:2,positive:['0'],negative:['1']});
            assert.equal(body.aggregation_confirmed,true);
            metric={...body,id:'m1',decision:'pending',revision:1,ready:true,usable:false,issues:[],review_context:'review-token',unit:'ریال',
                preview:{formula:'جمع فروش منهای برگشت',filters:['وضعیت ۲ و ۱۱'],null_policy:'مقدار تهی حذف می‌شود.'}};data=metric;
        }
        else if(url.includes('/objects/1/metrics?')){
            const q=new URLSearchParams(url.split('?')[1]);
            assert.equal(q.get('related_target'),'sale.Product');
            assert.equal(q.get('related_column'),'Group_Name');
            data={related_diagnostics:{target:'sale.Product',column:'Group_Name',total:1,truncated:false,message:'',
                items:[{target:'sale.Product',target_object_no:2,direction:'outgoing',pairs:[{source:'Product_ID',target:'ID'}],
                    decision:'approved',validation:'sample_passed',table_role:'dimension',table_decision:'pending',grain:'',
                    issues:['مفهوم هر ردیف (دانه‌بندی) جدول مقصد خالی است.'],
                    columns:[{name:'Group_Name',type:'sys.nvarchar',max_length_bytes:200,semantic_role:'category',
                        semantic_decision:'pending',issues:['دانش معنایی ستون هنوز تأیید مدیر را ندارد.'],eligible:false}]}]}};
        }
        else if(url.endsWith('/objects/1/metrics')){
            data={snapshot,current:true,name:'sale.Invoice',kind:'table',table:{decision:'approved',role:'fact',grain:'ردیف فاکتور'},
                columns:[{ordinal:1,name:'Amount',can_sum:true,can_distinct:true,can_filter:true,can_sign:true,semantic},
                    {ordinal:2,name:'Is_Return',can_sum:false,can_distinct:false,can_filter:true,can_sign:true,semantic:{label:'برگشت',decision:'approved'}},
                    {ordinal:3,name:'Status',can_sum:true,can_distinct:true,can_filter:true,can_sign:true,can_group:true,semantic:{label:'وضعیت',decision:'approved',role:'status',revision:4}}],
                related_groups:[{relation_id:'r1',column:2,expected_context:'dimension-token',title:'گروه کالا',
                    table:'sale.Product',column_name:'Group_Name',pairs:[{source:'Product_ID',target:'ID'}]}],
                calendar_options:[{relation_id:'r2',column:2,expected_context:'calendar-token',title:'روز شمسی',
                    table:'sale.Calendar',column_name:'PersianDay',encoding:'jalali_yyyymmdd',pairs:[{source:'Date_ID',target:'ID'}]}],
                metrics:metric?[metric]:[]};
        }
        else if(url.includes('/objects?'))data={snapshot,total:1,offset:0,limit:50,objects:[{object_no:1,schema_name:'sale',object_name:'Invoice',kind:'table',column_count:1,key_count:0,fk_count:0}]};
        else if(url.endsWith('/objects/1'))data={snapshot,object:{schema:'sale',name:'Invoice',columns:[{ordinal:1,name:'Amount',type_schema:'sys',type:'decimal',max_length_bytes:9,precision:18,scale:2,nullable:false,identity:false,computed:false}],keys:[],foreign_keys:[]}};
        else throw Error('Unexpected request: '+url);
        return {ok:true,json:async()=>data};
    };
    await import('../../app/ui/js/sources.js?catalog-test=1');
    await new Promise(resolve=>setImmediate(resolve));
    const actions=elements['source-list'].children[0].children.at(-1);
    await actions.children[2].fire('click');
    assert.equal(elements['catalog-content'].hidden,true);
    assert.equal(elements['catalog-scan'].disabled,false);
    await elements['catalog-scan'].fire('click');
    assert.equal(elements['catalog-content'].hidden,false);
    assert.match(elements['catalog-status'].textContent,/نسخه جدید/);
    elements['catalog-query'].value='Invoice';
    await elements['catalog-filter'].fire('submit');
    assert.match(requests.at(-1).url,/query=Invoice/);
    const detail=elements['catalog-objects'].children[0].children.at(-1).children[0];
    await detail.fire('click');
    assert.equal(elements['catalog-detail'].hidden,false);
    assert.equal(elements['catalog-object-name'].textContent,'sale.Invoice');
    assert.equal(elements['catalog-columns'].children[0].children[1].textContent,'Amount');
    await elements['relation-open'].fire('click');
    assert.equal(elements['relation-section'].hidden,false);
    await elements['relation-generate'].fire('click');
    let relationActions=elements['relation-rows'].children[0].children.at(-1);
    assert.equal(relationActions.children[1].disabled,true);
    await relationActions.children[0].fire('click');
    relationActions=elements['relation-rows'].children[0].children.at(-1);
    assert.equal(relationActions.children[1].disabled,false);
    await relationActions.children[1].fire('click');
    assert.equal(decision,'approved');
    assert.match(elements['relation-summary'].textContent,/تأیید مدیر: 1/);
    await elements['semantic-generate'].fire('click');
    assert.equal(hasSemantics,true);
    assert.match(elements['semantic-generation-status'].textContent,/2 پیشنهاد بررسی‌نشده/);
    const open=elements['catalog-objects'].children[0].children.at(-1).children[1];
    await open.fire('click');
    assert.equal(elements['semantic-section'].hidden,false);
    assert.equal(elements['relation-section'].hidden,true);
    const semanticRow=elements['semantic-rows'].children[1];
    assert.equal(semanticRow.children[0].children[0].textContent,'Amount');
    assert.equal(semanticRow.children[1].children[0].textContent,'مبلغ');
    assert.equal(semanticRow.children[2].children[0].textContent,'مبلغ پولی');
    assert.match(semanticRow.children[2].children[1].textContent,/فرمول تجمیع/);
    let semActions=semanticRow.children.at(-1);
    await semActions.children[0].fire('click');
    assert.equal(elements['semantic-form'].hidden,false);
    assert.match(elements['semantic-role-help'].textContent,/فرمول تجمیع/);
    elements['semantic-label'].value='فروش خالص';
    elements['semantic-unit'].value='ریال';
    await elements['semantic-form'].fire('submit');
    assert.equal(semantic.label,'فروش خالص');
    assert.equal(semantic.unit,'ریال');
    semActions=elements['semantic-rows'].children[1].children.at(-1);
    await semActions.children[1].fire('click');
    assert.equal(semantic.decision,'approved');
    assert.match(elements['semantic-summary'].textContent,/تأیید: 1/);
    const metricButton=elements['catalog-objects'].children[0].children.at(-1).children[2];
    await metricButton.fire('click');
    assert.equal(elements['metric-section'].hidden,false);
    assert.equal(elements['semantic-section'].hidden,true);
    await elements['metric-new'].fire('click');
    assert.equal(elements['metric-form'].hidden,false);
    elements['metric-label'].value='فروش خالص';
    elements['metric-calculation'].value='signed_sum';
    await elements['metric-calculation'].fire('change');
    elements['metric-value'].value='1';elements['metric-sign-column'].value='2';
    elements['metric-positive'].value='۰';elements['metric-negative'].value='۱';
    elements['metric-condition-1'].value='3';elements['metric-values-1'].value='۲،۱۱';
    elements['metric-confirm'].checked=true;
    await elements['metric-form'].fire('submit');
    assert.equal(metric.label,'فروش خالص');
    const card=elements['metric-rows'].children[0];
    assert.match(card.children[2].textContent,/منهای برگشت/);
    await card.children.at(-1).children[1].fire('click');
    assert.equal(metric.usable,true);
    assert.match(elements['metric-rows'].children[0].children[1].textContent,/آماده استفاده/);
    const preview=elements['metric-rows'].children[0].children.at(-1);
    assert.equal(preview.children[0].textContent,'پیش‌نمایش زنده گزارش');
    const group=preview.children[2].children[0].children[0];
    assert.equal(group.children[1].value,'3');
    group.value='3';
    await preview.children[4].fire('click');
    assert.match(preview.children[5].textContent,/مستقیماً/);
    const result=preview.children[6],table=result.children[2].children[0];
    assert.equal(table.children[1].children[0].children[1].textContent,'۱٬۲۳۴٬۵۶۷٬۸۹۰٬۱۲۳٬۴۵۶٬۷۸۹٫۱۲۰۰');
    await group.fire('change');
    assert.equal(result.children.length,0);
    assert.equal(group.children[2].value,'r1:2');
    assert.match(group.children[2].textContent,/Product_ID → ID/);
    group.value='r1:2';await preview.children[4].fire('click');
    assert.match(result.children[1].textContent,/sale.Product/);
    const relRows=result.children[3].children[0].children[1].children;
    assert.equal(relRows[0].children[0].textContent,'بدون تطبیق در جدول مقصد');
    assert.equal(relRows[1].children[0].textContent,'مقدار دسته‌بندی تهی در مقصد');
    assert.equal(relRows[2].children[0].textContent,'ابزار');
    assert.match(result.children.at(-1).textContent,/حذف نشده‌اند/);
    const calendarFields=preview.children[3],calendar=calendarFields.children[0].children[0];
    const start=calendarFields.children[1].children[0],end=calendarFields.children[2].children[0];
    assert.equal(start.disabled,true);
    calendar.value='r2:2';await calendar.fire('change');
    assert.equal(start.disabled,false);assert.equal(result.children.length,0);
    await preview.children[4].fire('click');
    assert.match(preview.children[5].textContent,/ابتدا و انتهای/);
    start.value='۱۴۰۵/۰۱/۰۱';end.value='1405/09/22';
    await preview.children[4].fire('click');
    assert.match(result.children[3].textContent,/1405\/01\/01 تا 1405\/09\/22/);
    await start.fire('input');assert.equal(result.children.length,0);
    const compare=calendarFields.children[3].children[0];
    const compareStart=calendarFields.children[4].children[0],compareEnd=calendarFields.children[5].children[0];
    assert.equal(compare.disabled,false);
    assert.equal(calendarFields.children[4].hidden,true);
    compare.checked=true;await compare.fire('change');
    assert.equal(calendarFields.children[4].hidden,false);
    await preview.children[4].fire('click');
    assert.match(preview.children[5].textContent,/دوره دوم/);
    compareStart.value='۱۴۰۴/۰۱/۰۱';compareEnd.value='1404/09/21';
    await preview.children[4].fire('click');
    assert.match(result.children[4].textContent,/دوره دوم: 1404\/01\/01/);
    assert.match(result.children[5].textContent,/طول دو دوره برابر نیست/);
    const comparisonTable=result.children[6].children[0];
    assert.match(comparisonTable.children[0].children[0].children[4].textContent,/رشد/);
    assert.equal(comparisonTable.children[1].children[2].children[4].textContent,'۱۰۰٫۰۰');
    group.value='calendar-month';await group.fire('change');
    assert.equal(compare.checked,false);assert.equal(compare.disabled,true);
    assert.equal(calendarFields.children[4].hidden,true);
    await preview.children[4].fire('click');
    assert.match(result.children[0].textContent,/ماه شمسی/);
    const monthTable=result.children[3].children[0];
    assert.equal(monthTable.children[1].children[0].children[0].textContent,'1405/01');
    assert.equal(monthTable.children[1].children[0].children[1].textContent,'۳۱');
    assert.equal(monthTable.children[1].children[0].children[2].textContent,'—');
    const group2=preview.children[2].children[1].children[0],group3=preview.children[2].children[2].children[0];
    assert.equal(group2.disabled,false);assert.equal(group3.disabled,true);
    group2.value='r1:2';await group2.fire('change');
    assert.equal(group3.disabled,false);
    group3.value='3';await group3.fire('change');
    assert.equal(compare.disabled,true);
    await preview.children[4].fire('click');
    const multiTable=result.children[6].children[0];
    assert.deepEqual(multiTable.children[0].children[0].children.slice(0,4).map(c=>c.textContent),
                     ['ماه شمسی','گروه کالا','وضعیت','روز تقویمی ماه']);
    assert.equal(multiTable.children[1].children[0].children[1].textContent,'ابزار');
    assert.equal(multiTable.children[1].children[1].children[1].textContent,'بدون تطبیق در جدول مقصد');
    assert.match(result.children.at(-1).textContent,/نباید بین گروه‌ها جمع شود/);
    group3.value='r1:2';await group3.fire('change');
    const before=requests.length;
    await preview.children[4].fire('click');
    assert.match(preview.children[5].textContent,/تفکیک تکراری/);
    assert.equal(requests.length,before);
    group2.value='';await group2.fire('change');
    assert.equal(group3.value,'');assert.equal(group3.disabled,true);
    calendar.value='';await calendar.fire('change');await preview.children[4].fire('click');
    assert.match(preview.children[5].textContent,/برای تفکیک ماهانه/);
    const diagnostic=preview.children.at(-1);
    assert.match(diagnostic.children[0].textContent,/چرا گزینه تفکیک/);
    const diagnosticFields=diagnostic.children[2];
    diagnosticFields.children[0].children[0].value='sale.Product';
    diagnosticFields.children[1].children[0].value='Group_Name';
    await diagnosticFields.children[2].fire('click');
    assert.match(diagnostic.children[3].textContent,/بررسی انجام شد/);
    const explanation=diagnostic.children[4].children[0];
    assert.match(explanation.children[0].textContent,/نیازمند بررسی/);
    assert.match(explanation.children[4].children[0].textContent,/دانه‌بندی/);
    assert.match(explanation.children[5].children[2].children[0].textContent,/تأیید مدیر/);

    await elements['metric-semantic'].fire('click');
    assert.equal(elements['metric-section'].hidden,true);
    assert.equal(elements['semantic-section'].hidden,false);

});
