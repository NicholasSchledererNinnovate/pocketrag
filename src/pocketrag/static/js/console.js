// The request console: streams /trace and shows each phase with its timing.
{
const $=id=>document.getElementById(id);
const ZC={client:'var(--client)',app:'var(--app)',index:'var(--index)',model:'var(--model)'};
const NAMES={received:'Request received',embed_query:'Embed the question',dense_search:'Vector search',keyword_search:'Keyword search (BM25)',fusion:'Fuse results',prompt:'Build the prompt',generate:'Generate',first_token:'First token'};
const EX=['How do I return a 404 with a custom message?','UploadFile vs bytes for uploads?','How do I deploy to AWS Lambda?'];
let phases=[],t0=0,answer='',srcs=[];

function el(tag,props,kids){const e=document.createElement(tag);Object.assign(e,props||{});(kids||[]).forEach(k=>e.append(k));return e}
EX.forEach(x=>{const b=el('button',{type:'button',className:'ex',textContent:x});b.addEventListener('click',()=>{$('q').value=x;run()});$('examples').append(b)});

async function status(){
  try{const i=await (await fetch('/info')).json();$('meta').textContent=i.chat_model+' · '+i.embedder+' · v'+i.version}catch(e){$('meta').textContent='server unreachable'}
  try{const r=await fetch('/ready');const ok=r.ok;$('dot').className='dot '+(ok?'ok':'bad');
    const d=await r.json();const b=ok?d:d.detail;$('ready').textContent=ok?'ready · '+b.chunks+' chunks':'not ready · '+(b&&b.ollama==='unreachable'?'model server unreachable':'index empty')}
  catch(e){$('dot').className='dot bad';$('ready').textContent='unreachable'}
}

function resetMap(){document.querySelectorAll('.ph').forEach(p=>{p.classList.remove('done','now');const s=p.querySelector('span');if(s)s.textContent=''});document.querySelectorAll('.zone').forEach(z=>z.classList.remove('live'))}
function mark(phase,where,ms){
  document.querySelectorAll('.ph.now').forEach(p=>{p.classList.remove('now');p.classList.add('done')});
  document.querySelectorAll('.zone').forEach(z=>z.classList.remove('live'));
  const z=$('z-'+where);if(z)z.classList.add('live');
  document.querySelectorAll('[data-p="'+phase+'"]').forEach(p=>{p.classList.add('now');const s=p.querySelector('span');if(s&&ms!=null)s.textContent=ms+' ms'});
}

function resultList(rs){
  const ol=el('ol');
  rs.forEach(r=>{
    const extra=(r.dense_rank!==undefined)?' · vector #'+(r.dense_rank??'–')+', keyword #'+(r.keyword_rank??'–'):'';
    ol.append(el('li',{},[el('span',{textContent:r.source+' › '+r.section}),el('small',{textContent:'  score '+r.score+extra})]));
  });
  return ol;
}
function addPhase(d){
  phases.push(d);
  const where=d.where||'app';
  const det=el('details');det.style.setProperty('--c',ZC[where]);
  const sum=el('summary',{},[el('span',{className:'chip'}),el('span',{textContent:NAMES[d.phase]||d.phase}),el('span',{className:'ms',textContent:(d.ms??0)+' ms'})]);
  const bar=el('span',{className:'bar'},[el('i')]);sum.append(bar);det.append(sum);
  const body=[];
  if(d.results)body.push(resultList(d.results));
  if(d.model)body.push(el('p',{textContent:'model: '+d.model+(d.dims?' · '+d.dims+' dimensions':'')}));
  if(d.messages)body.push(el('p',{textContent:d.chars+' characters, about '+d.approx_tokens+' tokens'}),el('pre',{textContent:d.messages.map(m=>'### '+m.role+'\n'+m.content).join('\n\n')}));
  if(d.question)body.push(el('p',{textContent:d.question}));
  body.forEach(b=>det.append(b));
  if(!body.length)det.querySelector('summary').style.cursor='default';
  $('tl').append(det);
  mark(d.phase,where,d.ms);
  scaleBars();
}
function scaleBars(){
  const max=Math.max(1,...phases.map(p=>p.ms||0));
  [...$('tl').querySelectorAll('details')].forEach((det,i)=>{const p=phases[i];det.querySelector('.bar i').style.width=Math.max(1,(p.ms||0)/max*100)+'%'});
}
function renderAnswer(final){
  const box=$('answer');box.className='';box.textContent='';
  answer.split(/(\[\d+\])/).forEach(part=>{
    const m=part.match(/^\[(\d+)\]$/);
    if(m&&final){const c=el('span',{className:'cite',textContent:m[1],tabIndex:0});c.addEventListener('click',()=>focusSrc(+m[1]));box.append(c)}
    else box.append(document.createTextNode(part));
  });
}
function focusSrc(n){document.querySelectorAll('.src').forEach(s=>s.classList.toggle('hit',s.dataset.n==n));const s=document.querySelector('.src[data-n="'+n+'"]');if(s)s.scrollIntoView({block:'nearest'})}
function renderSources(list,cited){
  $('sources').textContent='';
  list.forEach(s=>{const d=el('div',{className:'src'+(cited.includes(s.n)?' hit':'')},[el('b',{textContent:'['+s.n+'] '+s.source+' › '+s.section}),el('div',{textContent:s.text.slice(0,400)+(s.text.length>400?'…':'')})]);d.dataset.n=s.n;$('sources').append(d)});
}
function stat(label,val){return el('span',{},[el('strong',{textContent:val}),document.createTextNode(label)])}

function handle(ev,d){
  if(ev==='phase'){
    if(d.phase==='first_token'){mark('first_token','model',d.ms);phases.push(d);const det=el('details');det.style.setProperty('--c',ZC.model);det.append(el('summary',{},[el('span',{className:'chip'}),el('span',{textContent:'First token (time to first token)'}),el('span',{className:'ms',textContent:d.ms+' ms'}),el('span',{className:'bar'},[el('i')])]));$('tl').append(det);scaleBars();return}
    addPhase(d);
  }else if(ev==='token'){answer+=d.text;renderAnswer(false)}
  else if(ev==='done'){
    const gen=phases.find(p=>p.phase==='generate');if(gen){gen.ms=d.generate_ms;const gs=document.querySelector('[data-p="generate"] span');if(gs)gs.textContent=d.generate_ms+' ms';const i=phases.indexOf(gen);$('tl').querySelectorAll('details')[i].querySelector('.ms').textContent=d.generate_ms+' ms'}
    scaleBars();mark('done','client',null);
    document.querySelectorAll('.ph.now').forEach(p=>{p.classList.remove('now');p.classList.add('done')});
    $('z-client').classList.add('live');
    answer=d.answer;renderAnswer(true);renderSources(d.sources,d.citations);
    const st=$('stats');st.textContent='';
    st.append(stat('total',(d.total_ms/1000).toFixed(2)+' s'),stat('to first token',d.ttft_ms!=null?(d.ttft_ms/1000).toFixed(2)+' s':'–'),stat('stream pieces/s',d.pieces_per_s??'–'),stat('cited',d.citations.length?d.citations.join(', '):'none'));
  }else if(ev==='error'){const p=el('p',{className:'err',textContent:'Failed during '+(NAMES[d.phase]||d.phase)+': '+d.error});$('tl').append(p);mark(d.phase,'model',null)}
}

async function run(){
  const q=$('q').value.trim();if(!q)return;
  $('go').disabled=true;phases=[];answer='';$('tl').textContent='';$('sources').textContent='';$('stats').textContent='';
  $('answer').className='empty';$('answer').textContent='Waiting for the first token…';resetMap();mark('received','client',0);
  try{
    const r=await fetch('/trace',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({question:q,mode:$('mode').value,k:+$('k').value||5})});
    if(!r.ok){handle('error',{phase:'received',error:'HTTP '+r.status});return}
    const rd=r.body.getReader(),dec=new TextDecoder();let buf='';
    for(;;){
      const {value,done}=await rd.read();if(done)break;
      buf+=dec.decode(value,{stream:true});
      let i;while((i=buf.indexOf('\n\n'))>=0){
        const raw=buf.slice(0,i);buf=buf.slice(i+2);
        let ev='message',data='';raw.split('\n').forEach(l=>{if(l.startsWith('event: '))ev=l.slice(7);else if(l.startsWith('data: '))data+=l.slice(6)});
        if(data)handle(ev,JSON.parse(data));
      }
    }
  }catch(e){handle('error',{phase:'received',error:String(e)})}
  finally{$('go').disabled=false}
}
$('f').addEventListener('submit',e=>{e.preventDefault();run()});
status();setInterval(status,15000);
}
