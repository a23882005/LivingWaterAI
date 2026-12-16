"use strict";
const FILES = Object.freeze(Object.fromEntries(["Arthur","Joseph","MOU","Lilian"].map(k=>[k,k+"_Menu05.json"])));
const copy = x => JSON.parse(JSON.stringify(x));
const fail = code => { throw new Error(code); };
function unpack(r) {
  if (!r || r.isError) fail("SPACE_RESULT_UNCERTAIN");
  const value = r.structuredContent ?? (r.content?.[0]?.text ? JSON.parse(r.content[0].text) : r);
  return value.structuredContent ?? value;
}
function createMenu05SpaceWork(tools,{household,directoryId,sessionKey,stageJson,removeStage,withSlot,verifyDelivery,recordXattrs=async()=>{}}) {
  const fileName = Object.hasOwn(FILES,household) && FILES[household];
  if (!fileName || !directoryId || !/^[a-f0-9]{64}$/.test(sessionKey) ||
      ![stageJson,removeStage,withSlot,verifyDelivery].every(f=>typeof f==="function"))
    fail("SPACE_TRUSTED_WORK_BINDING_REQUIRED");
  const scoped = fn => withSlot(directoryId,fileName,fn); // durable lock and checkpoints for this directory/name
  function bound(data, round) {
    if (data?.schema_version!==1 || data.household!==household || data.session_key!==sessionKey ||
        data.round!==round || !Number.isSafeInteger(data.revision) || data.revision<0)
      fail("SPACE_WRONG_ROUND_OR_HOUSEHOLD");
    return data;
  }
  const receipt = (id,v,data)=>({fileId:id,version:v,round:data.round,revision:data.revision,data:copy(data)});
  async function readId(slot) {
    if (!slot?.fileId) fail("SPACE_FILE_ID_UNCONFIRMED");
    const result=unpack(await tools.mcp__codex_apps__library_read({read:[{ref_id:slot.fileId,mode:"full"}]}));
    const item=result.results?.[0], v=Number(item?.version_id);
    if (item?.library_file_id!==slot.fileId || item.name!==fileName || item.has_more ||
        (item.library_artifact_type!=null && item.library_artifact_type!=="other") || !Array.isArray(item.content) ||
        item.version_id==null || !Number.isSafeInteger(v) || v<0) fail("SPACE_READBACK_UNCONFIRMED");
    const data=bound(JSON.parse(item.content.join("\n")),slot.round);
    return receipt(slot.fileId,v,data);
  }
  function guard(slot,t) {
    if (!slot || slot.closed || slot.sessionKey!==sessionKey ||
        !t || slot.fileId!==t.fileId || slot.round!==t.round) fail("SPACE_INACTIVE_OR_WRONG_ROUND");
    if (slot.deletePending) fail("SPACE_CLEANUP_UNCERTAIN");
  }
  async function recoverReplace(slot,put) {
    if (!slot.pending) return slot;
    if (slot.pending.kind!=="replace") fail("SPACE_CREATE_OUTCOME_NEEDS_TRUSTED_RECONCILIATION");
    const seen=await readId(slot);
    if (seen.version!==slot.pending.oldVersion+1 ||
        JSON.stringify(seen.data)!==JSON.stringify(slot.pending.data))
      fail("SPACE_UPDATE_OUTCOME_NEEDS_TRUSTED_RECONCILIATION");
    slot={...slot,pending:null};
    await put(slot);
    return slot;
  }
  async function update(slot,put,data,previous) {
    const creating=previous===null;
    bound(data,slot.round);
    const file=await stageJson(fileName,JSON.stringify(data));
    if (typeof file!=="string" || !file.startsWith("/") || file.split("/").at(-1)!==fileName)
      fail("SPACE_STAGE_INVALID");
    try {
      // Persist ambiguity before making the external write; never blindly rerun a create/replace.
      await put({...slot,pending:creating?{kind:"create"}:{kind:"replace",oldVersion:previous.version,data}});
      const payload=creating
        ? await tools.mcp__codex_apps__library_create_library_file({file,directory_id:directoryId,library_artifact_type:"other"})
        : await tools.mcp__codex_apps__library_replace_library_file({file,library_file_id:slot.fileId,
             expected_current_version:previous.version,version_reason:"同一輪 Menu 05 進度"});
      const p=unpack(payload);
      if (p.status!=="succeeded" || p.file_name!==fileName || p.directory_id!==directoryId || !p.library_file_id ||
          (!creating && p.library_file_id!==slot.fileId)) fail("SPACE_WRITE_RECEIPT_UNCONFIRMED");
      slot={...slot,fileId:p.library_file_id,pending:{kind:"replace",oldVersion:creating?-1:previous.version,data}};
      await put(slot); // keep exact ID even if readback or xattrs fail
      await recordXattrs(file,p.xattrs??[],slot.fileId);
      await recoverReplace(slot,put);
      return await readId(slot);
    } finally { await removeStage(file); }
  }
  async function open(round) {
    if (!/^[a-f0-9]{16,32}$/.test(round)) fail("SPACE_BAD_ROUND");
    return scoped(async (get,put)=>{
      let slot=await get();
      if (slot && !slot.closed) {
        if (slot.sessionKey!==sessionKey) fail("SPACE_OTHER_ACTIVE_WORK");
        guard(slot,{fileId:slot.fileId,round:slot.round});
        slot=await recoverReplace(slot,put);
        return readId(slot);
      }
      if (slot?.round===round) fail("SPACE_ALREADY_CLEARED");
      return update({round,sessionKey,closed:false},put,{schema_version:1,household,
        session_key:sessionKey,round,revision:0,cursor:0,selected:[],phase:"question",completion_receipt:null},null);
    });
  }
  async function read(t) {
    return scoped(async (get,put)=>{
      let slot=await get();
      guard(slot,t);
      slot=await recoverReplace(slot,put);
      return readId(slot);
    });
  }
  const mutate = (t,fn) => scoped(async (get,put)=>{
    let slot=await get();
    guard(slot,t);
    slot=await recoverReplace(slot,put);
    const prior=await readId(slot);
    const data=prior.data;
    if (data.revision!==t.revision || prior.version!==t.version) fail("SPACE_STALE_REVISION");
    if (["completed","sealed"].includes(data.phase)) fail("SPACE_COMPLETED_IMMUTABLE");
    fn(data);
    data.revision++;
    return update(slot,put,data,prior);
  });
  const saveChoice=(t,{cursor,selected})=>mutate(t,d=>{
    if (d.phase!=="question" || !Number.isInteger(cursor) || cursor<0 || cursor>20 ||
        !Array.isArray(selected) || selected.some(x=>!Number.isInteger(x)||x<0||x>=20)) fail("SPACE_CHOICE_INVALID");
    d.cursor=cursor; d.selected=[...new Set(selected)];
  });
  const reserveSubmission=t=>mutate(t,d=>{
    if (!d.selected.length || !["question","needs_context"].includes(d.phase)) fail("SPACE_SUBMISSION_ALREADY_RESERVED_OR_EMPTY");
    d.phase="research_in_progress";
  });
  const recordResearch=(t,completionReceipt=null)=>mutate(t,d=>{
    if (d.phase!=="research_in_progress") fail("SPACE_RESEARCH_NOT_RESERVED");
    if (completionReceipt!==null && (typeof completionReceipt!=="string" || !completionReceipt.length || completionReceipt.length>256))
      fail("SPACE_RECEIPT_INVALID");
    d.phase=completionReceipt?"completed":"needs_context";d.completion_receipt=completionReceipt;
  });
  async function cleanupVerified(t) {
    return scoped(async (get,put)=>{
      let slot=await get();
      if (slot?.closed && t && slot.round===t.round && slot.fileId===t.fileId && slot.sessionKey===sessionKey)
        return {cleared:true,round:t.round}; // no Library operation repeated
      guard(slot,t);
      slot=await recoverReplace(slot,put);
      let prior=await readId(slot);
      if (t.revision!==prior.revision || t.version!==prior.version || prior.data.phase!=="completed" ||
          !prior.data.completion_receipt || !await verifyDelivery({household,session_key:sessionKey,
            round:t.round,receipt_id:prior.data.completion_receipt})) fail("SPACE_FINAL_DELIVERY_NOT_VERIFIED");
      // Under the same durable lock, make this ID unwritable to all participating hosts before deleting.
      prior=await update(slot,put,{...prior.data,phase:"sealed",revision:prior.revision+1},prior);
      slot={...slot,deletePending:true,pending:null}; await put(slot);
      const reply=unpack(await tools.mcp__codex_apps__library_manage_library({operations:[
        {operation:"delete",target:{kind:"file",library_file_id:prior.fileId}}
      ]}));
      if (reply.results?.[0]?.status!=="succeeded") fail("SPACE_CLEANUP_UNCERTAIN");
      await put({...slot,closed:true,deletePending:false});
      return {cleared:true,round:t.round};
    });
  }
  return {open,read,saveChoice,reserveSubmission,recordResearch,cleanupVerified};
}
if (typeof module!=="undefined") module.exports={createMenu05SpaceWork};
