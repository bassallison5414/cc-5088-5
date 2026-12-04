"""无头命令行入口：跑场景并把结果写到 outputs/，供自动核对。

用法：
  python3 -m habitat_succession.run_all                 # 跑全部场景
  python3 -m habitat_succession.run_all --scenario s7_mini_transect --engine ordered
  python3 -m habitat_succession.run_all --compare s1_pair_pre_seed s1_pair_post_seed
"""

from __future__ import annotations

import argparse
import json
import os
from typing import Optional

from . import engines
from .input_data import SCENARIOS, get_scenario, make_variant

OUT_DIR = os.path.join(os.path.dirname(__file__), "outputs")
IN_DIR = os.path.join(os.path.dirname(__file__), "inputs")


def _dump(name: str, payload: dict) -> str:
    os.makedirs(OUT_DIR, exist_ok=True)
    path = os.path.join(OUT_DIR, name)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    return path


def run_one(key: str, engine: str = "ordered",
            patch: Optional[dict] = None) -> dict:
    scenario = make_variant(key, patch) if patch else get_scenario(key)
    scenario["engine"] = engine
    result = engines.run(scenario)
    tag = f"{key}_{engine}" + ("_variant" if patch else "")
    path = _dump(f"{tag}.json", result)
    # 同时落一份输入副本，保证输出可被复算
    os.makedirs(IN_DIR, exist_ok=True)
    with open(os.path.join(IN_DIR, f"{tag}.input.json"), "w",
              encoding="utf-8") as fh:
        json.dump(scenario, fh, ensure_ascii=False, indent=2)
    result["_output_path"] = path
    return result


def stage_line(result: dict) -> str:
    return "".join(str(p["stage"]) for p in result["final"])


def main() -> None:
    ap = argparse.ArgumentParser(description="栖地演替模拟 CLI")
    ap.add_argument("--scenario", help="场景 key（默认全部）")
    ap.add_argument("--engine", choices=["ordered", "batch"],
                    default="ordered")
    ap.add_argument("--compare", nargs=2,
                    help="两个场景 key，分别跑双引擎并排对照")
    args = ap.parse_args()

    if args.compare:
        for key in args.compare:
            for eng in ("ordered", "batch"):
                r = run_one(key, eng)
                print(f"{key:32s} {eng:8s} 末年阶段序列 = {stage_line(r)} "
                      f"-> {r['_output_path']}")
        return

    keys = [args.scenario] if args.scenario else list(SCENARIOS)
    for key in keys:
        r = run_one(key, args.engine)
        print(f"{key:32s} {args.engine:8s} 末年阶段序列 = {stage_line(r)}")
        for d in r.get("map_decisions", []):
            print(f"    地块{d['pid']} 旧范围{d['map_range']} "
                  f"第二年出苗={d['observed_name']} -> {d['verdict']}")


if __name__ == "__main__":
    main()
