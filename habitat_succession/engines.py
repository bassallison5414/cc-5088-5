"""两套结算引擎：按季内事件时刻序贯结算，与按年末汇总一次性更新。

两套引擎共用同一份地块规则与春萌发引擎，差别只在事件何时入账，
因此同输入下的差异可直接归因于“结算次序”。
"""

from __future__ import annotations

import copy
import random
from typing import Dict, List, Optional

from . import model as M
from .model import Plot, STAGES, STAGE_COLORS, PHASES, POOL_OF_STAGE


# ---------------------------------------------------------------------------
# 场景装载
# ---------------------------------------------------------------------------
def build_plots(scenario: dict) -> List[Plot]:
    plots: List[Plot] = []
    for i, p in enumerate(scenario["plots"]):
        plots.append(
            Plot(
                pid=p.get("pid", i),
                stage=p.get("stage", 0),
                cover=p.get("cover", 0.30),
                soil=p.get("soil", 20.0),
                seedbank=dict(p.get("seedbank", {})),
                fallow=p.get("fallow", False),
                years_undisturbed=p.get("years_undisturbed", 0),
                established=list(p.get("established", [])),
                dormant_until=dict(p.get("dormant_until", {})),
                map_lo=p.get("map_lo"),
                map_hi=p.get("map_hi"),
            )
        )
    return plots


def _snapshot(plots: List[Plot]) -> List[dict]:
    return [M.habitat_conditions(p) for p in plots]


def _events_by_year(scenario: dict) -> Dict[int, List[dict]]:
    out: Dict[int, List[dict]] = {}
    for ev in scenario.get("events", []):
        out.setdefault(ev["year"], []).append(copy.deepcopy(ev))
    return out


def _rollback_check(plot: Plot, log: List[dict], year: int, tag: str) -> None:
    """扰动后若土壤低于当前阶段维持门槛，状态回退一级（用土壤余量解释）。

    仅对当年由群落晋级升上来的阶段回退；春萌发抬升不触发回退。
    """
    if plot.stage == 0 or plot.fallow or not plot.promoted_this_year:
        return
    # 维持门槛略低于晋级门槛：重扰动把土壤打穿维持线时回退一级
    maint = M.SOIL_NEED[plot.stage] * 0.9
    if plot.soil < maint:
        old = plot.stage
        plot.stage -= 1
        plot.promoted_this_year = False
        log.append({
            "year": year, "phase": tag, "pid": plot.pid,
            "type": "rollback",
            "detail": (f"土壤储备 {plot.soil:.1f} 低于 {STAGES[old]} 维持门槛 "
                       f"{maint:.1f}（余量 {M.soil_margin(plot):+.1f}），"
                       f"状态回退：{STAGES[old]} → {STAGES[plot.stage]}"),
        })


# ---------------------------------------------------------------------------
# 引擎一：季内次序结算
# ---------------------------------------------------------------------------
def run_ordered(scenario: dict) -> dict:
    rng = random.Random(scenario["seed"])
    plots = build_plots(scenario)
    by_year = _events_by_year(scenario)
    timeline: List[dict] = []
    log: List[dict] = []

    for year in range(1, scenario["years"] + 1):
        year_rec: dict = {"year": year, "phases": {}, "events": []}
        ylog = year_rec["events"]

        # 1) 春萌发：上一季结存的土壤种子库交给萌发引擎
        for idx, p in enumerate(plots):
            emerged = M.spring_germination(p, rng, year)
            if emerged:
                ylog.append({"year": year, "phase": "春萌发", "pid": p.pid,
                             "type": "germination", "emerged": emerged})
        year_rec["phases"]["春萌发"] = _snapshot(plots)

        # 2) 夏季生长
        for p in plots:
            M.summer_growth(p)
        year_rec["phases"]["夏季生长"] = _snapshot(plots)

        events = sorted(by_year.get(year, []), key=lambda e: e.get("order", 0))
        pre = [e for e in events if e.get("when", "pre_seed") == "pre_seed"]
        post = [e for e in events if e.get("when") == "post_seed"]

        # 3a) 种子成熟前窗口（扰动 / 被安排在此的晋级）
        for ev in pre:
            _apply_event(ev, year, "种子成熟前", plots, ylog, rng, do_seed=False)
        year_rec["phases"]["种子成熟前"] = _snapshot(plots)

        # 3b) 种子成熟：种子库入库（扰动 timing=pre_seed 在此之前已结算）
        for idx, p in enumerate(plots):
            added = M.seed_rain(p, rng, scenario.get("dispersal_radius", 1),
                                plots, idx)
            ylog.append({"year": year, "phase": "种子成熟", "pid": p.pid,
                         "type": "seed_rain", "added": added})
        year_rec["phases"]["种子成熟"] = _snapshot(plots)

        # 3c) 种子成熟后窗口：后扰动与秋末晋级按显式 order 排序
        for ev in post:
            _apply_event(ev, year, "种子成熟后", plots, ylog, rng, do_seed=False)
        # 秋末结算：自然晋级检查（事件型晋级之外的常规门槛判定）
        for p in plots:
            if M.promote(p):
                ylog.append({"year": year, "phase": "秋末结算", "pid": p.pid,
                             "type": "promotion",
                             "detail": f"晋级 → {STAGES[p.stage]}（土壤余量 "
                                       f"{M.soil_margin(p):+.1f}）"})
        year_rec["phases"]["秋末结算"] = _snapshot(plots)

        # 4) 冬季休眠：种子库衰减后交给下一季春萌发
        for p in plots:
            M.winter_decay(p)
            if p.last_disturb:
                p.years_undisturbed = 0
            else:
                p.years_undisturbed += 1
            p.last_disturb = None
            p.promoted_this_year = False
        year_rec["phases"]["冬季休眠"] = _snapshot(plots)

        timeline.append(year_rec)
        log.extend(ylog)

    result = _package(scenario, "ordered", plots, timeline, log)
    if scenario.get("map_adjudication"):
        result["map_decisions"] = adjudicate_maps(plots, timeline)
    return result


def _apply_event(ev: dict, year: int, tag: str, plots: List[Plot],
                 ylog: List[dict], rng, do_seed: bool) -> None:
    targets = [p for p in plots if p.pid in ev["plots"]]
    if ev["kind"] == "disturbance":
        for p in targets:
            before = (p.stage, round(p.soil, 2), round(p.cover, 3))
            effect = M.disturb(p, ev.get("intensity", 0.6), ev.get("when", "pre_seed"))
            if effect["applied"]:
                ylog.append({"year": year, "phase": tag, "pid": p.pid,
                             "type": "disturbance", "effect": effect,
                             "before": before,
                             "soil_margin_after": M.soil_margin(p)})
                _rollback_check(p, ylog, year, tag)
            else:
                ylog.append({"year": year, "phase": tag, "pid": p.pid,
                             "type": "disturbance_skipped",
                             "detail": "休耕区，扰动无效"})
    elif ev["kind"] == "promotion":
        for p in targets:
            if M.promote(p):
                ylog.append({"year": year, "phase": tag, "pid": p.pid,
                             "type": "promotion",
                             "detail": f"事件晋级 → {STAGES[p.stage]}（土壤余量 "
                                       f"{M.soil_margin(p):+.1f}）"})
            else:
                ylog.append({"year": year, "phase": tag, "pid": p.pid,
                             "type": "promotion_blocked",
                             "detail": (f"门槛未满足：土壤 {p.soil:.1f}/"
                                        f"{M.SOIL_NEED[p.stage + 1]}，覆盖 "
                                        f"{p.cover:.2f}，余量 "
                                        f"{M.soil_margin(p):+.1f}")})


# ---------------------------------------------------------------------------
# 引擎二：年末汇总更新（不区分扰动在种子成熟前还是后）
# ---------------------------------------------------------------------------
def run_batch(scenario: dict) -> dict:
    rng = random.Random(scenario["seed"])
    plots = build_plots(scenario)
    by_year = _events_by_year(scenario)
    timeline: List[dict] = []
    log: List[dict] = []

    for year in range(1, scenario["years"] + 1):
        ylog: List[dict] = []
        # 春萌发仍消费上一年末交下来的种子库
        for p in plots:
            emerged = M.spring_germination(p, rng, year)
            if emerged:
                ylog.append({"year": year, "phase": "春萌发", "pid": p.pid,
                             "type": "germination", "emerged": emerged})
        for p in plots:
            M.summer_growth(p)

        # 年内所有扰动合并，年末一次入账，时刻信息被丢弃
        combined: Dict[int, float] = {}
        seed_remove: Dict[int, float] = {}
        for ev in by_year.get(year, []):
            if ev["kind"] != "disturbance":
                continue
            for pid in ev["plots"]:
                combined[pid] = 1.0 - (1.0 - combined.get(pid, 0.0)) * \
                                (1.0 - ev.get("intensity", 0.6))
                if ev.get("when") == "post_seed":
                    seed_remove[pid] = max(seed_remove.get(pid, 0.0),
                                           0.5 * ev.get("intensity", 0.6))
        for p in plots:
            if p.pid in combined and not p.fallow:
                effect = M.disturb(p, combined[p.pid], "batch")
                if p.pid in seed_remove:
                    take_frac = seed_remove[p.pid]
                    for pool in list(p.seedbank):
                        take = int(p.seedbank[pool] * take_frac)
                        p.seedbank[pool] -= take
                        if p.seedbank[pool] <= 0:
                            del p.seedbank[pool]
                    effect["seeds_removed_batch"] = take_frac
                ylog.append({"year": year, "phase": "年末汇总", "pid": p.pid,
                             "type": "disturbance_batch", "effect": effect})
                _rollback_check(p, ylog, year, "年末汇总")
            elif p.pid in combined:
                ylog.append({"year": year, "phase": "年末汇总", "pid": p.pid,
                             "type": "disturbance_skipped",
                             "detail": "休耕区，扰动无效"})

        # 年末按年末状态统一产种——成熟前后扰动在此无差别
        for idx, p in enumerate(plots):
            added = M.seed_rain(p, rng, scenario.get("dispersal_radius", 1),
                                plots, idx)
            ylog.append({"year": year, "phase": "年末汇总", "pid": p.pid,
                         "type": "seed_rain_batch", "added": added})

        # 年末一次晋级判定
        for p in plots:
            if M.promote(p):
                ylog.append({"year": year, "phase": "年末汇总", "pid": p.pid,
                             "type": "promotion",
                             "detail": f"年末晋级 → {STAGES[p.stage]}"})

        for p in plots:
            M.winter_decay(p)
            p.years_undisturbed = 0 if p.last_disturb else p.years_undisturbed + 1
            p.last_disturb = None
            p.promoted_this_year = False

        timeline.append({"year": year,
                         "phases": {"年末汇总": _snapshot(plots)},
                         "events": ylog})
        log.extend(ylog)

    result = _package(scenario, "batch", plots, timeline, log)
    if scenario.get("map_adjudication"):
        result["map_decisions"] = adjudicate_maps(plots, timeline)
    return result


# ---------------------------------------------------------------------------
# 旧地图判决：时间只精确到整年，允许保留范围，由第二年真实出苗位置判决
# ---------------------------------------------------------------------------
def adjudicate_maps(plots: List[Plot], timeline: List[dict]) -> List[dict]:
    decisions: List[dict] = []
    if len(timeline) < 2:
        return decisions
    year2_germ = [e for e in timeline[1]["events"]
                  if e["type"] == "germination"]
    observed: Dict[int, int] = {}
    for e in year2_germ:
        stage = max(POOL_OF_STAGE.index(pool) for pool in e["emerged"])
        observed[e["pid"]] = max(observed.get(e["pid"], 0), stage)
    for p in plots:
        if p.map_lo is None:
            continue
        actual = observed.get(p.pid, p.stage)
        within = p.map_lo <= actual <= p.map_hi
        decisions.append({
            "pid": p.pid,
            "map_range": [p.map_lo, p.map_hi],
            "observed_stage_year2": actual,
            "observed_name": STAGES[actual],
            "verdict": "保留旧地图范围" if within else "推翻旧地图，按真实出苗改判",
            "final_stage": p.stage,
        })
    return decisions


def _package(scenario: dict, engine: str, plots: List[Plot],
             timeline: List[dict], log: List[dict]) -> dict:
    return {
        "scenario": scenario["name"],
        "engine": engine,
        "seed": scenario["seed"],
        "years": scenario["years"],
        "final": _snapshot(plots),
        "timeline": timeline,
        "log": log,
        "stage_colors": STAGE_COLORS,
        "stage_names": STAGES,
    }


def run(scenario: dict) -> dict:
    if scenario.get("engine", "ordered") == "batch":
        return run_batch(scenario)
    return run_ordered(scenario)
