const fs = require('node:fs');
const {LMStudioClient} = require('/Users/Pavlo_Fabuliak/.lmstudio/extensions/plugins/local/inject-time/node_modules/@lmstudio/sdk/dist/index.cjs');
(async()=> {
 const req=JSON.parse(fs.readFileSync('/private/tmp/god_original_request.json','utf8'));
 const client=new LMStudioClient();
 const model=await client.llm.model('qwen/qwen3.6-35b-a3b');
 const formatted=await model.applyPromptTemplate(req.messages);
 const result={model:await model.getModelInfo(),context_length:await model.getContextLength(),prompt_tokens:await model.countTokens(formatted),formatted_prompt_suffix:formatted.slice(-150),formatted_prompt_sha256:require('node:crypto').createHash('sha256').update(formatted).digest('hex'),generation_calls:0};
 fs.writeFileSync('/Users/Pavlo_Fabuliak/Documents/Personal/aider/trial-results/god-output-budget-diagnostic-20261210-v1/TOKEN_PREFLIGHT.json',JSON.stringify(result,null,2)+'\n');
 console.log(JSON.stringify(result,null,2));
})().then(()=>process.exit(0)).catch(e=>{console.error(e);process.exit(1)});
