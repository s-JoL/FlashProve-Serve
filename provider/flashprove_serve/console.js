"use strict";
const $=id=>document.getElementById(id);
const tokenFromHash=location.hash.slice(1);
if(tokenFromHash){sessionStorage.setItem("fp",tokenFromHash);history.replaceState(null,"","/");}
let token=sessionStorage.getItem("fp")||"", current="", summary, inFlight=false;
const title={VERIFIED:"证明通过",PENDING:"证明处理中",NOT_SELECTED:"未抽中",REJECTED:"验证未通过",FAULT_OR_UNSETTLED:"未能核实",WAITING_WINDOW:"等待抽样"};
const tone={VERIFIED:"ok",PENDING:"warn",REJECTED:"bad",FAULT_OR_UNSETTLED:"warn"};
const verdict=r=>r.requested?.outcome||r.outcome;
function el(tag,text,cls=""){const n=document.createElement(tag);n.textContent=text;n.className=cls;return n;}
function issue(e){$("msg").textContent=e.message;}
function signout(){
    token="";sessionStorage.removeItem("fp");$("login").hidden=false;$("workspace").hidden=true;
    $("state").textContent="本地工作台";
}
async function call(path,opts={}){
    const response=await fetch("/v1/"+path,{...opts,headers:{Authorization:"Bearer "+token,...opts.headers}});
    if(response.status===401){signout();throw Error("请重新连接本机服务。");}
    if(!response.ok){
        const error=await response.json().catch(()=>({}));
        throw Error(error.error?.message||"请求失败 ("+response.status+")");
    }
    return response;
}
function detail(row){
    current=row.req;
    const outcome=verdict(row), dt=new Date(row.ended*1000);
    $("verdict").textContent=title[outcome];$("verdict").className="pill "+(tone[outcome]||"");
    const list=el("dl","");
    const u=row.usage;
    for(const [k,v] of [["签收时间",dt.toLocaleString()],["公开输入",u.prompt_public],["隐藏系统提示",u.hidden_system],
        ["隐藏推理",u.hidden_reasoning],["可见输出计数",u.visible],["合计",u.total+" tokens"],["随机抽审",title[row.outcome]],
        ["指定抽审",row.requested?title[row.requested.outcome]:"未申请"]]){
        list.append(el("dt",k),el("dd",String(v)));
    }
    $("details").replaceChildren(el("code",row.req),list);
    for(const r of [row.report,row.requested?.report]){
        if(r?.reasons?.length)$("details").append(el("p",r.reasons.join(", "),"bad"));
        if(r?.verdict==="VERIFIED"){
            const score=r.score;
            const grade=!score||score.says_nothing?"没有可用的一致性结论":score.exact?
                "精确分数":"近似一致，平均差距上界 "+score.mean_gap_nats_at_most+" nats";
            $("details").append(el("p","FL2 全序列 · "+grade,"small"),
                el("p","分数覆盖整段生成序列。它没有单独评估可见答案，也不能证明实际运行过哪段程序。","small"));
        }
    }
    $("prove").hidden=!summary.allow_requested||!!row.requested||["PENDING","VERIFIED"].includes(row.outcome);
    $("prove").disabled=!!summary.requested.PENDING;
}
async function refresh(){
    if(!token||inFlight)return;
    inFlight=true;
    try{
        const info=await (await call("audits")).json();
        const {items}=await (await call("receipts")).json();
        if(!token)return;
        summary=info;
        $("login").hidden=true;$("workspace").hidden=false;
        $("state").textContent="已连接本地账本";
        $("summary").textContent="每签收 "+info.window_requests+" 条随机抽查 "+info.sample_requests+" 条。指定抽审单独统计。";
        $("pin").textContent="SHA-256  "+info.profile_sha256.slice(0,18)+"…";
        $("pin").title=info.profile_sha256;
        $("model").textContent=info.model;
        const s=info.audits,t=info.requested;
        const count=obj=>["VERIFIED","REJECTED","PENDING","FAULT_OR_UNSETTLED"].reduce((n,k)=>n+(obj[k]||0),0);
        $("signed").textContent=info.receipts.SIGNED||0;
        $("random").textContent=(s.VERIFIED||0)+" / "+count(s);
        $("requested").textContent=(t.VERIFIED||0)+" / "+count(t);
        $("pending").textContent=(t.PENDING||0)+(s.PENDING||0);
        if(items.length)detail(items.find(r=>r.req===current)||(current?await (await call("receipts/"+current)).json():items[0]));
        $("history").replaceChildren(...items.map(r=>{
            const b=el("button","","row"+(current===r.req?" selected":""));
            b.append(el("span",r.req.slice(0,12)+"…","id"),el("span",r.usage.total+" tokens"),
                el("span",title[verdict(r)],"pill "+(tone[verdict(r)]||"")));
            b.onclick=()=>{detail(r);for(const a of $("history").children)a.classList.toggle("selected",a===b);};
            return b;
        }));
    }finally{inFlight=false;}
}
$("access").onsubmit=event=>{
    event.preventDefault();token=$("token").value;$("token").value="";sessionStorage.setItem("fp",token);
    $("msg").textContent="";refresh().catch(issue);
};
$("chat").onsubmit=async event=>{
    event.preventDefault();const question=$("question").value.trim();
    if(!question||!summary)return;
    $("msg").textContent="";$("send").disabled=true;$("reply").textContent="";
    $("progress").textContent="等待首段可见回答，后台可能正在加载权重或生成隐藏推理。";
    const start=performance.now(),elapsed=()=>$("elapsed").textContent=((performance.now()-start)/1000).toFixed(1)+" s";
    const timer=setInterval(elapsed,200);
    try{
        const resp=await call("chat/completions",{method:"POST",headers:{"Content-Type":"application/json"},
            body:JSON.stringify({messages:[{role:"user",content:question}],temperature:0.7,model:summary.model,
                max_tokens:Number($("limit").value),stream:true,stream_options:{include_usage:true}})});
        let buffer="",id="",done=false,usage,finish;
        const reader=resp.body.pipeThrough(new TextDecoderStream()).getReader();
        while(true){
            const part=await reader.read();if(part.done)break;
            buffer+=part.value;
            let next;
            while((next=buffer.indexOf("\n\n"))!==-1){
                const line=buffer.slice(0,next);buffer=buffer.slice(next+2);
                if(!line.startsWith("data: "))continue;
                if(line==="data: [DONE]"){done=true;continue;}
                const c=JSON.parse(line.slice(6));if(c.error)throw Error(c.error.message);
                id=c.id;if(c.usage)usage=c.usage;
                for(const choice of c.choices){
                    if(choice.delta.content){
                        $("progress").textContent="正在接收内容，等待签收。";$("reply").textContent+=choice.delta.content;
                    }
                    if(choice.finish_reason)finish=choice.finish_reason;
                }
            }
        }
        if(!done||!id||!usage)throw Error("流不完整，请查收据状态。");
        current=id.replace(/^chatcmpl-/,"");
        $("progress").textContent="已签收 · "+usage.total_tokens+" tokens"+(finish==="length"?" · 已达到回复预算":"");
        if(!$("reply").textContent.trim())$("reply").textContent="本次没有可见回答。";
        await refresh();
    }catch(e){issue(e);$("progress").textContent="本次请求未确认完成。";}
    finally{clearInterval(timer);elapsed();$("send").disabled=false;}
};
$("prove").onclick=async()=>{
    if(!current||!confirm("为这条收据申请额外证明？这将占用证明资源，可能需要数分钟或更久。"))return;
    $("prove").disabled=true;
    try{await call("receipts/"+current+"/audit",{method:"POST"});await refresh();}catch(e){issue(e);}
};
$("download").onclick=async()=>{
    try{
        const link=document.createElement("a");link.href=URL.createObjectURL(await (await call("usage.csv")).blob());
        link.download="flashprove-usage.csv";link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);
    }catch(e){issue(e);}
};
$("compare").onclick=()=>$("bill").click();
$("bill").onchange=async()=>{
    const file=$("bill").files[0];if(!file)return;
    try{
        const r=await (await call("reconcile",{method:"POST",body:file})).json();
        const different=r.findings.filter(x=>x.verdict!=="VERIFIED");
        $("billResult").textContent="核对 "+r.rows+" 行，差异或缺失 "+different.length+" 条，已有证明 "+r.proof_verified_requests+" 条。"+
            (different[0]?"首条异常 "+different[0].req_id+" · "+different[0].reason:"");
    }catch(e){issue(e);}finally{$("bill").value="";}
};
$("logout").onclick=()=>{signout();location.reload();};
setInterval(()=>refresh().catch(issue),5000);refresh().catch(issue);
