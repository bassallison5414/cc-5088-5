"""核心数据结构与单地块栖地过程（与结算引擎无关的确定性规则）。"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 演替阶段：编号越大越成熟。早期群落不能一步跃为成熟林（每次最多 +1）。
# ---------------------------------------------------------------------------
STAGES: List[str] = [
    "弃耕地先锋草甸",   # 0
    "多年生草地",       # 1
    "灌丛",             # 2
    "先锋乔木林",       # 3
    "成熟阔叶林",       # 4
]

STAGE_COLORS: List[str] = [
    "#d9c26a",  # 先锋草甸：浅黄
    "#8fbf5f",  # 草地：浅绿
    "#4f9a41",  # 灌丛：绿
    "#2f6b3a",  # 先锋林：深绿
    "#163f24",  # 成熟林：墨绿
]

# 每个阶段对应的物种池与定植属性
POOL_OF_STAGE: List[str] = ["forb", "grass", "shrub", "pioneer_tree", "climax_tree"]
# 种子可在土壤中存活的平均季数（用于休眠库衰减）
SEED_LONGEVITY: Dict[str, int] = {
    "forb": 6,
    "grass": 5,
    "shrub": 2,
    "pioneer_tree": 3,
    "climax_tree": 1,
}
# 春萌发出苗率（受随机数控制，种子固定即可复现）
GERM_RATE: Dict[str, float] = {
    "forb": 0.55,
    "grass": 0.50,
    "shrub": 0.40,
    "pioneer_tree": 0.35,
    "climax_tree": 0.25,
}
# 晋级到阶段 i 所需的土壤储备（0..100）与植被覆盖（0..1）
SOIL_NEED: List[float] = [0.0, 25.0, 45.0, 65.0, 85.0]
COVER_NEED: List[float] = [0.0, 0.45, 0.55, 0.65, 0.75]

PHASES: List[str] = ["春萌发", "夏季生长", "种子成熟", "秋末结算", "冬季休眠"]


@dataclass
class Plot:
    """样带上的一个地块。"""

    pid: int
    stage: int = 0
    cover: float = 0.30
    soil: float = 20.0          # 土壤储备 0..100
    seedbank: Dict[str, int] = field(default_factory=dict)
    fallow: bool = False        # 休耕区：扰动对其无效
    years_undisturbed: int = 0
    promoted_this_year: bool = False
    established: List[str] = field(default_factory=list)
    dormant_until: Dict[str, int] = field(default_factory=dict)
    map_lo: Optional[int] = None   # 旧地图保留范围（仅精确到整年）
    map_hi: Optional[int] = None
    last_disturb: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


def _rng_next(rng) -> float:
    """标准库 random.Random 的 0..1 抽样。"""
    return rng.random()


# ---------------------------------------------------------------------------
# 季节过程
# ---------------------------------------------------------------------------
def seed_rain(plot: Plot, rng, dispersal_radius: int = 1,
              transect: Optional[List[Plot]] = None,
              index: Optional[int] = None) -> Dict[str, int]:
    """种子成熟季：当前阶段物种产种，并向邻近地块扩散。返回本地+外来入库量。"""
    added: Dict[str, int] = {}
    sources: List[Tuple[int, float]] = [(plot.stage, 1.0)]
    if transect is not None and index is not None:
        for d in range(1, dispersal_radius + 1):
            for j in (index - d, index + d):
                if 0 <= j < len(transect):
                    sources.append((transect[j].stage, 1.0 / (d + 1)))
    for src_stage, weight in sources:
        pool = POOL_OF_STAGE[src_stage]
        produced = int(round((8 + 10 * plot.cover) * weight))
        added[pool] = added.get(pool, 0) + produced
    for pool, n in added.items():
        plot.seedbank[pool] = plot.seedbank.get(pool, 0) + n
    return added


def winter_decay(plot: Plot) -> None:
    """冬季休眠：按寿命衰减休眠库；短寿命树种子若未萌发即消失。"""
    for pool in list(plot.seedbank):
        keep_frac = 1.0 - 1.0 / (SEED_LONGEVITY[pool] + 1)
        plot.seedbank[pool] = int(plot.seedbank[pool] * keep_frac)
        if plot.seedbank[pool] <= 0:
            del plot.seedbank[pool]


def spring_germination(plot: Plot, rng, year: int = 1) -> Dict[str, int]:
    """春萌发引擎：消费土壤种子库，返回真实出苗数（第二年判决依据）。"""
    emerged: Dict[str, int] = {}
    for pool in list(plot.seedbank):
        if plot.dormant_until.get(pool, 1) > year:
            continue  # 尚在休眠，本季不参与萌发
        n = plot.seedbank[pool]
        # 每粒独立抽芽，种子固定时结果可复现
        sprouts = sum(1 for _ in range(n) if _rng_next(rng) < GERM_RATE[pool])
        plot.seedbank[pool] = n - sprouts
        if plot.seedbank[pool] <= 0:
            del plot.seedbank[pool]
        if sprouts:
            emerged[pool] = emerged.get(pool, 0) + sprouts
            # 真实出苗即把该物种建立到地块；后续晋级必须看到对应物种已建立
            if pool not in plot.established:
                plot.established.append(pool)
    if emerged:
        plot.cover = min(1.0, plot.cover + 0.15 * sum(emerged.values()) / max(1, 8))
    return emerged


def summer_growth(plot: Plot) -> None:
    """夏季生长：植被恢复覆盖、土壤积累；休耕地积累更快。"""
    recovery = 0.12 if not plot.fallow else 0.20
    plot.cover = min(1.0, plot.cover + recovery)
    plot.soil = min(100.0, plot.soil + (4.0 if not plot.fallow else 7.0))


def can_promote(plot: Plot) -> bool:
    """晋级门槛：下一阶段所需土壤、覆盖、扰动后安静年数，且萌发引擎已
    建立下一阶段的物种（种子库→真实出苗→可晋级）。"""
    if plot.stage >= len(STAGES) - 1:
        return False
    nxt = plot.stage + 1
    return (
        POOL_OF_STAGE[nxt] in plot.established
        and plot.soil >= SOIL_NEED[nxt]
        and plot.cover >= COVER_NEED[nxt]
        and plot.years_undisturbed >= nxt
    )


def promote(plot: Plot) -> bool:
    """群落晋级：一次只升一级。"""
    if not can_promote(plot):
        return False
    plot.stage += 1
    plot.promoted_this_year = True
    return True


def disturb(plot: Plot, intensity: float, timing: str) -> dict:
    """扰动事件。timing: pre_seed（种子成熟前）或 post_seed（成熟后）。

    休耕区内的扰动直接失效。返回实际造成的影响。
    """
    effect = {"applied": False, "timing": timing, "intensity": intensity,
              "cover_loss": 0.0, "soil_loss": 0.0, "seeds_removed": 0}
    if plot.fallow:
        return effect
    effect["applied"] = True
    effect["cover_loss"] = round(plot.cover * intensity, 4)
    effect["soil_loss"] = round(18.0 * intensity, 4)
    plot.cover = max(0.05, plot.cover * (1.0 - intensity))
    plot.soil = max(0.0, plot.soil - effect["soil_loss"])
    plot.years_undisturbed = 0
    plot.last_disturb = timing
    if timing == "post_seed":
        # 成熟后扰动：地表植被与新落种子部分被带走
        removed = 0
        for pool in list(plot.seedbank):
            take = int(plot.seedbank[pool] * 0.5 * intensity)
            plot.seedbank[pool] -= take
            removed += take
            if plot.seedbank[pool] <= 0:
                del plot.seedbank[pool]
        effect["seeds_removed"] = removed
    # pre_seed 发生在产种之前，土壤库尚未接收当季种子，故不动库
    return effect


def soil_margin(plot: Plot) -> float:
    """土壤余量：当前土壤储备距下一阶段门槛的差（负值解释状态回退）。"""
    if plot.stage >= len(STAGES) - 1:
        return 0.0
    return round(plot.soil - SOIL_NEED[plot.stage + 1], 2)


def habitat_conditions(plot: Plot) -> dict:
    """当季起效的栖地条件，供 GUI 回看。"""
    return {
        "stage": plot.stage,
        "stage_name": STAGES[plot.stage],
        "color": STAGE_COLORS[plot.stage],
        "cover": round(plot.cover, 3),
        "soil": round(plot.soil, 2),
        "soil_margin": soil_margin(plot),
        "fallow": plot.fallow,
        "years_undisturbed": plot.years_undisturbed,
        "established": list(plot.established),
        "seedbank": dict(plot.seedbank),
        "last_disturb": plot.last_disturb,
    }
