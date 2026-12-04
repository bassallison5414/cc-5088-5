"""对全部需求的可复现自动验证：python3 -m habitat_succession.tests.verify"""

from __future__ import annotations

import copy

from .. import engines
from .. import rules as R
from ..input_data import get_scenario, make_variant, SCENARIOS
from ..previewer import Previewer, map_fingerprint

PASS, FAIL = "通过", "失败"
results: list[tuple[str, str, str]] = []


def check(req: str, ok: bool, detail: str = "") -> None:
    results.append((req, PASS if ok else FAIL, detail))


def stages(result, year_idx=-1, phase=None):
    yr = result["timeline"][year_idx]
    key = phase or list(yr["phases"])[-1]
    return [p["stage"] for p in yr["phases"][key]]


def run(key, engine="ordered", **patch):
    sc = make_variant(key, patch) if patch else get_scenario(key)
    sc["engine"] = engine
    return engines.run(sc)


# 1. 两块弃耕地年末植被比例相同，扰动在种子成熟前/后，结果分叉
pre = run("s1_pair_pre_seed")
post = run("s1_pair_post_seed")
y1_pre = pre["timeline"][0]["phases"]["冬季休眠"]
y1_post = post["timeline"][0]["phases"]["冬季休眠"]
cover_eq = abs(sum(p["cover"] for p in y1_pre) -
               sum(p["cover"] for p in y1_post)) < 1e-9
check("S1 年末植被比例相同", cover_eq,
      f"平均覆盖 {sum(p['cover'] for p in y1_pre)/6:.4f}")
check("S1 前/后扰动经种子库产生不同色块",
      stages(pre) != stages(post),
      f"前={stages(pre)} 后={stages(post)}")

# 2. 种子库交给下一季萌发引擎：冬季休眠后仍有库，春萌发消费它
bank_after_winter = pre["timeline"][0]["phases"]["冬季休眠"][0]["seedbank"]
germ_events = [e for e in pre["timeline"][1]["events"]
               if e["type"] == "germination"]
check("S1 种子库跨年交接并由春萌发消费",
      bool(bank_after_winter) and bool(germ_events),
      f"越冬库={bank_after_winter} 次年出苗事件={len(germ_events)}")

# 3. 年末汇总 vs 季内次序：后扰动在 batch 下时刻差异被抹平
batch_post = run("s1_pair_post_seed", "batch")
check("S1 双引擎可运行且结构不同（batch 无季相）",
      list(batch_post["timeline"][0]["phases"]) == ["年末汇总"]
      and list(pre["timeline"][0]["phases"])[0] == "春萌发",
      "ordered 五季相 / batch 单汇总")

# 4. 旧地图保留范围 + 第二年真实出苗判决
m = run("s8_old_map")
dec = m["map_decisions"]
overturned = [d for d in dec if "推翻" in d["verdict"]]
check("S8 旧地图按第二年出苗判决且能推翻保留范围",
      len(dec) == 4 and len(overturned) >= 1,
      f"判决{len(dec)}条，推翻{len(overturned)}条")

# 5. 扰动与晋级同年，先后次序改变结局（时序轨迹不同）
d_first = run("s2_disturb_first")
p_first = run("s2_promote_first")
traj_a = [stages(d_first, i)[0] for i in range(4)]
traj_b = [stages(p_first, i)[0] for i in range(4)]
check("S2 同年次序改变结局（晋级年份不同）",
      traj_a != traj_b and traj_b[0] == 1 and traj_a[0] == 0,
      f"先扰动={traj_a} 先晋级={traj_b}")
check("S2 日志含事件时刻与土壤余量解释",
      any("土壤余量" in e.get("detail", "") for e in
          d_first["log"] + p_first["log"]),
      "blocked/晋级日志携带余量")

# 6. 状态回退机制：重扰动 + 先晋级路径触发回退
rollback_scenario = make_variant("s2_promote_first", {})
for pl in rollback_scenario["plots"]:
    pl["soil"] = 34.0
rb = engines.run({**rollback_scenario, "engine": "ordered"})
check("S2 先晋级后重扰动触发状态回退",
      any(e["type"] == "rollback" for e in rb["log"]),
      "回退记录存在")

# 7. 晋级前后虚构扰动：后来物种可入住时间验证优先顺序
sb = run("s3_disturb_before_promotion")
sa = run("s3_disturb_after_promotion")
tb = [stages(sb, i)[0] for i in range(4)]
ta = [stages(sa, i)[0] for i in range(4)]
check("S3 扰动相对晋级的先后改变草地入住时间",
      tb != ta and ta[0] == 1 and tb[0] == 0,
      f"扰动在前={tb} 扰动在后={ta}")

# 8. 休耕区：扰动对休耕地块无效，且色块随年份变化
f4 = run("s4_fallow_transect")
skipped = [e for e in f4["log"] if e["type"] == "disturbance_skipped"]
fallow_advance = [stages(f4, i)[3] for i in range(5)]
check("S4 休耕区扰动被跳过",
      bool(skipped), f"跳过{len(skipped)}次")
check("S4 色块随年份推进而变化",
      len(set(fallow_advance)) > 1, f"休耕地块阶段轨迹={fallow_advance}")

# 9. 同年两次短期扰动：早期群落不能一步跃为成熟林
s5 = run("s5_two_disturbances_same_year")
check("S5 同年两次扰动后最高阶段不超过草地（不可跃为成熟林）",
      max(p["stage"] for p in s5["final"]) <= 1,
      f"末年阶段={sorted(set(p['stage'] for p in s5['final']))}")
# 通用不变量：任何地块每年最多升一级
max_jump_ok = True
for t in s5["timeline"]:
    seq = list(t["phases"].values())
    for a, b in zip(seq, seq[1:]):
        for x, y in zip(a, b):
            if y["stage"] - x["stage"] > 1:
                max_jump_ok = False
check("不变量 任一季地块阶段最多 +1", max_jump_ok)

# 10. 间隔不同的扰动 → 下一阶段最早进入时间不同
short = run("s6_short_interval")
long = run("s6_long_interval")
check("S6 短间隔停滞、长间隔更早进入草地",
      max(stages(short)) == 0 and max(stages(long)) == 1,
      f"短间隔={stages(short)} 长间隔={stages(long)}")

# 11. 迷你样带逐季可读色块与当季栖地条件
s7 = run("s7_mini_transect")
cond = s7["timeline"][0]["phases"]["春萌发"][0]
check("S7 少量地块 + 五季相 + 栖地条件可读",
      len(s7["final"]) == 3
      and all(k in cond for k in ("soil_margin", "seedbank", "established")),
      f"地块数={len(s7['final'])} 季相={list(s7['timeline'][0]['phases'])}")

# 12. 可复现输入：同种子两次运行逐位一致
r1 = run("s7_mini_transect")
r2 = run("s7_mini_transect")
import json
check("S7 同输入两次运行完全一致",
      json.dumps(r1, sort_keys=True) == json.dumps(r2, sort_keys=True))

# 13. 输入副本试另一种情况，输出随之变化
v = make_variant("s7_mini_transect", {})
for ev in v["events"]:
    if ev["kind"] == "disturbance":
        ev["intensity"] = 1.0
v["engine"] = "ordered"
rv = engines.run(v)
check("S9 输入副本（加重扰动）输出不同于原场景",
      [(p["cover"], p["soil"]) for p in rv["final"]]
      != [(p["cover"], p["soil"]) for p in r1["final"]],
      "受扰地块覆盖/土壤发生变化")

# 14. 规则资产 → 转移图检查器：派生边、不可达阶段、扰动门循环
graph = R.build_rule_graph()
kinds = {(e.src, e.dst, e.kind) for e in graph.edges}
check("规则图派生全部晋级边(0→1..3→4)",
      all((i, i + 1, "promotion") in kinds for i in range(4)),
      f"{len(graph.edges)} 条边")
check("规则图派生扰动回退边与休耕保护边",
      all((i, i - 1, "rollback") in kinds for i in range(1, 5))
      and (0, 0, "fallow_block") in kinds,
      "回退 1..0..4..3 + 休耕自环")
check("当前规则全集下无永远走不到的阶段",
      R.unreachable_stages(graph) == [],
      f"不可达={R.unreachable_stages(graph)}")
gated = R.disturbance_gated_cycles(graph)
check("识别只能经扰动恢复的循环（每个回退边成环）",
      len(gated) == 4 and all(c["recovery_via"] for c in gated),
      f"{len(gated)} 个扰动门循环")

# 15. 区分“当前地图缺少恢复事件”与“规则全集不允许恢复”
short_audit = R.audit_map({**get_scenario("s6_short_interval"),
                           "key": "s6_short_interval"}, graph)
check("短间隔地图：缺恢复事件被标 map_missing_recovery",
      short_audit.recovery_status[2] == "map_missing_recovery"
      and short_audit.per_stage[2]["quiet_years_available"]
      < short_audit.per_stage[2]["quiet_years_required"],
      f"阶段2={short_audit.recovery_status[2]}")
long_audit = R.audit_map({**get_scenario("s6_long_interval"),
                          "key": "s6_long_interval"}, graph)
check("长间隔地图：有恢复窗口的未抵达不被误判为缺恢复",
      long_audit.recovery_status[2] == "not_reached_in_horizon",
      f"阶段2={long_audit.recovery_status[2]}")
# 篡改规则（删掉通往成熟林的晋级边）→ 规则级禁止恢复
tampered = R.build_rule_graph()
tampered.edges = [e for e in tampered.edges
                  if not (e.kind == "promotion" and e.dst == 4)]
tampered.adjacency = {i: [e for e in tampered.edges if e.src == i]
                      for i in range(5)}
tampered_audit = R.audit_map({**get_scenario("s6_long_interval"),
                              "key": "x"}, tampered)
check("删掉晋级边后成熟林被判 rule_forbidden（非地图问题）",
      R.unreachable_stages(tampered) == [4]
      and tampered_audit.recovery_status[4] == "rule_forbidden",
      f"阶段4={tampered_audit.recovery_status[4]}")

# 16. 兼容清单覆盖全部内置地图且带规则指纹
compat = R.compatibility_list(SCENARIOS, graph)
check("兼容清单逐张地图重算可达条件",
      len(compat["maps"]) == len(SCENARIOS)
      and all("per_stage" in m and "fingerprint" in m for m in compat["maps"]),
      f"{len(compat['maps'])} 张地图，指纹 {compat['rule_fingerprint']}")

# 17. 一次性扰动预演：最短季节序列 + 删除扰动源后路线失效
pv = Previewer(get_scenario("s6_long_interval"))
route = pv.shortest_route(0, 1, intensity=0.5)
check("预演给出通向下一阶段的最短季节序列",
      route.reachable and route.length_seasons > 0
      and route.season_sequence[-1]["stage"] == 1
      and len(route.color_sequence) == route.length_seasons,
      f"{route.length_seasons} 季，扰动落第 {route.disturbance_year} 年")
verify_before = pv.verify_route(route)
check("路线先通过实际推进复核（指纹一致且确实可达）",
      verify_before["ok"] and 1 in verify_before["actual_reachable_stages"],
      f"实际可达 {verify_before['actual_reachable_stages']}")
removed = pv.remove_disturbance_source(pid=0)
check("删除一次性扰动源后曾经生成的路线失效",
      removed == 1 and not route.valid
      and not route.disturbance_source_present
      and not pv.verify_route(route)["ok"],
      f"删除 {removed} 个，原因：{route.invalid_reason}")

# 18. 用地图实际推进读出可达阶段，防止缓存旧路线让新规则误过验收
pv2 = Previewer(get_scenario("s6_long_interval"))
route2 = pv2.shortest_route(0, 1, intensity=0.5)
stale_fp = route2.rule_fingerprint
# 模拟规则资产变更：替换检查器图并刷新指纹
pv2.graph = tampered
pv2.rule_fp = R.rule_fingerprint(tampered)
verify_stale = pv2.verify_route(route2)
check("规则指纹变化后旧路线无法通过验收",
      stale_fp != pv2.rule_fp and not verify_stale["ok"]
      and any("指纹过期" in p for p in verify_stale["problems"]),
      f"{stale_fp} → {pv2.rule_fp}")
# 地图被改动（地块条件变化）后地图指纹同样失效
pv3 = Previewer(get_scenario("s7_mini_transect"))
route3 = pv3.shortest_route(0, 1, intensity=0.7)
old_map_fp = route3.map_fingerprint
pv3.scenario["plots"][0]["soil"] = 99.0
check("地图改动后地图指纹变化，缓存路线被标记过期",
      old_map_fp != map_fingerprint(pv3.scenario)
      and any("地图" in p for p in pv3.verify_route(route3)["problems"]),
      f"{old_map_fp} → {map_fingerprint(pv3.scenario)}")

# 19. S10 从空地重演受扰演替：核对阶段前置条件与色块预期
s10 = get_scenario("s10_bare_ground_recovery")
s10["engine"] = "ordered"
r10 = engines.run(s10)
visited10 = sorted({c["stage"] for yr in r10["timeline"]
                    for snap in yr["phases"].values() for c in snap})
check("S10 空地重演在年程内点亮全部五个阶段",
      visited10 == [0, 1, 2, 3, 4], f"抵达阶段={visited10}")
# 阶段前置：每次冬季休眠跃迁最多 +1（早期群落不能一步跃为成熟林）
no_skip = all(
    r10["timeline"][y]["phases"]["冬季休眠"][pid]["stage"]
    - r10["timeline"][y - 1]["phases"]["冬季休眠"][pid]["stage"] <= 1
    for y in range(1, len(r10["timeline"]))
    for pid in range(len(r10["final"])))
check("S10 前置条件：任一地块每年最多升一级", no_skip)
# 预期首达年份与可执行检查数据一致
first10 = {pid: {} for pid in range(3)}
for yr in r10["timeline"]:
    for pid, cell in enumerate(yr["phases"]["冬季休眠"]):
        first10[pid].setdefault(cell["stage"], yr["year"])
expect = s10["expected_first_stage_year"]
expect_ok = all(first10[pid].get(st) == yr
                for pid, m in expect.items() for st, yr in m.items())
check("S10 演替阶段色块首达年份符合内置预期",
      expect_ok, f"实测首达={first10}")
# 色块与阶段一一对应
color_ok = all(c["color"] == R.STAGE_COLORS[c["stage"]]
               for yr in r10["timeline"] for snap in yr["phases"].values()
               for c in snap)
check("S10 色块与演替阶段严格对应", color_ok)

# 20. S5 同年两次短期扰动：覆盖“双扰动”且不可跃为成熟林
s5 = run("s5_two_disturbances_same_year")
n_disturb_events = len({(e["phase"], e.get("effect", {}).get("timing"))
                        for e in s5["log"]
                        if e["year"] == 1 and e["type"] == "disturbance"})
check("S5 同年结算两次短期扰动事件",
      n_disturb_events == 2, f"第1年独立扰动事件={n_disturb_events}")
# 通用不变量：任意相邻季相、任意地块阶段最多 +1（早期群落不能一步成熟林）
max_jump_ok = True
for t in s5["timeline"]:
    seq = list(t["phases"].values())
    for a, b in zip(seq, seq[1:]):
        for x, y in zip(a, b):
            if y["stage"] - x["stage"] > 1:
                max_jump_ok = False
check("S5 早期群落不能一步跃为成熟林（季相级最多 +1）",
      max_jump_ok and max(p["stage"] for p in s5["final"]) <= 1)

# 21. 故意破坏弃耕农田样带引用 → 新工具定位 → 修正 → 复核色块
broken_lib = copy.deepcopy(SCENARIOS)
broken_lib["s4_fallow_transect"]["events"][0]["plots"] = [0, 99]
problems = R.check_references(graph, broken_lib)
located = next((p for p in problems
                if p["scenario"] == "s4_fallow_transect"
                and "pid=99" in p["problem"]), None)
check("破坏引用后检查器能定位坏引用与修复提示",
      located is not None and located["fix_hint"],
      located["problem"] if located else "未定位")
# 修正：把 pid 改回真实地块 7，再复核引用与色块
fixed_lib = copy.deepcopy(broken_lib)
fixed_lib["s4_fallow_transect"]["events"][0]["plots"] = [0, 1, 2, 3, 4, 5, 6, 7]
check("修正后引用检查恢复通过",
      R.check_references(graph, fixed_lib) == [])
fixed_sc = copy.deepcopy(fixed_lib["s4_fallow_transect"])
fixed_sc["engine"] = "ordered"
refixed = engines.run(fixed_sc)
baseline = run("s4_fallow_transect")
check("修正后 S4 色块与原始样带逐位一致",
      [[c["stage"] for c in yr["phases"]["冬季休眠"]]
       for yr in refixed["timeline"]]
      == [[c["stage"] for c in yr["phases"]["冬季休眠"]]
          for yr in baseline["timeline"]],
      "末年=" + "".join(str(c["stage"]) for c in refixed["final"]))

# 场景总数
check("场景库覆盖全部试验", len(SCENARIOS) == 14, f"{len(SCENARIOS)} 个场景")


def main() -> int:
    width = max(len(r[0]) for r in results)
    n_fail = 0
    for req, status, detail in results:
        if status == FAIL:
            n_fail += 1
        print(f"[{status}] {req.ljust(width)}  {detail}")
    print(f"\n共 {len(results)} 项，失败 {n_fail} 项。")
    return 1 if n_fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
