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
    const ids=['name','server','port','database','username','schemas','password','enabled','trust','source-form','form-title','save','cancel','current-source','source-key','tls-option','source-list','source-status','refresh','account-label','account-logout','catalog-section','catalog-source-name','catalog-content','catalog-detail','catalog-scan','catalog-scan-hint','catalog-status','catalog-version','catalog-summary','catalog-warning','catalog-schema','catalog-kind','catalog-query','catalog-filter','catalog-filter-submit','catalog-pagination','catalog-prev','catalog-next','catalog-objects','catalog-object-name','catalog-columns','catalog-keys','catalog-fks','relation-section','relation-title','relation-open','relation-generate','relation-status','relation-summary','relation-warning','relation-manual-form','relation-manual-from','relation-manual-source-cols','relation-manual-to','relation-manual-target-cols','relation-manual-submit','relation-filter','relation-origin','relation-decision','relation-query','relation-filter-submit','relation-pagination','relation-prev','relation-next','relation-rows','semantic-section','semantic-title','semantic-status','semantic-summary','semantic-warning','semantic-form','semantic-edit-title','semantic-label','semantic-role','semantic-role-help','semantic-aliases','semantic-unit-label','semantic-unit','semantic-grain-label','semantic-grain','semantic-description','semantic-save','semantic-cancel','semantic-rows','semantic-generate','semantic-generation-status'];
    const elements=Object.fromEntries(ids.map(id=>[id,new Element()]));
    globalThis.document={body:{dataset:{authMode:'users',role:'admin',displayName:'Admin'}},getElementById:id=>elements[id],createElement:()=>new Element()};
    globalThis.window={addEventListener(){},location:{replace(){},reload(){}}};
    const requests=[],source={id:'src1',name:'DWH',server:'sql',port:1433,database:'DWH',schemas:['sale'],enabled:true,trust_server_certificate:false,last_test_status:'connected',last_test_at:1760000000};
    const snapshot={id:'snap1',version:1,source_revision:1,stale:false,checked_at:1760000000,object_count:1,table_count:1,view_count:0,column_count:1,primary_key_count:0,unique_key_count:0,foreign_key_count:0,resolved_schemas:['sale'],unresolved_schemas:[]};
    let scanned=false,generated=false,validated=false,decision='pending',hasSemantics=false,semantic=null;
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

});
