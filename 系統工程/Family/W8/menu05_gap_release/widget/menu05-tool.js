const menu05Resource = { uri: "ui://arthur/menu05-backed-v2.html", name: "家人研究方向", mimeType: uiMimeType };
const menu05Keys = menu05Data.flatMap(group => group.items.map(item => item.key));
const stringSchema = { type: "string" };
const actionProperties = {label:stringSchema, message:stringSchema};
const actionSchema = {type:"object", additionalProperties:false, required:["label","message"], properties:actionProperties};
const rowSchema = {type:"object", additionalProperties:false, required:["label","message","checked"],
  properties:{...actionProperties, checked:{type:"boolean"}}};
const groupSchema = {type:"object", additionalProperties:false, required:["title","items"],
  properties:{title:stringSchema, items:{type:"array", minItems:5, maxItems:5, items:rowSchema}}};
const pageSchema = {
  type:"object", additionalProperties:false, required:["member","round","revision","selected","groups","actions"],
  properties:{
    notice:stringSchema,
    member:{type:"string",enum:members}, round:{type:"string",pattern:"^[a-f0-9]{16}$"},
    revision:{type:"integer",minimum:0},
    selected:{type:"array",uniqueItems:true,maxItems:20,items:{type:"string",enum:menu05Keys}},
    groups:{type:"array",minItems:4,maxItems:4,items:groupSchema},
    actions:{type:"array",minItems:2,maxItems:2,items:actionSchema}
  }
};
const menu05Tool = {
  name:"open_family_menu05", title:"尋找新標的物",
  description:"顯示本戶 05 程式傳回的可按項目。以完整 widget_args 呼叫，點一列只送該列原 message 到原對話。",
  annotations:tool.annotations, inputSchema:pageSchema, outputSchema:pageSchema,
  _meta:{ui:{resourceUri:menu05Resource.uri},"openai/outputTemplate":menu05Resource.uri}
};
function validMenu05Page(a) {
  if (!a || Object.keys(a).some(k => !(k in pageSchema.properties)) ||
      ("notice" in a && typeof a.notice !== "string") || !members.includes(a.member) ||
      typeof a.round !== "string" || !/^[a-f0-9]{16}$/.test(a.round) ||
      !Number.isSafeInteger(a.revision) || a.revision < 0 ||
      !Array.isArray(a.selected) || !a.selected.every(k => menu05Keys.includes(k)) ||
      new Set(a.selected).size !== a.selected.length ||
      !Array.isArray(a.groups) || a.groups.length !== 4 ||
      !Array.isArray(a.actions) || a.actions.length !== 2) return false;
  const prefix = `05｜${a.round}｜${a.revision}｜`;
  return a.groups.every((group, g) => group?.title === menu05Data[g].title &&
    Array.isArray(group.items) && group.items.length === 5 &&
    group.items.every((row, i) => {
      const spec = menu05Data[g].items[i], checked = a.selected.includes(spec.key);
      return row?.checked === checked && row.message === prefix + spec.key &&
        row.label === (checked ? "☑ " : "☐ ") + spec.label;
    })) && ["開始研究","清除選擇"].every((name,i) =>
      a.actions[i]?.label === name && a.actions[i].message === prefix + name);
}
