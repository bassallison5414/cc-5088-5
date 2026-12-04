"""可复现的输入场景库：弃耕农田样带的全部试验。

每个场景都带显式随机种子，同输入两次运行输出逐位一致，
可用于核对 GUI 中逐季演替阶段色块。
"""

from __future__ import annotations

import copy
from typing import Dict, List

# 基础地块行：6 块弃耕地，初始同为先锋草甸
BASE_PLOTS: List[dict] = [
    {"pid": 0, "stage": 0, "cover": 0.35, "soil": 22.0,
     "seedbank": {"forb": 20, "grass": 6}},
    {"pid": 1, "stage": 0, "cover": 0.32, "soil": 21.0,
     "seedbank": {"forb": 18}},
    {"pid": 2, "stage": 0, "cover": 0.30, "soil": 20.0,
     "seedbank": {"forb": 16, "grass": 4}},
    {"pid": 3, "stage": 0, "cover": 0.34, "soil": 23.0,
     "seedbank": {"forb": 19}},
    {"pid": 4, "stage": 0, "cover": 0.31, "soil": 19.0,
     "seedbank": {"forb": 15, "grass": 5}},
    {"pid": 5, "stage": 0, "cover": 0.33, "soil": 22.0,
     "seedbank": {"forb": 17}},
]


def _plots(n: int = 6, overrides: dict | None = None) -> List[dict]:
    plots = copy.deepcopy(BASE_PLOTS[:n])
    for p in plots:
        if overrides and p["pid"] in overrides:
            p.update(overrides[p["pid"]])
    return plots


def _s1_plots() -> List[dict]:
    """S1 两块地共用的初始行：草种休眠到第 2 年，初始覆盖完全一致。"""
    plots: List[dict] = []
    for i in range(6):
        plots.append({
            "pid": i, "stage": 0, "cover": 0.45, "soil": 28.0,
            "seedbank": {"forb": 8, "grass": 2},
            "dormant_until": {"grass": 2},
        })
    return plots


SCENARIOS: Dict[str, dict] = {
    # ------------------------------------------------------------------
    # S1 两块弃耕地：初始与每年末植被覆盖比例相同，扰动分别在种子成熟
    # 前 / 后。草种第 2 年才解除休眠，前扰动保住土壤库中的草种、后扰动
    # 在产种后清掉草种，于是两块地第 2 年春萌发不同、后续色块分叉。
    # 同输入分别跑 ordered 与 batch，比较两种结算。
    # ------------------------------------------------------------------
    "s1_pair_pre_seed": {
        "name": "S1A 成对弃耕地·种子成熟前扰动",
        "seed": 20261204,
        "years": 4,
        "dispersal_radius": 0,
        "plots": _s1_plots(),
        "events": [
            {"year": 1, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [0, 1, 2], "intensity": 1.0},
        ],
    },
    "s1_pair_post_seed": {
        "name": "S1B 成对弃耕地·种子成熟后扰动",
        "seed": 20261204,
        "years": 4,
        "dispersal_radius": 0,
        "plots": _s1_plots(),
        "events": [
            {"year": 1, "kind": "disturbance", "when": "post_seed",
             "order": 1, "plots": [0, 1, 2], "intensity": 1.0},
        ],
    },

    # ------------------------------------------------------------------
    # S2 扰动与群落晋级同年：仅改变先后次序，验证结局不同，
    # 并用事件时刻与土壤余量解释状态回退。
    # ------------------------------------------------------------------
    "s2_disturb_first": {
        "name": "S2A 同年先扰动后晋级",
        "seed": 77,
        "years": 4,
        "dispersal_radius": 0,
        "plots": _plots(3, {
            0: {"soil": 38.0, "cover": 0.62, "years_undisturbed": 1,
                "established": ["forb", "grass"], "seedbank": {"forb": 6, "grass": 4}},
            1: {"soil": 38.0, "cover": 0.62, "years_undisturbed": 1,
                "established": ["forb", "grass"], "seedbank": {"forb": 6, "grass": 4}},
            2: {"soil": 38.0, "cover": 0.62, "years_undisturbed": 1,
                "established": ["forb", "grass"], "seedbank": {"forb": 6, "grass": 4}},
        }),
        "events": [
            {"year": 1, "kind": "disturbance", "when": "post_seed",
             "order": 1, "plots": [0, 1, 2], "intensity": 1.0},
            {"year": 1, "kind": "promotion", "when": "post_seed",
             "order": 2, "plots": [0, 1, 2]},
        ],
    },
    "s2_promote_first": {
        "name": "S2B 同年先晋级后扰动",
        "seed": 77,
        "years": 4,
        "dispersal_radius": 0,
        "plots": _plots(3, {
            0: {"soil": 38.0, "cover": 0.62, "years_undisturbed": 1,
                "established": ["forb", "grass"], "seedbank": {"forb": 6, "grass": 4}},
            1: {"soil": 38.0, "cover": 0.62, "years_undisturbed": 1,
                "established": ["forb", "grass"], "seedbank": {"forb": 6, "grass": 4}},
            2: {"soil": 38.0, "cover": 0.62, "years_undisturbed": 1,
                "established": ["forb", "grass"], "seedbank": {"forb": 6, "grass": 4}},
        }),
        "events": [
            {"year": 1, "kind": "promotion", "when": "post_seed",
             "order": 1, "plots": [0, 1, 2]},
            {"year": 1, "kind": "disturbance", "when": "post_seed",
             "order": 2, "plots": [0, 1, 2], "intensity": 1.0},
        ],
    },

    # ------------------------------------------------------------------
    # S3 同一片地在晋级前后各经历一次“虚构扰动”，
    # 用后来物种（灌丛 shrub）的可入住时间窗验证优先顺序。
    # ------------------------------------------------------------------
    "s3_disturb_before_promotion": {
        "name": "S3A 虚构扰动在晋级之前",
        "seed": 901,
        "years": 4,
        "dispersal_radius": 0,
        "plots": _plots(2, {
            0: {"soil": 60.0, "cover": 0.6, "years_undisturbed": 2,
                "established": ["forb", "grass", "shrub"],
                "seedbank": {"forb": 6, "grass": 4, "shrub": 3}},
            1: {"soil": 60.0, "cover": 0.6, "years_undisturbed": 2,
                "established": ["forb", "grass", "shrub"],
                "seedbank": {"forb": 6, "grass": 4, "shrub": 3}},
        }),
        "events": [
            {"year": 1, "kind": "disturbance", "when": "post_seed",
             "order": 1, "plots": [0, 1], "intensity": 0.5},
            {"year": 2, "kind": "promotion", "when": "post_seed",
             "order": 2, "plots": [0, 1]},
        ],
    },
    "s3_disturb_after_promotion": {
        "name": "S3B 虚构扰动在晋级之后",
        "seed": 901,
        "years": 4,
        "dispersal_radius": 0,
        "plots": _plots(2, {
            0: {"soil": 60.0, "cover": 0.6, "years_undisturbed": 2,
                "established": ["forb", "grass", "shrub"],
                "seedbank": {"forb": 6, "grass": 4, "shrub": 3}},
            1: {"soil": 60.0, "cover": 0.6, "years_undisturbed": 2,
                "established": ["forb", "grass", "shrub"],
                "seedbank": {"forb": 6, "grass": 4, "shrub": 3}},
        }),
        "events": [
            {"year": 1, "kind": "promotion", "when": "post_seed",
             "order": 1, "plots": [0, 1]},
            {"year": 1, "kind": "disturbance", "when": "post_seed",
             "order": 2, "plots": [0, 1], "intensity": 0.5},
        ],
    },

    # ------------------------------------------------------------------
    # S4 样带上标记休耕区并切换年份，检验色块变化；
    # 群落转移由扰动频率与土壤储备决定，恢复保留先后顺序。
    # ------------------------------------------------------------------
    "s4_fallow_transect": {
        "name": "S4 休耕区样带（切换年份看色块）",
        "seed": 555,
        "years": 5,
        "dispersal_radius": 1,
        "plots": _plots(8, {
            3: {"fallow": True},
            4: {"fallow": True},
        }) + [
            {"pid": 6, "stage": 0, "cover": 0.3, "soil": 20.0,
             "seedbank": {"forb": 15}},
            {"pid": 7, "stage": 0, "cover": 0.3, "soil": 20.0,
             "seedbank": {"forb": 15}},
        ],
        "events": [
            {"year": 1, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [0, 1, 2, 3, 4, 5, 6, 7], "intensity": 0.6},
            {"year": 2, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [0, 1, 2, 3, 4, 5, 6, 7], "intensity": 0.6},
            {"year": 3, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [0, 1, 2, 3, 4, 5, 6, 7], "intensity": 0.6},
        ],
    },

    # ------------------------------------------------------------------
    # S5 同年两次短期扰动：预期早期群落不能一步跃为成熟林。
    # ------------------------------------------------------------------
    "s5_two_disturbances_same_year": {
        "name": "S5 同年两次短期扰动",
        "seed": 808,
        "years": 3,
        "dispersal_radius": 0,
        "plots": _plots(4, {
            0: {"soil": 70.0, "cover": 0.7, "established": ["forb", "grass"],
                "seedbank": {"forb": 8, "grass": 6}},
            1: {"soil": 70.0, "cover": 0.7, "established": ["forb", "grass"],
                "seedbank": {"forb": 8, "grass": 6}},
            2: {"soil": 70.0, "cover": 0.7, "established": ["forb", "grass"],
                "seedbank": {"forb": 8, "grass": 6}},
            3: {"soil": 70.0, "cover": 0.7, "established": ["forb", "grass"],
                "seedbank": {"forb": 8, "grass": 6}},
        }),
        "events": [
            {"year": 1, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [0, 1, 2, 3], "intensity": 0.4},
            {"year": 1, "kind": "disturbance", "when": "post_seed",
             "order": 2, "plots": [0, 1, 2, 3], "intensity": 0.4},
        ],
    },

    # ------------------------------------------------------------------
    # S6 同一片休耕田两次间隔不同的扰动，
    # 对照下一阶段（草地）最早能在何时进入。
    # ------------------------------------------------------------------
    "s6_short_interval": {
        "name": "S6A 短间隔扰动（每年一次）",
        "seed": 303,
        "years": 4,
        "dispersal_radius": 0,
        "plots": _plots(2),
        "events": [
            {"year": 1, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [0, 1], "intensity": 0.5},
            {"year": 2, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [0, 1], "intensity": 0.5},
            {"year": 3, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [0, 1], "intensity": 0.5},
        ],
    },
    "s6_long_interval": {
        "name": "S6B 长间隔扰动（仅第1年）",
        "seed": 303,
        "years": 4,
        "dispersal_radius": 0,
        "plots": _plots(2),
        "events": [
            {"year": 1, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [0, 1], "intensity": 0.5},
        ],
    },

    # ------------------------------------------------------------------
    # S7 缩到少量地块，逐季读出色块并回看当季栖地条件。
    # ------------------------------------------------------------------
    "s7_mini_transect": {
        "name": "S7 迷你样带·逐季回看",
        "seed": 11,
        "years": 2,
        "dispersal_radius": 1,
        "plots": _plots(3),
        "events": [
            {"year": 1, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [1], "intensity": 0.7},
        ],
    },

    # ------------------------------------------------------------------
    # S8 旧地图只精确到整年：保留范围，由第二年真实出苗位置判决。
    # ------------------------------------------------------------------
    "s8_old_map": {
        "name": "S8 旧地图保留范围判决",
        "seed": 240,
        "years": 3,
        "dispersal_radius": 1,
        "map_adjudication": True,
        "plots": [
            {"pid": 0, "stage": 0, "cover": 0.35, "soil": 28.0,
             "seedbank": {"forb": 25, "grass": 20}, "map_lo": 0, "map_hi": 1},
            {"pid": 1, "stage": 0, "cover": 0.35, "soil": 28.0,
             "seedbank": {"forb": 10}, "map_lo": 1, "map_hi": 2},
            {"pid": 2, "stage": 0, "cover": 0.35, "soil": 28.0,
             "seedbank": {"forb": 22, "grass": 18}, "map_lo": 0, "map_hi": 0},
            {"pid": 3, "stage": 0, "cover": 0.35, "soil": 28.0,
             "seedbank": {"forb": 8}, "map_lo": 0, "map_hi": 2},
        ],
        "events": [],
    },

    # ------------------------------------------------------------------
    # S9 输入副本：从 S7 复制一份并改扰动强度，试出另一种情况，
    # 对照输出变化（引擎与 GUI 均支持“副本试参”）。
    # ------------------------------------------------------------------
    "s9_copy_variant": {
        "name": "S9 S7 输入副本·加重扰动",
        "seed": 11,
        "years": 2,
        "dispersal_radius": 1,
        "derived_from": "s7_mini_transect",
        "plots": _plots(3),
        "events": [
            {"year": 1, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [1], "intensity": 0.95},
        ],
    },

    # ------------------------------------------------------------------
    # S10 从空地重演一次受扰后的演替：极低覆盖/土壤、各物种残留种子库，
    # 第 2 年对中央地块一次短期扰动。24 年里样带依次点亮全部五个阶段
    # （0 先锋草甸 → 4 成熟阔叶林），用于核对阶段前置条件与色块预期。
    # ------------------------------------------------------------------
    "s10_bare_ground_recovery": {
        "name": "S10 空地受扰后重演（全阶段色块）",
        "seed": 4242,
        "years": 24,
        "dispersal_radius": 1,
        "plots": [
            {"pid": i, "stage": 0, "cover": 0.06, "soil": 8.0,
             "years_undisturbed": 0, "established": [],
             "seedbank": {"forb": 14, "grass": 10, "shrub": 8,
                          "pioneer_tree": 6, "climax_tree": 6}}
            for i in range(3)
        ],
        "events": [
            {"year": 2, "kind": "disturbance", "when": "pre_seed",
             "order": 1, "plots": [1], "intensity": 0.7},
        ],
        # 可执行检查的预期：冬季休眠末各地块首次抵达各阶段的年份
        "expected_first_stage_year": {
            # pid: {stage: 首次抵达年份}
            0: {1: 5, 2: 10, 3: 15},
            2: {1: 5, 2: 10, 3: 15, 4: 20},
        },
    },
}


def scenario_names() -> List[str]:
    return list(SCENARIOS.keys())


def get_scenario(key: str, overrides: dict | None = None) -> dict:
    sc = copy.deepcopy(SCENARIOS[key])
    if overrides:
        sc.update(overrides)
    return sc


def make_variant(key: str, patch: dict) -> dict:
    """生成输入副本并施加修改，用于从同一样带试另一种情况。"""
    sc = get_scenario(key)
    sc["derived_from"] = key
    for k, v in patch.items():
        sc[k] = v
    return sc
