"use client";

import { useMemo, useState } from "react";
import ModelViewer, { type ElementRecord } from "@/components/ModelViewer";

const API = process.env.NEXT_PUBLIC_AEC_API || "http://127.0.0.1:8000";

const examples = [
  "在三层生成截面 400×600mm 框架梁并自动避让主风管",
  "生成一栋30m×20m的两层小楼，层高3.6m，外墙200mm，中间加一道隔墙，四个角放柱子",
  "生成一个6m×4m的房间，层高3.6m，墙厚200mm，包含楼板",
  "在0,0画一面6m长的墙",
];

type Attempt = {
  attempt: number;
  status: string;
  elapsed_ms: number;
  verification: { passed: boolean; differences: any[]; screenshot?: string };
};

type RunResult = {
  run_id: string;
  status: string;
  backend: string;
  engine: string;
  instruction: string;
  elements: ElementRecord[];
  attempts: Attempt[];
  plan: any;
  reports: Record<string, string>;
  output_dir: string;
};

type MepResult = {
  has_mep_scene: boolean;
  clash_count_before: number;
  clash_count_after: number;
  resolved: boolean;
  max_overlap_z_mm: number;
  clearance_mm: number;
  offset_margin_mm: number;
  clashes: Array<{
    clash_id: string;
    beam_id: string;
    duct_id: string;
    duct_system: string;
    overlap_z_mm: number;
    summary: string;
  }>;
  rerouted_ducts: Array<{
    original_duct_id: string;
    system: string;
    segments_created: number;
    original_center_z_mm: number;
    bypass_center_z_mm: number;
    drop_distance_mm: number;
  }>;
  clearance_check: {
    slab_top_z_mm: number | null;
    clear_height_before_mm: number | null;
    clear_height_after_mm: number | null;
    min_required_mm: number;
    compliant: boolean;
    note: string;
  };
  before_elements: ElementRecord[];
  after_elements: ElementRecord[];
  revit_python_script: string;
};

type CarbonScenario = {
  id: string;
  name: string;
  badge: string;
  green_star: string;
  green_score: number;
  recommended: boolean;
  total_cost_yuan: number;
  cost_per_m2_yuan: number;
  cost_delta_pct: number;
  total_carbon_tco2e: number;
  carbon_per_m2_kg: number;
  carbon_reduction_pct: number;
  carbon_breakdown_tco2e: {
    concrete: number;
    rebar: number;
    mep_duct: number;
  };
  materials: {
    concrete: string;
    rebar: string;
    duct: string;
  };
  strategy_notes: string[];
};

type CarbonOptResult = {
  quantities: {
    gfa_m2: number;
    wall_m3: number;
    column_m3: number;
    beam_m3: number;
    slab_m3: number;
    total_concrete_m3: number;
    rebar_t: number;
    formwork_m2: number;
    duct_length_m: number;
    duct_area_m2: number;
  };
  target_green_star: string;
  recommended_id: string;
  scenarios: CarbonScenario[];
  standards: string[];
  markdown_report: string;
};

type Preview = { plan: any; calls: any[] };

const TYPE_LABELS: Record<string, string> = {
  level: "标高",
  grid: "轴网",
  wall: "墙体",
  column: "框架柱",
  slab: "楼板",
  beam: "框架梁",
  duct: "主风管",
  door: "门",
  window: "窗",
  clash_box: "冲突体",
};

export default function Home() {
  const [instruction, setInstruction] = useState(examples[0]);
  const [engine, setEngine] = useState("revit");
  const [busy, setBusy] = useState<"preview" | "run" | null>(null);
  const [result, setResult] = useState<RunResult | null>(null);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState("");
  const [tab, setTab] = useState<"model" | "plan" | "script" | "trace">("model");
  const [audit, setAudit] = useState<any>(null);

  const [mep, setMep] = useState<MepResult | null>(null);
  const [mepMode, setMepMode] = useState<"before" | "after">("before");
  const [carbonOpt, setCarbonOpt] = useState<CarbonOptResult | null>(null);
  const [targetStar, setTargetStar] = useState<"二星" | "三星">("二星");
  const [copiedScript, setCopiedScript] = useState(false);

  const displayedElements = useMemo(() => {
    if (!result) return [];
    if (mep && mep.has_mep_scene) {
      return mepMode === "after" ? mep.after_elements : mep.before_elements;
    }
    return result.elements;
  }, [result, mep, mepMode]);

  const counts = useMemo(
    () =>
      displayedElements
        .filter((item) => item.type !== "clash_box")
        .reduce<Record<string, number>>((acc, item) => {
          acc[item.type] = (acc[item.type] || 0) + 1;
          return acc;
        }, {}),
    [displayedElements],
  );

  const maxCost = useMemo(
    () => Math.max(...(carbonOpt?.scenarios.map((s) => s.total_cost_yuan) || [1])),
    [carbonOpt],
  );
  const maxCarbon = useMemo(
    () => Math.max(...(carbonOpt?.scenarios.map((s) => s.total_carbon_tco2e) || [1])),
    [carbonOpt],
  );

  async function request(path: string, body: any) {
    const response = await fetch(`${API}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok && !data.run_id) {
      throw new Error(data?.error?.message || data?.message || `请求失败 (${response.status})`);
    }
    return data;
  }

  async function doPreview() {
    setBusy("preview");
    setError("");
    setAudit(null);
    try {
      setPreview(await request("/api/plan", { instruction, engine }));
      setTab("plan");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  async function refreshCarbon(elements: ElementRecord[], star: "二星" | "三星") {
    const opt: CarbonOptResult = await request("/api/optimize/cost-carbon", {
      elements,
      target_green_star: star,
    });
    setCarbonOpt(opt);
  }

  async function doRun() {
    setBusy("run");
    setError("");
    setAudit(null);
    setCopiedScript(false);
    try {
      const data: RunResult = await request("/api/run", {
        instruction,
        engine,
        max_attempts: 3,
        write_reports: true,
      });
      setResult(data);
      setPreview({ plan: data.plan, calls: [] });
      setTab("model");

      if (data.engine === "revit" && data.elements.length > 0) {
        const mepData: MepResult = await request("/api/mep/clash-avoid", {
          elements: data.elements,
        });
        setMep(mepData);
        setMepMode(mepData.clash_count_before > 0 ? "before" : "after");
        const optElements = mepData.has_mep_scene ? mepData.after_elements : data.elements;
        await refreshCarbon(optElements, targetStar);
      } else {
        setMep(null);
        setCarbonOpt(null);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(null);
    }
  }

  async function switchStar(star: "二星" | "三星") {
    setTargetStar(star);
    if (!result) return;
    const baseEls = mep && mep.has_mep_scene ? mep.after_elements : result.elements;
    try {
      await refreshCarbon(baseEls, star);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function doAudit() {
    if (!result) return;
    setError("");
    try {
      setAudit(await request("/api/audit", { elements: displayedElements.filter((e) => e.type !== "clash_box"), write_reports: false }));
      setTab("trace");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  }

  async function copyScript() {
    if (!mep?.revit_python_script) return;
    try {
      await navigator.clipboard.writeText(mep.revit_python_script);
      setCopiedScript(true);
      setTimeout(() => setCopiedScript(false), 2000);
    } catch {
      setError("浏览器剪贴板受限，请直接手动选中复制脚本");
    }
  }

  function downloadText(content: string, filename: string, mime = "text/plain;charset=utf-8") {
    const blob = new Blob([content], { type: mime });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }

  function artifact(filename: string) {
    return result ? `${API}/artifacts/${result.run_id}/${filename}` : "#";
  }

  const viewerBadge = useMemo(() => {
    if (!mep || !mep.has_mep_scene) return undefined;
    if (mepMode === "before") {
      return {
        text: `⚠ 避让前 · 检出 ${mep.clash_count_before} 处硬碰撞（红框高亮，最大侵入 ${mep.max_overlap_z_mm.toFixed(0)}mm）`,
        tone: "danger" as const,
      };
    }
    return {
      text: `✓ 避让后 · 自动下翻绕梁完成（${mep.clash_count_after} 冲突 · 净高 ${mep.clearance_check.clear_height_after_mm?.toFixed(0) ?? "-"}mm）`,
      tone: "success" as const,
    };
  }, [mep, mepMode]);

  return (
    <main>
      <header className="topbar">
        <a className="brand" href="/" aria-label="蓝图智匠首页">
          <span className="brand-mark">蓝</span>
          <span>
            <strong>蓝图智匠</strong>
            <small>AEC COPILOT · BIM AGENT</small>
          </span>
        </a>
        <div className="topbar-meta">
          <span className="status-dot" />
          设计—建模—算量—低碳闭环工作台 <span className="version">v0.2.0</span>
        </div>
      </header>

      <section className="hero">
        <div>
          <p className="eyebrow">NATURAL LANGUAGE → BIM API · MEP CLASH AVOIDANCE · LOW-CARBON OPTIMIZATION</p>
          <h1>
            让每一句工程指令，
            <br />
            <em>自动完成建模、避让与低碳寻优。</em>
          </h1>
        </div>
        <p className="hero-copy">
          将中文设计意图编译为确定性 BIM 建模 DSL 与 Revit/Dynamo 脚本，自动执行框架梁-风管三维碰撞检测与下翻避让，并联动 GB50854 造价与 GB/T 51366 碳排放因子库多方案寻优。
        </p>
      </section>

      <div className="workspace">
        <section className="command-panel panel">
          <div className="panel-heading">
            <span>01 / 描述工程意图</span>
            <span className="engine-label">目标引擎</span>
          </div>
          <div className="engine-switch" role="group" aria-label="目标引擎">
            {[
              ["revit", "Revit BIM"],
              ["acad", "AutoCAD 2D"],
              ["sw", "SolidWorks"],
            ].map(([value, label]) => (
              <button key={value} className={engine === value ? "active" : ""} onClick={() => setEngine(value)}>
                {label}
              </button>
            ))}
          </div>
          <textarea
            value={instruction}
            onChange={(event) => setInstruction(event.target.value)}
            aria-label="中文建模需求"
            rows={5}
          />
          <div className="examples">
            <span>快捷指令：</span>
            {examples.map((example, index) => (
              <button
                key={example}
                className={index === 0 ? "featured-example" : ""}
                onClick={() => {
                  setInstruction(example);
                  setEngine("revit");
                }}
              >
                {["框架梁+主风管避让", "两层小楼", "矩形房间", "单面墙"][index]}
              </button>
            ))}
          </div>
          <div className="actions">
            <button className="secondary" onClick={doPreview} disabled={!!busy || !instruction.trim()}>
              {busy === "preview" ? "正在编译…" : "预览计划"}
            </button>
            <button className="primary" onClick={doRun} disabled={!!busy || !instruction.trim()}>
              {busy === "run" ? "正在执行建模与寻优…" : "执行建模与管综寻优 →"}
            </button>
          </div>
          <p className="safety-note">
            当前为 <strong>SIMULATION + MEP/CARBON</strong> 沙箱闭环，可导出真实 Revit Python 脚本与联评报告。
          </p>
          {error && (
            <div className="error" role="alert">
              {error}
              <small>请确认后端 API 已启动在 {API}</small>
            </div>
          )}

          {mep && mep.has_mep_scene && (
            <div className="mep-summary-card">
              <div className="mep-summary-title">
                <strong>三维管综碰撞与净高校核</strong>
                <span className={mep.resolved ? "pill-ok" : "pill-warn"}>
                  {mep.resolved ? "✓ 冲突已全部自动消解" : `检出 ${mep.clash_count_before} 处冲突`}
                </span>
              </div>
              <div className="mep-metrics">
                <div>
                  <span>避让前冲突</span>
                  <strong className="text-danger">{mep.clash_count_before} 处</strong>
                </div>
                <div>
                  <span>避让后冲突</span>
                  <strong className="text-success">{mep.clash_count_after} 处</strong>
                </div>
                <div>
                  <span>最大竖向侵入</span>
                  <strong>{mep.max_overlap_z_mm.toFixed(0)} mm</strong>
                </div>
                <div>
                  <span>避让后净高</span>
                  <strong className={mep.clearance_check.compliant ? "text-success" : "text-danger"}>
                    {mep.clearance_check.clear_height_after_mm?.toFixed(0) ?? "-"} mm
                  </strong>
                </div>
              </div>
              <p className="mep-note">{mep.clearance_check.note}</p>
            </div>
          )}
        </section>

        <section className="viewer-panel panel">
          <div className="panel-heading">
            <span>02 / 三维模型、管综对比与验证</span>
            {result && (
              <span className={`result-badge ${result.status}`}>
                {result.status === "passed" ? "✓ 几何校验通过" : "未通过"}
              </span>
            )}
          </div>
          <div className="tabs">
            <button className={tab === "model" ? "active" : ""} onClick={() => setTab("model")}>
              三维预览
            </button>
            <button className={tab === "plan" ? "active" : ""} onClick={() => setTab("plan")}>
              建模 DSL
            </button>
            <button className={tab === "script" ? "active" : ""} onClick={() => setTab("script")}>
              Revit/Dynamo 脚本
            </button>
            <button className={tab === "trace" ? "active" : ""} onClick={() => setTab("trace")}>
              执行与审图
            </button>
          </div>

          {tab === "model" && mep && mep.has_mep_scene && (
            <div className="mep-toggle-bar">
              <div className="mep-segmented" role="group" aria-label="管综避让前后切换">
                <button
                  className={mepMode === "before" ? "active danger" : ""}
                  onClick={() => setMepMode("before")}
                >
                  避让前 · 红框冲突 ({mep.clash_count_before})
                </button>
                <button
                  className={mepMode === "after" ? "active success" : ""}
                  onClick={() => setMepMode("after")}
                >
                  避让后 · 自动下翻绕梁 ({mep.clash_count_after} 冲突)
                </button>
              </div>
              <span className="mep-toggle-hint">
                梁底留净距 {mep.clearance_mm}mm · 两侧翻弯过渡 {mep.offset_margin_mm}mm
              </span>
            </div>
          )}

          <div className={`tab-content ${tab === "model" && mep?.has_mep_scene ? "with-mep-bar" : ""}`}>
            {tab === "model" &&
              (result ? (
                <ModelViewer
                  elements={displayedElements}
                  badgeText={viewerBadge?.text}
                  badgeTone={viewerBadge?.tone}
                />
              ) : (
                <div className="empty">
                  <div className="empty-grid" />
                  <strong>模型将在这里生成</strong>
                  <p>点击左侧「执行建模与管综寻优」，支持 360° 旋转缩放与避让前后对比</p>
                </div>
              ))}

            {tab === "plan" && (
              <pre className="code-view">
                {preview ? JSON.stringify(preview.plan, null, 2) : "// 点击“预览计划”查看结构化建模 DSL"}
              </pre>
            )}

            {tab === "script" && (
              <div className="script-view-wrap">
                <div className="script-toolbar">
                  <span>Revit 2024 API / Dynamo CPython3 自动避让脚本</span>
                  <div>
                    <button onClick={copyScript} disabled={!mep?.revit_python_script}>
                      {copiedScript ? "✓ 已复制" : "复制脚本"}
                    </button>
                    <button
                      onClick={() =>
                        mep?.revit_python_script &&
                        downloadText(mep.revit_python_script, "aec_mep_clash_avoidance.py", "text/x-python;charset=utf-8")
                      }
                      disabled={!mep?.revit_python_script}
                    >
                      下载 .py
                    </button>
                  </div>
                </div>
                <pre className="code-view script-code">
                  {mep?.revit_python_script ||
                    "// 请先运行 Revit 建模指令（如“在三层生成截面 400×600mm 框架梁并自动避让主风管”）以生成可执行脚本"}
                </pre>
              </div>
            )}

            {tab === "trace" && (
              <div className="trace-view">
                {result?.attempts.map((attempt) => (
                  <div className="trace-item" key={attempt.attempt}>
                    <span className={attempt.verification.passed ? "trace-ok" : "trace-fail"}>{attempt.attempt}</span>
                    <div>
                      <strong>{attempt.verification.passed ? "模型清单校验通过" : "发现差异，已回滚"}</strong>
                      <p>
                        {attempt.elapsed_ms.toFixed(1)} ms · {attempt.verification.differences.length} 个差异
                      </p>
                      {attempt.verification.differences.slice(0, 3).map((difference, i) => (
                        <small key={i}>{difference.message}</small>
                      ))}
                    </div>
                  </div>
                ))}
                {mep && mep.clashes.length > 0 && (
                  <div className="audit-box">
                    <strong>三维管综碰撞明细（{mep.clashes.length} 处）：</strong>
                    {mep.clashes.map((c) => (
                      <p key={c.clash_id}>
                        [{c.clash_id}] {c.summary}
                      </p>
                    ))}
                    <small>自动避让策略：在主梁两侧各退 {mep.offset_margin_mm}mm 生成下翻立管，绕梁段顶距梁底保持 {mep.clearance_mm}mm 净距。</small>
                  </div>
                )}
                {!result && (
                  <div className="empty small">
                    <strong>尚无执行记录</strong>
                  </div>
                )}
                {audit && (
                  <div className="audit-box">
                    <strong>项目规则审图：{audit.issue_count} 项</strong>
                    {audit.issues.map((issue: any, i: number) => (
                      <p key={i}>
                        [{issue.severity}] {issue.rule_id} · {issue.message}
                      </p>
                    ))}
                    <small>{audit.disclaimer}</small>
                  </div>
                )}
              </div>
            )}
          </div>

          {result && (
            <div className="viewer-footer">
              <span>
                {result.engine.toUpperCase()} · {displayedElements.filter((e) => e.type !== "clash_box").length} 个构件 ·{" "}
                {result.attempts.length} 轮事务校验
              </span>
              <button onClick={doAudit}>运行项目规则审图</button>
            </div>
          )}
        </section>
      </div>

      {carbonOpt && (
        <section className="panel carbon-panel">
          <div className="panel-heading">
            <span>05 / 造价定额与碳排放多方案自动寻优（GB50854 × GB/T 51366-2019）</span>
            <div className="carbon-controls">
              <div className="star-switch" role="group" aria-label="绿建目标星级">
                <button className={targetStar === "二星" ? "active" : ""} onClick={() => switchStar("二星")}>
                  约束：绿建二星（性价比最优）
                </button>
                <button className={targetStar === "三星" ? "active" : ""} onClick={() => switchStar("三星")}>
                  约束：绿建三星（极致低碳）
                </button>
              </div>
              <button
                className="report-btn"
                onClick={() =>
                  downloadText(
                    carbonOpt.markdown_report,
                    `设计建模算量低碳联评报告_${result?.run_id || "latest"}.md`,
                    "text/markdown;charset=utf-8",
                  )
                }
              >
                下载联评报告 (.md) ↗
              </button>
            </div>
          </div>

          <div className="qty-ribbon">
            <div>
              <span>核算面积</span>
              <strong>{carbonOpt.quantities.gfa_m2.toFixed(1)} m²</strong>
            </div>
            <div>
              <span>主体混凝土总量</span>
              <strong>{carbonOpt.quantities.total_concrete_m3.toFixed(2)} m³</strong>
            </div>
            <div>
              <span>框架梁混凝土</span>
              <strong>{carbonOpt.quantities.beam_m3.toFixed(2)} m³</strong>
            </div>
            <div>
              <span>估算结构钢筋</span>
              <strong>{carbonOpt.quantities.rebar_t.toFixed(2)} t</strong>
            </div>
            <div>
              <span>模板措施面积</span>
              <strong>{carbonOpt.quantities.formwork_m2.toFixed(1)} m²</strong>
            </div>
            <div>
              <span>风管展开面积</span>
              <strong>{carbonOpt.quantities.duct_area_m2.toFixed(1)} m²</strong>
            </div>
          </div>

          <div className="scenario-grid">
            {carbonOpt.scenarios.map((sc) => {
              const costPct = Math.max(12, Math.round((sc.total_cost_yuan / maxCost) * 100));
              const carbonPct = Math.max(12, Math.round((sc.total_carbon_tco2e / maxCarbon) * 100));
              return (
                <article key={sc.id} className={`scenario-card ${sc.recommended ? "recommended" : ""}`}>
                  <div className="scenario-top">
                    <div>
                      <span className="star-tag">{sc.green_star} · {sc.green_score}分</span>
                      <h3>{sc.name}</h3>
                    </div>
                    <span className={`rec-badge ${sc.recommended ? "active" : ""}`}>{sc.badge}</span>
                  </div>

                  <div className="kpi-pair">
                    <div>
                      <label>估算总造价</label>
                      <strong>¥{sc.total_cost_yuan.toLocaleString("zh-CN", { minimumFractionDigits: 0, maximumFractionDigits: 0 })}</strong>
                      <small className={sc.cost_delta_pct <= 0 ? "good" : "warn"}>
                        {sc.cost_delta_pct === 0
                          ? "基准造价"
                          : `${sc.cost_delta_pct > 0 ? "+" : ""}${sc.cost_delta_pct.toFixed(1)}% · ¥${sc.cost_per_m2_yuan}/m²`}
                      </small>
                    </div>
                    <div>
                      <label>隐含碳排放</label>
                      <strong>{sc.total_carbon_tco2e.toFixed(2)} tCO₂e</strong>
                      <small className={sc.carbon_reduction_pct > 0 ? "good" : ""}>
                        {sc.carbon_reduction_pct === 0
                          ? `${sc.carbon_per_m2_kg} kgCO₂e/m²`
                          : `降碳 ${sc.carbon_reduction_pct.toFixed(1)}% · ${sc.carbon_per_m2_kg} kg/m²`}
                      </small>
                    </div>
                  </div>

                  <div className="bars">
                    <div className="bar-row">
                      <span>造价负荷</span>
                      <div className="bar-track">
                        <div className="bar-fill cost" style={{ width: `${costPct}%` }} />
                      </div>
                    </div>
                    <div className="bar-row">
                      <span>碳排强度</span>
                      <div className="bar-track">
                        <div className="bar-fill carbon" style={{ width: `${carbonPct}%` }} />
                      </div>
                    </div>
                  </div>

                  <div className="breakdown-pills">
                    <span>混凝土 {sc.carbon_breakdown_tco2e.concrete.toFixed(2)}t</span>
                    <span>钢筋 {sc.carbon_breakdown_tco2e.rebar.toFixed(2)}t</span>
                    {sc.carbon_breakdown_tco2e.mep_duct > 0 && (
                      <span>风管 {sc.carbon_breakdown_tco2e.mep_duct.toFixed(2)}t</span>
                    )}
                  </div>

                  <ul className="strategy-list">
                    {sc.strategy_notes.map((note, idx) => (
                      <li key={idx}>{note}</li>
                    ))}
                  </ul>
                </article>
              );
            })}
          </div>
        </section>
      )}

      {result && (
        <section className="summary-grid">
          <div className="panel summary">
            <div className="panel-heading">
              <span>03 / 构件清单（当前视图）</span>
            </div>
            <div className="counts">
              {Object.entries(counts).map(([type, count]) => (
                <div key={type}>
                  <strong>{count}</strong>
                  <span>{TYPE_LABELS[type] || type}</span>
                </div>
              ))}
            </div>
          </div>
          <div className="panel deliverables">
            <div className="panel-heading">
              <span>04 / 工程交付物</span>
            </div>
            <a href={artifact("model-schedule.xlsx")}>
              Excel 构件明细 <span>下载 ↗</span>
            </a>
            <a href={artifact("modeling-report.pdf")}>
              PDF 建模报告 <span>下载 ↗</span>
            </a>
            <a href={artifact("run.json")}>
              JSON 完整执行记录 <span>下载 ↗</span>
            </a>
          </div>
        </section>
      )}

      <footer>
        <span>AEC Copilot / 蓝图智匠 v0.2</span>
        <span>模拟沙箱闭环 · 造价单价为演示信息价，碳排放因子对齐 GB/T 51366-2019</span>
      </footer>
    </main>
  );
}
