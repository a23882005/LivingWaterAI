
const fs=require("fs"),vm=require("vm"),a=require("node:assert/strict");
if (process.argv.length !== 4) throw Error("Expected original HTML path and patched HTML path");
const original=fs.readFileSync(process.argv[2],"utf8");
const fixed=fs.readFileSync(process.argv[3],"utf8");
const text=(h)=>h.split("<script>")[1].split("</script>")[0];
const deferred=()=>{let r;const p=new Promise(x=>r=x);return {p,r}};
async function harness(html, mode) {
 let t=0,id=0;const timers=new Map(), events={}, tx=[], out=[];let late;
 class E {constructor(tag){this.tag=tag;this.children=[];this.textContent="";this.attrs={};}setAttribute(k,v){this.attrs[k]=v}addEventListener(k,f){this[k]=f}append(...x){this.children.push(...x)}replaceChildren(){this.children=[]}}
 const n=Object.fromEntries(["groups","actions","status","main"].map(k=>[k,new E(k)]));
 const item=(revision,checked=false)=>({member:"MOU",round:"a123456789012345",revision,groups:[{title:"one",items:[{label:"test",message:"05｜a123456789012345｜"+revision+"｜item",checked}]}],actions:[{label:"start",message:"05｜a123456789012345｜"+revision+"｜開始研究"}]});
 const legacy={sendFollowUpMessage(d){tx.push(d.prompt);if(mode==="legacy-hang"){late=deferred();return late.p;} return Promise.resolve({});},toolOutput:item(0)};
 function fromHost(data){events.message({source:parent,data:{jsonrpc:"2.0",...data}})}
 const parent={postMessage(d){out.push(d);if(d.method==="ui/initialize"&&mode.startsWith("mcp")) queueMicrotask(()=>fromHost({id:d.id,result:{hostCapabilities:{message:{text:{content:true}}}}})); if(d.method==="ui/message"){tx.push(d.params.content[0].text);if(mode==="mcp-ack")queueMicrotask(()=>fromHost({id:d.id,result:{}}))}}};
 const window={openai:mode.startsWith("legacy")?legacy:{toolOutput:item(0)},addEventListener(k,f){events[k]=f}};
 const document={body:{scrollHeight:300},querySelector(s){return n[s.replace("#","")]}, querySelectorAll(){return [...n.groups.children.flatMap(x=>x.children.filter(y=>y.tag==="button")),...n.actions.children]},createElement(t){return new E(t)}};
 vm.runInNewContext(text(html),{window,parent,document,setTimeout:(f,ms)=>{const k=++id;timers.set(k,[t+ms,f]);return k;},clearTimeout:k=>timers.delete(k)});
 const flush=async()=>{for(let i=0;i<8;++i)await Promise.resolve()};
 await flush();
 const b=()=>n.actions.children[0];
 const advance=async(ms)=>{const end=t+ms;for(;;){const next=[...timers.entries()].sort((x,y)=>x[1][0]-y[1][0])[0];if(!next||next[1][0]>end)break;timers.delete(next[0]);t=next[1][0];next[1][1]();await flush();}t=end;await flush();};
 const bind=(revision,checked=false)=>events["openai:set_globals"]({detail:{globals:{toolOutput:item(revision,checked)}}});
 return {b,advance,flush,bind,tx, status:()=>n.status.textContent, late:()=>late};
}
(async()=>{
 for(const type of ["legacy-ack","legacy-hang","mcp-ack"]){
   const x=await harness(original,type);a.equal(x.b().disabled,false);x.b().click();await x.flush();await x.advance(60000);a.equal(x.b().disabled,true,type);
   const y=await harness(fixed,type);y.b().click();await y.flush();a.equal(y.tx.length,1);await y.advance(14999);a.equal(y.b().disabled,true,type);await y.advance(1);a.equal(y.b().disabled,false,type);a.match(y.status(),/還沒收到結果，可以再按一次。/);a.deepEqual(y.tx,["05｜a123456789012345｜0｜開始研究"]);
   console.log(type+": reproduced baseline and fixed");
 }
 const retry=await harness(fixed,"legacy-hang");retry.b().click();const oldAck=retry.late();await retry.advance(15000);retry.b().click();a.deepEqual(retry.tx,["05｜a123456789012345｜0｜開始研究","05｜a123456789012345｜0｜開始研究"]);retry.bind(1,true);const fresh=retry.b();oldAck.r({isError:true});await retry.flush();retry.bind(0);a.equal(retry.b(),fresh);a.equal(fresh.disabled,false);a.equal(retry.status(),"");console.log("explicit retry sends the identical token once; old ACK/revision cannot overwrite fresh render");
 const m=await harness(fixed,"mcp-none");m.b().click();await m.advance(8000);a.equal(m.b().disabled,false);a.equal(m.tx.length,1);console.log("MCP missing ACK: existing RPC deadline releases promptly");
 const s=await harness(fixed,"legacy-hang");const old=s.b();old.click();const late=s.late();s.bind(0,true);a.equal(s.b(),old);await s.advance(1000);s.bind(1,true);a.notEqual(s.b(),old);a.equal(s.b().disabled,false);s.b().click();late.r({isError:true});await s.flush();a.equal(s.b().disabled,true);s.bind(0);a.equal(s.b().disabled,true);await s.advance(14000);a.equal(s.b().disabled,true);s.bind(2,true);a.equal(s.b().disabled,false);await s.advance(60000);a.equal(s.status(),"");old.click();a.equal(s.tx.length,2);console.log("authoritative newer revision cancels deadline; stale revision/click and late reject do not disturb new attempt");
})().catch(e=>{console.error(e);process.exitCode=1});
