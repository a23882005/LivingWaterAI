"use strict";
/**
 * Menu 05 browser-to-Work coordinator, independent of any browser plugin.
 * Bind one coordinate instance to an already authorized household and existing Work.
 * The host must supply a durable per-round mutex, file store and authenticated delivery.
 * Never install a mock or expose file IDs, credentials, or delivery tickets in HTML.
 */
const allowed = new Set(["MENU05_OPENING","MENU05_RESEARCH_PENDING","MENU05_RESEARCH_REQUEST","MENU05_ALREADY_SUBMITTED","NEEDS_INPUT","MENU05_COMPLETE"]);
const labels = ["要","不要","不用再找，開始研究"];
const mask = ["status","text","notice","round","revision","question_id","selected","choices","delivered"];
const shape = r => {
  if (!r || !allowed.has(r.status)) throw Error("MENU05_RESPONSE_INVALID");
  const out=Object.fromEntries(mask.filter(k=>k in r).map(k=>[k,r[k]]));
  if (out.status!=="MENU05_OPENING") delete out.choices;
  return out;
};
function createMenu05Host({runWork,store,transact,getResearchInput,deliverResult,orderedTopics}) {
  if (![runWork,transact,getResearchInput,deliverResult].every(x=>typeof x==="function")||
      !["open","read","saveChoice","reserveSubmission","recordResearch","cleanupVerified"].every(m=>typeof store?.[m]==="function")||
      !Array.isArray(orderedTopics)||orderedTopics.length!==20||new Set(orderedTopics).size!==20)
    throw Error("MENU05_TRUSTED_WORK_HOST_REQUIRED");
  const selections=p=>{
    if(!Array.isArray(p.selected))throw Error("MENU05_SELECTION_UNVERIFIED");
    return p.selected.map(t=>{const i=orderedTopics.indexOf(t);if(i<0)throw Error("MENU05_SELECTION_UNVERIFIED");return i;});
  };
  return event=>transact(async (get,put)=>{
    const e=event??{};
    let row=await get();
    if(e.type==="resume"){
      if(row?.indeterminate)throw Error("MENU05_HOST_RECOVERY_REQUIRED");
      if(row?.view)return shape(row.view);  // the original Work round does not restart on re-open
      const view=await runWork("05");
      if(view?.status!=="MENU05_OPENING"||view.question_id!==0||view.revision!==0)
        throw Error("MENU05_OPENING_REQUIRES_TRUSTED_STATE_RECOVERY");
      const saved=await store.open(view.round);
      if(saved.round!==view.round||saved.data.cursor!==0||saved.data.selected.length)
        throw Error("MENU05_SPACE_AND_WORK_MISMATCH");
      await put({view,saved});
      return shape(view);
    }
    if(e.type!=="action"||!row?.view||row.indeterminate)throw Error("MENU05_HOST_RECOVERY_REQUIRED");
    const {view,saved}=row;
    if(view.status!=="MENU05_OPENING" || !saved ||
       e.round!==view.round || e.revision!==view.revision) return shape(view);
    const choice=view.choices?.find(x=>x.message===e.message&&labels.includes(x.label));
    if(!choice) throw Error("MENU05_CHOICE_NOT_IN_BOUND_REPLY");
    if(choice.label==="不用再找，開始研究"&&Array.isArray(view.selected)&&!view.selected.length)
      return shape({...view,notice:"還沒選任何方向，研究未開始。"});
    await put({...row,indeterminate:true});
    if(choice.label!=="不用再找，開始研究"){
      const next=await runWork(choice.message);
      if(next.round!==view.round||next.revision!==view.revision+1||next.status!=="MENU05_OPENING")
        throw Error("MENU05_NEXT_VIEW_UNVERIFIED");
      const cursor=next.question_id??20;
      const nextSaved=await store.saveChoice(saved,{cursor,selected:selections(next)});
      await put({view:next,saved:nextSaved});
      return shape(next);
    }
    const reserved=await store.reserveSubmission(saved);
    const context=await getResearchInput({round:view.round,selected:[...view.selected]});
    const result=await runWork(choice.message,context);
    if(result?.round!==view.round)throw Error("MENU05_WRONG_RESEARCH_ROUND");
    if(result.status==="MENU05_RESEARCH_PENDING"||result.requires_research_context===true){
      const pending=await store.recordResearch(reserved);
      const next={status:"MENU05_RESEARCH_PENDING",text:result.text||"已停止出題，研究資料仍待補。",
        round:view.round,revision:view.revision+1,selected:view.selected,delivered:false};
      await put({view:next,saved:pending});
      return shape(next);
    }
    if(result.status!=="MENU05_RESEARCH_REQUEST")throw Error("MENU05_RESEARCH_UNVERIFIED");
    const delivered=await deliverResult(result); // only trusted route knows the user-facing message was delivered
    if(!delivered?.id||typeof delivered.text!=="string"||!delivered.text.trim())
      throw Error("MENU05_RESEARCH_DELIVERY_UNCONFIRMED");
    const complete=await store.recordResearch(reserved,delivered.id);
    const next={status:"MENU05_COMPLETE",text:delivered.text,round:view.round,revision:view.revision+1,
      selected:view.selected,delivered:true};
    await put({view:next,saved:complete,cleanupPending:true});
    const cleanup=await store.cleanupVerified(complete);
    if(cleanup?.cleared===true)await put({view:next,saved:null,cleanupPending:false});
    return shape(next);
  });
}
if(typeof module!=="undefined")module.exports={createMenu05Host};
