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
    const ids=['name','server','port','database','username','schemas','password','enabled','trust','source-form','form-title','save','cancel','current-source','source-key','tls-option','source-list','source-status','refresh','account-label','account-logout','catalog-section','catalog-source-name','catalog-content','catalog-detail','catalog-scan','catalog-scan-hint','catalog-status','catalog-version','catalog-summary','catalog-warning','catalog-schema','catalog-kind','catalog-query','catalog-filter','catalog-filter-submit','catalog-pagination','catalog-prev','catalog-next','catalog-objects','catalog-object-name','catalog-columns','catalog-keys','catalog-fks'];
    const elements=Object.fromEntries(ids.map(id=>[id,new Element()]));
    globalThis.document={body:{dataset:{authMode:'users',role:'admin',displayName:'Admin'}},getElementById:id=>elements[id],createElement:()=>new Element()};
    globalThis.window={addEventListener(){},location:{replace(){},reload(){}}};
    const requests=[],source={id:'src1',name:'DWH',server:'sql',port:1433,database:'DWH',schemas:['sale'],enabled:true,trust_server_certificate:false,last_test_status:'connected',last_test_at:1760000000};
    const snapshot={id:'snap1',version:1,source_revision:1,stale:false,checked_at:1760000000,object_count:1,table_count:1,view_count:0,column_count:1,primary_key_count:0,unique_key_count:0,foreign_key_count:0,resolved_schemas:['sale'],unresolved_schemas:[]};
    let scanned=false;
    globalThis.fetch=async (url,options)=>{
        requests.push({url,method:options.method});
        assert.equal(options.headers['x-reporter-request'],'1');
        let data;
        if(url==='/api/data-sources')data={sources:[source],key_initialized:true,allow_untrusted_tls:false,current:{configured:true,server:'sql',database:'DWH'}};
        else if(url.endsWith('/catalog/scan')){assert.equal(options.method,'POST');scanned=true;data={snapshot,unchanged:false}}
        else if(url.endsWith('/catalog'))data={snapshots:scanned?[snapshot]:[]};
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
});
