(() => {
  const panel = document.createElement("section");
  panel.id = "studio";
  panel.innerHTML = '<div class="title"><div><small>FINSIGHT　 /　 LANGCHAIN + LANGGRAPH</small><h2>LangGraph 研究室</h2></div><select id="archive" aria-label="研究历史"></select></div>' +
    '<div class="compose"><input id="topic" maxlength="500" aria-label="研究主题" value="对比英伟达和 AMD 近三年毛利率趋势"><button class="primary" id="runStudy">开始研究 →</button></div>' +
    '<div class="flags"><label><input type="checkbox" id="useDocs"> 检索本地 knowledge 文件夹</label><label id="continueBox" hidden><input id="follow" type="checkbox"> 沿用此报告的公司、财年和指标</label></div>' +
    '<p id="policy">默认使用上方筛选和模型设置。在线研究会发送问题、财务数据和选中的文档片段，可能产生费用。报告与研究检查点保存在本机。</p>' +
    '<div id="progress" role="status"></div><article id="draft" hidden><div class="title"><h2 id="studyTitle"></h2><strong id="stage"></strong></div><div id="paper"></div><div id="sourcesList"></div><div class="actions"><button id="reject">退回并编辑问题</button><button class="primary" id="approve">已核对，通过</button><a id="download">下载研报 ↓</a></div></article>';
  $("companies").after(panel);
  let current;
  const states = {pending:"待核对", approved:"已通过", rejected:"已退回"};
  async function refreshList(id="") {
    const items = await api("reports");
    $("archive").replaceChildren(new Option("研究历史 · 新建",""),...items.map(d=>new Option(states[d.status]+" · "+d.title,d.id)));
    $("archive").value = id;
  }
  function show(item) {
    current=item;
    $("draft").hidden=!item;
    $("continueBox").hidden=item?.status!=="approved";
    $("follow").checked=false;
    if(!item)return;
    $("studyTitle").textContent=item.title;
    $("stage").textContent=states[item.status];
    if(db && db.series[item.plan.year]) {
      selected=[...item.plan.symbols];
      $("year").value=item.plan.year;
      $("metric").value=item.plan.metric;
      render();
    }
    const paper=$("paper");
    paper.replaceChildren();
    for(const line of item.report.split("## SEC 来源")[0].split("\n")){
      if(!line.trim() || line.startsWith("# "))continue;
      const el=document.createElement(line.startsWith("## ")?"h3":"p");
      el.textContent=line.replace(/^## |^> |^- /,"");
      paper.append(el);
    }
    paper.scrollTop=0;
    const links=$("sourcesList");
    links.replaceChildren();
    const groups=item.citations || item.sources.map(url=>[url]);
    groups.forEach((group,i)=>group.forEach((url,j)=>{
      if(!url.startsWith("https://www.sec.gov/"))return;
      const a=document.createElement("a");
      a.href=url; a.target="_blank"; a.rel="noopener noreferrer";
      a.textContent="F"+(i+1)+(j?" 上年":" SEC")+" ↗";a.title=url;links.append(a);
    }));
    $("approve").hidden=$("reject").hidden=item.status!=="pending";
    $("download").hidden=item.status!=="approved";
    $("download").href="/api/reports/"+item.id+"/file";
  }
  $("archive").onchange=async()=>{
    const id=$("archive").value;
    $("progress").textContent="";
    show(id ? await api("reports/"+id) : null);
    if(current)$("topic").value=current.question;
  };
  async function decide(status){
    try{
      const item=await api("reports/"+current.id+"/"+status,{});
      show(item);if(status==="rejected"){$("topic").value=item.question;$("topic").focus();}$("progress").textContent=$("progress").textContent.replace("待人工确认",states[item.status]);await refreshList(item.id);
    }catch{$("progress").textContent="状态已变化，请重新打开历史记录。"}
  }
  $("approve").onclick=()=>decide("approved");
  $("reject").onclick=()=>decide("rejected");
  $("runStudy").onclick=async()=>{
    const question=$("topic").value.trim();
    if(!question||!db)return;
    if(settings.provider!=="offline" && !confirm("将向所选模型提交研究资料，可能产生费用。确认继续？"))return;
    const parent=$("follow").checked?current.id:"";
    const payload={question,parent,symbols:selected,metric:metric(),year:year(),...settings,include_files:$("useDocs").checked};
    $("runStudy").disabled=$("archive").disabled=true;
    $("archive").value="";
    show(null);
    const steps=[];
    $("progress").textContent="正在提交…";
    try{
      const r=await fetch("/api/research",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)});
      if(!r.ok)throw Error("提交失败，请检查公司、模型和财年。");
      const reader=r.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer="";
      while(true){
        const {value,done}=await reader.read();
        if(done)break;
        buffer+=value;
        const events=buffer.split("\n");buffer=events.pop();
        for(const raw of events){
          const event=JSON.parse(raw);
          if(event.error)throw Error(event.error);
          steps.push(event.step);
          $("progress").textContent=steps.join("  →  ");
          if(event.report){show(event);await refreshList(event.id);}
        }
      }
      if(!current)throw Error("连接中断，请重试。");
    }catch(e){$("progress").textContent=e.message;}
    finally{$("runStudy").disabled=$("archive").disabled=false;}
  };
  refreshList();
})();
