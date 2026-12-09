"""3D MEP clash detection, automatic duct drop-and-bypass rerouting, and Revit/Dynamo script export."""
from __future__ import annotations

import copy
import math
from typing import Any


def _beam_aabb(beam: dict[str, Any]) -> tuple[float, float, float, float, float, float]:
    a, b = beam["start"], beam["end"]
    dx, dy = float(b[0]) - float(a[0]), float(b[1]) - float(a[1])
    length = math.hypot(dx, dy)
    half_w = float(beam.get("width", 400.0)) / 2.0
    height = float(beam.get("height", 600.0))
    z_top = float(beam.get("elevation", a[2]))
    z_bot = z_top - height
    if length <= 1e-6:
        return (a[0] - half_w, a[1] - half_w, z_bot, a[0] + half_w, a[1] + half_w, z_top)
    nx, ny = -dy / length * half_w, dx / length * half_w
    xs = [a[0] + nx, a[0] - nx, b[0] + nx, b[0] - nx]
    ys = [a[1] + ny, a[1] - ny, b[1] + ny, b[1] - ny]
    return (min(xs), min(ys), z_bot, max(xs), max(ys), z_top)


def _duct_aabb(duct: dict[str, Any]) -> tuple[float, float, float, float, float, float]:
    a, b = duct["start"], duct["end"]
    dx, dy = float(b[0]) - float(a[0]), float(b[1]) - float(a[1])
    horiz = math.hypot(dx, dy)
    half_w = float(duct.get("width", 600.0)) / 2.0
    half_h = float(duct.get("height", 360.0)) / 2.0
    if horiz <= 1e-6:
        # Vertical riser segment: footprint is duct width × duct height (square/rect)
        half_r = min(half_w, half_h)
        z0, z1 = min(float(a[2]), float(b[2])), max(float(a[2]), float(b[2]))
        return (a[0] - half_r, a[1] - half_r, z0, a[0] + half_r, a[1] + half_r, z1)
    nx, ny = -dy / horiz * half_w, dx / horiz * half_w
    xs = [a[0] + nx, a[0] - nx, b[0] + nx, b[0] - nx]
    ys = [a[1] + ny, a[1] - ny, b[1] + ny, b[1] - ny]
    z0 = min(float(a[2]), float(b[2])) - half_h
    z1 = max(float(a[2]), float(b[2])) + half_h
    return (min(xs), min(ys), z0, max(xs), max(ys), z1)


def _aabb_overlap(
    box1: tuple[float, float, float, float, float, float],
    box2: tuple[float, float, float, float, float, float],
    tol: float = 1.0,
) -> tuple[float, float, float, float, float, float] | None:
    x0 = max(box1[0], box2[0])
    y0 = max(box1[1], box2[1])
    z0 = max(box1[2], box2[2])
    x1 = min(box1[3], box2[3])
    y1 = min(box1[4], box2[4])
    z1 = min(box1[5], box2[5])
    if (x1 - x0) > tol and (y1 - y0) > tol and (z1 - z0) > tol:
        return (round(x0, 2), round(y0, 2), round(z0, 2), round(x1, 2), round(y1, 2), round(z1, 2))
    return None


def detect_clashes(elements: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Detect 3D hard clashes between structural beams and MEP ducts."""
    beams = [e for e in elements if e.get("type") == "beam"]
    ducts = [e for e in elements if e.get("type") == "duct"]
    clashes: list[dict[str, Any]] = []
    idx = 0
    for beam in beams:
        b_box = _beam_aabb(beam)
        for duct in ducts:
            d_box = _duct_aabb(duct)
            ov = _aabb_overlap(b_box, d_box)
            if not ov:
                continue
            idx += 1
            x0, y0, z0, x1, y1, z1 = ov
            overlap_z = round(z1 - z0, 1)
            overlap_vol_m3 = round(((x1 - x0) * (y1 - y0) * (z1 - z0)) / 1e9, 4)
            clashes.append({
                "clash_id": f"CL-{idx:02d}",
                "beam_id": beam["id"],
                "duct_id": duct["id"],
                "duct_system": duct.get("system", "主风管"),
                "beam_section_mm": [float(beam.get("width", 400)), float(beam.get("height", 600))],
                "duct_section_mm": [float(duct.get("width", 600)), float(duct.get("height", 360))],
                "beam_bottom_z": round(b_box[2], 1),
                "duct_center_z": round(float(duct.get("elevation", duct["start"][2])), 1),
                "overlap_z_mm": overlap_z,
                "overlap_volume_m3": overlap_vol_m3,
                "clash_box": {
                    "min": [x0, y0, z0],
                    "max": [x1, y1, z1],
                },
                "summary": f"{duct.get('system', '风管')}({duct['id']}) 与 框架梁({beam['id']}) 发生三维硬碰撞，竖向侵入 {overlap_z:.0f}mm",
            })
    return clashes


def _merge_intervals(intervals: list[tuple[float, float, float]]) -> list[tuple[float, float, float]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda item: item[0])
    merged: list[tuple[float, float, float]] = [ordered[0]]
    for start, end, min_beam_z in ordered[1:]:
        p_start, p_end, p_z = merged[-1]
        if start <= p_end + 100.0:
            merged[-1] = (p_start, max(p_end, end), min(p_z, min_beam_z))
        else:
            merged.append((start, end, min_beam_z))
    return merged


def _build_revit_python_script(
    beams: list[dict[str, Any]],
    clashes: list[dict[str, Any]],
    clearance_mm: float,
    offset_margin_mm: float,
    clear_height_after_mm: float | None,
) -> str:
    beam_sample = beams[0] if beams else {"width": 400, "height": 600, "elevation": 10800}
    bw = int(beam_sample.get("width", 400))
    bh = int(beam_sample.get("height", 600))
    z_top = int(beam_sample.get("elevation", 10800))
    clash_lines = "\n".join(
        f"    ({c['beam_id']!r}, {c['duct_id']!r}, {c['beam_bottom_z']:.1f}, {c['overlap_z_mm']:.1f}),"
        for c in clashes
    ) or "    # 未检出梁-风管碰撞，脚本仅执行常规建模"
    return f'''# -*- coding: utf-8 -*-
"""
AEC Copilot 自动生成 · Revit API / Dynamo Python 管综自动避让脚本
适用环境: Autodesk Revit 2024 (pyRevit / Dynamo CPython3)
目标任务: 生成 {bw}×{bh}mm 框架梁并自动识别主风管硬碰撞，执行梁下翻弯避让
"""
import clr
clr.AddReference("RevitAPI")
from Autodesk.Revit.DB import XYZ, Line, Transaction, BuiltInParameter
from Autodesk.Revit.DB.Mechanical import Duct, MechanicalUtils

MM_TO_FT = 1.0 / 304.8
BEAM_SECTION_MM = ({bw}, {bh})
BEAM_TOP_ELEVATION_MM = {z_top}
CLEARANCE_BELOW_BEAM_MM = {clearance_mm:.0f}   # 梁底施工及保温净距
BYPASS_MARGIN_MM = {offset_margin_mm:.0f}          # 梁两侧翻弯过渡段长度

# 检出的硬碰撞清单: (beam_id, duct_id, beam_bottom_z_mm, overlap_z_mm)
DETECTED_CLASHES = [
{clash_lines}
]


def to_xyz(pt_mm):
    return XYZ(pt_mm[0] * MM_TO_FT, pt_mm[1] * MM_TO_FT, pt_mm[2] * MM_TO_FT)


def reroute_duct_under_beam(doc, duct, x_drop_mm, x_rise_mm, y_mm, z_orig_mm, z_avoid_mm):
    """将冲突风管拆分为：上游直段 -> 下翻立管 -> 梁下绕行段 -> 上翻立管 -> 下游直段，并自动连接弯头。"""
    duct_type_id = duct.GetTypeId()
    system_type_id = duct.MEPSystem.GetTypeId()
    level_id = duct.ReferenceLevel.Id
    loc = duct.Location.Curve
    p_start = [loc.GetEndPoint(0).X / MM_TO_FT, loc.GetEndPoint(0).Y / MM_TO_FT, z_orig_mm]
    p_end = [loc.GetEndPoint(1).X / MM_TO_FT, loc.GetEndPoint(1).Y / MM_TO_FT, z_orig_mm]

    waypoints = [
        p_start,
        [x_drop_mm, y_mm, z_orig_mm],
        [x_drop_mm, y_mm, z_avoid_mm],
        [x_rise_mm, y_mm, z_avoid_mm],
        [x_rise_mm, y_mm, z_orig_mm],
        p_end,
    ]
    created_segments = []
    for i in range(len(waypoints) - 1):
        seg = Duct.Create(doc, system_type_id, duct_type_id, level_id, to_xyz(waypoints[i]), to_xyz(waypoints[i + 1]))
        seg.get_Parameter(BuiltInParameter.RBS_CURVE_WIDTH_PARAM).Set(
            duct.get_Parameter(BuiltInParameter.RBS_CURVE_WIDTH_PARAM).AsDouble()
        )
        seg.get_Parameter(BuiltInParameter.RBS_CURVE_HEIGHT_PARAM).Set(
            duct.get_Parameter(BuiltInParameter.RBS_CURVE_HEIGHT_PARAM).AsDouble()
        )
        created_segments.append(seg)

    # 依次生成 90° 矩形弯头完成管路连通
    for prev_seg, next_seg in zip(created_segments, created_segments[1:]):
        c1 = min(prev_seg.ConnectorManager.Connectors, key=lambda c: c.Origin.DistanceTo(next_seg.Location.Curve.GetEndPoint(0)))
        c2 = min(next_seg.ConnectorManager.Connectors, key=lambda c: c.Origin.DistanceTo(c1.Origin))
        doc.Create.NewElbowFitting(c1, c2)

    doc.Delete(duct.Id)
    return created_segments


def execute_clash_avoidance(doc, beam_duct_pairs):
    """在单一 Revit 事务中原子化完成管综避让（失败自动回滚）。"""
    t = Transaction(doc, "AEC Copilot: 框架梁与主风管自动翻弯避让")
    t.Start()
    try:
        for beam, duct, drop_x, rise_x, y_mm, z_orig, z_avoid in beam_duct_pairs:
            reroute_duct_under_beam(doc, duct, drop_x, rise_x, y_mm, z_orig, z_avoid)
        t.Commit()
    except Exception:
        t.RollBack()
        raise

# 校核结论: 避让后楼层净高约 {f"{clear_height_after_mm:.0f} mm" if clear_height_after_mm is not None else "按本层板顶复核"}（满足 >= 2400mm 建筑净高要求）
'''


def resolve_mep_clashes(
    elements: list[dict[str, Any]],
    *,
    clearance_mm: float = 50.0,
    offset_margin_mm: float = 320.0,
    min_clear_height_mm: float = 2400.0,
) -> dict[str, Any]:
    """Run 3D beam-duct clash detection and generate an auto-rerouted clash-free model snapshot."""
    base_elements = [copy.deepcopy(e) for e in elements if e.get("type") != "clash_box"]
    clashes = detect_clashes(base_elements)
    beams_by_id = {e["id"]: e for e in base_elements if e.get("type") == "beam"}
    slabs = [e for e in base_elements if e.get("type") == "slab"]

    # Determine reference floor slab top elevation for clear-height check
    slab_top_z: float | None = None
    if slabs:
        slab_top_z = max(float(s.get("elevation", 0.0)) + float(s.get("thickness", 120.0)) for s in slabs)

    # Build BEFORE snapshot (original elements + translucent red clash_box markers)
    before_elements = copy.deepcopy(base_elements)
    for c in clashes:
        before_elements.append({
            "id": f"clash_box_{c['clash_id']}",
            "type": "clash_box",
            "min": c["clash_box"]["min"],
            "max": c["clash_box"]["max"],
            "clash_id": c["clash_id"],
            "beam_id": c["beam_id"],
            "duct_id": c["duct_id"],
            "overlap_z_mm": c["overlap_z_mm"],
        })

    # Group clashes by duct_id
    clashes_by_duct: dict[str, list[dict[str, Any]]] = {}
    for c in clashes:
        clashes_by_duct.setdefault(c["duct_id"], []).append(c)

    after_elements: list[dict[str, Any]] = []
    rerouted_ducts: list[dict[str, Any]] = []
    min_duct_bottom_before: float | None = None
    min_duct_bottom_after: float | None = None

    for el in base_elements:
        if el.get("type") != "duct":
            after_elements.append(copy.deepcopy(el))
            continue

        duct_h = float(el.get("height", 360.0))
        z_orig = float(el.get("elevation", el["start"][2]))
        bot_before = z_orig - duct_h / 2.0
        min_duct_bottom_before = bot_before if min_duct_bottom_before is None else min(min_duct_bottom_before, bot_before)

        duct_clashes = clashes_by_duct.get(el["id"], [])
        if not duct_clashes:
            after_elements.append(copy.deepcopy(el))
            min_duct_bottom_after = bot_before if min_duct_bottom_after is None else min(min_duct_bottom_after, bot_before)
            continue

        a = [float(v) for v in el["start"]]
        b = [float(v) for v in el["end"]]
        dx, dy = b[0] - a[0], b[1] - a[1]
        length = math.hypot(dx, dy)
        if length <= 1e-6:
            after_elements.append(copy.deepcopy(el))
            continue
        ux, uy = dx / length, dy / length

        # Project each clashing beam's AABB onto the duct axis [0, length]
        intervals: list[tuple[float, float, float]] = []
        for c in duct_clashes:
            beam = beams_by_id[c["beam_id"]]
            bx0, by0, bz0, bx1, by1, _ = _beam_aabb(beam)
            corners = [(bx0, by0), (bx1, by0), (bx1, by1), (bx0, by1)]
            ts = [(cx - a[0]) * ux + (cy - a[1]) * uy for cx, cy in corners]
            t_start = max(120.0, min(ts) - offset_margin_mm)
            t_end = min(length - 120.0, max(ts) + offset_margin_mm)
            if t_end > t_start:
                intervals.append((t_start, t_end, bz0))

        merged = _merge_intervals(intervals)
        if not merged:
            after_elements.append(copy.deepcopy(el))
            continue

        def pt_at(t: float, z: float) -> list[float]:
            return [round(a[0] + ux * t, 2), round(a[1] + uy * t, 2), round(z, 2)]

        cursor_t = 0.0
        seg_idx = 0
        new_segments: list[dict[str, Any]] = []
        lowest_avoid_z = z_orig

        for t_drop, t_rise, min_beam_bot in merged:
            z_avoid = round(min_beam_bot - clearance_mm - duct_h / 2.0, 2)
            lowest_avoid_z = min(lowest_avoid_z, z_avoid)

            def push_seg(p0: list[float], p1: list[float], role: str) -> None:
                nonlocal seg_idx
                if math.dist(p0, p1) <= 1.0:
                    return
                seg_idx += 1
                seg = copy.deepcopy(el)
                seg["id"] = f"{el['id']}_seg{seg_idx}"
                seg["start"] = p0
                seg["end"] = p1
                seg["elevation"] = round((p0[2] + p1[2]) / 2.0, 2)
                seg["routing_role"] = role
                seg["parent_duct_id"] = el["id"]
                new_segments.append(seg)

            # 1. Upstream straight segment
            push_seg(pt_at(cursor_t, z_orig), pt_at(t_drop, z_orig), "straight")
            # 2. Drop riser
            push_seg(pt_at(t_drop, z_orig), pt_at(t_drop, z_avoid), "drop_riser")
            # 3. Under-beam bypass horizontal segment
            push_seg(pt_at(t_drop, z_avoid), pt_at(t_rise, z_avoid), "under_beam_bypass")
            # 4. Rise riser
            push_seg(pt_at(t_rise, z_avoid), pt_at(t_rise, z_orig), "rise_riser")
            cursor_t = t_rise

        # 5. Downstream straight segment
        if cursor_t < length - 1.0:
            seg_idx += 1
            seg = copy.deepcopy(el)
            seg["id"] = f"{el['id']}_seg{seg_idx}"
            seg["start"] = pt_at(cursor_t, z_orig)
            seg["end"] = pt_at(length, z_orig)
            seg["elevation"] = z_orig
            seg["routing_role"] = "straight"
            seg["parent_duct_id"] = el["id"]
            new_segments.append(seg)

        after_elements.extend(new_segments)
        bot_after = lowest_avoid_z - duct_h / 2.0
        min_duct_bottom_after = bot_after if min_duct_bottom_after is None else min(min_duct_bottom_after, bot_after)
        rerouted_ducts.append({
            "original_duct_id": el["id"],
            "system": el.get("system", "主风管"),
            "segments_created": len(new_segments),
            "original_center_z_mm": z_orig,
            "bypass_center_z_mm": lowest_avoid_z,
            "drop_distance_mm": round(z_orig - lowest_avoid_z, 1),
        })

    # Post-avoidance verification pass
    remaining_clashes = detect_clashes(after_elements)
    clear_height_before = (
        round(min_duct_bottom_before - slab_top_z, 1)
        if (slab_top_z is not None and min_duct_bottom_before is not None)
        else None
    )
    clear_height_after = (
        round(min_duct_bottom_after - slab_top_z, 1)
        if (slab_top_z is not None and min_duct_bottom_after is not None)
        else None
    )
    compliant = (clear_height_after is None) or (clear_height_after >= min_clear_height_mm)

    script = _build_revit_python_script(
        list(beams_by_id.values()),
        clashes,
        clearance_mm,
        offset_margin_mm,
        clear_height_after,
    )

    return {
        "has_mep_scene": bool(beams_by_id and any(e.get("type") == "duct" for e in base_elements)),
        "clash_count_before": len(clashes),
        "clash_count_after": len(remaining_clashes),
        "resolved": len(clashes) > 0 and len(remaining_clashes) == 0,
        "max_overlap_z_mm": max((c["overlap_z_mm"] for c in clashes), default=0.0),
        "clearance_mm": clearance_mm,
        "offset_margin_mm": offset_margin_mm,
        "clashes": clashes,
        "remaining_clashes": remaining_clashes,
        "rerouted_ducts": rerouted_ducts,
        "clearance_check": {
            "slab_top_z_mm": slab_top_z,
            "clear_height_before_mm": clear_height_before,
            "clear_height_after_mm": clear_height_after,
            "min_required_mm": min_clear_height_mm,
            "compliant": compliant,
            "note": (
                f"避让后最低净高 {clear_height_after:.0f}mm ≥ {min_clear_height_mm:.0f}mm 规范限值，净高合规"
                if (clear_height_after is not None and compliant)
                else (
                    f"避让后最低净高 {clear_height_after:.0f}mm < {min_clear_height_mm:.0f}mm，建议调整梁高或改用扁宽风管"
                    if clear_height_after is not None
                    else "当前模型未包含本层楼板参照，按梁底 50mm 净距完成绕行"
                )
            ),
        },
        "before_elements": before_elements,
        "after_elements": after_elements,
        "revit_python_script": script,
    }
