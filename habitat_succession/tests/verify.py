"""对 13 项需求的可复现自动验证：python3 -m habitat_succession.tests.verify"""

from __future__ import annotations

from .. import engines
from ..input_data import get_scenario, make_variant, SCENARIOS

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

# 场景总数
check("场景库覆盖全部试验", len(SCENARIOS) == 13, f"{len(SCENARIOS)} 个场景")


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
