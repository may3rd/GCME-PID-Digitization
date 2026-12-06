// combined_view.js - viewer for build_combined_html.py (expects const G = {sheets,nodes,edges,links,mlinks,sources,counts})
const $=id=>document.getElementById(id);
const SH=Object.keys(G.sheets);
$('t').textContent='Combined connectivity – '+SH.join(' / ');
$('d').textContent=SH.map(k=>`${G.sheets[k].meta.DrawingNumber||k} Rev ${G.sheets[k].meta.RevisionNumber||'?'}`).join(' · ');
$('m').innerHTML=(G.sheets[SH[0]].meta.EnterpriseName||'')+'<br>'+G.sources.map(s=>`${s.role} md5 <code>${s.md5}</code>`).join('<br>');
const FLUID={F:'#e0531f',VG:'#7d8b99',CUL:'#1f6fd1',PL:'#0f9488',PWD:'#5aa9c9',NAS:'#8a4fc4',S12:'#c79a00'};
const fcol=f=>FLUID[f]||'#9aa7b3';
const MLK={tag_to_body:{lab:'Tag → body (model tag_to_body; not a pipe or signal)',col:'#7b3fbf',btn:'bTagBody'},annotates:{lab:'Annotation (model annotates; not a pipe or signal)',col:'#b0399b',btn:'bAnnot'}};
const N=Object.fromEntries(G.nodes.map(n=>[n.id,n]));
const ok=(s,t)=>s&&t&&N[s]&&N[t];
const els=[...SH.map(k=>({data:{id:'SHEET_'+k,lab:'Sheet '+k,col:G.sheets[k].color},classes:'sheet'})),
 ...G.nodes.map(n=>({data:{...n,lab:n.label},classes:n.kind+(n.hold?' held':'')+(n.terminal?' terminal':'')})),
 ...G.edges.filter(e=>ok(e.s,e.t)).map((e,i)=>({data:{id:'e'+i,source:e.s,target:e.t,...e,col:fcol(e.fluid)},classes:e.kind})),
 ...G.links.filter(l=>ok(l.s,l.t)).map((l,i)=>({data:{id:'x'+i,source:l.s,target:l.t,...l},classes:l.kind+' xl'})),
 ...G.mlinks.filter(l=>ok(l.s,l.t)).map((l,i)=>({data:{id:'m'+i,source:l.s,target:l.t,...l,col:MLK[l.kind].col},classes:'mlink '+l.kind}))];
const css=v=>getComputedStyle(document.documentElement).getPropertyValue(v).trim();
function style(){return[
 {selector:'node',style:{'label':'data(lab)','font-family':'Barlow, sans-serif','font-size':10,'color':css('--ink'),'text-valign':'bottom','text-margin-y':3,'background-color':css('--panel'),'border-width':1.5,'border-color':css('--ink'),'width':16,'height':16}},
 {selector:'.sheet',style:{'shape':'round-rectangle','background-opacity':.04,'border-color':'data(col)','border-width':3,'text-valign':'top','font-size':22,'font-weight':600,'color':'data(col)','padding':30}},
 {selector:'.equip',style:{'shape':'round-rectangle','width':110,'height':40,'text-valign':'center','text-margin-y':0,'font-weight':600,'border-width':2.5}},
 {selector:'.valve',style:{'shape':'diamond','width':14,'height':14}},
 {selector:'.cv',style:{'shape':'diamond','width':22,'height':22,'border-color':css('--accent')}},
 {selector:'.check',style:{'shape':'triangle','width':14,'height':14}},
 {selector:'.psv',style:{'shape':'octagon','width':28,'height':28,'border-color':css('--safety')}},
 {selector:'.blind',style:{'shape':'rectangle','width':5,'height':16,'background-color':css('--ink')}},
 {selector:'.tee',style:{'width':6,'height':6,'background-color':css('--ink'),'border-width':0,'label':''}},
 {selector:'.opc_in,.opc_out,.sopc',style:{'shape':'tag','width':70,'height':18,'font-size':8,'text-valign':'center','text-margin-y':0,'background-color':css('--grid')}},
 {selector:'.inst,.sensor',style:{'shape':'ellipse','width':38,'height':20,'text-valign':'center','text-margin-y':0,'font-size':9,'border-color':css('--mute')}},
 {selector:'.open',style:{'width':5,'height':5,'border-color':css('--amber')}},
 {selector:'.mref',style:{'shape':'round-tag','width':12,'height':12,'border-color':'#7b3fbf','border-style':'dotted'}},
 {selector:'.terminal',style:{'border-color':css('--amber'),'border-width':2.5}},
 {selector:'.held',style:{'border-style':'dashed'}},
 {selector:'edge',style:{'width':1.6,'curve-style':'bezier','line-color':'data(col)','target-arrow-color':'data(col)'}},
 {selector:'edge[?flow]',style:{'target-arrow-shape':'triangle','arrow-scale':.8}},
 {selector:'edge[?hold]',style:{'underlay-color':css('--amber'),'underlay-opacity':.35,'underlay-padding':3}},
 {selector:'edge.tap',style:{'line-style':'dotted','width':1.2}},
 {selector:'edge.sense,edge.signal',style:{'line-color':css('--mute'),'line-style':'dashed','line-dash-pattern':[4,3],'width':1}},
 {selector:'edge.xl',style:{'width':3,'line-color':css('--accent'),'curve-style':'unbundled-bezier','line-style':'solid'}},
 {selector:'edge.xsignal',style:{'line-style':'dashed'}},
 {selector:'edge.mlink',style:{'width':1,'line-color':'data(col)','line-style':'dotted','line-dash-pattern':[1,3],'target-arrow-shape':'none','curve-style':'straight'}},
 {selector:'.faded',style:{'opacity':.12}},{selector:'.hl',style:{'opacity':1}},
 {selector:':selected',style:{'overlay-color':css('--accent'),'overlay-opacity':.25}}];}
const cy=cytoscape({container:$('cy'),elements:els,style:style(),wheelSensitivity:.25,minZoom:.05,maxZoom:4,
 layout:{name:'cose',animate:false,randomize:false,nodeRepulsion:()=>6000,idealEdgeLength:()=>30,numIter:1500,padding:20}});
const P=$('p');
const esc=s=>String(s??'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const row=(k,v)=>v?`<tr><td>${k}</td><td>${esc(v)}</td></tr>`:'';
function clear(){cy.elements().removeClass('faded hl')}
function focus(s){cy.elements().addClass('faded');s.removeClass('faded').addClass('hl')}
let sel=null;
function show(e){const d=e.data();sel=e.isNode()?e:null;$('bTrace').disabled=!sel;let h=`<h2>${esc(d.lab||d.line||d.id)}</h2><table>`;
 for(const k of ['kind','cls','sheet','line','size','fluid','pclass','seg','desc','ref','result','mid'])h+=row(k,d[k]);
 h+=row('Hold',d.hold?'HOLD':'')+row('Source',N[d.source]?.label||d.source)+row('Target',N[d.target]?.label||d.target)+'</table>';
 for(const s of [...(d.notes||[]),...(d.holds||[])])h+=`<div class="note">${esc(s)}</div>`;
 h+='<p><a href="#" id="back">Back to summary</a></p>';P.innerHTML=h;$('back').onclick=ev=>{ev.preventDefault();clear();summary()}}
function summary(){const c=G.counts;let h='<h2>Source files</h2><table>'+G.sources.map(s=>`<tr><td>${esc(s.role)}</td><td><code>${s.md5}</code><br><span class="note">${esc(s.file)}</span></td></tr>`).join('')+'</table>';
 h+=`<h2>Counts</h2><table>${row('Nodes',String(c.nodes))}${row('Edges',String(c.edges))}${row('Sheet links',String(c.links))}${Object.entries(c.model_links).map(([k,v])=>row(k,String(v))).join('')}${row('Unmatched terminals',String(c.terminals))}</table>`;
 h+='<h2>Sheet links</h2>'+G.links.map((l,i)=>`<div class="item" data-x="${i}"><b>${l.ok?'':'⚠ '}${esc(l.kind)}</b> ${esc(l.line)}${l.hold?' <span class="flag">HOLD</span>':''}</div>`).join('');
 h+=`<h2>Legend</h2><div class="legend">${SH.map(k=>`<span class="sw" style="border-color:${G.sheets[k].color}"></span><span>Sheet ${k} frame</span>`).join('')}<span class="sw" style="border-color:#9aa7b3"></span><span>Pipe (fluid colour)</span><span class="sw" style="border-top:2px dashed #9aa7b3"></span><span>Signal / measuring line</span><span class="sw" style="border-top:2px dotted #9aa7b3"></span><span>Tap / nozzle</span><span class="sw" style="border-color:${css('--accent')}"></span><span>Sheet link (off-page match)</span>${Object.values(MLK).map(v=>`<span class="sw" style="border-top:2px dotted ${v.col}"></span><span>${esc(v.lab)}</span>`).join('')}</div>`;
 for(const k of SH)if(G.sheets[k].notes.length)h+=`<h2>Notes ${k}</h2>`+G.sheets[k].notes.map(s=>`<div class="note">${esc(s)}</div>`).join('');
 P.innerHTML=h;P.querySelectorAll('.item').forEach(x=>x.onclick=()=>{const e=cy.getElementById('x'+x.dataset.x);if(e.length){focus(e.union(e.connectedNodes()));show(e)}})}
function trace(start){let seen=start,q=[start];while(q.length){const n=q.shift();n.connectedEdges('.process,.tap,.xlink').forEach(e=>{seen=seen.union(e);const o=e.source().same(n)?e.target():e.source();if(!seen.contains(o)){seen=seen.union(o);if(!o.is('.equip'))q.push(o)}})}return seen}
cy.on('tap','node,edge',ev=>show(ev.target));
cy.on('tap',ev=>{if(ev.target===cy){clear();summary()}});
$('bTrace').onclick=()=>sel&&focus(trace(sel));
$('bClr').onclick=()=>clear();
const press=b=>{const on=b.getAttribute('aria-pressed')!=='true';b.setAttribute('aria-pressed',on);return on};
$('bSafe').onclick=function(){clear();if(press(this)){const s=cy.nodes('.psv,.cv,.check,.blind');focus(s.union(s.connectedEdges()))}};
const tog=(btn,sel)=>$(btn).onclick=function(){cy.$(sel).style('display',press(this)?'element':'none')};
tog('bInst','.inst,.sensor,.sopc,edge.sense,edge.signal');
tog('bTagBody','edge.tag_to_body');tog('bAnnot','edge.annotates');
$('bTees').onclick=function(){const on=press(this);cy.nodes('.tee').style({'width':on?6:2,'height':on?6:2})};
$('bHold').onclick=function(){clear();if(press(this))focus(cy.$('edge[?hold],node.held').union(cy.$('edge[?hold]').connectedNodes()))};
$('bLinks').onclick=function(){clear();if(press(this)){const x=cy.edges('.xl');focus(x.union(x.connectedNodes()))}};
$('q').addEventListener('keydown',e=>{if(e.key!=='Enter')return;const v=e.target.value.trim().toUpperCase();const n=G.nodes.find(n=>(n.label||'').toUpperCase().includes(v));if(n){const x=cy.getElementById(n.id);cy.animate({center:{eles:x},zoom:1.5});show(x)}});
summary();
