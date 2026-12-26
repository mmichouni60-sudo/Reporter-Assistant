import assert from 'node:assert/strict';
import {test} from 'node:test';
import {authHeaders,credential,authFetch,setupAccountMenu,accountRequest} from '../../app/ui/js/auth.js';

class Element {
    constructor(){this.value='';this.textContent='';this.disabled=false;this.hidden=false;this.children=[];this.listeners={};this.checked=false}
    append(...children){this.children.push(...children)}
    prepend(child){this.children.unshift(child)}
    replaceChildren(...children){this.children=children}
    addEventListener(name,fn){this.listeners[name]=fn}
    setAttribute(){}
    scrollIntoView(){}
    async fire(name){await this.listeners[name]?.({preventDefault(){}})}
}
function environment(ids,role='analyst'){
    const elements=Object.fromEntries(ids.map(id=>[id,new Element()]));
    const navigations=[];
    globalThis.document={body:{dataset:{authMode:'users',role,displayName:'کاربر آزمایشی'}},getElementById:id=>elements[id],createElement:()=>new Element()};
    globalThis.window={addEventListener(){},location:{replace:path=>navigations.push(path),reload(){}}};
    return {elements,navigations};
}
test('users mode never sends old API key and redirects on expired session',async()=>{
    const {navigations}=environment([]);
    assert.equal(credential({value:'old-secret'}),'session');
    assert.deepEqual(authHeaders('old-secret',{'Content-Type':'application/json'}),{'x-reporter-request':'1','Content-Type':'application/json'});
    globalThis.fetch=async (url,options)=>{
        assert.equal(options.credentials,'same-origin');assert.equal(options.cache,'no-store');
        return {ok:false,status:401};
    };
    await authFetch('/api/reports/dashboard',{headers:authHeaders('old-secret')});
    assert.deepEqual(navigations,['/login']);
});
test('account menu sends protected logout and never stores a bearer token',async()=>{
    const {elements,navigations}=environment(['account-label','account-logout']);
    globalThis.fetch=async (url,options)=>{
        assert.equal(url,'/api/auth/logout');assert.equal(options.method,'POST');
        assert.equal(options.headers['x-reporter-request'],'1');
        assert.equal(options.headers['x-api-key'],undefined);
        return {ok:true,json:async()=>({status:'ok'})};
    };
    setupAccountMenu();
    assert.match(elements['account-label'].textContent,/کاربر آزمایشی/);
    await elements['account-logout'].fire('click');
    assert.deepEqual(navigations,['/login']);
});
test('assistant uses authenticated cookie on asks and history without key input',async()=>{
    const ids=['key','question','follow-up','ask','clear','send','status','memory-status','history','report-nav','freshness','saved-reports','saved-status','saved-load','saved-more','saved-view','account-label','account-logout'];
    const {elements}=environment(ids),requests=[];
    globalThis.fetch=async (url,options)=>{
        requests.push({url,options});
        assert.equal(options.headers['x-reporter-request'],'1');
        assert.equal(options.headers['x-api-key'],undefined);
        if(url.startsWith('/api/reports/history'))return {ok:true,json:async()=>({items:[],next_before_id:null})};
        return {ok:true,json:async()=>({status:'ok',title:'نتیجه',columns:[],rows:[],memory_context:{received_structured_reports:0}})};
    };
    await import('../../app/ui/js/assistant.js?account-test=1');
    assert.equal(elements.key.value,'');
    elements.question.value='گزارش فروش';
    await elements.ask.fire('submit');
    await elements['saved-load'].fire('click');
    assert.equal(requests[0].url,'/api/assistant/ask');
    assert.match(requests[1].url,/\/api\/reports\/history/);
    assert.equal(elements.history.children.length,1);
});
test('login sends JSON credentials and navigates to viewer dashboard',async()=>{
    const {elements,navigations}=environment(['login-form','login-username','login-password','login-submit','login-status']);
    document.body.dataset.authMode='';elements['login-username'].value='viewer';
    elements['login-password'].value='test-only-password';
    globalThis.fetch=async (url,options)=>{
        assert.equal(url,'/api/auth/login');assert.equal(options.method,'POST');
        assert.deepEqual(JSON.parse(options.body),{username:'viewer',password:'test-only-password'});
        assert.equal(options.headers['x-reporter-request'],'1');
        return {ok:true,json:async()=>({user:{role:'viewer'}})};
    };
    await import('../../app/ui/js/login.js?account-test=1');
    await elements['login-form'].fire('submit');
    assert.equal(elements['login-password'].value,'');
    assert.deepEqual(navigations,['/dashboard']);
});
