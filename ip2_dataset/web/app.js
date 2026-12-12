const pages = {
  overview: ["Genel bakış", "Araştırma", "M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z"],
  graph: ["Graf gezgini", "Araştırma", "M4 6l8 6 8-8 M12 12l7 8 M4 18l8-6 M2 4h4v4H2z M10 10h4v4h-4z M18 2h4v4h-4z M17 18h4v4h-4z M2 16h4v4H2z"],
  questions: ["Soru seti", "Araştırma", "M4 5h7l1 2 1-2h7v14h-7l-1 2-1-2H4z M12 7v13"],
  robustness: ["Dayanıklılık seti", "Araştırma", "M12 2l8 4v6c0 5-4 8-8 10-4-2-8-5-8-10V6z M8 12l3 3 5-6"],
  models: ["Model ve maliyet", "İzleme", "M3 20h18 M5 16V9h3v7z M11 16V4h3v12z M17 16v-5h3v5z"],
  operations: ["Akış ve kalite", "İzleme", "M2 12h5l3-8 4 16 3-8h5"],
  query: ["Sorgu", "Deneyler", "M3 4h18v13H8l-5 4z M7 8h10 M7 12h6"],
  evaluate: ["Değerlendirme", "Deneyler", "M5 3h14v18H5z M8 8l1 1 2-3 M13 8h3 M8 14l1 1 2-3 M13 14h3"],
  compare: ["Yöntem karşılaştırma", "Deneyler", "M4 5h6v15H4z M14 5h6v15h-6z"]
};
export const esc = value => String(value ?? "").replace(/[&<>"']/g, s => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[s]));
export const fmt = v => v == null ? "Henüz bağlanmadı" : typeof v === "number" ? v.toLocaleString("tr-TR",{maximumFractionDigits:6}) : esc(v);
export const words = {single_article:"Tek madde",definition:"Tanım",multi_hop:"Çok adımlı",law_regulation:"Kanun ve yönetmelik",authority_temporal:"Yetki ve zaman",abstention:"Yanıttan kaçınma",train:"Eğitim",val:"Doğrulama",test:"Test",easy:"Kolay",medium:"Orta",hard:"Zor",True:"Evet",False:"Hayır",wrong_chunk:"Yanlış parça",missing_chunk:"Eksik parça",conflicting_chunk:"Çelişkili parça",irrelevant_result:"İlgisiz sonuç",DOGRU:"Doğru",YANLIS:"Yanlış",BELIRSIZ:"Belirsiz",GRAPH_RE_RETRIEVE:"Grafta yeniden ara",REFINE_AND_ANSWER:"Düzelt ve cevapla",ABSTAIN:"Yanıttan vazgeç",Norm:"Norm",Kisim:"Kısım",Bolum:"Bölüm",Fikra:"Fıkra",Degisiklik:"Değişiklik",Atif:"Atıf"};
export const tr = v => esc(words[v] ?? v);
export const href = (page, params={}) => "#"+page+"?"+esc(new URLSearchParams(params).toString());
export const panel = (title,body) => '<section class="panel"><h2>'+esc(title)+'</h2>'+body+'</section>';
export const intro = (title,desc) => '<div class="intro"><h1>'+esc(title)+'</h1><p>'+esc(desc)+'</p></div>';
export const empty = msg => '<p class="empty">'+esc(msg)+'</p>';
export const table = (headers,rows) => '<div class="scroller"><table><thead><tr>'+headers.map(h=>'<th scope="col">'+esc(h)+'</th>').join("")+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map(c=>'<td>'+c+'</td>').join("")+'</tr>').join("")+'</tbody></table></div>';
export const stats = pairs => '<div class="stats">'+pairs.map(([name,v])=>'<div class="stat"><span>'+esc(name)+'</span><strong>'+fmt(v)+'</strong></div>').join("")+'</div>';
export function bars(entries) {
  const max = Math.max(1,...entries.map(([,v])=>v));
  return '<div class="bars">'+entries.map(([k,v])=>'<div class="bar-row"><span>'+tr(k)+'</span><span class="track"><i style="width:'+100*v/max+'%"></i></span><b>'+fmt(v)+'</b></div>').join("")+'</div>';
}
export const select = (name,label,values,current,all=true) => '<label>'+esc(label)+'<select name="'+esc(name)+'">'+(all?'<option value="">Tümü</option>':'')+values.map(v=>'<option value="'+esc(v)+'" '+(String(current)===String(v)?"selected":"")+'>'+tr(v)+'</option>').join("")+'</select></label>';
const badge = k => '<span class="badge" data-cat="'+esc(k)+'">'+tr(k)+'</span>';
export async function api(path,params={}) {
  const res = await fetch(path+"?"+new URLSearchParams(params),{cache:"no-store"});
  const d = await res.json();
  if (!res.ok || d.error) throw Error(d.error || "Veri okunamadı.");
  return d;
}
const request = (route,params) => api("/api/tez/"+route,params);
const icon = path => '<svg class="ico" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="'+path+'"/></svg>';
function navigation(active) {
  let group;
  document.querySelector("#nav").innerHTML=Object.entries(pages).map(([id,[label,section,path]])=>{
    const head=group!==section?'<div class="nav-head">'+esc(section)+'</div>':"";
    group=section;
    return head+'<a href="#'+id+'" '+(id===active?'aria-current="page"':'')+'>'+icon(path)+esc(label)+'</a>';
  }).join("");
}
function theme(value) {
  document.documentElement.dataset.theme=value;
  const btn=document.querySelector("#theme");
  btn.innerHTML=icon(value==="dark"?"M12 3v2 M12 19v2 M3 12h2 M19 12h2 M12 7a5 5 0 1 0 .01 0":"M20 15A9 9 0 0 1 9 4a8 8 0 1 0 11 11z")+(value==="dark"?"Açık tema":"Koyu tema");
  btn.onclick=()=>{ const next=value==="dark"?"light":"dark"; localStorage.setItem("tez-theme",next); theme(next); };
}
async function overview() {
  const d=await request("overview"), g=d.graph;
  const nodes=Object.entries(g.nodes||{}).sort((a,b)=>b[1]-a[1]);
  const splits=["train","val","test"];
  return intro("Genel bakış","Mevzuat bilgi grafı, soru dağılımı ve denetim sonuçları.")+
    stats([["Graf düğümü",g.total_nodes],["Graf ilişkisi",g.total_edges],["Soru",d.questions],["Dayanıklılık örneği",d.robustness]])+
    '<div class="columns">'+panel("Düğüm dağılımı",nodes.length?bars(nodes.slice(0,6))+'<details><summary>Tüm düğüm ve ilişki türleri</summary>'+table(["Tür","Adet"],[...nodes,...Object.entries(g.edges||{})].map(([k,v])=>[tr(k),fmt(v)]))+'</details><small>Kaynak · Adım 6 graf envanteri</small>':empty("Graf envanteri henüz bağlanmadı."))+
    panel("Soru dağılımı",d.questions==null?empty("Soru seti henüz bağlanmadı."):table(["Kategori","Eğitim","Doğrulama","Test"],Object.entries(d.matrix).map(([k,row])=>[badge(k),...splits.map(s=>fmt(row[s]??0))]))+'<div class="actions"><a href="#questions">Soru setini incele →</a></div>')+'</div>'+
    panel("Kalite göstergeleri",table(["Gösterge","Değer","Kaynak rapor"],d.quality.map(r=>[esc(r.label),fmt(r.value),'<code>'+esc(r.source)+'</code>'])));
}
const fieldLabels={category:"Kategori",split:"Veri bölümü",must_abstain:"Yanıttan kaçınma",difficulty:"Zorluk",generator_model:"Üreten model",robustness_scenario:"Senaryo",gold_crag_label:"Doğru etiket",gold_action:"Doğru eylem"};
async function browse(page,params) {
  const d=await request(page,params), robust=page==="robustness", name=pages[page][0];
  if (params.id) {
    const r=d.item, back='<div class="actions"><a href="#'+page+'">← '+name+'</a></div>';
    if (!r) return back+empty("Bu kimlik güncel veri setinde bulunamadı.");
    const text=v=>'<p class="prose">'+esc(v||"Kayıt yok.")+'</p>';
    return back+intro(robust?"Dayanıklılık örneği":"Soru ayrıntısı",r.id)+panel(r.question,robust?
      badge(r.robustness_scenario)+badge(r.gold_crag_label)+badge(r.gold_action)+'<h3>Bozuk parçalar</h3>'+
      ((r.injected_chunks||[]).map(c=>'<h3>'+esc(c.node_id)+'</h3>'+text(c.text)).join("")||empty("Bu senaryoda parça yok."))+
      '<div class="actions"><a href="'+href("questions",{id:r.source_qa_id})+'">Özgün soru · '+esc(r.source_qa_id)+'</a></div>':
      badge(r.category)+badge(r.split)+'<h3>Beklenen cevap</h3>'+text(r.expected_answer)+'<h3>Kanıt cümlesi</h3>'+text(r.evidence_quote)+'<h3>Dayanak düğümler</h3>'+
      ((r.gold_node_ids||[]).map(id=>'<a class="button" href="'+href("graph",{id})+'">'+esc(id)+'</a>').join(" ")||empty("Dayanak düğümü yok.")));
  }
  const filters='<form class="filters" data-route="'+page+'"><label>Soruda veya kimlikte ara<input name="q" value="'+esc(params.q)+'"></label>'+Object.entries(d.filters).map(([k,vs])=>select(k,fieldLabels[k],vs,params[k])).join("")+'<button>Uygula</button><a href="#'+page+'">Temizle</a></form>';
  const pageLink=(n,label)=>'<a class="button" href="'+href(page,{...params,page:n})+'">'+label+'</a>';
  return intro(name,robust?"Bozulmuş bağlamları, hakem etiketlerini ve beklenen eylemleri inceleyin.":"Soruları süzün, beklenen yanıtı ve dayanak mevzuatı inceleyin.")+filters+
    '<p class="muted">'+fmt(d.total)+' kayıt</p>'+d.items.map(r=>'<a class="record" href="'+href(page,{id:r.id})+'"><strong>'+esc(r.question)+'</strong>'+badge(robust?r.robustness_scenario:r.category)+badge(robust?r.gold_crag_label:r.split)+' <small>'+esc(r.id)+'</small></a>').join("")+
    (!d.total?empty("Filtrelere uyan kayıt bulunamadı."):'<div class="actions">'+(d.page>1?pageLink(d.page-1,"← Önceki"):"")+'Sayfa '+d.page+' / '+Math.ceil(d.total/d.size)+(d.page*d.size<d.total?pageLink(d.page+1,"Sonraki →"):"")+'</div>');
}
const content=document.querySelector("#content");
content.addEventListener("submit",event=>{
  const form=event.target;
  if (!form.dataset.route) return;
  event.preventDefault();
  location.hash=form.dataset.route+"?"+new URLSearchParams(new FormData(form));
});
let generation=0;
export async function render() {
  const serial=++generation;
  const [key,query]=location.hash.slice(1).split("?");
  const page=Object.hasOwn(pages,key)?key:"overview", params=Object.fromEntries(new URLSearchParams(query));
  navigation(page);
  document.title=pages[page][0]+" · Mevzuat Atlası";
  document.querySelector("#crumb").textContent=pages[page][1]+"  /  "+pages[page][0];
  content.setAttribute("aria-busy","true");
  try {
    let html;
    if(page==="overview") html=await overview();
    else if(page==="graph") html=await (await import("./graph.js")).graph(params);
    else if(page==="models" || page==="operations") html=await (await import("./operations.js"))[page](params);
    else if(["query","evaluate","compare"].includes(page)) html=await (await import("./lab.js")).lab(page);
    else html=await browse(page,params);
    if(serial===generation) content.innerHTML=html;
  } catch(err) {
    if(serial===generation) content.innerHTML=intro(pages[page][0],err.message)+'<button id="retry">Tekrar dene</button>';
  } finally {
    if(serial===generation) content.removeAttribute("aria-busy");
  }
}
content.addEventListener("click",e=>{if(e.target.closest("#retry")) render();});
theme(localStorage.getItem("tez-theme") || (matchMedia("(prefers-color-scheme: dark)").matches?"dark":"light"));
window.addEventListener("hashchange",()=>{render();window.scrollTo(0,0);});
render();
