"""演替规则资产 → 可运行的转移图检查器。

把 model.py 中以常量与门槛函数形式存在的规则资产提升为显式转移图，
并对“某张具体地图”重算每类转移的可达条件。检查器必须区分两类失败：

* map_missing_recovery —— 规则全集允许恢复，但当前地图没有安排恢复事件
  （例如反复扰动、安静年数始终凑不够）；
* rule_forbidden       —— 规则全集根本不允许该恢复（例如被改写后的规则
  删掉了对应回边或把门槛抬到不可满足）。

同时识别：
* 永远走不到的阶段（unreachable stages）；
* 只能经扰动恢复的循环（disturbance-gated cycles）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from . import engines
from . import model as M
from .model import STAGES, STAGE_COLORS, SOIL_NEED, COVER_NEED, POOL_OF_STAGE

# 恢复事件类别：扰动后重新积累所需的可调度条件
RECOVERY_KINDS = ("quiet_years", "summer_growth", "seed_rain", "germination")


@dataclass
class Transition:
    """一条规则级转移边。"""

    src: int
    dst: int
    kind: str                       # promotion / rollback / fallow_block
    trigger: str                    # 人类可读的触发条件
    requires: Dict[str, object] = field(default_factory=dict)
    recovery_via: Optional[Tuple[str, ...]] = None  # 回边所需恢复事件

    def key(self) -> Tuple[int, int, str]:
        return (self.src, self.dst, self.kind)


@dataclass
class RuleGraph:
    stages: List[str]
    colors: List[str]
    edges: List[Transition]
    adjacency: Dict[int, List[Transition]]

    def edge_keys(self) -> Set[Tuple[int, int, str]]:
        return {e.key() for e in self.edges}

    def to_dict(self) -> dict:
        return {
            "stages": list(self.stages),
            "stage_colors": list(self.colors),
            "edges": [
                {
                    "src": e.src, "dst": e.dst, "kind": e.kind,
                    "src_name": self.stages[e.src],
                    "dst_name": self.stages[e.dst],
                    "trigger": e.trigger, "requires": e.requires,
                    "recovery_via": list(e.recovery_via) if e.recovery_via else [],
                }
                for e in self.edges
            ],
        }


def _stage_name(graph: RuleGraph, idx: int) -> str:
    return graph.stages[idx]


def build_rule_graph() -> RuleGraph:
    """从 model.py 的规则资产直接派生转移图（单一事实来源，不另抄规则）。"""
    edges: List[Transition] = []
    n = len(STAGES)

    # 晋级边 i → i+1：条件完全照抄 can_promote 的四项门槛
    for i in range(n - 1):
        edges.append(Transition(
            src=i, dst=i + 1, kind="promotion",
            trigger=f"秋末结算晋级：{STAGES[i]} → {STAGES[i + 1]}（每次最多 +1）",
            requires={
                "established_pool": POOL_OF_STAGE[i + 1],
                "soil_min": SOIL_NEED[i + 1],
                "cover_min": COVER_NEED[i + 1],
                "quiet_years_min": i + 1,
            },
        ))

    # 回退边 i → i-1：仅当年晋级后被重扰动打穿维持线（见 engines._rollback_check）
    for i in range(1, n):
        maint = round(SOIL_NEED[i] * 0.9, 2)
        edges.append(Transition(
            src=i, dst=i - 1, kind="rollback",
            trigger=(f"重扰动使土壤低于 {STAGES[i]} 维持门槛 {maint}，"
                     f"且该阶段由当年晋级获得"),
            requires={"promoted_this_year": True, "soil_below": maint,
                      "fallow": False},
            # 回退后要重新晋级，必须靠这些恢复事件把门槛重新攒回来
            recovery_via=("quiet_years", "summer_growth", "seed_rain",
                          "germination"),
        ))

    # 休耕保护边：休耕地块上扰动被直接跳过（不产生回退/损失）
    edges.append(Transition(
        src=0, dst=0, kind="fallow_block",
        trigger="休耕区内扰动无效，阶段与条件保持",
        requires={"fallow": True},
    ))

    adj: Dict[int, List[Transition]] = {i: [] for i in range(n)}
    for e in edges:
        adj[e.src].append(e)
    return RuleGraph(stages=list(STAGES), colors=list(STAGE_COLORS),
                     edges=edges, adjacency=adj)


# ---------------------------------------------------------------------------
# 图分析：不可达阶段、只能经扰动恢复的循环、规则级恢复能力
# ---------------------------------------------------------------------------
def _reachable_from(graph: RuleGraph, start: int = 0,
                    allowed: Optional[Set[str]] = None) -> Set[int]:
    seen = {start}
    stack = [start]
    while stack:
        cur = stack.pop()
        for e in graph.adjacency.get(cur, []):
            if allowed is not None and e.kind not in allowed:
                continue
            if e.dst not in seen:
                seen.add(e.dst)
                stack.append(e.dst)
    return seen


def unreachable_stages(graph: RuleGraph, start: int = 0) -> List[int]:
    """规则全集下从空地出发永远走不到的阶段。"""
    reach = _reachable_from(graph, start)
    return [i for i in range(len(graph.stages)) if i not in reach]


def disturbance_gated_cycles(graph: RuleGraph) -> List[dict]:
    """识别只能经扰动恢复的循环。

    去掉所有扰动相关边（rollback / fallow_block）后图是一张纯晋级 DAG；
    任何有向环都必然包含一条扰动边，即“只能经扰动回到早先阶段”的循环。
    """
    quiet = _reachable_from(graph, allowed={"promotion"})
    cycles: List[dict] = []
    for e in graph.edges:
        if e.kind != "rollback":
            continue
        # 回退边 e.src → e.dst；若沿纯晋级边还能再回到 e.src，则成环
        can_recover = e.src in _reachable_from(
            graph, start=e.dst, allowed={"promotion"})
        if can_recover:
            cycles.append({
                "stages": list(range(e.dst, e.src + 1)),
                "loop": [_stage_name(graph, s)
                         for s in range(e.dst, e.src + 1)],
                "gated_by": e.trigger,
                "recovery_via": list(e.recovery_via or ()),
                "quiet_promotion_path_exists": True,
            })
    # 纯晋级下根本回不到成熟阶段的回边，是“有去无回”的规则级禁止恢复
    dead = [e for e in graph.edges
            if e.kind == "rollback"
            and e.src not in _reachable_from(graph, start=e.dst,
                                             allowed={"promotion"})]
    return cycles


def rule_allows_recovery(graph: RuleGraph, stage: int) -> bool:
    """规则全集是否允许从受扰回退中恢复到给定阶段。"""
    if stage <= 0:
        return True
    # 存在一条指向该阶段的纯晋级边，即规则允许重新积累后回来
    return any(e.kind == "promotion" and e.dst == stage
               for e in graph.edges)


# ---------------------------------------------------------------------------
# 地图审计：用地图的实际推进读出可达阶段，而不是相信任何缓存路线
# ---------------------------------------------------------------------------
@dataclass
class MapAudit:
    scenario_key: str
    scenario_name: str
    visited_stages: List[int]
    reachable_stages: List[int]
    unreachable: List[int]
    per_stage: Dict[int, dict]
    fired_transitions: List[dict]
    recovery_status: Dict[int, str]
    fingerprint: str

    def to_dict(self) -> dict:
        return {
            "scenario": self.scenario_key,
            "scenario_name": self.scenario_name,
            "visited_stages": self.visited_stages,
            "reachable_stages": self.reachable_stages,
            "unreachable_stages": self.unreachable,
            "per_stage": self.per_stage,
            "fired_transitions": self.fired_transitions,
            "recovery_status": self.recovery_status,
            "fingerprint": self.fingerprint,
        }


def _has_recovery_events(scenario: dict) -> bool:
    """地图是否给受扰地块安排了恢复窗口（存在无扰动的完整年份）。"""
    years = scenario["years"]
    disturbed_years = {e["year"] for e in scenario.get("events", [])
                       if e.get("kind") == "disturbance"}
    return len(disturbed_years) < years


def _plots_denied_recovery(scenario: dict) -> Set[int]:
    """哪些非休耕地块在整个年程里年年被扰动、始终拿不到安静恢复期。"""
    years = scenario["years"]
    disturbed: Dict[int, Set[int]] = {}
    fallow = {p["pid"] for p in scenario["plots"] if p.get("fallow")}
    for ev in scenario.get("events", []):
        if ev.get("kind") != "disturbance":
            continue
        for pid in ev["plots"]:
            disturbed.setdefault(pid, set()).add(ev["year"])
    return {pid for pid, ys in disturbed.items()
            if len(ys) >= years and pid not in fallow}


def _max_quiet_run(scenario: dict) -> int:
    """地图中任一非休耕地块能获得的最长连续安静年数（恢复事件供给）。"""
    years = scenario["years"]
    disturbed_years = {e["year"] for e in scenario.get("events", [])
                       if e.get("kind") == "disturbance"}
    longest = run = 0
    for y in range(1, years + 1):
        if y in disturbed_years:
            run = 0
        else:
            run += 1
            longest = max(longest, run)
    return longest


def audit_map(scenario: dict, graph: Optional[RuleGraph] = None) -> MapAudit:
    """对单张内置地图重算每类转移的可达条件与阶段可达性。"""
    graph = graph or build_rule_graph()
    result = engines.run(scenario)

    visited: Set[int] = set()
    first_visit: Dict[int, dict] = {}
    fired: List[dict] = []
    for yr in result["timeline"]:
        for phase, snap in yr["phases"].items():
            for cell in snap:
                s = cell["stage"]
                if s not in visited:
                    visited.add(s)
                    first_visit[s] = {"year": yr["year"], "phase": phase,
                                      "color": cell["color"]}
    for ev in result["log"]:
        if ev["type"] in ("promotion", "rollback", "disturbance",
                          "disturbance_skipped"):
            fired.append({"year": ev["year"], "phase": ev.get("phase"),
                          "pid": ev["pid"], "type": ev["type"]})

    rollback_pids = {e["pid"] for e in result["log"]
                     if e["type"] == "rollback"}
    has_recovery_window = _has_recovery_events(scenario)
    denied_pids = _plots_denied_recovery(scenario)
    max_quiet = _max_quiet_run(scenario)
    has_disturbance = any(e.get("kind") == "disturbance"
                          for e in scenario.get("events", []))

    per_stage: Dict[int, dict] = {}
    recovery_status: Dict[int, str] = {}
    unreachable: List[int] = []
    for i in range(len(graph.stages)):
        rule_ok = rule_allows_recovery(graph, i)
        # 晋级到阶段 i 至少需要 i 个安静年（见 can_promote）
        quiet_need = i
        recovery_starved = has_disturbance and max_quiet < quiet_need
        if i in visited:
            # 地图实际推进抵达了该阶段：以地图读出的可达性为准
            status = "reachable"
        elif not rule_ok:
            # 规则全集根本不允许恢复到该阶段
            status = "rule_forbidden"
            unreachable.append(i)
        elif denied_pids or recovery_starved:
            # 规则允许恢复，但本地图缺少恢复事件：反复扰动/安静年数凑不够
            status = "map_missing_recovery"
            unreachable.append(i)
        else:
            # 规则允许、地图也有恢复窗口，只是年程/初始条件不够，属未抵达
            status = "not_reached_in_horizon"
            unreachable.append(i)
        recovery_status[i] = status
        per_stage[i] = {
            "name": graph.stages[i],
            "color": graph.colors[i],
            "visited": i in visited,
            "first_visit": first_visit.get(i),
            "rule_allows_recovery": rule_ok,
            "map_has_recovery_window": has_recovery_window,
            "quiet_years_available": max_quiet,
            "quiet_years_required": quiet_need,
            "plots_denied_recovery": sorted(denied_pids),
            "status": status,
        }

    return MapAudit(
        scenario_key=scenario.get("key", scenario["name"]),
        scenario_name=scenario["name"],
        visited_stages=sorted(visited),
        reachable_stages=sorted(visited),
        unreachable=unreachable,
        per_stage=per_stage,
        fired_transitions=fired,
        recovery_status=recovery_status,
        fingerprint=rule_fingerprint(graph),
    )


def compatibility_list(scenarios: Dict[str, dict],
                       graph: Optional[RuleGraph] = None) -> dict:
    """维护演替规则与全部内置地图的兼容清单。"""
    graph = graph or build_rule_graph()
    audits = [audit_map({**sc, "key": key}, graph).to_dict()
              for key, sc in scenarios.items()]
    return {
        "rule_fingerprint": rule_fingerprint(graph),
        "rule_graph": graph.to_dict(),
        "unreachable_stages_rule_level": unreachable_stages(graph),
        "disturbance_gated_cycles": disturbance_gated_cycles(graph),
        "maps": audits,
    }


# ---------------------------------------------------------------------------
# 规则指纹：让缓存的旧路线在规则/地图变化后无法通过验收
# ---------------------------------------------------------------------------
def rule_fingerprint(graph: Optional[RuleGraph] = None) -> str:
    """对规则资产与阶段色块做稳定哈希；任一门槛/颜色变化都会换指纹。"""
    import hashlib
    graph = graph or build_rule_graph()
    payload = repr({
        "stages": graph.stages,
        "colors": graph.colors,
        "edges": sorted((e.src, e.dst, e.kind, e.trigger,
                         tuple(sorted(repr(e.requires).split())))
                        for e in graph.edges),
        "soil_need": list(SOIL_NEED),
        "cover_need": list(COVER_NEED),
        "germ": M.GERM_RATE,
        "longevity": M.SEED_LONGEVITY,
    })
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def check_references(graph: RuleGraph, scenarios: Dict[str, dict]) -> List[dict]:
    """校验内置地图对规则资产的引用（阶段编号 / 物种池 / 事件类型）。"""
    valid_pools = set(POOL_OF_STAGE)
    valid_kinds = {"disturbance", "promotion"}
    problems: List[dict] = []
    n_stages = len(graph.stages)
    for key, sc in scenarios.items():
        for p in sc.get("plots", []):
            st = p.get("stage", 0)
            if not isinstance(st, int) or not 0 <= st < n_stages:
                problems.append({"scenario": key, "where": f"plot {p.get('pid')}",
                                 "problem": f"阶段引用越界: {st!r}",
                                 "fix_hint": f"取 0..{n_stages - 1} 的整数"})
            for pool in p.get("established", []):
                if pool not in valid_pools:
                    problems.append({"scenario": key,
                                     "where": f"plot {p.get('pid')} established",
                                     "problem": f"未知物种池引用: {pool!r}",
                                     "fix_hint": f"取值 {sorted(valid_pools)}"})
            for pool in p.get("seedbank", {}):
                if pool not in valid_pools:
                    problems.append({"scenario": key,
                                     "where": f"plot {p.get('pid')} seedbank",
                                     "problem": f"未知物种池引用: {pool!r}",
                                     "fix_hint": f"取值 {sorted(valid_pools)}"})
        for ev in sc.get("events", []):
            if ev.get("kind") not in valid_kinds:
                problems.append({"scenario": key,
                                 "where": f"event year {ev.get('year')}",
                                 "problem": f"未知事件类型: {ev.get('kind')!r}",
                                 "fix_hint": f"取值 {sorted(valid_kinds)}"})
            for pid in ev.get("plots", []):
                if not any(p.get("pid") == pid for p in sc["plots"]):
                    problems.append({"scenario": key,
                                     "where": f"event year {ev.get('year')}",
                                     "problem": f"事件引用了不存在的地块 pid={pid}",
                                     "fix_hint": "改为本地图已有的 pid"})
    return problems
