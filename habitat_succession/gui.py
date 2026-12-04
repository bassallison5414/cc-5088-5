"""独立图形入口：本地 Web GUI（仅用标准库，启动后自动打开浏览器）。

运行：python3 -m habitat_succession.gui
打开后默认载入“弃耕农田样带”，可切换年份、季相、引擎、标记休耕区、
逐块回看当季起效的栖地条件，并能复制输入试另一种情况。
"""

from __future__ import annotations

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

from . import engines
from .input_data import SCENARIOS, get_scenario, make_variant

HOST = "127.0.0.1"
PORT = 8723


def _run_payload(params: dict) -> dict:
    key = params.get("scenario", "s7_mini_transect")
    engine = params.get("engine", "ordered")
    scenario = get_scenario(key)
    scenario["engine"] = engine

    # 休耕区切换：GUI 可临时把指定地块标为休耕
    fallow = params.get("fallow")
    if fallow:
        ids = {int(x) for x in fallow.split(",") if x != ""}
        for p in scenario["plots"]:
            if p["pid"] in ids:
                p["fallow"] = True

    # 输入副本试参：覆盖扰动强度 / 种子
    patch: dict = {}
    if params.get("intensity"):
        inten = float(params["intensity"])
        for ev in scenario["events"]:
            if ev["kind"] == "disturbance":
                ev["intensity"] = inten
        scenario["derived_from"] = key
    if params.get("seed"):
        patch["seed"] = int(params["seed"])
        scenario["seed"] = int(params["seed"])

    return engines.run(scenario)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):  # 静音
        pass

    def _send(self, obj, code=200, ctype="application/json"):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            self._send(PAGE, ctype="text/html")
            return
        if parsed.path == "/api/scenarios":
            self._send([{"key": k, "name": v["name"],
                         "plots": len(v["plots"]),
                         "years": v["years"]} for k, v in SCENARIOS.items()])
            return
        if parsed.path == "/api/run":
            params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            try:
                self._send(_run_payload(params))
            except Exception as exc:  # noqa: BLE001
                self._send({"error": str(exc)}, code=400)
            return
        self._send({"error": "not found"}, code=404)


PAGE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>栖地演替 · 弃耕农田样带</title>
<style>
  :root { font-family: "PingFang SC","Microsoft YaHei",sans-serif; }
  body { margin:0; background:#f4f1e8; color:#24301f; }
  header { background:#2f4a2e; color:#f3f6ec; padding:12px 20px; }
  header h1 { margin:0; font-size:18px; }
  header p { margin:4px 0 0; font-size:12px; opacity:.85; }
  .wrap { display:flex; gap:16px; padding:16px; flex-wrap:wrap; }
  .panel { background:#fff; border-radius:10px; padding:14px 16px;
           box-shadow:0 1px 4px rgba(0,0,0,.12); }
  .controls { flex:1 1 260px; min-width:240px; }
  .stage { flex:2 1 520px; min-width:320px; }
  label { display:block; font-size:13px; margin:10px 0 4px; color:#41503a; }
  select,input,button { font:inherit; padding:6px 8px; border:1px solid #b9c3ad;
           border-radius:6px; width:100%; box-sizing:border-box; }
  button { background:#4f7a3f; color:#fff; border:none; cursor:pointer; margin-top:10px; }
  button.sec { background:#7a8a6a; }
  .row { display:flex; gap:8px; }
  .row > * { flex:1; }
  .transect { display:flex; gap:6px; flex-wrap:wrap; margin-top:8px; }
  .cell { width:84px; border:2px solid transparent; border-radius:8px; padding:8px 6px;
          text-align:center; cursor:pointer; color:#fff; font-size:12px; position:relative; }
  .cell.sel { border-color:#d28b1f; }
  .cell.fallow::after { content:"休耕"; position:absolute; top:2px; right:4px;
          font-size:10px; background:rgba(0,0,0,.35); padding:1px 4px; border-radius:4px; }
  .cell .pid { font-weight:bold; font-size:14px; }
  .legend { display:flex; gap:8px; flex-wrap:wrap; margin-top:12px; font-size:12px; }
  .legend span { display:inline-flex; align-items:center; gap:4px; }
  .sw { width:14px; height:14px; border-radius:3px; display:inline-block; }
  table { border-collapse:collapse; width:100%; font-size:12px; margin-top:8px; }
  td,th { border:1px solid #dde3d4; padding:4px 6px; text-align:left; }
  .log { max-height:220px; overflow:auto; font-size:12px; background:#f7f8f2;
         border:1px solid #dde3d4; border-radius:6px; padding:8px; margin-top:8px; }
  .log .rb { color:#a33; } .log .pm { color:#2a6b2f; }
  .muted { color:#77836c; font-size:12px; }
  h2 { font-size:15px; margin:0 0 6px; }
</style>
</head>
<body>
<header>
  <h1>栖地演替模拟 · 弃耕农田样带</h1>
  <p>独立图形入口：选择场景即可开始。逐季色块 + 当季栖地条件，结果由固定随机种子复现。</p>
</header>
<div class="wrap">
  <div class="panel controls">
    <h2>输入</h2>
    <label>场景（弃耕农田样带）</label>
    <select id="scenario"></select>
    <label>结算引擎</label>
    <select id="engine">
      <option value="ordered">按季内次序结算</option>
      <option value="batch">按年末汇总更新</option>
    </select>
    <div class="row">
      <div><label>年份</label><select id="year"></select></div>
      <div><label>季相</label><select id="phase"></select></div>
    </div>
    <label>休耕区地块（逗号分隔，留空清除）</label>
    <input id="fallow" placeholder="例如 3,4">
    <label>输入副本试参：扰动强度（留空用原值）</label>
    <input id="intensity" placeholder="0.0–1.0">
    <label>随机种子（留空用原值）</label>
    <input id="seed" placeholder="例如 20261204">
    <button onclick="run()">运行 / 刷新色块</button>
    <button class="sec" onclick="toggleFallow()">切换选中地块为休耕区</button>
    <p class="muted">点击任意地块查看该季起效的栖地条件；切换年份/季相后色块即时更新。</p>
  </div>

  <div class="panel stage">
    <h2 id="title">演替阶段色块</h2>
    <div class="transect" id="transect"></div>
    <div class="legend" id="legend"></div>
    <h2 style="margin-top:16px">选中地块的当季栖地条件</h2>
    <div id="detail" class="muted">点击地块查看。</div>
    <h2 style="margin-top:16px">事件与结算日志（含土壤余量 / 状态回退）</h2>
    <div class="log" id="log"></div>
    <div id="map" style="margin-top:12px"></div>
  </div>
</div>

<script>
let DATA=null, SEL=0, NAMES=[], COLORS=[];
const $ = id => document.getElementById(id);
function qs(){return new URLSearchParams({
  scenario:$("scenario").value, engine:$("engine").value,
  fallow:$("fallow").value, intensity:$("intensity").value, seed:$("seed").value});}
async function loadScenarios(){
  const list = await (await fetch("/api/scenarios")).json();
  $("scenario").innerHTML = list.map(s=>`<option value="${s.key}">${s.name}</option>`).join("");
  $("scenario").value = "s7_mini_transect";
  await run();
}
async function run(){
  DATA = await (await fetch("/api/run?"+qs().toString())).json();
  if(DATA.error){alert(DATA.error);return;}
  NAMES=DATA.stage_names; COLORS=DATA.stage_colors;
  $("title").textContent = DATA.scenario + "（" +
    ($("engine").value==="ordered"?"季内次序":"年末汇总")+"引擎）";
  // 年份/季相下拉
  const yrs = DATA.timeline.map(t=>t.year);
  $("year").innerHTML = yrs.map(y=>`<option>${y}</option>`).join("");
  $("year").value = String(yrs[yrs.length-1]);
  fillPhases(); render();
}
function fillPhases(){
  const yr = DATA.timeline.find(t=>t.year===parseInt($("year").value));
  $("phase").innerHTML = Object.keys(yr.phases).map(p=>`<option>${p}</option>`).join("");
}
function curSnap(){
  const yr = DATA.timeline.find(t=>t.year===parseInt($("year").value));
  return yr.phases[$("phase").value];
}
function render(){
  const snap = curSnap();
  $("transect").innerHTML = snap.map((p,i)=>`
    <div class="cell ${i===SEL?"sel":""} ${p.fallow?"fallow":""}"
         style="background:${COLORS[p.stage]}" onclick="SEL=${i};render();detail()">
      <div class="pid">地块 ${i}</div><div>${NAMES[p.stage]}</div>
      <div>覆盖 ${(p.cover*100).toFixed(0)}%</div>
    </div>`).join("");
  $("legend").innerHTML = NAMES.map((n,i)=>
    `<span><i class="sw" style="background:${COLORS[i]}"></i>${n}</span>`).join("");
  detail(); renderLog(); renderMap();
}
function detail(){
  const p = curSnap()[SEL];
  const rows = Object.entries({
    "演替阶段":NAMES[p.stage], "植被覆盖":(p.cover*100).toFixed(1)+"%",
    "土壤储备":p.soil, "距下一阶段土壤余量":p.soil_margin,
    "扰动后安静年数":p.years_undisturbed,
    "已建立物种":(p.established||[]).join("、")||"—",
    "土壤种子库":JSON.stringify(p.seedbank),
    "休耕":p.fallow?"是":"否", "末次扰动":p.last_disturb||"—"
  }).map(([k,v])=>`<tr><th>${k}</th><td>${v}</td></tr>`).join("");
  $("detail").innerHTML = `<table>${rows}</table>`;
}
function renderLog(){
  const y = parseInt($("year").value);
  const items = DATA.log.filter(e=>e.year===y).map(e=>{
    const cls = e.type==="rollback"?"rb":(e.type.includes("promotion")?"pm":"");
    const txt = e.detail || `${e.type} ${e.effect?JSON.stringify(e.effect):""} ${e.emerged?JSON.stringify(e.emerged):""} ${e.added?JSON.stringify(e.added):""}`;
    return `<div class="${cls}">[${e.phase}] 地块${e.pid} · ${txt}</div>`;
  });
  $("log").innerHTML = items.join("") || "<span class='muted'>本年无事件。</span>";
}
function renderMap(){
  if(!DATA.map_decisions){$("map").innerHTML="";return;}
  $("map").innerHTML = "<h2>旧地图保留范围判决（第二年真实出苗）</h2><table>"+
    DATA.map_decisions.map(d=>`<tr><th>地块${d.pid}</th><td>旧范围 ${d.map_range.join("–")}</th>
      <td>出苗=${d.observed_name}</td><td>${d.verdict}</td></tr>`).join("")+"</table>";
}
function toggleFallow(){
  const cur = $("fallow").value ? $("fallow").value.split(",").map(Number) : [];
  const idx = cur.indexOf(SEL);
  if(idx>=0) cur.splice(idx,1); else cur.push(SEL);
  $("fallow").value = cur.sort((a,b)=>a-b).join(",");
  run();
}
$("year").onchange = ()=>{fillPhases();render();};
$("phase").onchange = render;
$("engine").onchange = run;
$("scenario").onchange = run;
loadScenarios();
</script>
</body>
</html>"""


def serve() -> None:
    httpd = ThreadingHTTPServer((HOST, PORT), Handler)
    url = f"http://{HOST}:{PORT}/"
    print(f"栖地演替图形入口已启动：{url}")
    print("在浏览器打开上述地址；按 Ctrl+C 停止。")
    threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    serve()
