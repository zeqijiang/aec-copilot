"""Costing & embodied carbon multi-objective optimizer aligned with GB50854 & GB/T 51366-2019."""
from __future__ import annotations

import math
from typing import Any

from .costing import DEFAULT_RATES, load_prices

# GB/T 51366-2019《建筑碳排放计算标准》代表性建材隐含碳排放因子
CARBON_FACTORS: dict[str, dict[str, Any]] = {
    "concrete_c30_standard": {
        "name": "C30 常规预拌混凝土",
        "unit": "m³",
        "factor": 295.0,
        "source": "GB/T 51366-2019 附录D",
    },
    "concrete_c30_low_carbon": {
        "name": "C30 矿粉/再生骨料低碳混凝土",
        "unit": "m³",
        "factor": 228.0,
        "source": "矿粉35%替代+再生骨料测算",
    },
    "concrete_c30_ultra_low": {
        "name": "C30 高掺量低碳装配叠合混凝土",
        "unit": "m³",
        "factor": 198.0,
        "source": "低碳胶凝体系+工厂预制减损",
    },
    "rebar_hrb400_standard": {
        "name": "HRB400 常规长流程钢筋",
        "unit": "t",
        "factor": 2340.0,
        "source": "GB/T 51366-2019 附录D",
    },
    "rebar_hrb400_recycled": {
        "name": "HRB400E 短流程再生低碳钢筋",
        "unit": "t",
        "factor": 1520.0,
        "source": "电炉废钢短流程 EPD 指标",
    },
    "duct_galvanized": {
        "name": "镀锌钢板风管（含支吊架折算）",
        "unit": "m²",
        "factor": 26.8,
        "source": "GB/T 51366-2019 镀锌钢板折算",
    },
    "duct_composite_eco": {
        "name": "环保复合保温节能风管",
        "unit": "m²",
        "factor": 18.5,
        "source": "轻质复合风管建材因子",
    },
}

# 构件含钢率经验指标 (kg/m³ 混凝土)
REBAR_INTENSITY_KG_PER_M3 = {
    "wall": 110.0,
    "column": 135.0,
    "beam": 125.0,
    "slab": 100.0,
}

# 扩展演示单价（补齐梁/柱模板及风管项，兼容 data/price-table.demo.json）
EXTENDED_DEMO_PRICES = {
    "010504001": 530.0,   # 直形墙 C30 混凝土 (元/m³)
    "010505003": 480.0,   # 平板 C30 混凝土 (元/m³)
    "010502001": 560.0,   # 矩形柱 C30 混凝土 (元/m³)
    "010503002": 545.0,   # 矩形梁 C30 混凝土 (元/m³)
    "010515001": 4200.0,  # 现浇构件钢筋 (元/t)
    "011702002": 48.0,    # 模板工程（墙/柱/梁/板综合，元/m²）
    "030701001": 168.0,   # 碳钢/镀锌钢板矩形风管制作安装 (元/m²)
}


def _polygon_area_m2(boundary: list[list[float]]) -> float:
    if len(boundary) < 3:
        return 0.0
    area_mm2 = abs(
        sum(
            boundary[i][0] * boundary[(i + 1) % len(boundary)][1]
            - boundary[(i + 1) % len(boundary)][0] * boundary[i][1]
            for i in range(len(boundary))
        )
    ) / 2.0
    return area_mm2 / 1e6


def extract_quantities(elements: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute traceable geometric quantities (m³, m², t) from arbitrary AEC model elements."""
    wall_m3 = wall_fw_m2 = 0.0
    column_m3 = column_fw_m2 = 0.0
    beam_m3 = beam_fw_m2 = 0.0
    slab_m3 = slab_area_m2 = 0.0
    duct_area_m2 = duct_length_m = 0.0
    counts: dict[str, int] = {}

    for el in elements:
        typ = el.get("type")
        if typ == "clash_box":
            continue
        counts[typ] = counts.get(typ, 0) + 1
        if typ == "wall":
            a, b = el["start"], el["end"]
            length_m = math.hypot(b[0] - a[0], b[1] - a[1]) / 1000.0
            h_m = float(el.get("height", 3600.0)) / 1000.0
            t_m = float(el.get("thickness", 200.0)) / 1000.0
            wall_m3 += length_m * h_m * t_m
            wall_fw_m2 += length_m * h_m * 2.0
        elif typ == "column":
            w_m = float(el.get("width", 400.0)) / 1000.0
            d_m = float(el.get("depth", 400.0)) / 1000.0
            h_m = float(el.get("height", 3600.0)) / 1000.0
            column_m3 += w_m * d_m * h_m
            column_fw_m2 += 2.0 * (w_m + d_m) * h_m
        elif typ == "beam":
            a, b = el["start"], el["end"]
            length_m = math.hypot(b[0] - a[0], b[1] - a[1]) / 1000.0
            w_m = float(el.get("width", 400.0)) / 1000.0
            h_m = float(el.get("height", 600.0)) / 1000.0
            beam_m3 += length_m * w_m * h_m
            beam_fw_m2 += (w_m + 2.0 * h_m) * length_m
        elif typ == "slab":
            area = _polygon_area_m2(el.get("boundary", []))
            t_m = float(el.get("thickness", 120.0)) / 1000.0
            slab_area_m2 += area
            slab_m3 += area * t_m
        elif typ == "duct":
            a, b = el["start"], el["end"]
            length_m = math.dist(a, b) / 1000.0
            w_m = float(el.get("width", 600.0)) / 1000.0
            h_m = float(el.get("height", 360.0)) / 1000.0
            duct_length_m += length_m
            duct_area_m2 += 2.0 * (w_m + h_m) * length_m

    total_concrete_m3 = wall_m3 + column_m3 + beam_m3 + slab_m3
    total_formwork_m2 = wall_fw_m2 + column_fw_m2 + beam_fw_m2 + slab_area_m2
    rebar_t = (
        wall_m3 * REBAR_INTENSITY_KG_PER_M3["wall"]
        + column_m3 * REBAR_INTENSITY_KG_PER_M3["column"]
        + beam_m3 * REBAR_INTENSITY_KG_PER_M3["beam"]
        + slab_m3 * REBAR_INTENSITY_KG_PER_M3["slab"]
    ) / 1000.0
    gfa_m2 = slab_area_m2 if slab_area_m2 > 0 else max(wall_fw_m2 * 0.4, 80.0)

    return {
        "counts": counts,
        "gfa_m2": round(gfa_m2, 2),
        "wall_m3": round(wall_m3, 3),
        "column_m3": round(column_m3, 3),
        "beam_m3": round(beam_m3, 3),
        "slab_m3": round(slab_m3, 3),
        "total_concrete_m3": round(total_concrete_m3, 3),
        "rebar_t": round(rebar_t, 3),
        "formwork_m2": round(total_formwork_m2, 2),
        "duct_length_m": round(duct_length_m, 2),
        "duct_area_m2": round(duct_area_m2, 2),
    }


def _evaluate_scenario(
    qty: dict[str, Any],
    prices: dict[str, float],
    *,
    scenario_id: str,
    name: str,
    badge: str,
    green_star: str,
    green_score: int,
    recommended: bool,
    concrete_vol_factor: float,
    rebar_weight_factor: float,
    formwork_factor: float,
    concrete_price_factor: float,
    rebar_price_factor: float,
    duct_price_factor: float,
    concrete_carbon_key: str,
    rebar_carbon_key: str,
    duct_carbon_key: str,
    strategy_notes: list[str],
) -> dict[str, Any]:
    wall_m3 = qty["wall_m3"] * concrete_vol_factor
    col_m3 = qty["column_m3"] * concrete_vol_factor
    beam_m3 = qty["beam_m3"] * concrete_vol_factor
    slab_m3 = qty["slab_m3"] * concrete_vol_factor
    total_conc_m3 = wall_m3 + col_m3 + beam_m3 + slab_m3
    rebar_t = qty["rebar_t"] * rebar_weight_factor
    fw_m2 = qty["formwork_m2"] * formwork_factor
    duct_m2 = qty["duct_area_m2"]

    line_items = [
        {
            "code": "010504001",
            "name": "直形墙混凝土",
            "unit": "m³",
            "qty": round(wall_m3, 2),
            "unit_price": round(prices["010504001"] * concrete_price_factor, 2),
            "amount": round(wall_m3 * prices["010504001"] * concrete_price_factor, 2),
        },
        {
            "code": "010502001",
            "name": "框架矩形柱混凝土",
            "unit": "m³",
            "qty": round(col_m3, 2),
            "unit_price": round(prices["010502001"] * concrete_price_factor, 2),
            "amount": round(col_m3 * prices["010502001"] * concrete_price_factor, 2),
        },
        {
            "code": "010503002",
            "name": "框架矩形梁混凝土",
            "unit": "m³",
            "qty": round(beam_m3, 2),
            "unit_price": round(prices["010503002"] * concrete_price_factor, 2),
            "amount": round(beam_m3 * prices["010503002"] * concrete_price_factor, 2),
        },
        {
            "code": "010505003",
            "name": "现浇/叠合楼板混凝土",
            "unit": "m³",
            "qty": round(slab_m3, 2),
            "unit_price": round(prices["010505003"] * concrete_price_factor, 2),
            "amount": round(slab_m3 * prices["010505003"] * concrete_price_factor, 2),
        },
        {
            "code": "010515001",
            "name": "结构受力钢筋",
            "unit": "t",
            "qty": round(rebar_t, 2),
            "unit_price": round(prices["010515001"] * rebar_price_factor, 2),
            "amount": round(rebar_t * prices["010515001"] * rebar_price_factor, 2),
        },
        {
            "code": "011702002",
            "name": "模板与支撑措施",
            "unit": "m²",
            "qty": round(fw_m2, 2),
            "unit_price": round(prices["011702002"], 2),
            "amount": round(fw_m2 * prices["011702002"], 2),
        },
        {
            "code": "030701001",
            "name": "主风管制作安装",
            "unit": "m²",
            "qty": round(duct_m2, 2),
            "unit_price": round(prices["030701001"] * duct_price_factor, 2),
            "amount": round(duct_m2 * prices["030701001"] * duct_price_factor, 2),
        },
    ]
    line_items = [item for item in line_items if item["qty"] > 0]

    direct_cost = sum(item["amount"] for item in line_items)
    mgmt = direct_cost * DEFAULT_RATES["管理费利润"]
    statutory = (direct_cost + mgmt) * DEFAULT_RATES["规费"]
    tax = (direct_cost + mgmt + statutory) * DEFAULT_RATES["税金"]
    total_cost = round(direct_cost + mgmt + statutory + tax, 2)

    conc_ef = CARBON_FACTORS[concrete_carbon_key]["factor"]
    rebar_ef = CARBON_FACTORS[rebar_carbon_key]["factor"]
    duct_ef = CARBON_FACTORS[duct_carbon_key]["factor"]

    carbon_concrete_kg = total_conc_m3 * conc_ef
    carbon_rebar_kg = rebar_t * rebar_ef
    carbon_duct_kg = duct_m2 * duct_ef
    total_carbon_kg = carbon_concrete_kg + carbon_rebar_kg + carbon_duct_kg
    total_carbon_t = round(total_carbon_kg / 1000.0, 3)
    carbon_per_m2 = round(total_carbon_kg / max(qty["gfa_m2"], 1.0), 1)
    cost_per_m2 = round(total_cost / max(qty["gfa_m2"], 1.0), 1)

    return {
        "id": scenario_id,
        "name": name,
        "badge": badge,
        "green_star": green_star,
        "green_score": green_score,
        "recommended": recommended,
        "total_cost_yuan": total_cost,
        "cost_per_m2_yuan": cost_per_m2,
        "total_carbon_tco2e": total_carbon_t,
        "carbon_per_m2_kg": carbon_per_m2,
        "carbon_breakdown_tco2e": {
            "concrete": round(carbon_concrete_kg / 1000.0, 3),
            "rebar": round(carbon_rebar_kg / 1000.0, 3),
            "mep_duct": round(carbon_duct_kg / 1000.0, 3),
        },
        "materials": {
            "concrete": CARBON_FACTORS[concrete_carbon_key]["name"],
            "rebar": CARBON_FACTORS[rebar_carbon_key]["name"],
            "duct": CARBON_FACTORS[duct_carbon_key]["name"],
        },
        "strategy_notes": strategy_notes,
        "line_items": line_items,
    }


def optimize_cost_and_carbon(
    elements: list[dict[str, Any]],
    *,
    target_green_star: str = "二星",
    budget_cap_yuan: float | None = None,
) -> dict[str, Any]:
    """Run multi-scheme optimization under cost and green-building star constraints."""
    qty = extract_quantities(elements)
    demo_raw = load_prices()
    prices = dict(EXTENDED_DEMO_PRICES)
    for code, row in demo_raw.items():
        if isinstance(row, dict) and "综合单价" in row:
            prices[code] = float(row["综合单价"])

    baseline = _evaluate_scenario(
        qty,
        prices,
        scenario_id="baseline",
        name="方案 A · 基准设计方案",
        badge="常规基准",
        green_star="绿建一星",
        green_score=64,
        recommended=False,
        concrete_vol_factor=1.0,
        rebar_weight_factor=1.0,
        formwork_factor=1.0,
        concrete_price_factor=1.0,
        rebar_price_factor=1.0,
        duct_price_factor=1.0,
        concrete_carbon_key="concrete_c30_standard",
        rebar_carbon_key="rebar_hrb400_standard",
        duct_carbon_key="duct_galvanized",
        strategy_notes=[
            "常规 C30 预拌混凝土 + 普通长流程 HRB400 钢筋",
            "标准镀锌钢板风管与常规满堂模板体系",
            "作为造价与隐含碳排对比基线",
        ],
    )

    balanced = _evaluate_scenario(
        qty,
        prices,
        scenario_id="balanced_low_carbon",
        name="方案 B · 低碳经济寻优方案",
        badge="帕累托推荐",
        green_star="绿建二星+",
        green_score=79,
        recommended=True,
        concrete_vol_factor=0.95,
        rebar_weight_factor=0.92,
        formwork_factor=0.96,
        concrete_price_factor=0.985,
        rebar_price_factor=1.0,
        duct_price_factor=0.96,
        concrete_carbon_key="concrete_c30_low_carbon",
        rebar_carbon_key="rebar_hrb400_standard",
        duct_carbon_key="duct_composite_eco",
        strategy_notes=[
            "35% 矿粉/再生骨料低碳 C30 混凝土（单方碳排降 22.7%）",
            "框架梁柱截面与配筋协同优化（混凝土省 5%、含钢率省 8%）",
            "主风管换用轻质复合保温节能风管，同步降低造价与碳排",
        ],
    )

    ultra = _evaluate_scenario(
        qty,
        prices,
        scenario_id="green_three_star",
        name="方案 C · 绿建三星极致低碳",
        badge="极致降碳",
        green_star="绿建三星",
        green_score=88,
        recommended=False,
        concrete_vol_factor=0.93,
        rebar_weight_factor=0.90,
        formwork_factor=0.72,
        concrete_price_factor=1.24,
        rebar_price_factor=1.15,
        duct_price_factor=1.12,
        concrete_carbon_key="concrete_c30_ultra_low",
        rebar_carbon_key="rebar_hrb400_recycled",
        duct_carbon_key="duct_composite_eco",
        strategy_notes=[
            "高掺量低碳装配式叠合构件（含预制吊装，现场支模减 28%）",
            "短流程电炉再生 HRB400E 钢筋（吨钢碳排降 35%）",
            "满足 GB/T 50378 绿建三星高阶低碳指标",
        ],
    )

    scenarios = [baseline, balanced, ultra]
    # Re-pick recommendation if user explicitly demands 3-star and budget allows
    if "三" in target_green_star and (budget_cap_yuan is None or ultra["total_cost_yuan"] <= budget_cap_yuan):
        balanced["recommended"] = False
        ultra["recommended"] = True
        ultra["badge"] = "目标星级推荐"

    base_cost = max(baseline["total_cost_yuan"], 1.0)
    base_carbon = max(baseline["total_carbon_tco2e"], 0.001)
    for sc in scenarios:
        sc["cost_delta_pct"] = round((sc["total_cost_yuan"] - baseline["total_cost_yuan"]) / base_cost * 100.0, 1)
        sc["carbon_reduction_pct"] = round((baseline["total_carbon_tco2e"] - sc["total_carbon_tco2e"]) / base_carbon * 100.0, 1)
        sc["within_budget"] = budget_cap_yuan is None or sc["total_cost_yuan"] <= budget_cap_yuan

    recommended = next((s for s in scenarios if s["recommended"]), balanced)
    md_lines = [
        "# 设计—建模—算量—造价—低碳联评报告",
        "",
        f"- **核算建筑面积**：{qty['gfa_m2']:.2f} m²",
        f"- **主体混凝土总工程量**：{qty['total_concrete_m3']:.2f} m³（墙 {qty['wall_m3']:.2f} / 柱 {qty['column_m3']:.2f} / 梁 {qty['beam_m3']:.2f} / 板 {qty['slab_m3']:.2f}）",
        f"- **估算结构钢筋总量**：{qty['rebar_t']:.2f} t　**模板面积**：{qty['formwork_m2']:.1f} m²　**风管展开面积**：{qty['duct_area_m2']:.1f} m²",
        f"- **推荐寻优方案**：**{recommended['name']}**（{recommended['green_star']}，总造价 ¥{recommended['total_cost_yuan']:,.2f}，隐含碳排 {recommended['total_carbon_tco2e']:.3f} tCO₂e，较基准降碳 {recommended['carbon_reduction_pct']:.1f}%）",
        "",
        "## 多方案造价与低碳对比",
        "",
        "| 方案 | 绿建星级 | 总造价（元） | 造价变化 | 隐含碳排（tCO₂e） | 单位碳排（kgCO₂e/m²） | 降碳率 |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for sc in scenarios:
        sign = "+" if sc["cost_delta_pct"] > 0 else ""
        md_lines.append(
            f"| {sc['name']} | {sc['green_star']} ({sc['green_score']}分) | ¥{sc['total_cost_yuan']:,.2f} | {sign}{sc['cost_delta_pct']:.1f}% | {sc['total_carbon_tco2e']:.3f} | {sc['carbon_per_m2_kg']:.1f} | -{sc['carbon_reduction_pct']:.1f}% |"
        )
    md_lines += [
        "",
        "## 推荐方案优化措施",
        "",
        *[f"- {note}" for note in recommended["strategy_notes"]],
        "",
        "> 说明：清单编码对齐 GB50854-2013，隐含碳排放因子参考 GB/T 51366-2019《建筑碳排放计算标准》与低碳建材 EPD 测算，综合单价采用演示价目表（导入真实定额即可自动替换）。",
    ]

    return {
        "quantities": qty,
        "target_green_star": target_green_star,
        "budget_cap_yuan": budget_cap_yuan,
        "recommended_id": recommended["id"],
        "scenarios": scenarios,
        "carbon_factors": CARBON_FACTORS,
        "standards": ["GB50854-2013 房屋建筑与装饰工程工程量计算规范", "GB/T 51366-2019 建筑碳排放计算标准", "GB/T 50378 绿色建筑评价标准"],
        "markdown_report": "\n".join(md_lines) + "\n",
    }
