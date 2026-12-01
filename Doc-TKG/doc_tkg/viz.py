"""Self-contained HTML viewer for a DocTKG (no CDN, works offline).

  Timeline view : one lane per document, one column per revision, claim boxes, transition edges coloured by
                  UPDATES / CONTRADICTS / CORRECTS / REVERTS; click a claim or an edge for provenance details,
                  click an entity chip to highlight every claim that mentions it; ripple alerts outlined in orange.
  Graph view    : the actual node/edge graph (Document, Revision, Section, Claim, Span, Entity, Citation) as a
                  force-directed layout with type filters.

Usage:
  from doc_tkg.viz import render; render(kg, "kg.html", ripple_alerts=ripple(kg, "Page"))
  python -m doc_tkg.viz demo  out.html                    # synthetic multi-revision example
  python -m doc_tkg.viz wikistar out.html --row 3         # a WikiSTAR-Bench row (prev -> cur)
"""
from __future__ import annotations

import argparse
import json
import os
import sys


def _short(s, n=60):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def kg_to_json(kg, ripple_alerts=None) -> dict:
    ents = kg.linker.entities
    revs = []
    for doc, states in kg.chain.items():
        for st in states:
            revs.append({"doc": doc, "rev_id": st.rev.rev_id, "index": st.index, "tau_rev": st.rev.timestamp,
                         "author": st.rev.author, "comment": st.rev.comment})
    claims = []
    for c in kg.claims.values():
        claims.append({
            "id": c.id, "doc": c.doc, "rev_id": c.rev_id, "rev_index": c.rev_index, "section": c.section, "kind": c.kind,
            "text": c.text, "span": kg.g.nodes[f"span:{c.id}"]["raw"], "tau_rev": c.tau_rev, "tau_event": c.tau_event,
            "mutability": c.fact.mutability, "subject": c.fact.subject, "attribute": c.fact.attribute, "object": c.fact.obj,
            "entities": [{"key": k, "name": ents.get(k, {}).get("name", k), "linked": ents.get(k, {}).get("linked", False)} for k in c.entity_keys],
            "citations": [{"key": k, "academic": a} for k, a in c.citations.items()], "quantities": c.quantities})
    trs = [{"old": t.old, "new": t.new, "kind": t.kind, "sem": t.sem.value if t.sem else None, "edge": t.edge,
            "confidence": t.confidence, "features": json.loads(json.dumps(t.features, default=str)),
            "rev_from": t.rev_from, "rev_to": t.rev_to} for t in kg.transitions]
    nodes = []
    for n, d in kg.g.nodes(data=True):
        ty = d.get("type", "?")
        label = {"Claim": d.get("text"), "Entity": d.get("name"), "Citation": d.get("key"), "Span": d.get("raw"),
                 "Section": d.get("title"), "Document": d.get("title"), "Revision": d.get("rev_id")}.get(ty, n)
        nodes.append({"id": n, "type": ty, "label": _short(label, 48), "full": str(label), "academic": d.get("academic")})
    edges = [{"s": u, "t": v, "rel": d.get("rel"), "sem": d.get("sem")} for u, v, d in kg.g.edges(data=True)]
    rip = [{"claim": a.claim, "risk": a.risk, "hop": a.hop, "via": a.via, "reason": a.reason, "cause": a.cause}
           for a in (ripple_alerts or [])]
    return {"revisions": revs, "claims": claims, "transitions": trs, "nodes": nodes, "edges": edges, "ripple": rip,
            "stats": kg.stats()}


def render(kg, path: str, ripple_alerts=None, title: str = "Doc-TKG") -> str:
    data = json.dumps(kg_to_json(kg, ripple_alerts), ensure_ascii=False).replace("</", "<\\/")
    html = _HTML.replace("__DATA__", data).replace("__TITLE__", title)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    return path


# ----------------------------------------------------------------------------------------------- demos
def demo_kg():
    from .kg import DocTKG
    from .schema import Revision
    r1 = ("{{Infobox club\n| coach = [[Alice Smith]]\n}}\n[[Alice Smith]] is the current head coach of [[FC Foo]]. "
          "The club won 12 titles by 2015.\nUnder [[Alice Smith]], FC Foo reached the final in 2019. The stadium opened in 1950.")
    r2 = r1.replace("| coach = [[Alice Smith]]", "| coach = [[Bob Jones]]").replace("[[Alice Smith]] is the current", "[[Bob Jones]] is the current")
    r3 = (r2.replace("12 titles by 2015.", "12 titles by 2015.<ref>{{cite journal|doi=10.1/abc|title=Titles}}</ref>")
          .replace("12 titles by 2015", "14 titles by 2015"))
    r4 = r1
    kg = DocTKG()
    for i, (t, a, c) in enumerate([(r1, "alice", ""), (r2, "bob", "new coach"), (r3, "carol", "added source"), (r4, "mallory", "rv vandalism")], 1):
        kg.add_revision("FC Foo", Revision(f"r{i}", f"202{i}-01-01", a, t, c))
    return kg


def wikistar_kg(row_idx: int):
    from . import wikistar_eval as ws
    df = ws.load()
    return ws.RowKG(df.iloc[row_idx]).kg


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("what", choices=["demo", "wikistar"])
    ap.add_argument("out")
    ap.add_argument("--row", type=int, default=0)
    a = ap.parse_args()
    from .ripple import ripple
    kg = demo_kg() if a.what == "demo" else wikistar_kg(a.row)
    doc = next(iter(kg.chain))
    render(kg, a.out, ripple(kg, doc), title=f"Doc-TKG - {doc}")
    print(f"wrote {a.out}  {kg.stats()}")


_HTML = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>__TITLE__</title>
<style>
:root{--bg:#fafaf9;--fg:#1c1917;--mut:#78716c;--card:#fff;--bd:#d6d3d1;--sel:#2563eb;
--upd:#2563eb;--con:#dc2626;--cor:#16a34a;--rev:#78716c;--rip:#ea580c}
@media (prefers-color-scheme:dark){:root{--bg:#1c1917;--fg:#f5f5f4;--mut:#a8a29e;--card:#292524;--bd:#57534e;--sel:#60a5fa;
--upd:#60a5fa;--con:#f87171;--cor:#4ade80;--rev:#a8a29e;--rip:#fb923c}}
*{box-sizing:border-box}body{margin:0;font:13px/1.4 system-ui,sans-serif;background:var(--bg);color:var(--fg);display:flex;height:100vh}
#main{flex:1;display:flex;flex-direction:column;min-width:0}
header{padding:8px 12px;border-bottom:1px solid var(--bd);display:flex;gap:14px;align-items:center;flex-wrap:wrap}
header h1{font-size:15px;margin:0}.tabs button{border:1px solid var(--bd);background:var(--card);color:var(--fg);padding:4px 12px;cursor:pointer}
.tabs button.on{background:var(--sel);color:#fff;border-color:var(--sel)}
.lg{display:flex;gap:10px;flex-wrap:wrap;color:var(--mut);font-size:12px}.lg i{display:inline-block;width:18px;height:3px;vertical-align:middle;margin-right:4px}
#view{flex:1;overflow:auto;position:relative}svg{display:block}
#side{width:370px;border-left:1px solid var(--bd);padding:12px;overflow:auto;background:var(--card)}
#side h3{margin:0 0 6px;font-size:13px}#side .k{color:var(--mut);font-size:11px;text-transform:uppercase;margin-top:10px}
.chip{display:inline-block;border:1px solid var(--bd);border-radius:10px;padding:0 7px;margin:2px 3px 0 0;cursor:pointer;font-size:12px}
.chip.on{background:var(--sel);color:#fff;border-color:var(--sel)}.chip.ac{border-color:var(--cor)}
pre{white-space:pre-wrap;word-break:break-word;background:var(--bg);border:1px solid var(--bd);padding:6px;font-size:11px;margin:4px 0}
.claim{cursor:pointer}.claim rect{fill:var(--card);stroke:var(--bd);stroke-width:1}.claim.sel rect{stroke:var(--sel);stroke-width:2.5}
.claim.dim{opacity:.3}.claim.hl rect{stroke:var(--sel);stroke-width:2.5}.claim text{fill:var(--fg);font-size:11px}
.claim .sub{fill:var(--mut);font-size:10px}.edge{cursor:pointer;fill:none}
.lane{fill:var(--mut);font-weight:600;font-size:12px}.rh{fill:var(--fg);font-size:12px;font-weight:600}.rs{fill:var(--mut);font-size:10px}
.sec{fill:var(--mut);font-size:10px;font-style:italic}
#gctl{padding:6px 12px;border-bottom:1px solid var(--bd);display:flex;gap:12px;flex-wrap:wrap;color:var(--mut)}
.gl{font-size:10px;fill:var(--fg);pointer-events:none}.hint{color:var(--mut);padding:12px}
</style></head><body>
<div id="main">
 <header><h1>__TITLE__</h1>
  <span class="tabs"><button id="t1" class="on">Timeline</button><button id="t2">Graph</button></span>
  <span class="lg" id="legend"></span><span class="lg" id="stats"></span></header>
 <div id="gctl" style="display:none"></div>
 <div id="view"></div>
</div>
<div id="side"><div class="hint">Click a claim box, a transition edge, or (Graph view) a node. Click an entity chip to highlight every claim that mentions it.</div></div>
<script>
const D = __DATA__;
const NS="http://www.w3.org/2000/svg";
const EC={UPDATES:"var(--upd)",CONTRADICTS:"var(--con)",CORRECTS:"var(--cor)",REVERTS:"var(--rev)",REVISES:"var(--mut)",SAME:"var(--bd)"};
const $=s=>document.querySelector(s);
const esc=s=>String(s==null?"":s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
function el(tag,attrs,parent,txt){const e=document.createElementNS(NS,tag);for(const k in (attrs||{}))e.setAttribute(k,attrs[k]);if(txt!=null)e.textContent=txt;if(parent)parent.appendChild(e);return e}
const claimById={};D.claims.forEach(c=>claimById[c.id]=c);
let selEntity=null, selClaim=null, showRipple=true;
const ripById={};D.ripple.forEach(r=>ripById[r.claim]=r);
$("#legend").innerHTML=[["UPDATES","STATE_UPDATE"],["CONTRADICTS","CONTRADICTION"],["CORRECTS","SOURCE_BACKED_CORRECTION"],["REVERTS","EDITORIAL_REVERT_NOISE"],["REVISES","refinement"]]
 .map(([e,s])=>`<span><i style="background:${EC[e]}"></i>${e} <small>(${s})</small></span>`).join("")+`<span><i style="background:var(--rip)"></i>ripple alert</span>`;
$("#stats").textContent=`${D.stats.nodes} nodes · ${D.stats.edges} edges · ${D.claims.length} claims · ${D.transitions.length} transitions`;

/* ---------------- timeline ---------------- */
function wrap(t,n){const w=t.split(/\s+/),L=[];let cur="";for(const x of w){if((cur+" "+x).trim().length>n){L.push(cur);cur=x}else cur=(cur+" "+x).trim()}if(cur)L.push(cur);return L}
function timeline(){
  const v=$("#view");v.innerHTML="";
  const BW=250,CW=320,PADX=30,topH=64;
  const docs=[...new Set(D.revisions.map(r=>r.doc))];
  const pos={};let y0=10,W=0,H=0;const svg=el("svg",{});
  docs.forEach(doc=>{
    const revs=D.revisions.filter(r=>r.doc===doc).sort((a,b)=>a.index-b.index);
    el("text",{x:PADX,y:y0+14,class:"lane"},svg,doc);
    let laneH=0;
    revs.forEach(r=>{
      const x=PADX+r.index*CW, g=el("g",{},svg);
      el("text",{x:x,y:y0+36,class:"rh"},g,`${r.rev_id}`);
      el("text",{x:x+(String(r.rev_id).length*8+8),y:y0+36,class:"rs"},g,`${r.tau_rev||""} ${r.author?("· "+r.author):""}`);
      if(r.comment)el("text",{x:x,y:y0+50,class:"rs"},g,"“"+r.comment.slice(0,44)+"”");
      let y=y0+topH, lastSec=null;
      D.claims.filter(c=>c.doc===doc&&c.rev_index===r.index).forEach(c=>{
        if(c.section!==lastSec){el("text",{x:x,y:y+9,class:"sec"},svg,"§ "+c.section);y+=14;lastSec=c.section}
        const lines=wrap(c.text,40).slice(0,4),h=18+lines.length*13+(c.kind!=="sentence"||c.tau_event?12:0);
        const gc=el("g",{class:"claim","data-id":c.id},svg);
        el("rect",{x:x,y:y,width:BW,height:h,rx:5},gc);
        if(c.kind!=="sentence")el("rect",{x:x,y:y,width:4,height:h,fill:c.kind==="infobox"?"#a855f7":"#0891b2"},gc);
        lines.forEach((l,i)=>el("text",{x:x+10,y:y+15+i*13},gc,l+(i===3&&wrap(c.text,40).length>4?"…":"")));
        const sub=[c.kind!=="sentence"?c.kind:"",c.tau_event?("event "+c.tau_event):"",c.mutability!=="slow"?c.mutability:""].filter(Boolean).join(" · ");
        if(sub)el("text",{x:x+10,y:y+h-5,class:"sub"},gc,sub);
        gc.addEventListener("click",()=>{selClaim=c.id;showClaim(c.id);paint()});
        pos[c.id]={x:x,y:y,h:h,g:gc,w:BW};
        y+=h+8;
      });
      laneH=Math.max(laneH,y-y0);W=Math.max(W,x+BW+PADX);
    });
    y0+=laneH+30;H=y0;
  });
  // transition edges
  const eg=el("g",{},svg);svg.insertBefore(eg,svg.firstChild);   // edges drawn underneath claim boxes
  D.transitions.forEach(t=>{
    if(!t.old||!t.new||!pos[t.old]||!pos[t.new])return;
    const name=t.edge||t.kind; if(t.kind==="SAME"&&pos[t.old].x===pos[t.new].x)return;
    const a=pos[t.old],b=pos[t.new],x1=a.x+a.w,y1=a.y+a.h/2,x2=b.x,y2=b.y+b.h/2,dx=Math.max(30,(x2-x1)/2);
    const col=EC[t.edge]||EC[t.kind]||EC.REVISES, strong=!!t.edge;
    const p=el("path",{d:`M${x1},${y1} C${x1+dx},${y1} ${x2-dx},${y2} ${x2},${y2}`,class:"edge",stroke:col,
      "stroke-width":strong?3:(t.kind==="SAME"?1:1.8),"stroke-opacity":t.kind==="SAME"?.35:.9,
      "stroke-dasharray":t.edge==="REVERTS"?"6 4":""},eg);
    el("title",{},p,`${name}${t.sem?" ("+t.sem+")":""}`);
    el("path",{d:p.getAttribute("d"),class:"edge",stroke:"transparent","stroke-width":12},eg)
      .addEventListener("click",()=>showEdge(t));
  });
  svg.setAttribute("width",W+PADX);svg.setAttribute("height",H+PADX);v.appendChild(svg);paint();
}
function paint(){
  document.querySelectorAll(".claim").forEach(g=>{
    const c=claimById[g.dataset.id],hit=selEntity&&c.entities.some(e=>e.key===selEntity);
    g.classList.toggle("sel",g.dataset.id===selClaim);g.classList.toggle("hl",!!hit);
    g.classList.toggle("dim",!!selEntity&&!hit);
    const r=ripById[c.id], rect=g.querySelector("rect");
    if(showRipple&&r){rect.setAttribute("stroke","var(--rip)");rect.setAttribute("stroke-dasharray","5 3");rect.setAttribute("stroke-width","2.5")}
    else{rect.removeAttribute("stroke-dasharray");if(!g.classList.contains("sel")&&!hit){rect.setAttribute("stroke","var(--bd)");rect.setAttribute("stroke-width","1")}else{rect.removeAttribute("stroke");rect.removeAttribute("stroke-width")}}
  });
}

/* ---------------- side panel ---------------- */
function chips(c){return (c.entities.length?c.entities.map(e=>`<span class="chip ${selEntity===e.key?"on":""}" data-ent="${esc(e.key)}" title="${e.linked?"linked (wikilink)":"unlinked"}">${esc(e.name)}${e.linked?"":" ?"}</span>`).join(""):"<i>none</i>")}
function bindChips(){document.querySelectorAll("#side [data-ent]").forEach(s=>s.onclick=()=>{selEntity=selEntity===s.dataset.ent?null:s.dataset.ent;
  if(selClaim&&claimById[selClaim])showClaim(selClaim);paint();if(D._g)graphPaint()})}
function showClaim(id){
  const c=claimById[id],ts=D.transitions.filter(t=>t.old===id||t.new===id),r=ripById[id];
  $("#side").innerHTML=`<h3>Claim <small>${esc(c.kind)}</small></h3><div>${esc(c.text)}</div>
  <div class="k">Document / revision / section</div>${esc(c.doc)} · ${esc(c.rev_id)} · ${esc(c.section)}
  <div class="k">Time axes</div>tau_rev = ${esc(c.tau_rev||"?")} · tau_event = ${c.tau_event==null?"?":c.tau_event} · mutability = ${esc(c.mutability)}
  <div class="k">Atomic fact (S · attribute · O)</div>${esc(c.subject||"—")} · ${esc(c.attribute||"—")} · ${esc(c.object||"—")}
  <div class="k">Entities (click to highlight)</div>${chips(c)}
  <div class="k">Citations</div>${c.citations.length?c.citations.map(x=>`<span class="chip ${x.academic?"ac":""}">${esc(x.key)}${x.academic?" · academic":""}</span>`).join(""):"<i>none</i>"}
  <div class="k">Quantities</div>${c.quantities.length?esc(c.quantities.join(", ")):"<i>none</i>"}
  <div class="k">Evidence span (raw wikitext)</div><pre>${esc(c.span)}</pre>
  ${r?`<div class="k">Ripple alert</div>hop ${r.hop} · risk ${r.risk}<br>${esc(r.reason)}<br>via ${esc(r.via.join(" → "))}<br><small>caused by ${esc(r.cause)}</small>`:""}
  <div class="k">Transitions</div>${ts.length?ts.map((t,i)=>`<div><a href="#" data-t="${D.transitions.indexOf(t)}">${esc(t.kind)}${t.edge?" · "+t.edge:""}</a></div>`).join(""):"<i>none (stable claim)</i>"}`;
  bindChips();document.querySelectorAll("#side [data-t]").forEach(a=>a.onclick=e=>{e.preventDefault();showEdge(D.transitions[a.dataset.t])});
}
function showEdge(t){
  const o=t.old?claimById[t.old]:null,n=t.new?claimById[t.new]:null,f=t.features||{};
  $("#side").innerHTML=`<h3>${esc(t.edge||t.kind)} <small>${esc(t.sem||"no semantic class (refinement / structural)")}</small></h3>
  <div>confidence ${t.confidence}</div>
  ${o?`<div class="k">Old · ${esc(o.rev_id)} · ${esc(o.tau_rev||"")}</div><pre>${esc(o.text)}</pre>`:""}
  ${n?`<div class="k">New · ${esc(n.rev_id)} · ${esc(n.tau_rev||"")}</div><pre>${esc(n.text)}</pre>`:""}
  <div class="k">Why (features used by the classifier)</div><pre>${esc(JSON.stringify(f,null,1))}</pre>
  ${n&&o?`<div class="k">Citations</div>+ ${esc((f.cites_added||[]).join(", ")||"none")}<br>− ${esc((f.cites_removed||[]).join(", ")||"none")}`:""}`;
}

/* ---------------- graph view ---------------- */
const TC={Document:"#78716c",Revision:"#a8a29e",Section:"#0891b2",Claim:"#2563eb",Span:"#cbd5e1",Entity:"#ea580c",Citation:"#16a34a"};
const TR={Document:9,Revision:6,Section:6,Claim:7,Span:4,Entity:8,Citation:7};
function graph(){
  const v=$("#view");v.innerHTML="";const ctl=$("#gctl");ctl.style.display="flex";
  const types=Object.keys(TC),vis=D._vis||(D._vis=Object.fromEntries(types.map(t=>[t,t!=="Span"])));
  ctl.innerHTML=types.map(t=>`<label><input type="checkbox" data-ty="${t}" ${vis[t]?"checked":""}> <span style="color:${TC[t]}">●</span> ${t}</label>`).join("")+
    `<label><input type="checkbox" id="same" ${D._same?"checked":""}> SAME edges</label>`;
  ctl.querySelectorAll("[data-ty]").forEach(i=>i.onchange=()=>{vis[i.dataset.ty]=i.checked;graph()});$("#same").onchange=e=>{D._same=e.target.checked;graph()};
  const W=Math.max(900,v.clientWidth-10),H=Math.max(600,v.clientHeight-10);
  const nodes=D.nodes.filter(n=>vis[n.type]),idx={};nodes.forEach((n,i)=>{idx[n.id]=i;n.x=n.x??(W/2+(Math.random()-.5)*W*.6);n.y=n.y??(H/2+(Math.random()-.5)*H*.6);n.vx=0;n.vy=0});
  const seen={},pri=e=>e.sem||["UPDATES","CONTRADICTS","CORRECTS","REVERTS"].includes(e.rel)?3:e.rel==="REVISES"?2:1;
  D.edges.forEach(e=>{if(!(e.s in idx&&e.t in idx))return;if(e.rel==="SAME"&&!D._same)return;const k=e.s+"|"+e.t;if(!seen[k]||pri(e)>pri(seen[k]))seen[k]=e});
  const edges=Object.values(seen);
  const svg=el("svg",{width:W,height:H});v.appendChild(svg);
  const eg=el("g",{},svg),ng=el("g",{},svg),lines=edges.map(e=>{const c=EC[e.rel]||"var(--bd)";
    const l=el("line",{stroke:c,"stroke-width":EC[e.rel]&&e.rel!=="SAME"&&e.rel!=="REVISES"?2.5:1,"stroke-opacity":.7},eg);el("title",{},l,e.rel);return l});
  const els=nodes.map(n=>{const g=el("g",{style:"cursor:pointer"},ng),c=el("circle",{r:TR[n.type],fill:TC[n.type]||"#999",stroke:"var(--bg)","stroke-width":1.5},g);
    el("title",{},g,n.type+": "+n.full);if(n.type!=="Span")el("text",{class:"gl",dx:TR[n.type]+3,dy:3},g,n.label.slice(0,n.type==="Claim"?30:24));
    g.addEventListener("click",()=>{if(n.type==="Claim"&&claimById[n.id]){selClaim=n.id;showClaim(n.id)}else $("#side").innerHTML=`<h3>${esc(n.type)}</h3><pre>${esc(n.full)}</pre><div class="k">id</div><pre>${esc(n.id)}</pre>`;graphPaint()});
    let drag=false;g.addEventListener("mousedown",e=>{drag=true;e.preventDefault()});
    window.addEventListener("mousemove",e=>{if(!drag)return;const r=svg.getBoundingClientRect();n.x=e.clientX-r.left;n.y=e.clientY-r.top;n.vx=n.vy=0;alpha=Math.max(alpha,.3);tick()});
    window.addEventListener("mouseup",()=>drag=false);return g});
  D._g={nodes,els};let alpha=1,raf=null;
  function step(){
    for(let i=0;i<nodes.length;i++){const a=nodes[i];for(let j=i+1;j<nodes.length;j++){const b=nodes[j];let dx=a.x-b.x,dy=a.y-b.y,d2=dx*dx+dy*dy+.01;if(d2>90000)continue;const f=420/d2;dx*=f;dy*=f;a.vx+=dx;a.vy+=dy;b.vx-=dx;b.vy-=dy}}
    edges.forEach(e=>{const a=nodes[idx[e.s]],b=nodes[idx[e.t]];let dx=b.x-a.x,dy=b.y-a.y,d=Math.sqrt(dx*dx+dy*dy)||1,k=(d-60)*.02;dx=dx/d*k;dy=dy/d*k;a.vx+=dx;a.vy+=dy;b.vx-=dx;b.vy-=dy});
    nodes.forEach(n=>{n.vx+=(W/2-n.x)*.004;n.vy+=(H/2-n.y)*.004;n.x+=n.vx*alpha;n.y+=n.vy*alpha;n.vx*=.6;n.vy*=.6;n.x=Math.min(W-10,Math.max(10,n.x));n.y=Math.min(H-10,Math.max(10,n.y))});
    alpha*=.985}
  function tick(){edges.forEach((e,i)=>{const a=nodes[idx[e.s]],b=nodes[idx[e.t]];lines[i].setAttribute("x1",a.x);lines[i].setAttribute("y1",a.y);lines[i].setAttribute("x2",b.x);lines[i].setAttribute("y2",b.y)});
    nodes.forEach((n,i)=>els[i].setAttribute("transform",`translate(${n.x},${n.y})`))}
  (function loop(){step();tick();if(alpha>.02)raf=requestAnimationFrame(loop)})();graphPaint();
}
function graphPaint(){if(!D._g)return;D._g.nodes.forEach((n,i)=>{const g=D._g.els[i],c=g.querySelector("circle");
  const hit=selEntity&&(n.id==="ent:"+selEntity||(claimById[n.id]&&claimById[n.id].entities.some(e=>e.key===selEntity)));
  g.style.opacity=selEntity&&!hit?.25:1;c.setAttribute("stroke",n.id===selClaim?"var(--sel)":(ripById[n.id]&&showRipple?"var(--rip)":"var(--bg)"));c.setAttribute("stroke-width",n.id===selClaim||ripById[n.id]?3:1.5)})}

$("#t1").onclick=()=>{$("#t1").classList.add("on");$("#t2").classList.remove("on");$("#gctl").style.display="none";D._g=null;timeline()};
$("#t2").onclick=()=>{$("#t2").classList.add("on");$("#t1").classList.remove("on");graph()};
timeline();
</script></body></html>
"""

if __name__ == "__main__":
    sys.exit(main())
