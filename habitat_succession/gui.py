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
from . import rules as R
from .input_data import SCENARIOS, get_scenario
from .previewer import Previewer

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


def _graph_payload(params: dict) -> dict:
    graph = R.build_rule_graph()
    key = params.get("scenario")
    if key:
        audit = R.audit_map({**get_scenario(key), "key": key}, graph)
        return {"fingerprint": R.rule_fingerprint(graph),
                "graph": graph.to_dict(),
                "unreachable_stages": R.unreachable_stages(graph),
                "disturbance_gated_cycles": R.disturbance_gated_cycles(graph),
                "map_audit": audit.to_dict(),
                "reference_problems": R.check_references(graph, SCENARIOS)}
    return {"fingerprint": R.rule_fingerprint(graph),
            "graph": graph.to_dict(),
            "unreachable_stages": R.unreachable_stages(graph),
            "disturbance_gated_cycles": R.disturbance_gated_cycles(graph),
            "compatibility": R.compatibility_list(SCENARIOS, graph)}


def _preview_payload(params: dict) -> dict:
    """一次性扰动预演：最短季节序列 + 删除扰动源后的失效复核。"""
    key = params.get("scenario", "s7_mini_transect")
    pid = int(params.get("pid", 0))
    target = int(params.get("target_stage", 1))
    intensity = float(params.get("intensity", 0.6))
    when = params.get("when", "pre_seed")

    pv = Previewer(get_scenario(key))
    route = pv.shortest_route(pid, target, intensity=intensity, when=when)
    before = pv.verify_route(route)

    # 删除一次性扰动源：曾经生成的路线必须失效
    removed = pv.remove_disturbance_source(pid=pid)
    after = pv.verify_route(route)
    return {
        "scenario": key,
        "route_before_removal": before,
        "removed_sources": removed,
        "route_after_removal": after,
        "route_invalid_after_removal": (not after["ok"]) and removed > 0,
    }


def _checkpoint_payload(params: dict) -> dict:
    """生态关卡视图：试验前/后两份样带并排，便于核对色块。"""
    key = params.get("scenario", "s4_fallow_transect")
    year = int(params.get("year", 1))
    base = get_scenario(key)
    base["engine"] = "ordered"

    before = engines.run(base)
    # 试验后：在指定年份对全部非休耕地块追加一次一次性扰动
    after_sc = get_scenario(key)
    after_sc["engine"] = "ordered"
    after_sc.setdefault("events", []).append({
        "year": max(1, min(year, after_sc["years"])),
        "kind": "disturbance", "when": "pre_seed", "order": 0,
        "plots": [p["pid"] for p in after_sc["plots"] if not p.get("fallow")],
        "intensity": float(params.get("intensity", 0.7)), "one_shot": True})
    after = engines.run(after_sc)

    def pick(result):
        yi = min(year, len(result["timeline"])) - 1
        yr = result["timeline"][yi]
        phase = "冬季休眠" if "冬季休眠" in yr["phases"] else \
            list(yr["phases"])[-1]
        return {"year": yr["year"], "phase": phase,
                "cells": yr["phases"][phase]}

    return {"scenario": key, "stage_names": before["stage_names"],
            "stage_colors": before["stage_colors"],
            "before": pick(before), "after": pick(after)}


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
        if parsed.path == "/api/graph":
            params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            try:
                self._send(_graph_payload(params))
            except Exception as exc:  # noqa: BLE001
                self._send({"error": str(exc)}, code=400)
            return
        if parsed.path == "/api/preview":
            params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            try:
                self._send(_preview_payload(params))
            except Exception as exc:  # noqa: BLE001
                self._send({"error": str(exc)}, code=400)
            return
        if parsed.path == "/api/checkpoint":
            params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
            try:
                self._send(_checkpoint_payload(params))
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
  .tools { flex:1 1 320px; min-width:280px; }
  .edge { font-size:12px; background:#f7f8f2; border:1px solid #dde3d4;
          border-radius:6px; padding:5px 7px; margin:4px 0; }
  .edge .k { font-weight:bold; color:#4f7a3f; }
  .edge.roll { border-left:4px solid #b5651d; }
  .badge { display:inline-block; font-size:11px; padding:1px 6px; border-radius:8px;
           margin-left:4px; }
  .badge.ok { background:#dcecd2; color:#2a6b2f; }
  .badge.warn { background:#f6e0c2; color:#9a5b12; }
  .badge.bad { background:#f3d3d3; color:#a33; }
  .cp { display:flex; gap:10px; flex-wrap:wrap; margin-top:6px; }
  .cp .lane { flex:1 1 220px; min-width:200px; }
  .cp .lane h3 { font-size:13px; margin:0 0 4px; color:#41503a; }
  .mini { display:flex; gap:4px; flex-wrap:wrap; }
  .mini .c { width:42px; height:42px; border-radius:6px; color:#fff; font-size:11px;
             display:flex; align-items:center; justify-content:center; text-align:center; }
  .route { display:flex; gap:2px; flex-wrap:wrap; margin-top:6px; }
  .route .sw2 { width:22px; height:22px; border-radius:4px; }
  table.tight td,table.tight th{ font-size:11px; padding:3px 5px; }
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

  <div class="panel tools">
    <h2>转移图检查器（规则资产可运行化）</h2>
    <p class="muted">从 model.py 规则派生转移边，识别永远走不到的阶段与只能经扰动恢复的循环；
       并区分“当前地图缺少恢复事件”与“规则全集不允许恢复”。</p>
    <button onclick="loadGraph()">重算转移图与本地图可达条件</button>
    <div id="graphbox" style="margin-top:8px"></div>
  </div>

  <div class="panel tools">
    <h2>一次性扰动预演（最短季节序列）</h2>
    <div class="row">
      <div><label>目标地块序号</label><input id="pv_pid" type="number" value="0" min="0"></div>
      <div><label>目标阶段编号 0–4</label><input id="pv_target" type="number" value="1" min="0" max="4"></div>
    </div>
    <div class="row">
      <div><label>扰动强度</label><input id="pv_inten" type="number" value="0.6" step="0.05" min="0" max="1"></div>
      <div><label>时刻</label>
        <select id="pv_when"><option value="pre_seed">种子成熟前</option>
        <option value="post_seed">种子成熟后</option></select></div>
    </div>
    <button onclick="loadPreview()">预演最短路线并复核删除后失效</button>
    <div id="previewbox" style="margin-top:8px"></div>
  </div>

  <div class="panel tools" style="flex-basis:100%">
    <h2>生态关卡视图 · 试验前后两份弃耕农田样带</h2>
    <div class="row">
      <div><label>关卡年份</label><input id="cp_year" type="number" value="1" min="1"></div>
      <div><label>试验扰动强度</label><input id="cp_inten" type="number" value="0.7" step="0.05" min="0" max="1"></div>
    </div>
    <button onclick="loadCheckpoint()">并排核对演替阶段色块</button>
    <div id="checkpointbox" style="margin-top:8px"></div>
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
$("scenario").onchange = ()=>{run();loadGraph();};

const STATUS_BADGE = {
  reachable:["ok","实际抵达"], rule_forbidden:["bad","规则不允许恢复"],
  map_missing_recovery:["warn","地图缺恢复事件"],
  "not_reached_in_horizon":["ok","年程内未抵达"]};

async function loadGraph(){
  const key = $("scenario").value;
  const d = await (await fetch("/api/graph?scenario="+encodeURIComponent(key))).json();
  if(d.error){$("graphbox").innerHTML="<span class='muted'>"+d.error+"</span>";return;}
  const edges = d.graph.edges.map(e=>
    `<div class="edge ${e.kind==='rollback'?'roll':''}"><span class="k">[${e.kind}]</span>
      ${e.src_name}(${e.src}) → ${e.dst_name}(${e.dst})<div class="muted">${e.trigger}</div></div>`).join("");
  const cyc = d.disturbance_gated_cycles.map(c=>
    `<div class="muted">环：${c.loop.join(" → ")}（只能经扰动回退，恢复需 ${c.recovery_via.join("、")}）</div>`).join("");
  const aud = d.map_audit;
  const stages = aud ? Object.values(aud.per_stage).map(s=>{
    const b = STATUS_BADGE[s.status]||["",""];
    const fv = s.first_visit ? `首达${s.first_visit.year}年` : "未抵达";
    return `<tr><td><i class="sw" style="background:${s.color}"></i> ${s.name}</td>
      <td><span class="badge ${b[0]}">${b[1]}</span></td><td>${fv}</td>
      <td>安静年 ${s.quiet_years_available}/需${s.quiet_years_required}</td></tr>`;
  }).join("") : "";
  const refs = (d.reference_problems||[]).length
    ? d.reference_problems.map(p=>`<div class="badge bad">坏引用 ${p.scenario}: ${p.problem}</div>`).join("")
    : `<span class="badge ok">规则资产引用全部有效</span>`;
  $("graphbox").innerHTML =
    `<div class="muted">规则指纹 ${d.fingerprint}｜规则级不可达阶段：${(d.unreachable_stages||[]).join("、")||"无"}</div>
     <div style="margin-top:6px">${edges}</div>
     <h2 style="margin-top:10px">只能经扰动恢复的循环</h2>${cyc||"<span class='muted'>无</span>"}
     <h2 style="margin-top:10px">本地图实际推进读出的阶段可达性</h2>
     <table class="tight">${stages}</table>
     <div style="margin-top:8px">${refs}</div>`;
}

async function loadPreview(){
  const q = new URLSearchParams({scenario:$("scenario").value, pid:$("pv_pid").value,
    target_stage:$("pv_target").value, intensity:$("pv_inten").value, when:$("pv_when").value});
  const d = await (await fetch("/api/preview?"+q.toString())).json();
  if(d.error){$("previewbox").innerHTML="<span class='muted'>"+d.error+"</span>";return;}
  const r = d.route_before_removal.route;
  const head = r.reachable
    ? `<div>地块${r.target_pid} → ${r.target_stage_name}：最短 <b>${r.length_seasons}</b> 个季节，
       一次性扰动落在第 ${r.disturbance_year} 年（${r.disturbance.when}，强度 ${r.disturbance.intensity}）</div>
       <div class="route">${r.color_sequence.map(c=>`<i class="sw2" style="background:${c}"></i>`).join("")}</div>
       <table class="tight">${r.season_sequence.filter((_,i)=>i%3===0||i===r.season_sequence.length-1).map(s=>
         `<tr><td>${s.year}年/${s.phase}</td><td>${s.stage_name}</td>
         <td>土壤${s.soil}</td><td>安静${s.quiet_years}年</td></tr>`).join("")}</table>`
    : `<div class="badge bad">该年程内无法抵达目标阶段</div>`;
  const after = d.route_after_removal;
  const verdict = d.route_invalid_after_removal
    ? `<span class="badge bad">删除扰动源后路线已失效（${after.problems.join("；")}）</span>`
    : `<span class="badge ok">路线仍有效</span>`;
  $("previewbox").innerHTML = head +
    `<div style="margin-top:8px">删除一次性扰动源 ${d.removed_sources} 个：${verdict}</div>
     <div class="muted">复核以当前地图实际推进为准，实际可达阶段：${after.actual_reachable_stages.join("、")}</div>`;
}

function laneHtml(title, snap, colors, names){
  const cells = snap.cells.map(c=>
    `<div class="c" style="background:${colors[c.stage]}" title="${names[c.stage]}">${c.stage}</div>`).join("");
  return `<div class="lane"><h3>${title}（${snap.year}年 · ${snap.phase}）</h3><div class="mini">${cells}</div></div>`;
}

async function loadCheckpoint(){
  const q = new URLSearchParams({scenario:$("scenario").value,
    year:$("cp_year").value, intensity:$("cp_inten").value});
  const d = await (await fetch("/api/checkpoint?"+q.toString())).json();
  if(d.error){$("checkpointbox").innerHTML="<span class='muted'>"+d.error+"</span>";return;}
  $("checkpointbox").innerHTML =
    `<div class="muted">${d.scenario}：左为试验前样带，右为追加一次性扰动后的试验后样带（数字为阶段编号，颜色为演替阶段色块）。</div>
     <div class="cp">${laneHtml("试验前", d.before, d.stage_colors, d.stage_names)}
     ${laneHtml("试验后", d.after, d.stage_colors, d.stage_names)}</div>`;
}

loadScenarios().then(loadGraph);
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
