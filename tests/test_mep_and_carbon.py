"""End-to-end tests for MEP beam-duct clash avoidance and cost/carbon optimization."""
from __future__ import annotations

import json
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from aec_copilot.carbon_optimizer import optimize_cost_and_carbon
from aec_copilot.mep_clash import detect_clashes, resolve_mep_clashes
from aec_copilot.runner import Runner
from aec_copilot.server import make_handler


def test_beam_duct_clash_and_auto_avoidance(tmp_path: Path) -> None:
    instruction = "在三层生成截面 400×600mm 框架梁并自动避让主风管"
    result = Runner(output_root=tmp_path).run(instruction, engine="revit", backend="simulation", write_reports=True)
    assert result.status == "passed"
    beams = [e for e in result.elements if e["type"] == "beam"]
    ducts = [e for e in result.elements if e["type"] == "duct"]
    assert len(beams) == 5
    assert len(ducts) == 2
    assert all(b["width"] == 400.0 and b["height"] == 600.0 for b in beams)

    before_clashes = detect_clashes(result.elements)
    assert len(before_clashes) == 2

    avoidance = resolve_mep_clashes(result.elements)
    assert avoidance["has_mep_scene"] is True
    assert avoidance["clash_count_before"] == 2
    assert avoidance["clash_count_after"] == 0
    assert avoidance["resolved"] is True
    assert avoidance["clearance_check"]["compliant"] is True
    assert avoidance["clearance_check"]["clear_height_after_mm"] >= 2400.0
    assert any(e["type"] == "clash_box" for e in avoidance["before_elements"])
    assert not any(e["type"] == "clash_box" for e in avoidance["after_elements"])
    assert "Autodesk.Revit.DB" in avoidance["revit_python_script"]
    assert "reroute_duct_under_beam" in avoidance["revit_python_script"]


def test_cost_and_carbon_multi_scheme_optimization(tmp_path: Path) -> None:
    result = Runner(output_root=tmp_path).run(
        "在三层生成截面 400×600mm 框架梁并自动避让主风管",
        engine="revit",
        backend="simulation",
        write_reports=False,
    )
    avoidance = resolve_mep_clashes(result.elements)
    opt = optimize_cost_and_carbon(avoidance["after_elements"])
    assert opt["quantities"]["beam_m3"] > 0
    assert opt["quantities"]["duct_area_m2"] > 0
    assert len(opt["scenarios"]) == 3

    sc_base, sc_bal, sc_ultra = opt["scenarios"]
    assert sc_bal["recommended"] is True
    assert sc_bal["total_cost_yuan"] <= sc_base["total_cost_yuan"]
    assert sc_ultra["total_cost_yuan"] > sc_bal["total_cost_yuan"]
    assert sc_bal["total_carbon_tco2e"] < sc_base["total_carbon_tco2e"]
    assert sc_ultra["total_carbon_tco2e"] < sc_bal["total_carbon_tco2e"]
    assert sc_ultra["carbon_reduction_pct"] > sc_bal["carbon_reduction_pct"] > 0
    assert "设计—建模—算量—造价—低碳联评报告" in opt["markdown_report"]

    opt_three_star = optimize_cost_and_carbon(avoidance["after_elements"], target_green_star="三星")
    assert opt_three_star["recommended_id"] == "green_three_star"


def test_http_api_mep_and_carbon_endpoints(tmp_path: Path) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(tmp_path / "runs"))
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        def post(path: str, payload: dict) -> dict:
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}{path}",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json", "Origin": "http://127.0.0.1:3000"},
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                assert resp.status == 200
                assert resp.headers.get("Access-Control-Allow-Origin") == "http://127.0.0.1:3000"
                return json.loads(resp.read().decode("utf-8"))

        run_data = post("/api/run", {"instruction": "在三层生成截面 400×600mm 框架梁并自动避让主风管", "engine": "revit", "write_reports": False})
        assert run_data["status"] == "passed"

        mep_data = post("/api/mep/clash-avoid", {"elements": run_data["elements"]})
        assert mep_data["clash_count_before"] == 2
        assert mep_data["clash_count_after"] == 0

        opt_data = post("/api/optimize/cost-carbon", {"elements": mep_data["after_elements"]})
        assert len(opt_data["scenarios"]) == 3
        assert opt_data["recommended_id"] == "balanced_low_carbon"
    finally:
        server.shutdown()
        server.server_close()
