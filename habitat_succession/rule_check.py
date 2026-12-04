"""规则资产 → 转移图检查器的命令行入口。

用法：
  python3 -m habitat_succession.rule_check                 # 重算全部内置地图兼容清单
  python3 -m habitat_succession.rule_check --map s6_short_interval
  python3 -m habitat_succession.rule_check --graph         # 只打印规则转移图与环
  python3 -m habitat_succession.rule_check --check-refs    # 校验地图对规则资产的引用
"""

from __future__ import annotations

import argparse
import json
import os

from . import rules as R
from .input_data import SCENARIOS

OUT_DIR = os.path.join(os.path.dirname(__file__), "outputs")

STATUS_LABEL = {
    "reachable": "实际抵达",
    "rule_forbidden": "规则全集不允许恢复",
    "map_missing_recovery": "当前地图缺少恢复事件",
    "not_reached_in_horizon": "年程内未抵达（规则允许）",
}


def build_compatibility() -> dict:
    return R.compatibility_list(SCENARIOS)


def _print_graph(compat: dict) -> None:
    g = compat["rule_graph"]
    print("规则指纹：", compat["rule_fingerprint"])
    print("\n转移边：")
    for e in g["edges"]:
        rec = f"  恢复需 {('、'.join(e['recovery_via']))}" if e["recovery_via"] else ""
        print(f"  [{e['kind']:11s}] {e['src_name']}({e['src']}) → "
              f"{e['dst_name']}({e['dst']})  {e['trigger']}{rec}")
    print("\n规则级永远走不到的阶段：",
          compat["unreachable_stages_rule_level"] or "无")
    print("只能经扰动恢复的循环：")
    for c in compat["disturbance_gated_cycles"]:
        print("  环：", " → ".join(c["loop"]),
              f"（扰动门：{c['gated_by'][:24]}…；恢复需 "
              f"{'、'.join(c['recovery_via'])}）")


def _print_maps(compat: dict, only: str | None = None) -> None:
    for m in compat["maps"]:
        if only and m["scenario"] != only:
            continue
        print(f"\n地图 {m['scenario']}：{m['scenario_name']}")
        print("  实际抵达阶段：", m["visited_stages"])
        for idx, info in m["per_stage"].items():
            label = STATUS_LABEL[info["status"]]
            fv = info["first_visit"]
            fv_txt = f"首达 {fv['year']}年/{fv['phase']}" if fv else "未抵达"
            print(f"    阶段{idx} {info['name']:8s} {info['color']}  "
                  f"{label:14s} {fv_txt}  "
                  f"安静年 {info['quiet_years_available']}/需{info['quiet_years_required']}")


def main() -> int:
    ap = argparse.ArgumentParser(description="演替转移图检查器")
    ap.add_argument("--map", help="只审计单个场景 key")
    ap.add_argument("--graph", action="store_true", help="只打印规则转移图")
    ap.add_argument("--check-refs", action="store_true",
                    help="校验内置地图对规则资产的引用")
    ap.add_argument("--json", action="store_true", help="输出 JSON 兼容清单")
    args = ap.parse_args()

    if args.check_refs:
        problems = R.check_references(R.build_rule_graph(), SCENARIOS)
        if not problems:
            print("引用检查通过：所有内置地图的阶段/物种池/事件引用均有效。")
            return 0
        for p in problems:
            print(f"[坏引用] {p['scenario']} · {p['where']}：{p['problem']}"
                  f"（修复提示：{p['fix_hint']}）")
        return 1

    compat = build_compatibility()
    if args.json:
        os.makedirs(OUT_DIR, exist_ok=True)
        path = os.path.join(OUT_DIR, "rule_compatibility.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(compat, fh, ensure_ascii=False, indent=2)
        print(path)
        return 0

    _print_graph(compat)
    _print_maps(compat, args.map)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
