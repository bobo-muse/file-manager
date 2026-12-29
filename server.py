#!/usr/bin/env python3
"""Local file manager + lightweight webdev editor. Stdlib only.

Browse/edit files under a root dir: tabs, line numbers, syntax highlight,
find, quick-open (Ctrl+P), search-in-files, HTML/Markdown/image preview
with live reload on save. Binds 127.0.0.1 only; expose via a tunnel if
needed. Optional Basic Auth via FM_USER/FM_PASSWORD env.
Usage: server.py [root] [port]
"""
import base64
import hmac
import json
import mimetypes
import os
import re
import shutil
import subprocess
import threading
import uuid
import sys
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else "~/workspace").expanduser().resolve()
PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8765
MAX_EDIT = 2 * 1024 * 1024
MAX_UPLOAD = 50 * 1024 * 1024
AUTH_USER = os.environ.get("FM_USER", "admin")
HOME_HOSTS = {h.strip() for h in os.environ.get("FM_HOME_HOSTS", "").split(",") if h.strip()}
AUTH_PASSWORD = os.environ.get("FM_PASSWORD", "")
SKIP_DIRS = {".git", "node_modules", ".cache", ".npm", "__pycache__",
             ".venv", "venv", "dist", "build", ".next", "target"}
DEFAULT_EXCLUDES = sorted(SKIP_DIRS | {
    ".local", ".bun", ".opencode", ".codex", ".pi", "agents",
    "downloaded_files"})

PAGE = r"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>文件管理 · WebDev</title>
<style>
:root{--bg:#f5f5f5;--surface:#fff;--panel:#fafafa;--muted:#737373;--text:#171717;
--border:#e2e2e2;--accent:#171717;--code:#fff;--sel:#ececec;--hover:#f0f0f0;--mark:#fde68a}
@media(prefers-color-scheme:dark){:root{--bg:#0a0a0a;--surface:#141414;--panel:#101010;
--muted:#a3a3a3;--text:#fafafa;--border:#262626;--accent:#fafafa;--code:#0d0d0d;
--sel:#262626;--hover:#1c1c1c;--mark:#854d0e}}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;overflow:hidden;font:14px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;
background:var(--bg);color:var(--text)}
#app{height:100dvh;display:flex;flex-direction:column}
header{flex:0 0 auto;display:flex;gap:6px;align-items:center;padding:7px 10px;
border-bottom:1px solid var(--border);background:var(--surface);z-index:6}
header b{font-size:15px;margin-right:2px;white-space:nowrap}
header .spacer{flex:1}
button{font:inherit;font-size:13px;padding:4px 10px;border:1px solid var(--border);
border-radius:6px;background:var(--surface);color:var(--text);cursor:pointer;white-space:nowrap}
button:hover{border-color:var(--muted)}
button.primary{background:var(--accent);color:var(--bg);border-color:var(--accent)}
button.on{background:var(--accent);color:var(--bg)}
button:disabled{opacity:.45;cursor:default}
input[type=search],input[type=text],select{font:inherit;font-size:13px;padding:5px 9px;
border:1px solid var(--border);border-radius:6px;background:var(--bg);color:var(--text);min-width:0}
#main{flex:1;display:flex;min-height:0;position:relative}
/* ---------- sidebar ---------- */
#side{flex:0 0 300px;width:300px;min-width:180px;max-width:70vw;display:flex;flex-direction:column;
min-height:0;border-right:1px solid var(--border);background:var(--panel)}
#sidetabs{flex:0 0 auto;display:flex;gap:2px;padding:6px 8px 0}
#sidetabs button{border-bottom:0;border-radius:6px 6px 0 0;color:var(--muted)}
#sidetabs button.on{background:var(--surface);color:var(--text);font-weight:600}
.sidepane{flex:1;display:none;flex-direction:column;min-height:0;background:var(--surface);
border-top:1px solid var(--border)}
.sidepane.open{display:flex}
#crumbs{flex:0 0 auto;padding:7px 10px 3px;color:var(--muted);font-size:12.5px;
word-break:break-all;max-height:64px;overflow:auto}
#crumbs a{color:var(--text);text-decoration:none;cursor:pointer}
#crumbs a:hover{text-decoration:underline}
#filterrow{flex:0 0 auto;padding:5px 8px}
#filterrow input{width:100%}
#list{flex:1;overflow:auto;min-height:0;padding-bottom:24px}
.row{display:flex;gap:7px;align-items:center;padding:5px 10px;cursor:pointer}
.row:hover{background:var(--hover)}
.row.sel{background:var(--sel);box-shadow:inset 2px 0 0 var(--text)}
.row .name{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.row .meta{color:var(--muted);font-size:12px;white-space:nowrap}
.row .act{visibility:hidden;padding:0 6px;font-size:12px}
.row:hover .act{visibility:visible}
#searchhead{flex:0 0 auto;padding:8px;border-bottom:1px solid var(--border);
display:flex;flex-direction:column;gap:6px;background:var(--surface)}
#searchhead .opts{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
#searchhead label{font-size:13px;color:var(--muted);white-space:nowrap;cursor:pointer}
#searchinfo{color:var(--muted);font-size:12px}
#results{flex:1;overflow:auto;min-height:0;padding-bottom:24px}
.hit{padding:6px 10px;cursor:pointer;border-bottom:1px solid var(--border);font-size:13px}
.hit:hover{background:var(--hover)}
.hit .loc{color:var(--muted);font-size:12px;word-break:break-all}
.hit code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;
white-space:pre-wrap;word-break:break-all}
.hit mark{background:var(--mark);color:inherit;padding:0 1px;border-radius:2px}
#drag{flex:0 0 5px;cursor:col-resize;background:transparent;margin-left:-3px;z-index:4}
#drag:hover{background:var(--border)}
/* ---------- editor ---------- */
#editor{flex:1;display:flex;flex-direction:column;min-width:0;min-height:0}
#tabs{flex:0 0 auto;display:flex;gap:2px;overflow-x:auto;overflow-y:hidden;
background:var(--panel);border-bottom:1px solid var(--border);padding:4px 6px 0;scrollbar-width:thin}
.tab{padding:4px 8px 5px;border:1px solid var(--border);border-bottom:0;
border-radius:6px 6px 0 0;cursor:pointer;white-space:nowrap;font-size:13px;
color:var(--muted);background:var(--bg)}
.tab.active{color:var(--text);background:var(--code);font-weight:600}
.tab .x{margin-left:6px;color:var(--muted)}
.tab .dot{color:#d97706}
#bar{flex:0 0 auto;display:flex;gap:6px;align-items:center;padding:6px 10px;
border-bottom:1px solid var(--border);background:var(--surface);overflow-x:auto;scrollbar-width:none}
#bar::-webkit-scrollbar{display:none}
#bar .path{flex:1;min-width:80px;overflow:hidden;text-overflow:ellipsis;
white-space:nowrap;font-weight:600;font-size:13px}
#work{flex:1;display:flex;min-height:0;position:relative}
#codewrap{flex:1;display:flex;min-width:0;min-height:0;background:var(--code);position:relative}
#gutter{flex:0 0 52px;overflow:hidden;white-space:pre;text-align:right;padding:12px 9px 40px 0;
color:var(--muted);font:13px/21px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
border-right:1px solid var(--border);user-select:none}
#codearea{flex:1;position:relative;min-width:0;min-height:0;overflow:hidden}
#hl,#ta{position:absolute;inset:0;letter-spacing:0;font-kerning:none;margin:0;padding:12px 12px 40px;border:0;outline:0;
resize:none;overflow:auto;font:13px/21px ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
tab-size:2;white-space:pre}
#hl{pointer-events:none;color:var(--text);overflow:visible;height:auto;min-height:100%;will-change:transform}
#ta{background:transparent;color:transparent;caret-color:var(--text);z-index:1}
#ta::selection{background:rgba(59,130,246,.35)}
body.wrap #hl,body.wrap #ta{white-space:pre-wrap;word-break:break-all}
.tok-k{color:#7c3aed}.tok-s{color:#16a34a}.tok-c{color:#9ca3af;font-style:italic}
.tok-n{color:#d97706}.tok-t{color:#2563eb}
@media(prefers-color-scheme:dark){.tok-k{color:#c4b5fd}.tok-s{color:#86efac}.tok-t{color:#93c5fd}}
#findbar{position:absolute;top:8px;right:14px;z-index:5;display:none;gap:6px;align-items:center;
padding:6px;background:var(--surface);border:1px solid var(--border);border-radius:8px;
box-shadow:0 6px 24px rgba(0,0,0,.18);max-width:calc(100% - 28px)}
#findbar.open{display:flex;flex-wrap:wrap;justify-content:flex-end}
#findbar input{width:150px}
#findinfo{color:var(--muted);font-size:12px;white-space:nowrap}
#preview{flex:1;display:none;flex-direction:column;min-width:0;min-height:0;
border-left:1px solid var(--border);background:#fff}
#preview.open{display:flex}
#preview iframe{flex:1;border:0;width:100%;min-height:0;background:#fff}
#mdview{flex:1;overflow:auto;min-height:0;padding:16px;background:var(--surface);color:var(--text)}
#mdview pre{background:var(--bg);padding:10px;overflow:auto;border-radius:6px}
#mdview code{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px}
#imgview{flex:1;overflow:auto;min-height:0;display:none;align-items:center;
justify-content:center;background:var(--bg)}
#imgview img{max-width:100%;max-height:100%}
#empty{padding:32px 12px;color:var(--muted);text-align:center}
#statusbar{flex:0 0 auto;display:flex;gap:14px;align-items:center;padding:4px 12px;
border-top:1px solid var(--border);background:var(--surface);
color:var(--muted);font-size:12px;overflow:hidden;white-space:nowrap}
#statusbar .grow{flex:1;overflow:hidden;text-overflow:ellipsis}
#quick{display:none;position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:20;padding:8vh 12px}
#quick.open{display:block}
#quickbox{max-width:560px;margin:0 auto;background:var(--surface);border-radius:10px;
padding:10px;box-shadow:0 12px 40px rgba(0,0,0,.3)}
#quickbox input{width:100%;padding:8px 10px}
#quicklist{max-height:50vh;overflow:auto;margin-top:8px}
#sidebtn{display:none}
@media(max-width:760px){
 #sidebtn{display:block}
 #side{position:absolute;top:0;bottom:0;left:0;z-index:10;width:min(84vw,320px);
  max-width:none;transform:translateX(-102%);transition:transform .18s;
  box-shadow:8px 0 28px rgba(0,0,0,.25)}
 #side.open{transform:none}
 #drag{display:none}
 #work{flex-direction:column}
 #preview{border-left:0;border-top:1px solid var(--border)}
 header .hidem{display:none}
}

#diffview{position:absolute;inset:0;background:#1e1e1e;display:flex;flex-direction:column;z-index:30}
#diffview[hidden]{display:none}
#diffbar{display:flex;align-items:center;gap:12px;padding:8px 12px;border-bottom:1px solid #3c3c3c;font-size:13px}
#diffbar .grow,#difftitle{font-weight:600}#diffstat{color:#999;flex:1}
#diffbody{flex:1;overflow:auto;font-family:ui-monospace,Menlo,Consolas,monospace;font-size:13px;line-height:1.55}
.dline{display:flex;white-space:pre}
.dline .ln{width:52px;flex:none;text-align:right;padding-right:10px;color:#666;user-select:none}
.dline .tx{flex:1;padding:0 8px}
.dline.add{background:rgba(46,160,67,.18)}.dline.add .tx{color:#7ee787}
.dline.del{background:rgba(248,81,73,.15)}.dline.del .tx{color:#ffa198}
.dline.ctx .tx{color:#bbb}
.dfold{padding:2px 62px;color:#888;background:#252526;font-size:12px}
</style></head><body>
<div id="app">
<header>
<button id="sidebtn" onclick="toggleSide()">☰ 文件</button>
<b>文件管理</b>
<button onclick="newItem('file')">新建文件</button>
<button class="hidem" onclick="newItem('dir')">新建文件夹</button>
<button onclick="document.getElementById('up').click()">上传</button>
<input type="file" id="up" hidden onchange="upload(this)">
<span class="spacer"></span>
<button class="hidem" onclick="openQuick()">快速打开 Ctrl+P</button>
<button onclick="showSide('search')">搜内容</button>
<button onclick="load(cur)">刷新</button>
</header>
<div id="main">
<aside id="side">
<div id="sidetabs">
<button id="tab-files" class="on" onclick="showSide('files')">文件</button>
<button id="tab-search" onclick="showSide('search')">搜内容</button>
</div>
<section class="sidepane open" id="pane-files">
<div id="crumbs"></div>
<div id="filterrow"><input type="search" id="q" placeholder="过滤当前目录…" oninput="renderList()"></div>
<div id="list"></div>
</section>
<section class="sidepane" id="pane-search">
<div id="searchhead">
<input type="text" id="searchq" placeholder="全文搜索（只搜文本文件）…"
 onkeydown="if(event.key==='Enter')doSearch()">
<div class="opts">
<select id="searchscope"><option value="cur">当前目录</option><option value="root">根目录全部</option></select>
<label><input type="checkbox" id="searchcase"> 大小写</label>
<label><input type="checkbox" id="searchregex"> 正则</label>
<label><input type="checkbox" id="searchword"> 全词</label>
<button class="primary" onclick="doSearch()">搜索</button>
</div>
<div class="opts">
<input type="text" id="greplq" placeholder="替换为…" style="flex:1;min-width:0"
 onkeydown="if(event.key==='Enter')doGlobalReplace()">
<button onclick="doGlobalReplace()">全部替换</button>
</div>
<div id="searchinfo"></div>
</div>
<div id="results"><div class="hit">输入关键词后回车。结果在这里滚动，搜索框不会消失。</div></div>
</section>
</aside>
<div id="drag" title="拖动调整侧边栏宽度"></div>
<section id="editor">
<div id="tabs"></div>
<div id="bar"><span class="path" id="epath">未打开文件</span>
<button id="btn-preview" onclick="togglePreview()">预览</button>
<button id="btn-wrap" onclick="toggleWrap()">换行</button>
<button onclick="fontSize(-1)">A-</button><button onclick="fontSize(1)">A+</button>
<button id="btn-diff" onclick="showDiff()">Diff</button>
<button id="btn-fmt" onclick="formatJson()">格式化</button>
<button id="btn-auto" onclick="toggleAuto()">自动保存</button>
<button id="btn-settings" onclick="toggleSettings()">设置</button>
<button id="dl" disabled onclick="download()">下载</button>
<button class="primary" id="save" disabled onclick="save()">保存 Ctrl+S</button></div>
<div id="settings" hidden style="flex:0 0 auto;padding:8px 12px;border-bottom:1px solid var(--border);font-size:13px">
<label style="cursor:pointer"><input type="checkbox" id="set-diffsave"
 onchange="setDiffSave(this.checked)"> 保存时先打开 Diff 确认，确认后才保存</label>
<span style="color:var(--muted)">（自动保存不受影响）</span>
<div style="margin-top:8px">全文搜索/全局替换排除目录（逗号分隔，目录名）：
<input type="text" id="set-excludes" style="width:min(560px,90%)"
 onchange="setExcludes(this.value)">
<button onclick="resetExcludes()">恢复默认</button></div></div>
<div id="work">
<div id="codewrap"><div id="gutter">1</div><div id="codearea">
<pre id="hl" aria-hidden="true"></pre>
<textarea id="ta" spellcheck="false" placeholder="点左侧文件打开编辑。Ctrl+P 快速打开，Ctrl+F 查找，Ctrl+S 保存。"></textarea>
</div>
<div id="findbar"><input type="text" id="findq" placeholder="查找…" oninput="findCount()"
 onkeydown="if(event.key==='Enter')findStep(event.shiftKey?-1:1)">
<button onclick="findStep(-1)">上一个</button><button onclick="findStep(1)">下一个</button>
<span id="findinfo"></span><button onclick="closeFind()">✕</button>
<input type="text" id="replq" placeholder="替换为…"
 onkeydown="if(event.key==='Enter')replaceOne()">
<button onclick="replaceOne()">替换</button>
<button onclick="replaceAll()">全部替换</button></div>
</div>
<div id="preview"><iframe id="pvframe" sandbox="allow-scripts allow-same-origin allow-forms allow-modals"></iframe>
<div id="mdview" hidden></div><div id="imgview"><img id="pvimg" alt=""></div></div>
<div id="diffview" hidden><div id="diffbar"><span id="difftitle">Diff</span><span id="diffstat"></span><button id="diff-confirm" class="primary" hidden onclick="confirmDiffSave()">确认保存</button><button onclick="closeDiff()">关闭 ✕</button></div><div id="diffbody"></div></div>
</div>
</section>
</div>
<footer id="statusbar"><span class="grow" id="status">就绪</span><span id="curdir"></span></footer>
</div>
<div id="quick"><div id="quickbox">
<input type="text" id="quickq" placeholder="输入文件名快速打开（当前目录递归）…" oninput="renderQuick()">
<div id="quicklist"></div></div></div>
<script>
let cur="",items=[],tabs=[],active=-1,previewOn=false,autoSave=false,quickFiles=[];
const $=id=>document.getElementById(id),ta=$("ta"),hl=$("hl");
const esc=s=>s.replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const fmt=n=>n<1024?n+" B":n<1048576?(n/1024).toFixed(1)+" KB":(n/1048576).toFixed(1)+" MB";
const ext=p=>(p.split(".").pop()||"").toLowerCase();
async function api(url,opt){const r=await fetch(url,{headers:{"X-File-Manager":"1"},...opt});
 const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||r.status);return d}
const post=(url,obj)=>api(url,{method:"POST",headers:{"X-File-Manager":"1","Content-Type":"application/json"},body:JSON.stringify(obj)});

/* ---------- sidebar ---------- */
function showSide(which){
 $("pane-files").classList.toggle("open",which==="files");
 $("pane-search").classList.toggle("open",which==="search");
 $("tab-files").classList.toggle("on",which==="files");
 $("tab-search").classList.toggle("on",which==="search");
 $("side").classList.add("open");
 if(which==="search")$("searchq").focus()}
function toggleSide(){$("side").classList.toggle("open")}
$("drag").addEventListener("pointerdown",e=>{
 e.preventDefault();const side=$("side"),x0=e.clientX,w0=side.offsetWidth;
 const move=ev=>{side.style.flexBasis=Math.min(innerWidth*.7,Math.max(180,w0+ev.clientX-x0))+"px";
  side.style.width=side.style.flexBasis};
 const up=()=>{removeEventListener("pointermove",move);removeEventListener("pointerup",up)};
 addEventListener("pointermove",move);addEventListener("pointerup",up)});

/* ---------- file list ---------- */
async function load(path){try{const d=await api("/api/list?path="+encodeURIComponent(path));
 cur=d.path;items=d.items;renderList()}catch(e){alert(e.message)}}
function renderList(){const parts=cur?cur.split("/"):[];
 $("crumbs").innerHTML='<a onclick="load(\'\')">根目录</a>'+parts.map((p,i)=>
  ' / <a onclick="load(\''+esc(parts.slice(0,i+1).join("/"))+'\')">'+esc(p)+"</a>").join("");
 $("curdir").textContent=cur?"/"+cur:"/";
 const q=$("q").value.toLowerCase(),open=tabs[active]?.path;
 $("list").innerHTML=items.filter(it=>it.name.toLowerCase().includes(q)).map(it=>
  `<div class="row ${it.path===open?"sel":""}" onclick="openItem('${esc(it.path)}',${it.dir})">
   <span>${it.dir?"📁":icon(it.name)}</span><span class="name" title="${esc(it.name)}">${esc(it.name)}</span>
   <span class="meta">${it.dir?"":fmt(it.size)}</span>
   <button class="act" onclick="event.stopPropagation();rename('${esc(it.path)}','${esc(it.name)}')">改名</button>
   <button class="act" onclick="event.stopPropagation();del('${esc(it.path)}','${esc(it.name)}')">删除</button></div>`).join("")
  ||'<div id="empty">空目录</div>'}
function icon(n){const e=ext(n);return["html","htm"].includes(e)?"🌐":["js","ts","jsx","tsx","mjs"].includes(e)?"🟨":
 e==="css"?"🎨":e==="json"?"🧾":e==="md"?"📝":["png","jpg","jpeg","gif","svg","webp"].includes(e)?"🖼️":"📄"}
function openItem(path,dir){if(dir){load(path);return}
 openFile(path);if(innerWidth<=760)$("side").classList.remove("open")}

/* ---------- tabs + editor ---------- */
async function openFile(path,line){
 const i=tabs.findIndex(t=>t.path===path);
 if(i>=0){activate(i);if(line)gotoLine(line);return}
 const isImg=["png","jpg","jpeg","gif","svg","webp","ico"].includes(ext(path));
 try{let content="";
  if(!isImg){const d=await api("/api/read?path="+encodeURIComponent(path));content=d.content}
  tabs.push({path,content,orig:content,dirty:false,isImg});activate(tabs.length-1);
  if(isImg&&!previewOn)togglePreview();
  if(line)gotoLine(line);
 }catch(e){alert(e.message)}}
function activate(i){if(active>=0&&tabs[active])tabs[active].content=ta.value;
 active=i;const t=tabs[i];
 ta.value=t?t.content:"";ta.disabled=!t||t.isImg;
 $("epath").textContent=t?t.path:"未打开文件";
 $("save").disabled=!t||t.isImg;$("dl").disabled=!t;
 renderTabs();syncEditor();updateStatus();renderList();
 if(previewOn)renderPreview()}
function renderTabs(){$("tabs").innerHTML=tabs.map((t,i)=>
 `<div class="tab ${i===active?"active":""}" onclick="activate(${i})" title="${esc(t.path)}">
  ${t.dirty?'<span class="dot">●</span> ':""}${esc(t.path.split("/").pop())}
  <span class="x" onclick="event.stopPropagation();closeTab(${i})">✕</span></div>`).join("")}
function closeTab(i){if(tabs[i].dirty&&!confirm("有未保存修改，关闭？"))return;
 tabs.splice(i,1);active=Math.min(active,tabs.length-1);
 if(active<0){ta.value="";ta.disabled=false;$("epath").textContent="未打开文件";
  $("save").disabled=true;$("dl").disabled=true;renderTabs();syncEditor();renderList();updateStatus()}
 else activate(active)}
ta.addEventListener("input",()=>{const t=tabs[active];if(!t)return;
 t.content=ta.value;t.dirty=true;renderTabs();updateStatus();
syncEditor();
 if(autoSave){clearTimeout(ta._as);ta._as=setTimeout(()=>save(true),1200)}});
function syncScroll(){hl.style.transform=
 `translate(${-ta.scrollLeft}px,${-ta.scrollTop}px)`;
 $("gutter").scrollTop=ta.scrollTop}
ta.addEventListener("scroll",syncScroll);
ta.addEventListener("keydown",e=>{
 if(e.key==="Tab"){e.preventDefault();insertText("  ")}
 else if(e.key==="Enter"){const s=ta.selectionStart,before=ta.value.slice(0,s);
  const indent=(before.split("\n").pop().match(/^\s*/) || [""])[0];
  if(indent){e.preventDefault();insertText("\n"+indent)}}
});
function insertText(txt){const s=ta.selectionStart;
 ta.setRangeText(txt,s,ta.selectionEnd,"end");
 ta.dispatchEvent(new Event("input"))}
function syncEditor(){const lines=ta.value.split("\n").length;
 if(lines!==syncEditor._lines){syncEditor._lines=lines;
  $("gutter").textContent=Array.from({length:lines},(_,i)=>i+1).join("\n")}
 const t=tabs[active];
 hl.innerHTML=(ta.value.length>100000?esc(ta.value):highlight(ta.value))+"\n";
 syncScroll()}
function updateStatus(){const t=tabs[active];
 if(!t){$("status").textContent="就绪";return}
 const upto=ta.value.slice(0,ta.selectionStart),ln=upto.split("\n").length;
 const col=ta.selectionStart-upto.lastIndexOf("\n");
 $("status").textContent=`${t.path} · 行 ${ln}, 列 ${col} · ${ta.value.length} 字符${t.dirty?" · 未保存 ●":""}`}
["keyup","click"].forEach(ev=>ta.addEventListener(ev,updateStatus));
function gotoLine(n){const lines=ta.value.split("\n");let pos=0;
 for(let i=0;i<Math.min(n-1,lines.length);i++)pos+=lines[i].length+1;
 ta.focus();ta.setSelectionRange(pos,pos+(lines[n-1]||"").length);
 ta.scrollTop=Math.max(0,(n-4)*21);updateStatus()}

/* ---------- syntax highlight (lightweight) ---------- */
const KW=new Set("const let var function return if else for while class extends new import from export default async await try catch throw switch case break continue typeof in of this null undefined true false def print None True False lambda with as pass raise yield".split(" "));
function highlight(code){
 let out="",i=0;
 const push=(cls,txt)=>{out+=cls?`<span class="${cls}">${esc(txt)}</span>`:esc(txt)};
 while(i<code.length){const rest=code.slice(i);let m;
  if(m=rest.match(/^(\/\/[^\n]*|#[^\n]*|\/\*[\s\S]*?\*\/|<!--[\s\S]*?-->)/)){push("tok-c",m[0]);i+=m[0].length}
  else if(m=rest.match(/^("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)/)){push("tok-s",m[0]);i+=m[0].length}
  else if(m=rest.match(/^<\/?[a-zA-Z][\w-]*/)){push("tok-t",m[0]);i+=m[0].length}
  else if(m=rest.match(/^\b\d+(?:\.\d+)?\b/)){push("tok-n",m[0]);i+=m[0].length}
  else if(m=rest.match(/^[A-Za-z_$][\w$]*/)){
   push(KW.has(m[0])?"tok-k":(/^[A-Z]/.test(m[0])?"tok-t":""),m[0]);i+=m[0].length}
  else{push("",code[i]);i++}}
 return out}


/* ---------- diff (original vs current, unified) ---------- */
function diffLines(a,b){
 const A=a.split("\n"),B=b.split("\n"),n=A.length,m=B.length;
 if(n*m>4000000)return null; // too big for LCS table
 const dp=Array.from({length:n+1},()=>new Uint32Array(m+1));
 for(let i=n-1;i>=0;i--)for(let j=m-1;j>=0;j--)
  dp[i][j]=A[i]===B[j]?dp[i+1][j+1]+1:Math.max(dp[i+1][j],dp[i][j+1]);
 const ops=[];let i=0,j=0;
 while(i<n&&j<m){
  if(A[i]===B[j]){ops.push(["ctx",A[i],i+1,j+1]);i++;j++}
  else if(dp[i+1][j]>=dp[i][j+1]){ops.push(["del",A[i],i+1,null]);i++}
  else{ops.push(["add",B[j],null,j+1]);j++}}
 while(i<n){ops.push(["del",A[i],i+1,null]);i++}
 while(j<m){ops.push(["add",B[j],null,j+1]);j++}
 return ops}
function showDiff(){const t=tabs[active];if(!t||t.isImg)return;
 t.content=ta.value;
 const ops=diffLines(t.orig??t.content,t.content);
 const body=$("diffbody");$("diffview").hidden=false;
 $("difftitle").textContent="Diff · "+t.path;
 if(!ops){body.innerHTML='<div class="dfold">文件太大，无法计算 diff</div>';
  $("diffstat").textContent="";return}
 const adds=ops.filter(o=>o[0]==="add").length,dels=ops.filter(o=>o[0]==="del").length;
 $("diffstat").textContent=adds||dels?`+${adds} 行 / -${dels} 行（相对已保存版本）`:"与已保存版本无差异";
 if(!adds&&!dels){body.innerHTML='<div class="dfold">没有改动</div>';return}
 const CTX=3,keep=new Set();
 ops.forEach((o,idx)=>{if(o[0]!=="ctx")
  for(let k=Math.max(0,idx-CTX);k<=Math.min(ops.length-1,idx+CTX);k++)keep.add(k)});
 let html="",skip=0;
 ops.forEach((o,idx)=>{
  if(!keep.has(idx)){skip++;return}
  if(skip){html+=`<div class="dfold">⋯ 省略 ${skip} 行未改动 ⋯</div>`;skip=0}
  const sign=o[0]==="add"?"+":o[0]==="del"?"-":" ";
  html+=`<div class="dline ${o[0]}"><span class="ln">${o[2]??""}</span>`+
        `<span class="ln">${o[3]??""}</span><span class="tx">${sign} ${esc(o[1])||" "}</span></div>`});
 if(skip)html+=`<div class="dfold">⋯ 省略 ${skip} 行未改动 ⋯</div>`;
 body.innerHTML=html}
function closeDiff(){$("diffview").hidden=true;$("diff-confirm").hidden=true}
let diffSave=localStorage.getItem("fm-diff-save")==="1";
const DEFAULT_EXCLUDES=__EXCLUDES_JSON__;
function getExcludes(){const v=localStorage.getItem("fm-excludes");
 return v===null?DEFAULT_EXCLUDES.join(","):v}
function setExcludes(v){localStorage.setItem("fm-excludes",v);
 $("status").textContent="排除目录已更新"}
function resetExcludes(){localStorage.removeItem("fm-excludes");
 $("set-excludes").value=DEFAULT_EXCLUDES.join(",")}
function toggleSettings(){$("settings").hidden=!$("settings").hidden;
 $("set-diffsave").checked=diffSave;$("set-excludes").value=getExcludes()}
function setDiffSave(v){diffSave=v;
 localStorage.setItem("fm-diff-save",v?"1":"0");
 $("status").textContent=v?"保存时先 Diff 确认":"保存直接生效"}
async function confirmDiffSave(){closeDiff();await doSave(false)}

/* ---------- save / misc actions ---------- */
async function save(silent){const t=tabs[active];if(!t||t.isImg)return;
 if(diffSave&&!silent){showDiff();$("diff-confirm").hidden=false;
  $("difftitle").textContent="保存前确认 · "+t.path;return}
 await doSave(silent)}
async function doSave(silent){const t=tabs[active];if(!t||t.isImg)return;
 t.content=ta.value;
 try{await post("/api/save",{path:t.path,content:t.content});
  t.dirty=false;t.orig=t.content;renderTabs();
  $("status").textContent="已保存 "+new Date().toLocaleTimeString()+" · "+t.path;
  if(previewOn)renderPreview();load(cur)}
 catch(e){if(!silent)alert("保存失败："+e.message)}}
document.addEventListener("keydown",e=>{
 if((e.ctrlKey||e.metaKey)&&e.key==="s"){e.preventDefault();save()}
 else if((e.ctrlKey||e.metaKey)&&e.key==="p"){e.preventDefault();openQuick()}
 else if((e.ctrlKey||e.metaKey)&&e.key==="f"){e.preventDefault();openFind()}
 else if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==="h"){e.preventDefault();openFind();$("replq").focus()}
 else if(e.key==="Escape"){closeDiff();closeFind();$("quick").classList.remove("open")}});
async function newItem(type){const name=prompt(type==="dir"?"文件夹名（可带路径）":"文件名（可带路径，如 src/app.js）");
 if(!name)return;const path=cur?cur+"/"+name:name;
 try{await post("/api/create",{path,type});await load(cur);
  if(type==="file")openFile(path)}catch(e){alert(e.message)}}
async function rename(path,name){const n=prompt("新名字",name);if(!n||n===name)return;
 try{await post("/api/rename",{path,new_name:n});
  tabs=tabs.filter(t=>t.path!==path);active=Math.min(active,tabs.length-1);load(cur);
  if(active>=0)activate(active)}catch(e){alert(e.message)}}
async function del(path,name){if(!confirm("删除「"+name+"」？不可恢复。"))return;
 try{await post("/api/delete",{path});
  const i=tabs.findIndex(t=>t.path===path);if(i>=0)closeTabForce(i);load(cur)}
 catch(e){alert(e.message)}}
function closeTabForce(i){tabs.splice(i,1);active=Math.min(active,tabs.length-1);
 if(active>=0)activate(active);else{ta.value="";renderTabs();syncEditor()}}
async function upload(input){const f=input.files[0];if(!f)return;
 try{await api("/api/upload?path="+encodeURIComponent(cur)+"&name="+encodeURIComponent(f.name),
  {method:"POST",body:f});load(cur)}catch(e){alert(e.message)}input.value=""}
function download(){const t=tabs[active];
 if(t)location.href="/api/download?path="+encodeURIComponent(t.path)}
function toggleWrap(){document.body.classList.toggle("wrap");
 $("btn-wrap").classList.toggle("on");syncEditor()}
let fs=13;function fontSize(d){fs=Math.min(20,Math.max(11,fs+d));
 [ta,hl,$("gutter")].forEach(el=>{el.style.fontSize=fs+"px";el.style.lineHeight=Math.round(fs*1.6)+"px"});syncEditor()}
function toggleAuto(){autoSave=!autoSave;$("btn-auto").classList.toggle("on",autoSave);
 $("status").textContent=autoSave?"自动保存开（停打 1.2 秒存）":"自动保存关"}
function formatJson(){const t=tabs[active];if(!t)return;
 try{ta.value=JSON.stringify(JSON.parse(ta.value),null,2);
  ta.dispatchEvent(new Event("input"))}
 catch(e){alert("不是合法 JSON："+e.message)}}

/* ---------- find (overlay, editor keeps its height) ---------- */
function openFind(){$("findbar").classList.add("open");$("findq").focus();$("findq").select();findCount()}
function closeFind(){$("findbar").classList.remove("open")}
function findAll(){const q=$("findq").value;if(!q)return[];
 const hay=ta.value.toLowerCase(),needle=q.toLowerCase(),idx=[];
 let i=hay.indexOf(needle);
 while(i>=0){idx.push(i);i=hay.indexOf(needle,i+1)}return idx}
function findCount(){$("findinfo").textContent=findAll().length+" 处"}
function replaceOne(){const q=$("findq").value,r=$("replq").value;if(!q)return;
 const sel=ta.value.slice(ta.selectionStart,ta.selectionEnd);
 if(sel.toLowerCase()!==q.toLowerCase()){findStep(1);return}
 ta.setRangeText(r,ta.selectionStart,ta.selectionEnd,"end");
 ta.dispatchEvent(new Event("input"));findCount();findStep(1)}
function replaceAll(){const q=$("findq").value,r=$("replq").value;if(!q)return;
 const idx=findAll();if(!idx.length)return;
 let out="",last=0;
 for(const i of idx){out+=ta.value.slice(last,i)+r;last=i+q.length}
 out+=ta.value.slice(last);
 const pos=ta.selectionStart;ta.value=out;
 ta.setSelectionRange(pos,pos);ta.dispatchEvent(new Event("input"));
 $("findinfo").textContent="已替换 "+idx.length+" 处"}
function findStep(dir){const q=$("findq").value,idx=findAll();if(!idx.length)return;
 let pos=dir>0?idx.find(i=>i>ta.selectionStart):[...idx].reverse().find(i=>i<ta.selectionStart);
 if(pos===undefined)pos=dir>0?idx[0]:idx[idx.length-1];
 ta.focus();ta.setSelectionRange(pos,pos+q.length);
 ta.scrollTop=Math.max(0,ta.value.slice(0,pos).split("\n").length*21-80);updateStatus()}

/* ---------- preview ---------- */
function togglePreview(){previewOn=!previewOn;
 $("preview").classList.toggle("open",previewOn);
 $("btn-preview").classList.toggle("on",previewOn);
 if(previewOn)renderPreview()}
function renderPreview(){const t=tabs[active];if(!t)return;
 const e=ext(t.path),frame=$("pvframe"),md=$("mdview"),img=$("imgview");
 frame.style.display="none";md.hidden=true;img.style.display="none";
 if(["html","htm"].includes(e)){frame.style.display="block";
  frame.src="/raw/"+t.path.split("/").map(encodeURIComponent).join("/")+"?t="+Date.now()}
 else if(e==="md"){md.hidden=false;md.innerHTML=renderMd(ta.value)}
 else if(t.isImg){img.style.display="flex";
  $("pvimg").src="/raw/"+t.path.split("/").map(encodeURIComponent).join("/")}
 else{md.hidden=false;md.innerHTML="<p>这个文件类型没有预览。HTML / Markdown / 图片可预览，保存后自动刷新。</p>"}}
function renderMd(s){let h=esc(s);
 h=h.replace(/```(\w*)\n([\s\S]*?)```/g,(m,l,c)=>"<pre><code>"+c+"</code></pre>");
 h=h.replace(/^###### (.*)$/gm,"<h6>$1</h6>").replace(/^##### (.*)$/gm,"<h5>$1</h5>")
  .replace(/^#### (.*)$/gm,"<h4>$1</h4>").replace(/^### (.*)$/gm,"<h3>$1</h3>")
  .replace(/^## (.*)$/gm,"<h2>$1</h2>").replace(/^# (.*)$/gm,"<h1>$1</h1>");
 h=h.replace(/\*\*([^*]+)\*\*/g,"<b>$1</b>").replace(/`([^`]+)`/g,"<code>$1</code>");
 h=h.replace(/\[([^\]]+)\]\((https?:[^)]+)\)/g,'<a href="$2" target="_blank">$1</a>');
 h=h.replace(/^- (.*)$/gm,"<li>$1</li>");
 return h.split(/\n{2,}/).map(p=>/^<h\d|^<pre|^<li/.test(p)?p:"<p>"+p.replace(/\n/g,"<br>")+"</p>").join("")}

/* ---------- search in files + quick open ---------- */
async function pollJob(jid,onDone){
 while(true){const d=await api("/api/job?id="+jid);
  if(d.done){if(d.error)throw new Error(d.error);return d}
  await new Promise(r=>setTimeout(r,800))}}
async function doSearch(){const q=$("searchq").value;if(!q.trim())return;
 const scope=$("searchscope").value==="root"?"":cur;
 const params=new URLSearchParams({path:scope,q,
  case:$("searchcase").checked?1:0,regex:$("searchregex").checked?1:0,
  word:$("searchword").checked?1:0,exclude:getExcludes()});
 $("results").innerHTML='<div class="hit">搜索中…（后台搜全部，不截断）</div>';
 $("searchinfo").textContent="搜索中…";
 const t0=Date.now();
 try{const {job}=await api("/api/search/start?"+params);
  let hits=[],off=0,meta=null;
  while(true){const d=await api(`/api/job?id=${job}&offset=${off}`);
   if(!d.done){$("searchinfo").textContent=
     "搜索中… "+Math.round((Date.now()-t0)/1000)+"s";
    await new Promise(r=>setTimeout(r,800));continue}
   meta=d;hits=hits.concat(d.hits);off+=d.hits.length;
   if(off>=d.total)break}
  $("searchinfo").textContent=meta.total+" 处"
   +(meta.truncated?"（超过 5000 处上限）":"")
   +" · "+meta.ms+"ms · 只搜文本文件";
  $("results").innerHTML=hits.map(h=>
   `<div class="hit" onclick="openFile('${esc(h.path)}',${h.line})">
    <span class="loc">${esc(h.path)}:${h.line}</span><br><code>${markHit(h.text,q)}</code></div>`).join("")
   ||'<div class="hit">没找到</div>'}
 catch(e){$("results").innerHTML='<div class="hit">'+esc(e.message)+"</div>"}}
async function doGlobalReplace(){
 const q=$("searchq").value,repl=$("greplq").value;
 if(!q.trim()){alert("先填搜索词");return}
 const scope=$("searchscope").value==="root"?"":cur;
 const where=scope?("当前目录 "+scope):"根目录全部";
 if(!confirm(`在${where}的文本文件里，把「${q}」全部替换为「${repl}」？\n此操作直接改文件，不可撤销。`))return;
 $("searchinfo").textContent="替换中…";
 try{const {job}=await api("/api/replace",{method:"POST",body:JSON.stringify(
   {path:scope,q,repl,case:$("searchcase").checked,regex:$("searchregex").checked,
    word:$("searchword").checked,exclude:getExcludes()})});
  const d=await pollJob(job);
  $("searchinfo").textContent=`已在 ${d.files} 个文件替换 ${d.count} 处`
   +(d.truncated?"（文件数超过上限）":"");
  doSearch()}
 catch(e){$("searchinfo").textContent=e.message}}
function markHit(text,q){let re;
 try{re=$("searchregex").checked?new RegExp(q,$("searchcase").checked?"g":"gi")
  :new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g,"\\$&"),$("searchcase").checked?"g":"gi")}
 catch(e){return esc(text)}
 let out="",last=0,m;const s=text;
 while((m=re.exec(s))&&m[0]){out+=esc(s.slice(last,m.index))+"<mark>"+esc(m[0])+"</mark>";
  last=m.index+m[0].length}
 return out+esc(s.slice(last))}
async function openQuick(){$("quick").classList.add("open");$("quickq").value="";
 $("quickq").focus();
 try{const d=await api("/api/files?path="+encodeURIComponent(cur));
  quickFiles=d.files;renderQuick()}catch(e){alert(e.message)}}
function renderQuick(){const q=$("quickq").value.toLowerCase();
 const list=quickFiles.filter(f=>f.toLowerCase().includes(q)).slice(0,60);
 $("quicklist").innerHTML=list.map(f=>
  `<div class="hit" onclick="quickPick('${esc(f)}')">${icon(f)} ${esc(f)}</div>`).join("")
  ||'<div class="hit">没有匹配文件</div>'}
function quickPick(f){$("quick").classList.remove("open");openFile(f)}
$("quick").addEventListener("click",e=>{if(e.target.id==="quick")$("quick").classList.remove("open")});
$("quickq").addEventListener("keydown",e=>{if(e.key==="Enter"){
 const first=$("quicklist").querySelector(".hit");if(first)first.click()}});

load("");
</script>
</body></html>
"""


# Credential stores stay blocked only while there is NO password (Ken's rule,
# 2026-12-29: with a password on, everything is visible).
BLOCKED_PARTS = {".ssh", ".gnupg", ".aws", ".file-manager-password", "auth.json"}
BLOCKED_PREFIXES = (".config/opencode",)


def is_blocked(p: Path) -> bool:
    if AUTH_PASSWORD:
        return False
    try:
        rel = p.resolve().relative_to(ROOT)
    except ValueError:
        return True
    if any(part in BLOCKED_PARTS for part in rel.parts):
        return True
    return any(rel.as_posix() == pre or rel.as_posix().startswith(pre + "/")
               for pre in BLOCKED_PREFIXES)


def resolve(rel: str) -> Path:
    p = (ROOT / rel).resolve()
    if p != ROOT and ROOT not in p.parents:
        raise ValueError("路径超出根目录")
    if is_blocked(p):
        raise ValueError("该路径含凭据，无密码时已屏蔽（加密码后全部开放）")
    return p


def rel_of(p: Path) -> str:
    return "" if p == ROOT else p.relative_to(ROOT).as_posix()


# Full-text search covers text files only (Ken, 2026-12-29).
TEXT_EXTS = {
    "txt", "md", "markdown", "rst", "log", "csv", "tsv",
    "js", "mjs", "cjs", "ts", "tsx", "jsx", "vue", "svelte", "astro",
    "html", "htm", "css", "scss", "sass", "less", "svg", "xml",
    "json", "jsonc", "json5", "yml", "yaml", "toml", "ini", "cfg", "conf",
    "env", "properties", "gradle", "sql",
    "py", "rb", "go", "rs", "java", "kt", "scala", "c", "h", "cpp", "hpp",
    "cc", "cs", "php", "sh", "bash", "zsh", "fish", "ps1", "bat", "cmd",
    "lua", "pl", "r", "swift", "hs", "ex", "exs", "erl", "clj", "groovy",
    "dart", "jl", "nim", "zig", "v", "sol", "move", "proto", "graphql",
    "dockerfile", "makefile", "cmake", "tf", "hcl", "nix", "vim", "el",
    "lisp", "scm", "ml", "fs", "vb", "pas", "asm", "s",
}
TEXT_NAMES = {"Dockerfile", "Makefile", "README", "LICENSE", "CHANGELOG",
              ".gitignore", ".dockerignore", ".env", "go.mod", "go.sum"}


def is_text_file(p: Path) -> bool:
    return p.name in TEXT_NAMES or p.suffix.lstrip(".").lower() in TEXT_EXTS

def content_type_of(f: Path) -> str:
    ctype = mimetypes.guess_type(f.name)[0]
    if ctype is None and is_text_file(f):
        ctype = "text/plain"
    ctype = ctype or "application/octet-stream"
    if ctype.startswith("text/") or ctype in (
            "application/json", "application/javascript",
            "application/xml", "image/svg+xml"):
        ctype += "; charset=utf-8"
    return ctype




def full_text_search(base: Path, query: str, case=False, regex=False,
                     word=False, limit=5000, excludes=None):
    """Search text files under base; returns (hits, truncated)."""
    started = time.time()
    if shutil.which("rg"):
        args = ["rg", "--line-number", "--no-heading", "--with-filename",
                "--hidden", "--no-ignore", "--max-filesize", "2M",
                "--max-count", "200", "--color", "never"]
        if not regex:
            args.append("-F")
        if not case:
            args.append("-i")
        if word:
            args.append("-w")
        for ext_name in sorted(TEXT_EXTS):
            args += ["-g", f"*.{ext_name}"]
        for name in sorted(TEXT_NAMES):
            args += ["-g", name]
        base_rel = rel_of(base)
        for skip in (DEFAULT_EXCLUDES if excludes is None else excludes):
            if skip in Path(base_rel).parts:
                continue  # searching inside it on purpose
            args += ["-g", f"!**/{skip}/**"]
        if not AUTH_PASSWORD:
            for part in sorted(BLOCKED_PARTS):
                args += ["-g", f"!**/{part}/**", "-g", f"!**/{part}"]
            for pre in BLOCKED_PREFIXES:
                args += ["-g", f"!{pre}/**"]
        target = base_rel or "."
        args += ["--", query, target]
        # Runs in a background job (frontend polls), so no tunnel
        # ~10s response cap: search to completion, 180s safety cap.
        proc = subprocess.Popen(args, cwd=ROOT, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True)
        lines, truncated = [], False
        deadline = started + 180
        import select as _select
        try:
            while True:
                remain = deadline - time.time()
                if remain <= 0:
                    truncated = True
                    break
                ready, _, _ = _select.select([proc.stdout], [], [],
                                             min(remain, 0.5))
                if not ready:
                    if proc.poll() is not None:
                        break
                    continue
                line = proc.stdout.readline()
                if not line:
                    break
                lines.append(line)
                if len(lines) >= limit * 2:
                    truncated = True
                    break
        finally:
            try:
                proc.kill()
            except OSError:
                pass
            proc.wait()
        hits = parse_rg("".join(lines), limit)
        return hits, truncated or len(hits) >= limit, \
            int((time.time() - started) * 1000)
    # Fallback: pure-Python scan, same text-only rule.
    pattern = re.compile(query if regex else re.escape(query),
                         0 if case else re.IGNORECASE)
    hits = []
    for f in walk_files(base, limit=20000):
        if len(hits) >= limit:
            break
        if not is_text_file(f):
            continue
        try:
            if f.stat().st_size > 2 * 1024 * 1024:
                continue
            text = f.read_bytes()
        except OSError:
            continue
        if b"\x00" in text[:4096]:
            continue
        for n, line in enumerate(
                text.decode("utf-8", errors="replace").splitlines(), 1):
            if pattern.search(line):
                hits.append({"path": rel_of(f), "line": n,
                             "text": line.strip()[:240]})
                if len(hits) >= limit:
                    break
    return hits, len(hits) >= limit, int((time.time() - started) * 1000)


def parse_rg(out: str, limit: int):
    hits = []
    for line in out.splitlines():
        m = re.match(r"^(.*?):(\d+):(.*)$", line)
        if not m:
            continue
        path = m.group(1)
        if path.startswith("./"):
            path = path[2:]
        hits.append({"path": path, "line": int(m.group(2)),
                     "text": m.group(3).strip()[:240]})
        if len(hits) >= limit:
            break
    return hits


def global_replace(base: Path, query: str, repl: str, case=False,
                   regex=False, word=False, excludes=None):
    """Replace in text files under base; returns (files, count, truncated)."""
    import re as _re
    pat = query if regex else _re.escape(query)
    if word:
        pat = r"\b(?:" + pat + r")\b"
    try:
        rx = _re.compile(pat, 0 if case else _re.IGNORECASE)
    except _re.error as e:
        raise ValueError(f"正则不对：{e}")
    # candidate files via rg -l with same filters as search
    files, truncated = [], False
    if shutil.which("rg"):
        args = ["rg", "-l", "--hidden", "--no-ignore", "--max-filesize", "2M"]
        if not regex:
            args.append("-F")
        if not case:
            args.append("-i")
        if word:
            args.append("-w")
        for ext_name in sorted(TEXT_EXTS):
            args += ["-g", f"*.{ext_name}"]
        for name in sorted(TEXT_NAMES):
            args += ["-g", name]
        for skip in (DEFAULT_EXCLUDES if excludes is None else excludes):
            if skip in Path(rel_of(base)).parts:
                continue
            args += ["-g", f"!**/{skip}/**"]
        if not AUTH_PASSWORD:
            for part in sorted(BLOCKED_PARTS):
                args += ["-g", f"!**/{part}/**", "-g", f"!**/{part}"]
            for pre in BLOCKED_PREFIXES:
                args += ["-g", f"!{pre}/**"]
        args += ["--", query, rel_of(base) or "."]
        try:
            out = subprocess.run(args, cwd=ROOT, capture_output=True,
                                 text=True, timeout=180)
            files = [ROOT / ln for ln in out.stdout.splitlines() if ln]
        except subprocess.TimeoutExpired:
            truncated = True
    else:
        files = [f for f in walk_files(base) if is_text_file(f)]
    changed, total = 0, 0
    for f in files[:2000]:
        try:
            if not f.is_file() or f.stat().st_size > MAX_EDIT:
                continue
            raw = f.read_bytes()
            if b"\x00" in raw[:8192]:
                continue
            text = raw.decode("utf-8", errors="strict")
        except (OSError, UnicodeDecodeError):
            continue
        new, n = rx.subn(repl, text)
        if n and new != text:
            tmp = f.with_name(f.name + ".tmp-save")
            tmp.write_bytes(new.encode())
            os.replace(tmp, f)
            changed += 1
            total += n
    if len(files) > 2000:
        truncated = True
    return changed, total, truncated


def parse_excludes(raw):
    if raw is None:
        return None
    if isinstance(raw, list):
        raw = ",".join(raw)
    return [x.strip().strip("/") for x in str(raw).split(",")
            if x.strip() and "/" not in x.strip().strip("/")]


JOBS = {}


def start_job(kind, fn):
    jid = uuid.uuid4().hex[:12]
    JOBS[jid] = {"kind": kind, "done": False, "result": None, "error": None,
                 "started": time.time()}
    # prune old jobs
    for k in [k for k, v in JOBS.items()
              if v["done"] and time.time() - v["started"] > 600]:
        del JOBS[k]

    def run():
        try:
            JOBS[jid]["result"] = fn()
        except Exception as e:  # noqa: BLE001
            JOBS[jid]["error"] = str(e)
        JOBS[jid]["done"] = True

    threading.Thread(target=run, daemon=True).start()
    return jid


def walk_files(base: Path, limit=8000):
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames
                       if d not in SKIP_DIRS and not is_blocked(Path(dirpath) / d)]
        for name in sorted(filenames):
            f = Path(dirpath) / name
            if is_blocked(f):
                continue
            out.append(f)
            if len(out) >= limit:
                return out
    return out


LOGIN_PAGE = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>文件管理 · 登录</title>
<style>
*{box-sizing:border-box}body{margin:0;min-height:100dvh;display:flex;align-items:center;justify-content:center;
font-family:system-ui,-apple-system,"Segoe UI",sans-serif;background:#1e1e1e;color:#ddd;padding:16px}
.card{width:min(360px,100%);background:#252526;border:1px solid #3c3c3c;border-radius:12px;padding:28px 24px}
h1{font-size:18px;margin:0 0 4px}.sub{color:#999;font-size:13px;margin-bottom:20px}
label{display:block;font-size:13px;color:#bbb;margin:14px 0 6px}
input[type=text],input[type=password]{width:100%;padding:10px 12px;border-radius:8px;border:1px solid #3c3c3c;
background:#1e1e1e;color:#eee;font-size:15px;outline:none}
input:focus{border-color:#0078d4}
.row{display:flex;align-items:center;gap:8px;margin-top:16px;font-size:14px;color:#bbb}
button{width:100%;margin-top:20px;padding:11px;border:0;border-radius:8px;background:#0078d4;color:#fff;
font-size:15px;cursor:pointer}button:active{opacity:.85}
.err{color:#f48771;font-size:13px;margin-top:12px;min-height:18px}
</style></head><body>
<form class="card" id="f" autocomplete="on">
<h1>文件管理</h1><div class="sub">请输入账号密码</div>
<label>用户名</label><input type="text" id="u" name="username" autocomplete="username">
<label>密码</label><input type="password" id="p" name="password" autocomplete="current-password">
<div class="row"><input type="checkbox" id="remember" checked><label for="remember" style="margin:0">保存密码到浏览器本地，下次自动登录</label></div>
<button type="submit">登录</button><div class="err" id="err"></div>
</form>
<script>
const u=document.getElementById('u'),pw=document.getElementById('p'),
rm=document.getElementById('remember'),err=document.getElementById('err');
try{
  if(new URLSearchParams(location.search).get('logout')){
    localStorage.removeItem('fm_user');localStorage.removeItem('fm_pass');
    sessionStorage.removeItem('fm_tried');
  }
  const su=localStorage.getItem('fm_user'),sp=localStorage.getItem('fm_pass');
  if(su)u.value=su; if(sp)pw.value=sp;
  if(su&&sp&&!sessionStorage.getItem('fm_tried')){
    sessionStorage.setItem('fm_tried','1'); login();
  }
}catch(e){}
async function login(){
  err.textContent='';
  try{
    const r=await fetch('/login',{method:'POST',headers:{'Content-Type':'application/json',
      'X-File-Manager':'1'},body:JSON.stringify({user:u.value,password:pw.value})});
    if(r.ok){
      try{
        if(rm.checked){localStorage.setItem('fm_user',u.value);localStorage.setItem('fm_pass',pw.value);}
        else{localStorage.removeItem('fm_user');localStorage.removeItem('fm_pass');}
      }catch(e){}
      location.href='/';
    }else{err.textContent='用户名或密码不对';}
  }catch(e){err.textContent='网络错误，再试一次';}
}
document.getElementById('f').addEventListener('submit',e=>{e.preventDefault();login();});
</script></body></html>"""


def render_home() -> bytes:
    """可选主页：应用跳转列表，读同目录 apps.json（FM_HOME_HOSTS 启用）。"""
    import html as _html
    apps = []
    try:
        apps = json.loads((Path(__file__).parent / "apps.json").read_text())
    except Exception:  # noqa: BLE001
        pass
    cards = []
    for app in apps:
        online = None
        check = app.get("check")
        if check:
            try:
                import urllib.request
                with urllib.request.urlopen(check, timeout=2) as r:
                    online = r.status == 200
            except Exception:  # noqa: BLE001
                online = False
        dot = "" if online is None else (
            '<span class="dot on"></span>' if online else '<span class="dot off"></span>')
        cards.append(
            f'<a class="card" href="{_html.escape(app.get("url", "#"))}">'
            f'<div class="icon">{_html.escape(app.get("icon", "🔗"))}</div>'
            f'<div class="name">{dot}{_html.escape(app.get("name", ""))}</div>'
            f'<div class="desc">{_html.escape(app.get("desc", ""))}</div></a>')
    page = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Bobo Home</title>
<style>
*{box-sizing:border-box}body{margin:0;min-height:100dvh;font-family:system-ui,-apple-system,"Segoe UI",sans-serif;
background:#1e1e1e;color:#ddd;padding:40px 20px}
.wrap{max-width:760px;margin:0 auto}h1{font-size:26px;margin:0 0 6px}
.sub{color:#999;font-size:14px;margin-bottom:28px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:14px}
.card{display:block;background:#252526;border:1px solid #3c3c3c;border-radius:12px;padding:20px;
text-decoration:none;color:#ddd;transition:border-color .15s,transform .15s}
.card:hover{border-color:#0078d4;transform:translateY(-2px)}
.icon{font-size:30px;margin-bottom:10px}.name{font-size:16px;font-weight:600;margin-bottom:6px}
.desc{color:#999;font-size:13px;line-height:1.5}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:7px;vertical-align:2px}
.dot.on{background:#4caf50}.dot.off{background:#f48771}
footer{color:#666;font-size:12px;margin-top:32px}
</style></head><body><div class="wrap">
<h1>🏠 Home</h1><div class="sub">应用入口</div>
<div class="grid">""" + "".join(cards) + """</div>
<footer>绿点 = 在线，红点 = 暂时不可用</footer>
</div></body></html>"""
    return page.encode()


class Handler(BaseHTTPRequestHandler):
    server_version = "FileManager/2.0"

    def log_message(self, fmt, *args):
        # No operation logs by default (Ken, 2026-12-29); FM_LOG=1 only
        # when troubleshooting.
        if os.environ.get("FM_LOG") == "1":
            # Method only, never the path: filenames are private even in
            # troubleshooting logs (Ken, 2026-12-29).
            sys.stderr.write("%s\n" % self.command)

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def session_token(self, expiry: int) -> str:
        sig = hmac.new(AUTH_PASSWORD.encode(), str(expiry).encode(),
                       "sha256").hexdigest()
        return f"{expiry}.{sig}"

    def cookie_ok(self) -> bool:
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "fm_session" and "." in value:
                expiry, _, _sig = value.partition(".")
                try:
                    if int(expiry) < time.time():
                        return False
                except ValueError:
                    return False
                return hmac.compare_digest(value, self.session_token(int(expiry)))
        return False

    def check_auth(self, redirect_login=False) -> bool:
        if not AUTH_PASSWORD:
            return True
        if self.cookie_ok():
            return True
        header = self.headers.get("Authorization", "")
        ok = False
        if header.startswith("Basic "):
            try:
                user, _, password = base64.b64decode(header[6:]).decode().partition(":")
                ok = hmac.compare_digest(user, AUTH_USER) and \
                    hmac.compare_digest(password, AUTH_PASSWORD)
            except Exception:  # noqa: BLE001
                ok = False
        if not ok:
            if redirect_login:
                self.send_response(302)
                self.send_header("Location", "/login")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                time.sleep(0.5)
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="file-manager"')
                self.send_header("Content-Length", "0")
                self.end_headers()
        return ok

    def guard_mutation(self) -> bool:
        if self.headers.get("X-File-Manager") != "1":
            self.send_json({"error": "缺少请求头"}, 403)
            return False
        origin = self.headers.get("Origin", "")
        if origin:
            origin_host = urllib.parse.urlparse(origin).hostname
            host = (self.headers.get("Host") or "").split(":")[0]
            if origin_host not in ("localhost", "127.0.0.1", host):
                self.send_json({"error": "来源不允许"}, 403)
                return False
        return True

    def read_json(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def serve_file(self, f: Path, download=False):
        data = f.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type_of(f))
        self.send_header("Cache-Control", "no-store")
        if download:
            self.send_header("Content-Disposition",
                             "attachment; filename*=UTF-8''" + urllib.parse.quote(f.name))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


    # ---------- WebDAV (/dav/<path>, same Basic Auth) ----------
    def dav_path(self):
        u = urllib.parse.urlparse(self.path)
        rel = urllib.parse.unquote(u.path[5:]) if u.path.startswith("/dav/") else ""
        return resolve(rel.strip("/"))

    def dav_href(self, f: Path) -> str:
        rel = rel_of(f)
        href = "/dav/" + urllib.parse.quote(rel)
        if f.is_dir() and not href.endswith("/"):
            href += "/"
        return href

    def dav_prop(self, f: Path) -> str:
        from xml.sax.saxutils import escape as xesc
        st = f.stat()
        is_dir = f.is_dir()
        modified = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(st.st_mtime))
        return ("<D:response><D:href>" + xesc(self.dav_href(f)) + "</D:href>"
                "<D:propstat><D:prop>"
                "<D:displayname>" + xesc(f.name or "dav") + "</D:displayname>"
                "<D:resourcetype>" + ("<D:collection/>" if is_dir else "") + "</D:resourcetype>"
                + ("" if is_dir else "<D:getcontentlength>%d</D:getcontentlength>" % st.st_size)
                + ("" if is_dir else "<D:getcontenttype>%s</D:getcontenttype>" % xesc(content_type_of(f)))
                + "<D:getlastmodified>" + modified + "</D:getlastmodified>"
                "</D:prop><D:status>HTTP/1.1 200 OK</D:status></D:propstat></D:response>")

    def dav_send(self, code, body=b"", ctype="application/xml; charset=utf-8"):
        self.send_response(code)
        self.send_header("DAV", "1, 2")
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def do_OPTIONS(self):
        if not self.check_auth():
            return
        self.send_response(200)
        self.send_header("DAV", "1, 2")
        self.send_header("Allow", "OPTIONS, GET, HEAD, PUT, DELETE, MKCOL, MOVE, COPY, PROPFIND")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_PROPFIND(self):
        if not self.check_auth():
            return
        # drain request body if any
        n = int(self.headers.get("Content-Length") or 0)
        if n:
            self.rfile.read(n)
        try:
            f = self.dav_path()
        except Exception:
            return self.dav_send(403)
        if is_blocked(f) or not f.exists():
            return self.dav_send(404)
        depth = self.headers.get("Depth", "1")
        props = [self.dav_prop(f)]
        if f.is_dir() and depth != "0":
            for child in sorted(f.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
                if is_blocked(child):
                    continue
                try:
                    props.append(self.dav_prop(child))
                except OSError:
                    continue
        body = ('<?xml version="1.0" encoding="utf-8"?>'
                '<D:multistatus xmlns:D="DAV:">' + "".join(props) + "</D:multistatus>").encode()
        self.dav_send(207, body)

    def do_PUT(self):
        if not self.check_auth():
            return
        try:
            f = self.dav_path()
        except Exception:
            return self.dav_send(403)
        if is_blocked(f) or f == ROOT:
            return self.dav_send(403)
        if f.is_dir():
            return self.dav_send(405)
        if not f.parent.is_dir():
            return self.dav_send(409)
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_UPLOAD:
            return self.dav_send(413)
        existed = f.exists()
        data = self.rfile.read(n) if n else b""
        tmp = f.with_name(f.name + ".tmp-dav")
        tmp.write_bytes(data)
        os.replace(tmp, f)
        self.dav_send(204 if existed else 201)

    def do_DELETE(self):
        if not self.check_auth():
            return
        try:
            f = self.dav_path()
        except Exception:
            return self.dav_send(403)
        if is_blocked(f) or f == ROOT:
            return self.dav_send(403)
        if not f.exists():
            return self.dav_send(404)
        if f.is_dir():
            shutil.rmtree(f)
        else:
            f.unlink()
        self.dav_send(204)

    def do_MKCOL(self):
        if not self.check_auth():
            return
        try:
            f = self.dav_path()
        except Exception:
            return self.dav_send(403)
        if is_blocked(f) or f == ROOT or f.exists():
            return self.dav_send(405)
        if not f.parent.is_dir():
            return self.dav_send(409)
        f.mkdir()
        self.dav_send(201)

    def _dav_move_copy(self, copy=False):
        if not self.check_auth():
            return
        try:
            src = self.dav_path()
            dest_url = urllib.parse.urlparse(self.headers.get("Destination", ""))
            if not dest_url.path.startswith("/dav/"):
                return self.dav_send(400)
            dst = resolve(urllib.parse.unquote(dest_url.path[5:]).strip("/"))
        except Exception:
            return self.dav_send(403)
        if is_blocked(src) or is_blocked(dst) or src == ROOT or dst == ROOT:
            return self.dav_send(403)
        if not src.exists():
            return self.dav_send(404)
        if not dst.parent.is_dir():
            return self.dav_send(409)
        existed = dst.exists()
        if existed:
            if self.headers.get("Overwrite", "T").upper() == "F":
                return self.dav_send(412)
            if dst.is_dir():
                shutil.rmtree(dst)
            else:
                dst.unlink()
        if copy:
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
        else:
            shutil.move(str(src), str(dst))
        self.dav_send(204 if existed else 201)

    def do_MOVE(self):
        self._dav_move_copy(copy=False)

    def do_COPY(self):
        self._dav_move_copy(copy=True)

    def do_HEAD(self):
        u = urllib.parse.urlparse(self.path)
        if u.path.startswith("/dav"):
            if not self.check_auth():
                return
            try:
                f = self.dav_path()
            except Exception:
                return self.dav_send(403)
            if is_blocked(f) or not f.is_file():
                return self.dav_send(404)
            self.send_response(200)
            self.send_header("Content-Type",
                             content_type_of(f))
            self.send_header("Content-Length", str(f.stat().st_size))
            self.end_headers()
            return
        self.dav_send(404)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        host = (self.headers.get("Host") or "").split(":")[0]
        if host in HOME_HOSTS and u.path == "/":
            body = render_home()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/login":
            body = LOGIN_PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == "/logout":
            self.send_response(302)
            self.send_header("Location", "/login?logout=1")
            self.send_header("Set-Cookie", "fm_session=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if u.path != "/healthz" and not self.check_auth(redirect_login=(u.path == "/")):
            return
        try:
            if u.path == "/":
                body = PAGE.replace("__EXCLUDES_JSON__",
                                json.dumps(DEFAULT_EXCLUDES)).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif u.path == "/healthz":
                self.send_json({"ok": True})
            elif u.path == "/dav" or u.path.startswith("/dav/"):
                f = self.dav_path()
                if is_blocked(f) or not f.exists():
                    return self.send_json({"error": "不存在"}, 404)
                if f.is_dir():
                    return self.do_PROPFIND()
                self.serve_file(f, download=True)
            elif u.path.startswith("/raw/"):
                f = resolve(urllib.parse.unquote(u.path[5:]))
                if not f.is_file():
                    return self.send_json({"error": "不是文件"}, 400)
                self.serve_file(f)
            elif u.path == "/api/list":
                d = resolve(q.get("path", [""])[0])
                if not d.is_dir():
                    return self.send_json({"error": "不是目录"}, 400)
                items = []
                for child in sorted(d.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
                    if is_blocked(child):
                        continue
                    try:
                        st = child.stat()
                    except OSError:
                        continue
                    items.append({"name": child.name,
                                  "path": (rel_of(d) + "/" + child.name).strip("/"),
                                  "dir": child.is_dir(), "size": st.st_size,
                                  "mtime": int(st.st_mtime)})
                self.send_json({"path": rel_of(d), "items": items})
            elif u.path == "/api/read":
                f = resolve(q.get("path", [""])[0])
                if not f.is_file():
                    return self.send_json({"error": "不是文件"}, 400)
                size = f.stat().st_size
                if size > MAX_EDIT:
                    return self.send_json({"error": f"文件 {size} 字节，超过可编辑上限 2 MiB，可下载查看"}, 413)
                raw = f.read_bytes()
                if b"\x00" in raw[:8192]:
                    return self.send_json({"error": "二进制文件，不能在线编辑，可下载"}, 415)
                self.send_json({"path": rel_of(f), "size": size,
                                "content": raw.decode("utf-8", errors="replace")})
            elif u.path == "/api/files":
                d = resolve(q.get("path", [""])[0])
                if not d.is_dir():
                    return self.send_json({"error": "不是目录"}, 400)
                self.send_json({"files": [rel_of(f) for f in walk_files(d)]})
            elif u.path == "/api/search":
                d = resolve(q.get("path", [""])[0])
                if not d.is_dir():
                    return self.send_json({"error": "不是目录"}, 400)
                query = q.get("q", [""])[0]
                if not query.strip():
                    return self.send_json({"hits": [], "truncated": False, "ms": 0})
                hits, truncated, ms = full_text_search(
                    d, query,
                    case=q.get("case", ["0"])[0] == "1",
                    regex=q.get("regex", ["0"])[0] == "1",
                    word=q.get("word", ["0"])[0] == "1")
                self.send_json({"hits": hits, "truncated": truncated, "ms": ms})
            elif u.path == "/api/search/start":
                d = resolve(q.get("path", [""])[0])
                if not d.is_dir():
                    return self.send_json({"error": "不是目录"}, 400)
                query = q.get("q", [""])[0]
                if not query.strip():
                    return self.send_json({"error": "搜索词为空"}, 400)
                kw = dict(case=q.get("case", ["0"])[0] == "1",
                          regex=q.get("regex", ["0"])[0] == "1",
                          word=q.get("word", ["0"])[0] == "1",
                          excludes=parse_excludes(q.get("exclude", [None])[0]))
                jid = start_job("search",
                                lambda: full_text_search(d, query, **kw))
                self.send_json({"job": jid})
            elif u.path == "/api/job":
                job = JOBS.get(q.get("id", [""])[0])
                if not job:
                    return self.send_json({"error": "任务不存在或已过期"}, 404)
                if not job["done"]:
                    return self.send_json({"done": False})
                if job["error"]:
                    return self.send_json({"done": True, "error": job["error"]})
                r = job["result"]
                if job["kind"] == "search":
                    hits, truncated, ms = r
                    off = int(q.get("offset", ["0"])[0] or 0)
                    self.send_json({"done": True, "hits": hits[off:off + 500],
                                    "total": len(hits), "truncated": truncated,
                                    "ms": ms})
                else:
                    files, count, truncated = r
                    self.send_json({"done": True, "files": files,
                                    "count": count, "truncated": truncated})
            elif u.path == "/api/download":
                f = resolve(q.get("path", [""])[0])
                if not f.is_file():
                    return self.send_json({"error": "不是文件"}, 400)
                self.serve_file(f, download=True)
            else:
                self.send_json({"error": "not found"}, 404)
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            self.send_json({"error": str(e)}, 500)

    def do_POST(self):
        u0 = urllib.parse.urlparse(self.path)
        if u0.path == "/login":
            if not AUTH_PASSWORD:
                return self.send_json({"ok": True})
            try:
                d = self.read_json()
            except Exception:  # noqa: BLE001
                return self.send_json({"error": "格式不对"}, 400)
            ok = hmac.compare_digest(str(d.get("user", "")), AUTH_USER) and \
                hmac.compare_digest(str(d.get("password", "")), AUTH_PASSWORD)
            if not ok:
                time.sleep(0.5)
                return self.send_json({"error": "用户名或密码不对"}, 401)
            expiry = int(time.time()) + 30 * 24 * 3600
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
            body = json.dumps({"ok": True}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Set-Cookie",
                             f"fm_session={self.session_token(expiry)}; Path=/; "
                             f"Max-Age={30 * 24 * 3600}; HttpOnly; SameSite=Lax{secure}")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if not self.check_auth():
            return
        if not self.guard_mutation():
            return
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path == "/api/save":
                d = self.read_json()
                f = resolve(d["path"])
                if f == ROOT or f.is_dir():
                    return self.send_json({"error": "目标不是文件"}, 400)
                content = d["content"].encode()
                if len(content) > MAX_EDIT:
                    return self.send_json({"error": "内容超过 2 MiB 上限"}, 413)
                tmp = f.with_name(f.name + ".tmp-save")
                tmp.write_bytes(content)
                os.replace(tmp, f)
                self.send_json({"ok": True, "size": len(content)})
            elif u.path == "/api/replace":
                d = self.read_json()
                base = resolve(d.get("path", ""))
                if not base.is_dir():
                    return self.send_json({"error": "不是目录"}, 400)
                if not str(d.get("q", "")).strip():
                    return self.send_json({"error": "搜索词为空"}, 400)
                kw = dict(case=bool(d.get("case")),
                          regex=bool(d.get("regex")),
                          word=bool(d.get("word")),
                          excludes=parse_excludes(d.get("exclude")))
                jid = start_job("replace", lambda: global_replace(
                    base, d["q"], d.get("repl", ""), **kw))
                self.send_json({"job": jid})
            elif u.path == "/api/create":
                d = self.read_json()
                p = resolve(d["path"])
                if p.exists():
                    return self.send_json({"error": "已存在"}, 409)
                if d.get("type") == "dir":
                    p.mkdir(parents=True)
                else:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.touch()
                self.send_json({"ok": True})
            elif u.path == "/api/rename":
                d = self.read_json()
                p = resolve(d["path"])
                name = d["new_name"].strip()
                if not name or "/" in name or name in (".", ".."):
                    return self.send_json({"error": "名字不合法"}, 400)
                target = p.parent / name
                if target.exists():
                    return self.send_json({"error": "目标已存在"}, 409)
                p.rename(target)
                self.send_json({"ok": True})
            elif u.path == "/api/delete":
                d = self.read_json()
                p = resolve(d["path"])
                if p == ROOT:
                    return self.send_json({"error": "不能删根目录"}, 400)
                if p.is_dir():
                    p.rmdir()
                else:
                    p.unlink()
                self.send_json({"ok": True})
            elif u.path == "/api/upload":
                d = resolve(q.get("path", [""])[0])
                name = os.path.basename(q.get("name", [""])[0])
                if not name or not d.is_dir():
                    return self.send_json({"error": "上传目标不合法"}, 400)
                n = int(self.headers.get("Content-Length") or 0)
                if n > MAX_UPLOAD:
                    return self.send_json({"error": "文件超过 50 MiB 上限"}, 413)
                (d / name).write_bytes(self.rfile.read(n))
                self.send_json({"ok": True})
            else:
                self.send_json({"error": "not found"}, 404)
        except FileNotFoundError:
            self.send_json({"error": "文件不存在"}, 404)
        except OSError as e:
            self.send_json({"error": str(e)}, 400)
        except Exception as e:  # noqa: BLE001
            self.send_json({"error": str(e)}, 500)


if __name__ == "__main__":
    if not ROOT.is_dir():
        sys.exit(f"根目录不存在: {ROOT}")
    print(f"文件管理: http://localhost:{PORT}/  根目录 {ROOT}  "
          f"密码{'开' if AUTH_PASSWORD else '关'}", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
