// Execute the built widget script against both message transports and an isolated original family Work.
const assert = require("node:assert/strict");
const {execFileSync} = require("node:child_process");
const {readFileSync, existsSync, mkdtempSync, rmSync} = require("node:fs");
const {tmpdir} = require("node:os");
const path = require("node:path");
const vm = require("node:vm");

class Element {
  constructor(tag) { this.tag=tag; this.children=[]; this.attrs={}; this.events={}; }
  append(...children) {this.children.push(...children);}
  replaceChildren() {this.children=[];}
  setAttribute(key,value) {this.attrs[key]=value;}
  addEventListener(name,cb) {this.events[name]=cb;}
  buttons() {return this.tag==="button" ? [this] : this.children.flatMap(child=>child.buttons());}
}
function mount(html, receive, sdk) {
  const areas = Object.fromEntries(["#groups","#actions","#status","main"].map(id=>[id,new Element("div")]));
  const buttons = () => [...areas["#groups"].buttons(),...areas["#actions"].buttons()];
  const document = {querySelector:id=>areas[id],querySelectorAll:()=>buttons(),
    createElement:tag=>new Element(tag),body:{scrollHeight:1200}};
  const listeners = {};
  const parent = {postMessage(m) {
    let result={}, error;
    if (m.method==="ui/initialize") result={hostCapabilities:{message:{text:{}}}};
    else if (m.method==="ui/message") {
      try {
        assert.equal(m.params.role,"user");
        assert.equal(m.params.content.length,1);
        assert.equal(m.params.content[0].type,"text");
        receive({prompt:m.params.content[0].text});
      } catch {error={code:-1,message:"wrong message argument"};}
    } else return;
    queueMicrotask(()=>listeners.message({source:parent,data:{jsonrpc:"2.0",id:m.id,result,error}}));
  }};
  const window={openai:sdk ? {sendFollowUpMessage:receive} : {},addEventListener:(name,cb)=>{listeners[name]=cb;}};
  const source=html.match(/<script>([\s\S]*?)<\/script>/)[1];
  vm.runInNewContext(source,{window,document,parent,setTimeout,clearTimeout});
  return {areas,buttons,draw:content=>listeners["openai:set_globals"]({detail:{globals:{toolOutput:content}}})};
}
async function main() {
  const workerCode = readFileSync(process.argv[2], "utf8");
  const worker = (await import("data:text/javascript;base64," + Buffer.from(workerCode).toString("base64"))).default;
  async function rpc(method, params) {
    const req = new Request("https://fixture.invalid/mcp",{method:"POST",body:JSON.stringify({jsonrpc:"2.0",id:1,method,params})});
    return (await worker.fetch(req)).json();
  }
  const tool = (await rpc("tools/list",{})).result.tools.find(row=>row.name==="open_family_menu05");
  const html = (await rpc("resources/read",{uri:tool._meta.ui.resourceUri})).result.contents[0].text;
  const callTool = args => rpc("tools/call",{name:tool.name,arguments:args});
  for (const member of ["Arthur","Joseph","MOU","Lilian"]) {
    const folder=mkdtempSync(path.join(tmpdir(),"menu05-widget-"));
    const drive=payload=>JSON.parse(execFileSync("python",[path.join(__dirname,"menu05_widget_fixture.py"),member,folder],
      {input:JSON.stringify(payload),encoding:"utf8"}));
    const count=()=>existsSync(path.join(folder,"queries")) ? readFileSync(path.join(folder,"queries"),"utf8").trim().split("\n").length : 0;
    let failed=false, next, state=drive("05");
    const sent=[];
    function receive(args) {
      if (failed || Object.keys(args).length!==1 || typeof args.prompt!=="string") throw Error("unexpected message argument");
      sent.push(args.prompt);
      next=drive(args.prompt);
    }
    try {
      const sdk=member==="Arthur" || member==="MOU";
      const view=mount(html,receive,sdk);
      await new Promise(r=>setImmediate(r));
      const draw=async args=>{
        const r=await callTool(args);
        assert.ok(r.result,JSON.stringify(r.error));
        assert.deepEqual(r.result.structuredContent,args);
        view.draw(r.result);
      };
      const click=async(i, redraw=true)=>{
        const el=view.buttons()[i], before=sent.length;
        const expected=[...state.items,...state.actions][i].message;
        assert.equal(el.disabled,false);
        await el.events.click();
        assert.equal(sent.length,before+1);
        assert.equal(sent.at(-1),expected);
        assert.ok(view.buttons().every(b=>b.disabled));
        await el.events.click();
        assert.equal(sent.length,before+1);
        state=next;
        if (redraw) await draw(state.widget_args);
        return el;
      };
      await draw(state.widget_args);
      assert.equal(view.areas["#groups"].children.length,4);
      assert.equal(view.buttons().length,22);
      assert.equal(view.buttons().filter(b=>b.attrs.role==="checkbox").length,20);
      const bad=structuredClone(state.widget_args);
      bad.groups[0].items[0].message="f";
      assert.equal((await callTool(bad)).error.code,-32602);
      assert.deepEqual(drive(state.items[0].message.replace(/[^｜]+$/,"f")).selected,[]);
      await click(20);
      assert.match(view.areas["#status"].textContent,/請先勾選/);
      const old=view.buttons()[0], original=state.widget_args;
      failed=true;
      await old.events.click();
      failed=false;
      assert.equal(sent.length,1);
      assert.equal(old.attrs["aria-checked"],"false");
      assert.equal(old.disabled,false);
      assert.match(view.areas["#status"].textContent,/還沒收到結果，可以再按一次。/);
      await click(0);
      await click(11);
      assert.deepEqual(state.selected,["跨地區分散","市場環境"]);
      await draw(original);
      await old.events.click();
      assert.equal(sent.length,3);
      assert.equal(view.buttons()[0].attrs["aria-checked"],"true");
      assert.equal(view.buttons()[11].attrs["aria-checked"],"true");
      await click(0);
      await draw(drive({menu05_action:"resume"}).widget_args);
      assert.equal(view.buttons()[0].attrs["aria-checked"],"false");
      assert.equal(view.buttons()[11].attrs["aria-checked"],"true");
      await click(21);
      assert.deepEqual(state.selected,[]);
      await click(0);
      await click(11);
      assert.equal(count(),0);
      const submit=state.actions[0];
      await click(20,false);
      assert.match(state.answer,/合成案例先研究分散型產品/);
      assert.deepEqual(state.questions.map(q=>q.topic),["跨地區分散","市場環境"]);
      assert.equal(drive(submit.message).status,"MENU05_ALREADY_SUBMITTED");
      assert.equal(count(),1);
      console.log(member,sdk?"sendFollowUpMessage":"ui/message","22 controls, malformed and stale rejected, one research");
    } finally {rmSync(folder,{recursive:true,force:true});}
  }
}
main().catch(err=>{console.error(err);process.exitCode=1;});
