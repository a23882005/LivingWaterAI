import assert from "node:assert/strict";
import {readFile} from "node:fs/promises";
const source=await readFile(process.argv[2],"utf8");
const {default:worker}=await import("data:text/javascript;base64," + Buffer.from(source).toString("base64"));
async function rpc(method,params={},protocol="2026-07-28"){
 const req=new Request("https://test.invalid/mcp",{method:"POST",headers:{"MCP-Protocol-Version":protocol},body:JSON.stringify({jsonrpc:"2.0",id:1,method,params})});
 return (await worker.fetch(req)).json();
}
const tools=(await rpc("tools/list")).result.tools;
const menu05=tools.find(x=>x.name==="open_family_menu05");
const modern=menu05._meta.ui.resourceUri;
const legacy=menu05._meta["openai/outputTemplate"];
assert.equal(modern,"ui://arthur/menu05-backed-v2.html");
const main=await rpc("resources/read",{uri:modern});
assert.equal(main.result.contents[0].mimeType,"text/html;profile=mcp-app");
const prior=await rpc("resources/read",{uri:"ui://arthur/menu05-checkbox-v1.html"},"2025-11-25");
assert.ok(prior.result, "a previously published 05 resource URI must still load");
const compat=await rpc("resources/read",{uri:legacy},"2025-11-25");
assert.equal(compat.result.contents[0].mimeType,"text/html+skybridge");
assert.ok(compat.result.contents[0]._meta["openai/widgetDomain"]);
assert.equal((await rpc("resources/read",{uri:"ui://arthur/unknown.html"})).error.code,-32002);
for(const toolName of ["open_family_controls","open_arthur_controls","adopt_family_menu03_preview"]){
 const t=tools.find(x=>x.name===toolName);
 if(t) assert.ok((await rpc("resources/read",{uri:t._meta.ui.resourceUri})).result);
}
console.log("05 modern, legacy and old saved resource load; unknown URI rejected; unrelated menu tools still load");
const vm=await import("node:vm");
const card=compat.result.contents[0].text;
const raw=card.match(/<script type="application\/json" id="menu05-fallback-data">([\s\S]*?)<\/script>/)[1];
const script=card.match(/<script>([\s\S]*?)<\/script>/)[1];
class E {
 constructor(tag){this.tag=tag;this.children=[];this.attrs={};this.handlers={}}
 append(...children){this.children.push(...children)}
 replaceChildren(){this.children=[]}
 setAttribute(key,v){this.attrs[key]=v}
 addEventListener(k,v){this.handlers[k]=v}
 buttons(){return this.tag==="button"?[this]:this.children.flatMap(c=>c.buttons())}
}
const ids=Object.fromEntries(["#groups","#actions","#status","main","#menu05-fallback-data"].map(k=>[k,new E(k)]));
ids["#menu05-fallback-data"].textContent=raw;
const buttons=()=>[...ids["#groups"].buttons(),...ids["#actions"].buttons()];
const oldReceipt={member:"MOU",round:"0505050505050505",revision:1,selected:["市場環境"]};
const eventHandlers={};const sent=[];
const window={openai:{toolOutput:oldReceipt,sendFollowUpMessage:async x=>sent.push(x.prompt)},addEventListener:(k,f)=>{eventHandlers[k]=f}};
const document={querySelector:k=>ids[k],querySelectorAll:buttons,createElement:t=>new E(t),body:{scrollHeight:1000}};
const parent={postMessage:x=>{if(x.id)queueMicrotask(()=>eventHandlers.message({source:parent,data:{jsonrpc:"2.0",id:x.id,result:{hostCapabilities:{}}}}));}};
vm.runInNewContext(script,{window,document,parent,setTimeout,clearTimeout});
assert.equal(buttons().length,22);
assert.equal(buttons()[11].attrs["aria-checked"],"true");
assert.equal(buttons()[0].attrs["aria-checked"],"false");
await buttons()[0].handlers.click();
assert.deepEqual(sent,["05｜0505050505050505｜1｜跨地區分散"]);
console.log("old receipt renders 22 controls and reuses its exact same-round action");
