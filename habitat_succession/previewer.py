"""一次性扰动预演器：给出通向下一阶段的最短季节序列。

编辑者可以为某片地加入一个一次性扰动，预演器在确定性引擎上做宽度优先
搜索（BFS），找到目标地块最早抵达目标阶段的“年份 × 季相”序列，并把
沿途的演替阶段色块一并返回。

缓存的路线绝不盲目相信：

* 路线记录生成时的规则指纹与地图指纹；
* 删除扰动源后，曾经生成的路线立即失效（disturbance_source_present=False）；
* 验收前用地图的实际推进重读可达阶段，旧规则/旧地图留下的缓存路线无法
  通过验收。
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Dict, List, Optional

from . import engines
from . import rules as R
from .model import STAGES, STAGE_COLORS, PHASES

# 一年五个季相（ordered 引擎），用于把“步数”翻译成最短季节序列
SEASON_ORDER: List[str] = list(PHASES)


@dataclass
class PlannedRoute:
    target_pid: int
    target_stage: int
    disturbance: Optional[dict]
    disturbance_year: Optional[int]
    length_seasons: int
    season_sequence: List[dict]
    color_sequence: List[str]
    reachable: bool
    rule_fingerprint: str
    map_fingerprint: str
    disturbance_source_present: bool = True
    valid: bool = True
    invalid_reason: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "target_pid": self.target_pid,
            "target_stage": self.target_stage,
            "target_stage_name": STAGES[self.target_stage]
            if 0 <= self.target_stage < len(STAGES) else None,
            "disturbance": self.disturbance,
            "disturbance_year": self.disturbance_year,
            "length_seasons": self.length_seasons,
            "season_sequence": self.season_sequence,
            "color_sequence": self.color_sequence,
            "reachable": self.reachable,
            "rule_fingerprint": self.rule_fingerprint,
            "map_fingerprint": self.map_fingerprint,
            "disturbance_source_present": self.disturbance_source_present,
            "valid": self.valid,
            "invalid_reason": self.invalid_reason,
        }


def map_fingerprint(scenario: dict) -> str:
    """对地图本身（地块初始条件 + 事件 + 年程）做稳定哈希。"""
    import hashlib
    import json
    payload = json.dumps(
        {"plots": scenario["plots"], "events": scenario.get("events", []),
         "years": scenario["years"], "seed": scenario["seed"],
         "dispersal_radius": scenario.get("dispersal_radius", 1)},
        sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _disturbance_event(year: int, pid: int, intensity: float,
                       when: str) -> dict:
    return {"year": year, "kind": "disturbance", "when": when,
            "order": 1, "plots": [pid], "intensity": intensity,
            "one_shot": True}


def _first_hit(result: dict, pid: int, target_stage: int) -> Optional[dict]:
    """从实际推进中读出目标地块首次抵达目标阶段的年份/季相。

    快照单元格不含 pid（与 GUI 一致），地块以样带序号定位。
    """
    for yr in result["timeline"]:
        for phase in SEASON_ORDER:
            snap = yr["phases"].get(phase)
            if snap is None or not 0 <= pid < len(snap):
                continue
            cell = snap[pid]
            if cell["stage"] >= target_stage:
                return {"year": yr["year"], "phase": phase, "cell": cell}
    return None


class Previewer:
    """为一张地图维护一次性扰动与最短路线（含失效缓存）。"""

    def __init__(self, scenario: dict, graph: Optional[R.RuleGraph] = None):
        self.scenario = copy.deepcopy(scenario)
        self.graph = graph or R.build_rule_graph()
        self.rule_fp = R.rule_fingerprint(self.graph)
        self._cache: Dict[tuple, PlannedRoute] = {}
        # 预演器登记过的一次性扰动源 key=(pid,year,when)，删除时据此失效路线
        self._sources: Dict[tuple, dict] = {}

    # ------------------------------------------------------------------
    # 编辑操作：加入 / 删除一次性扰动源
    # ------------------------------------------------------------------
    def add_one_shot_disturbance(self, pid: int, year: int,
                                 intensity: float = 0.6,
                                 when: str = "pre_seed") -> dict:
        ev = _disturbance_event(year, pid, intensity, when)
        self.scenario.setdefault("events", []).append(ev)
        self._sources[(pid, year, when)] = ev
        self._invalidate_cache("扰动源已变更")
        return ev

    def remove_disturbance_source(self, pid: Optional[int] = None,
                                  year: Optional[int] = None,
                                  when: Optional[str] = None) -> int:
        """删除一次性扰动源；返回删除条数。删除后曾经生成的路线全部失效。"""
        doomed = [k for k in self._sources
                  if (pid is None or k[0] == pid)
                  and (year is None or k[1] == year)
                  and (when is None or k[2] == when)]
        if not doomed:
            return 0
        for k in doomed:
            ev = self._sources.pop(k)
            try:
                self.scenario.setdefault("events", []).remove(ev)
            except ValueError:
                pass
        self._invalidate_cache("一次性扰动源已删除，曾经生成的路线失效")
        return len(doomed)

    def _invalidate_cache(self, reason: str) -> None:
        for route in self._cache.values():
            route.valid = False
            route.disturbance_source_present = False
            route.invalid_reason = reason
        self._cache = {}

    # ------------------------------------------------------------------
    # 最短季节序列：枚举一次性扰动的插入年份做 BFS（按季节步数取最早）
    # ------------------------------------------------------------------
    def shortest_route(self, target_pid: int, target_stage: int,
                       intensity: float = 0.6,
                       when: str = "pre_seed") -> PlannedRoute:
        # 登记过的同一扰动源直接复用，不重复插入
        existing = next((k for k in self._sources
                         if k[0] == target_pid and k[2] == when), None)
        if existing is not None:
            dyear = existing[1]
            return self._route_for_year(target_pid, target_stage, dyear,
                                        intensity, when)

        base_fp = map_fingerprint(self.scenario)
        horizon = self.scenario["years"]
        best: Optional[tuple] = None  # (season_index, year, result)

        # 候选 1..horizon 年各插入一次一次性扰动，选首次抵达最早的
        for dyear in range(1, horizon + 1):
            trial = copy.deepcopy(self.scenario)
            trial.setdefault("events", []).append(
                _disturbance_event(dyear, target_pid, intensity, when))
            trial["engine"] = "ordered"
            result = engines.run(trial)
            hit = _first_hit(result, target_pid, target_stage)
            if hit is None:
                continue
            idx = (hit["year"] - 1) * len(SEASON_ORDER) + \
                SEASON_ORDER.index(hit["phase"])
            if best is None or idx < best[0]:
                best = (idx, dyear, result)

        if best is None:
            route = PlannedRoute(
                target_pid=target_pid, target_stage=target_stage,
                disturbance=None, disturbance_year=None,
                length_seasons=0, season_sequence=[], color_sequence=[],
                reachable=False, rule_fingerprint=self.rule_fp,
                map_fingerprint=base_fp, valid=True)
            return route

        idx, dyear, result = best
        # 登记本次一次性扰动源，使后续删除能让这条路线失效
        ev = _disturbance_event(dyear, target_pid, intensity, when)
        self.scenario.setdefault("events", []).append(ev)
        self._sources[(target_pid, dyear, when)] = ev
        route = self._build_route(result, target_pid, target_stage,
                                  dyear, intensity, when, idx,
                                  map_fingerprint(self.scenario))
        self._cache[(target_pid, dyear, when)] = route
        return route

    def _route_for_year(self, target_pid: int, target_stage: int,
                        dyear: int, intensity: float, when: str):
        key = (target_pid, dyear, when)
        if key in self._cache and self._cache[key].valid:
            return self._cache[key]
        trial = copy.deepcopy(self.scenario)
        trial["engine"] = "ordered"
        result = engines.run(trial)
        hit = _first_hit(result, target_pid, target_stage)
        if hit is None:
            route = PlannedRoute(
                target_pid=target_pid, target_stage=target_stage,
                disturbance=None, disturbance_year=dyear,
                length_seasons=0, season_sequence=[], color_sequence=[],
                reachable=False, rule_fingerprint=self.rule_fp,
                map_fingerprint=map_fingerprint(self.scenario))
        else:
            end_idx = (hit["year"] - 1) * len(SEASON_ORDER) + \
                SEASON_ORDER.index(hit["phase"])
            route = self._build_route(result, target_pid, target_stage,
                                      dyear, intensity, when, end_idx,
                                      map_fingerprint(self.scenario))
        self._cache[key] = route
        return route

    def _build_route(self, result: dict, pid: int, target_stage: int,
                     dyear: int, intensity: float, when: str,
                     end_idx: int, base_fp: str) -> PlannedRoute:
        seq: List[dict] = []
        colors: List[str] = []
        for yr in result["timeline"]:
            for phase in SEASON_ORDER:
                snap = yr["phases"].get(phase)
                if snap is None or not 0 <= pid < len(snap):
                    continue
                cell = snap[pid]
                sidx = (yr["year"] - 1) * len(SEASON_ORDER) + \
                    SEASON_ORDER.index(phase)
                if sidx > end_idx:
                    break
                seq.append({"year": yr["year"], "phase": phase,
                            "stage": cell["stage"],
                            "stage_name": STAGES[cell["stage"]],
                            "cover": cell["cover"], "soil": cell["soil"],
                            "quiet_years": cell["years_undisturbed"]})
                colors.append(STAGE_COLORS[cell["stage"]])
        return PlannedRoute(
            target_pid=pid, target_stage=target_stage,
            disturbance={"intensity": intensity, "when": when},
            disturbance_year=dyear, length_seasons=len(seq),
            season_sequence=seq, color_sequence=colors, reachable=True,
            rule_fingerprint=self.rule_fp, map_fingerprint=base_fp,
            disturbance_source_present=True, valid=True)

    # ------------------------------------------------------------------
    # 验收：用地图的实际推进重读可达阶段，拒绝缓存的旧路线
    # ------------------------------------------------------------------
    def verify_route(self, route: PlannedRoute) -> dict:
        current_rule_fp = R.rule_fingerprint(self.graph)
        current_map_fp = map_fingerprint(self.scenario)
        problems: List[str] = []

        if route.rule_fingerprint != current_rule_fp:
            problems.append("规则资产已变更，缓存路线的规则指纹过期")
        if route.map_fingerprint != current_map_fp:
            problems.append("地图已变更，缓存路线的地图指纹过期")
        if not route.disturbance_source_present:
            problems.append("一次性扰动源已删除，路线失效")

        # 关键：不看缓存，直接用当前地图实际推进读出可达阶段
        live = copy.deepcopy(self.scenario)
        live["engine"] = "ordered"
        result = engines.run(live)
        hit = _first_hit(result, route.target_pid, route.target_stage)
        actually_reachable = hit is not None
        if route.reachable and not actually_reachable:
            problems.append(
                f"实际推进中地块{route.target_pid}无法抵达阶段"
                f"{route.target_stage}，缓存路线为旧规则误判")

        ok = not problems
        return {
            "ok": ok,
            "problems": problems,
            "route": route.to_dict(),
            "actual_first_visit": hit,
            "actual_reachable_stages": sorted({
                snap[route.target_pid]["stage"]
                for yr in result["timeline"]
                for snap in yr["phases"].values()
                if 0 <= route.target_pid < len(snap)}),
            "rule_fingerprint": current_rule_fp,
            "map_fingerprint": current_map_fp,
        }
