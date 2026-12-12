import {api,esc,fmt,tr,words,intro,panel,empty,select,table,href} from "./app.js";
Object.assign(words,{vector:"Vektör RAG",graph:"GraphRAG",hybrid:"Hibrit"});
const methods=["vector","graph","hybrid"];
const metrics={hit:"Hit@k",mrr:"MRR",recall:"Recall@k",any:"Çok maddeli · biri",all:"Çok maddeli · hepsi",abstention:"Yanıttan kaçınma doğruluğu"};
const offline="Arama yöntemi henüz bağlanmadı.";
function queryResult(d) {
  const connected=d?.connected;
  const chunks=connected?d.chunks:[];
  const chunkRows=chunks.map((c,i)=>[esc(c.node_id),esc(c.text),fmt(c.score),d.judgments[i]?tr(d.judgments[i].label):"—",d.judgments[i]?tr(d.judgments[i].action):"—"]);
  return panel("Getirilen parçalar",!connected?empty(offline):chunks.length?table(["Kimlik","Metin","Skor","Hakem etiketi","Karar"],chunkRows):empty("Parça getirilmedi."))+
    panel("Nihai cevap ve kaynak maddeler",connected?'<p class="prose">'+esc(d.answer.text)+'</p>'+d.answer.sources.map(id=>'<a class="button" href="'+href("graph",{id})+'">'+esc(id)+'</a>').join(""):empty(offline));
}
function evaluation(d,compare,method) {
  const names=compare?methods.slice(0,2):[method], result=d?.results||{};
  const cells=(bucket,key)=>names.map(name=>result[name]?.[bucket]?.[key]);
  const row=(bucket,key)=>{
    const values=cells(bucket,key);
    return [metrics[key],...values.map(v=>v==null?"—":fmt(v)),...(compare?[values.every(v=>v!=null)?fmt(values[1]-values[0]):"—"]:[])];
  };
  const headers=["Ölçüt",...names.map(n=>words[n]),...(compare?["Fark (graf − vektör)"]:[])];
  const aggregate=table(headers,Object.keys(metrics).map(k=>row("total",k)));
  const categories=Object.keys(result[names[0]]||{}).filter(k=>k!=="total");
  return panel(compare?"Yöntem sonuçları":"Değerlendirme sonuçları",(d?.connected?'<p>'+fmt(d.count)+' test sorusu</p>':empty(offline))+aggregate)+
    panel("Kategori kırılımı",categories.length?categories.map(c=>'<h3>'+tr(c)+'</h3>'+table(headers,Object.keys(metrics).map(k=>row(c,k)))).join(""):empty(d?.connected?"Seçimde test sorusu yok.":offline));
}
export async function lab(page) {
  const cfg=await api("/api/tez/lab"), ask=page==="query", compare=page==="compare";
  const title=ask?"Sorgu":compare?"Yöntem karşılaştırma":"Değerlendirme";
  const desc=ask?"Bir mevzuat sorusu için arama ve hakem ayarlarını belirleyin.":compare?"Vektör RAG ve GraphRAG yöntemlerini aynı test sorularında karşılaştırın.":"Getirilen düğümleri madde düzeyinde test sorularının dayanaklarıyla karşılaştırın.";
  const fields=(ask?'<label>Sorunuz<textarea name="question" maxlength="5000" rows="3" required placeholder="Mevzuat hakkında bir soru yazın"></textarea></label>':'')+
    '<div class="filters">'+(!compare?select("method","Arama yöntemi",methods,"vector",false):"")+'<label>Parça sayısı (k)<input name="k" type="number" min="1" max="50" value="5" required></label>'+
    (!ask?select("category","Test kategorisi",cfg.categories,""):"")+select("generator","Cevap üretici",cfg.models,cfg.models[0],false)+select("judge_model","Hakem modeli",cfg.models,cfg.models[0],false)+
    '<label class="check"><input name="use_judge" type="checkbox" checked> Hakemi kullan</label></div>';
  return intro(title,desc)+panel(ask?"Sorgu ayarları":"Test ayarları",'<form data-lab="'+page+'">'+fields+'<button>'+(ask?"Sorgula":compare?"Yöntemleri karşılaştır":"Test setini değerlendir")+'</button></form>')+
    (!ask?'<p class="muted">Hit@k, MRR ve Recall@k yalnızca dayanak maddesi olan yanıtlanabilir sorulardan hesaplanır. Çok maddeli sorularda en az birini ve tümünü bulma oranları ayrı ölçülür.</p>':'')+
    '<div id="lab-result" aria-live="polite">'+(ask?queryResult(null):evaluation(null,compare,"vector"))+'</div>';
}
document.addEventListener("submit",async e=>{
  const form=e.target, page=form.dataset.lab;
  if(!page) return;
  e.preventDefault();
  const output=document.querySelector("#lab-result"), btn=form.querySelector("button");
  const body=Object.fromEntries(new FormData(form));
  body.k=Number(body.k);body.use_judge=Boolean(body.use_judge);
  btn.disabled=true;output.textContent="İstek işleniyor…";
  try {
    const res=await fetch("/api/tez/"+page,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)});
    const d=await res.json();
    if(!res.ok||d.error) throw Error(d.error||"İstek tamamlanamadı.");
    output.innerHTML=page==="query"?queryResult(d):evaluation(d,page==="compare",body.method);
  } catch(err) {output.textContent=err.message;}
  finally {btn.disabled=false;}
});
