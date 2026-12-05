"""Public discovery page for retained evidence and paper MCP releases."""


def page():
    return """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Search AI Post Transformers</title><style>
*{box-sizing:border-box}body{font:16px/1.6 system-ui,sans-serif;background:#141414;color:#eee;margin:0}
main{max-width:960px;margin:auto;padding:2rem 1.2rem}a{color:#ff6570}h1{font-size:2rem}
form{display:flex;gap:.6rem;margin:1.5rem 0}input{flex:1;min-width:0;font:inherit;padding:.7rem}
button{font:inherit;padding:.7rem;background:#e50914;color:white;border:0;border-radius:5px;cursor:pointer}
article{border:1px solid #444;border-radius:8px;padding:1rem;margin:1rem 0;overflow-wrap:anywhere}
.muted{color:#aaa}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:inherit}summary{cursor:pointer}
code{overflow-wrap:anywhere}select{font:inherit}h2{margin-top:2rem}
</style></head><body><main><a href="/">← Episodes</a><h1>Search the podcast library</h1>
<p>Find papers, published discussions and editorial reviews already collected by AI Post Transformers.
Results identify their source and any missing full text.</p><p id="coverage" class="muted">Loading coverage…</p>
<form id="search"><input id="q" type="search" required aria-label="Search the podcast library"
placeholder="Try linear attention or an exact paper title"><button>Search</button></form>
<p id="state" role="status"></p><div id="results"></div>
<h2>Connect to paper tools</h2><p>Use <code>https://podcast.do-not-panic.com/aipt/mcp</code>
to search from an MCP client. Select a paper's endpoint below for its own evidence and verified capabilities.
Knowledge-only servers search and read material; executable tools are labeled separately.</p>
<p><a href="/aipt/catalog.json">Machine-readable catalog</a></p><div id="catalog"></div><button id="more-papers" hidden>More papers</button>
</main><script>
const node=(tag,text)=>{const e=document.createElement(tag);e.textContent=text;return e};
const link=(text,url)=>{const a=node('a',text);if(/^https:\\/\\//.test(url))a.href=url;return a};
fetch('/aipt/api/status').then(r=>r.json()).then(s=>{
 document.querySelector('#coverage').textContent=`${s.coverage.papers} papers; ${s.coverage.papers_with_full_text} with reusable source text. Corpus revision ${s.corpus_revision}.`;
}).catch(()=>{document.querySelector('#coverage').textContent='Coverage is temporarily unavailable.'});
document.querySelector('#search').addEventListener('submit',async e=>{
 e.preventDefault();const root=document.querySelector('#results');root.replaceChildren();
 const state=document.querySelector('#state');state.textContent='Searching…';
 try{const s=await fetch('/aipt/api/search?'+new URLSearchParams({query:document.querySelector('#q').value})).then(r=>r.json());
 if(s.errors?.length)throw Error(s.errors[0].message||'Search unavailable');
 state.textContent=s.results.length?`${s.results.length} passages. Sources and generated discussion are labeled separately.`:'Not found in the harvested corpus. Other literature may contain an answer.';
 for(const hit of s.results){const card=node('article','');card.append(node('p',hit.kind),link(hit.title,hit.source_url),node('pre',hit.excerpt));
 card.append(node('p',`Version: ${hit.version}; page: ${hit.locator.page??'unavailable'}; section: ${hit.locator.section}`));
 const details=node('details','');details.append(node('summary','Read this passage'));const body=node('pre','');details.append(body);
 details.addEventListener('toggle',async()=>{if(!details.open||body.textContent)return;const r=await fetch('/aipt/api/read?'+new URLSearchParams({document_id:hit.document_id,section:hit.locator.section})).then(r=>r.json());body.textContent=r.results?.map(p=>p.text).join('\\n')||'Passage unavailable.'});card.append(details);
 for(const ep of hit.episodes)card.append(link(ep.title,ep.url));root.append(card)}
 }catch(err){state.textContent=err.message}
});
let catalogOffset=0;
async function loadCatalog(){
 const params=new URLSearchParams({offset:catalogOffset});const selected=new URLSearchParams(location.search).get('paper');if(selected)params.set('paper',selected);
 try{const s=await fetch('/aipt/catalog.json?'+params).then(r=>r.json());const root=document.querySelector('#catalog');
 for(const r of s.releases){const d=node('details','');d.append(node('summary',`${r.title||r.paper_key} — ${r.capability} (${r.status})`));
 d.append(node('p',r.limitations||''),node('code',r.endpoint||'Endpoint not yet live.'));
 if(r.package_url)d.append(node('p',''),link('Download server package',r.package_url));root.append(d)}
 catalogOffset=s.next_offset;document.querySelector('#more-papers').hidden=catalogOffset==null;
 }catch(err){document.querySelector('#catalog').append(node('p','Paper catalog is temporarily unavailable.'))}
}
document.querySelector('#more-papers').addEventListener('click',loadCatalog);loadCatalog();
</script></body></html>"""
