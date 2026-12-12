import {api,esc,fmt,tr,words,intro,panel,stats,table,bars,empty,select,render} from "./app.js";

export async function models() {
  const d=await api("/api/tez/models"), entries=Object.entries(d.models), prices=Object.entries(d.pricing);
  return intro("Model ve maliyet","EVREN kullanım kayıtları ve bir milyon token başına kredi tarifesi.")+
    stats([["Toplam çağrı",d.metrics.calls],["Toplam token",d.metrics.total_tokens],["Toplam kredi",d.metrics.credits]])+
    panel("Model kullanımı",entries.length?table(["Model","Çağrı","Token","Önbellek tokenı","Kredi"],entries.map(([k,v])=>[esc(k),fmt(v.calls),fmt(v.total_tokens),fmt(v.cached_tokens),fmt(v.credits)])):empty("Model kullanımı henüz bağlanmadı."))+
    '<div class="columns">'+panel("Modele göre kredi",entries.length?bars(entries.filter(([,r])=>r.credits!=null).sort((a,b)=>b[1].credits-a[1].credits).map(([k,v])=>[k,v.credits])):empty("Kredi verisi henüz bağlanmadı."))+
    panel("Aşama dökümü",'<p>Son kaydedilen aşama · '+fmt(d.phase)+'</p><p class="muted">Kaynak dosya model toplamlarını tutuyor. Aşama başına çağrı, token ve kredi dökümü henüz bağlanmadı.</p>')+'</div>'+
    panel("EVREN tarifesi",table(["Model","Giriş","Önbellek","Çıkış"],prices.map(([k,v])=>[esc(k),...v.map(fmt)]))+'<small>Bir milyon token başına kredi · MODEL_PRICING_PER_1M</small>');
}
Object.assign(words,{run:"Devam",pause:"Duraklat",stop:"Durdur",done:"Tamamlandı",running:"Çalışıyor",failed:"Başarısız",stopped:"Durduruldu",pending:"Bekliyor"});
function live(d) {
  const stages=Object.entries(d.run.stages||{});
  return '<div class="columns">'+panel("Akış durumu",'<p>'+esc(d.run.message)+'</p><p>'+esc(d.phase)+' · '+esc(d.message)+'</p>'+(d.progress_pct!=null?'<p>Kaydedilen ilerleme · %'+fmt(d.progress_pct)+'</p>':'')+'<small>Son güncelleme · '+fmt(d.updated_at)+'</small>')+
    panel("Akış kontrolü",'<p>Son kontrol komutu · '+tr(d.control)+'</p><div class="actions">'+["pause","run","stop"].map(k=>'<button type="button" data-control="'+k+'">'+tr(k)+'</button>').join("")+'</div><small>Durdur komutu çalışan akışın güvenli çıkışını ister.</small>')+'</div>'+
    panel("Aşamalar",stages.length?table(["Aşama","İşlem","Durum","Commit"],stages.map(([k,v])=>[esc(k),esc(v.title),tr(v.status),esc(v.commit)])):empty("Aşama kaydı henüz bağlanmadı."))+
    (d.tail.length?panel("Aktif aşama günlüğü",'<pre class="prose">'+esc(d.tail.join("\n"))+'</pre>'):"");
}
export async function operations(params) {
  const [d,c]=await Promise.all([api("/api/ops"),api("/api/changes",{...params,limit:60})]);
  return intro("Akış ve kalite","İş paketlerinin ilerlemesi, işlem kayıtları ve soru değişimleri.")+
    '<div id="flow-live">'+live(d)+'</div>'+
    panel("Soru değişimi",'<p>'+Object.entries(c.counts).map(([k,v])=>esc(k)+' · '+fmt(v)).join("　")+'</p><form class="filters" data-route="operations">'+
      select("status","Durum",["korunan","elenen","yeni"],params.status)+select("category","Kategori",["single_article","definition","multi_hop","law_regulation","authority_temporal","abstention"],params.category)+select("split","Veri bölümü",["train","val","test"],params.split)+
      '<label>Soruda veya kimlikte ara<input name="search" value="'+esc(params.search)+'"></label><button>Uygula</button></form>'+
      (c.items.length?table(["Durum","Kategori","Soru","Gerekçe"],c.items.map(r=>[esc(r.status),tr(r.category),esc(r.question),esc(r.reason)]))+'<small>'+fmt(c.total)+' kayıttan ilk '+fmt(c.items.length)+' tanesi gösteriliyor.</small>':empty("Eşleşen değişim kaydı yok.")));
}
let loading=false;
setInterval(async()=>{
  const el=document.querySelector("#flow-live");
  if(!el || loading || el.contains(document.activeElement)) return;
  loading=true;
  try { const d=await api("/api/ops"); if(el.isConnected) el.innerHTML=live(d); }
  catch { if(el.isConnected) el.innerHTML=empty("Akış okunamadı. Yeniden deneniyor."); }
  finally {loading=false;}
},5000);
document.addEventListener("click",async e=>{
  const btn=e.target.closest("[data-control]");
  if(!btn) return;
  const cmd=btn.dataset.control;
  if(cmd==="stop" && !confirm("Çalışan veri akışı durdurulsun mu?")) return;
  btn.disabled=true;
  try {
    const res=await fetch("/api/control",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({cmd})});
    if(!res.ok) throw Error("Kontrol komutu kaydedilemedi.");
    await render();
  } catch(err) {alert(err.message);btn.disabled=false;}
});
