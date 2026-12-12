import {api,esc,fmt,tr,href,panel,intro,empty,select} from "./app.js";
const link=(r,opts={})=>'<a href="'+href("graph",{id:r.id,...opts})+'">'+esc(r.name||r.id)+'</a>';
function network(d) {
  const nodes=new Map([[d.item.id,d.item.name||d.item.id]]), edges=new Map();
  for (const r of d.links) {
    nodes.set(r.id,r.name);
    edges.set(JSON.stringify([r.source,r.target,r.kind]),r);
  }
  const ids=[...nodes.keys()], pos=new Map(), count=ids.length-1;
  ids.forEach((id,i)=>{
    const angle=2*Math.PI*(i-1)/Math.max(1,count);
    pos.set(id,i===0?[360,190]:[360+290*Math.cos(angle),190+142*Math.sin(angle)]);
  });
  const colors=["#467d60","#bb8240","#557fb2","#9a6293","#3a9299","#986e51"];
  const color=k=>colors[Math.max(0,d.types.indexOf(k))%colors.length];
  const lines=[...edges.values()].map(r=>{
    const [x,y]=pos.get(r.source),[u,v]=pos.get(r.target);
    return '<line x1="'+x+'" y1="'+y+'" x2="'+u+'" y2="'+v+'" stroke="'+color(r.kind)+'" stroke-width="2"><title>'+esc(r.kind)+'</title></line>';
  });
  const dots=ids.map((id,i)=>{
    const [x,y]=pos.get(id), name=nodes.get(id);
    return '<a href="'+href("graph",{id})+'" aria-label="'+esc(name)+'"><title>'+esc(name)+'</title><circle cx="'+x+'" cy="'+y+'" r="'+(i?7:12)+'"/><text x="'+x+'" y="'+(y+(i%2?20:-14))+'" text-anchor="middle">'+esc(name.length>16?name.slice(0,15)+"…":name)+'</text></a>';
  });
  return '<svg class="network" viewBox="0 0 720 380" role="group" aria-label="Tıklanabilir düğüm komşuluğu">'+lines.join("")+dots.join("")+'</svg><div class="group">'+[...new Set(d.links.map(r=>r.kind))].map(k=>'<small><i class="swatch" style="background:'+color(k)+'"></i>'+esc(k)+'</small>').join("")+'</div>';
}
export async function graph(params) {
  const d=await api("/api/tez/graph",params);
  const head=intro("Graf gezgini","Mevzuat hiyerarşisini ve maddeler arasındaki ilişkileri keşfedin.");
  if(d.norms) return head+panel("Mevzuat seçimi",d.norms.length?'<form class="filters" data-route="graph"><label>Kanun veya düzenleme<select name="id">'+d.norms.map(n=>'<option value="'+esc(n.id)+'">'+esc(n.name)+'</option>').join("")+'</select></label><button>Ağacı aç</button></form>':empty("Gezilebilir norm bulunamadı."));
  if(!d.item) return head+empty("Bu düğüm graf içinde bulunamadı.")+'<a href="#graph">Mevzuat seçimine dön</a>';
  const n=d.item, page=Math.max(0,Number(params.offset)||0);
  const childList='<ul class="tree">'+d.children.map(c=>'<li>'+link(c)+(c.title?' <small>'+esc(c.title)+'</small>':'')+'</li>').join("")+'</ul>';
  const trail='<div class="trail"><a href="#graph">Mevzuat</a> / '+d.ancestors.map(a=>link(a)+' / ').join("")+esc(n.name||n.id)+'</div>';
  const status={YURURLUKTE:"Yürürlükte",MULGA:"Mülga",IPTAL:"İptal",STUB:"Dış kayıt"};
  const details=panel(n.title||n.name||n.id,'<code>'+esc(n.id)+'</code><p>'+n.labels.map(tr).join(", ")+(n.status?' · <b class="state" data-state="'+esc(n.status)+'">'+esc(status[n.status]||n.status)+'</b>':'')+'</p><p class="prose">'+esc(n.text||"Bu düğümde metin kaydı yok.")+'</p>');
  const branch=panel("Hiyerarşi",trail+(d.children.length?childList:empty("Alt düğüm yok."))+'<div class="actions">'+(page?link({id:n.id,name:"← Önceki"},{offset:Math.max(0,page-25)}):'')+(d.more?link({id:n.id,name:"Sonraki →"},{offset:page+25}):'')+'</div>');
  const relationTitles={history:"Değişiklik geçmişi",citations:"Atıflar",entities:"Kurum ve kavramlar"};
  const relations=Object.entries(d.groups).map(([key,rs])=>'<details><summary>'+relationTitles[key]+'</summary>'+(rs.length?'<ul>'+rs.map(r=>'<li>'+link(r)+' <small>'+esc(r.kind)+' '+esc(r.date)+'</small>'+(r.excerpt?'<p>'+esc(r.excerpt)+'</p>':'')+'</li>').join("")+'</ul>':empty("Kayıtlı ilişki yok."))+'</details>').join("");
  return head+branch+details+panel("Düğüm komşuluğu",'<form class="filters" data-route="graph"><input type="hidden" name="id" value="'+esc(n.id)+'">'+select("depth","Adım sayısı",["1","2"],params.depth||"1",false)+select("edge","Kenar türü",d.types,params.edge)+'<button>Göster</button></form>'+network(d)+'<small>İlk adımda en fazla 12 komşu, ikinci adımda komşu başına 4 ilişki gösterilir.</small>')+panel("İlişkili kayıtlar",relations+'<small>Her grupta en fazla 30 kayıt gösterilir.</small>');
}
