import React, { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import cytoscape from "cytoscape";
import "./styles.css";

const api = (p) => fetch(p).then((r) => (r.ok ? r.json() : Promise.reject(r)));

function copyText(text) {
  if (navigator.clipboard?.writeText) {
    return navigator.clipboard.writeText(text).catch(() => fallbackCopy(text));
  }
  return Promise.resolve(fallbackCopy(text));
}
function fallbackCopy(text) {
  const ta = document.createElement("textarea");
  ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
  document.body.appendChild(ta); ta.select();
  try { document.execCommand("copy"); } finally { document.body.removeChild(ta); }
}
function CopyBtn({ getText }) {
  const [done, setDone] = useState(false);
  return (
    <button className="iconbtn" onClick={() => {
      copyText(typeof getText === "function" ? getText() : getText);
      setDone(true); setTimeout(() => setDone(false), 1400);
    }}>{done ? "Copied ✓" : "Copy"}</button>
  );
}
function ShowMore({ shown, total, expanded, toggle }) {
  if (total <= shown && !expanded) return null;
  return <button className="showmore" onClick={toggle}>
    {expanded ? "Show less" : `Show all ${total} …`}</button>;
}

/* ---------- status rail (signature element) ---------- */
function Rail({ rep }) {
  const cyc = rep.circular_dependencies.length + rep.high_risk_clusters.length;
  const god = rep.refactor_candidates.filter((r) => r.out_degree > 20).length;
  const lamps = [
    { k: "Architecture", v: cyc ? `${cyc} cycle${cyc > 1 ? "s" : ""}` : "Clear",
      s: cyc ? "alert" : "ok" },
    { k: "Coupling", v: god ? `${god} god module${god > 1 ? "s" : ""}` : "Nominal",
      s: god ? "warn" : "ok" },
    { k: "Dead code", v: rep.dead_exports.length ? `${rep.dead_exports.length} unused` : "None",
      s: rep.dead_exports.length ? "warn" : "ok" },
    { k: "Layering", v: rep.layer_violations.length ? `${rep.layer_violations.length} violation${rep.layer_violations.length > 1 ? "s" : ""}` : "Respected",
      s: rep.layer_violations.length ? "alert" : "ok" },
    { k: "Resolution", v: rep.unresolved_imports.length ? `${rep.unresolved_imports.length} unresolved` : "100%",
      s: rep.unresolved_imports.length ? "warn" : "ok" },
  ];
  return (
    <div className="rail" role="status">
      {lamps.map((l) => (
        <div key={l.k} className={`lamp ${l.s}`}>
          <span className="bulb" aria-hidden="true" />
          <div><div className="k">{l.k}</div><div className="v">{l.v}</div></div>
        </div>
      ))}
    </div>
  );
}

/* ---------- dashboard ---------- */
function CycleCard({ idx, cycle, openFile }) {
  const [ans, setAns] = useState(null);
  const [busy, setBusy] = useState(false);
  const explain = () => {
    setBusy(true);
    api("/api/explain-cycle?i=" + idx)
      .then((d) => setAns(d.llm_available ? d.answer
        : "LLM offline — start Ollama for a narrated refactoring plan."))
      .catch(() => setAns("Request failed."))
      .finally(() => setBusy(false));
  };
  return (
    <div className="cycle">
      <div style={{ display: "flex", justifyContent: "space-between", gap: 10, alignItems: "baseline" }}>
        <div>
          {cycle.map((f, j) => (
            <span key={j}>
              <span className="path" onClick={() => openFile(f)}>{f}</span>
              {j < cycle.length - 1 && <span className="arrow">→</span>}
            </span>
          ))}
        </div>
        <span style={{ flex: "none", display: "flex", gap: 6 }}>
          <button className="iconbtn" onClick={explain} disabled={busy}>
            {busy ? "Thinking…" : "Explain"}</button>
          {ans && <CopyBtn getText={() => ans} />}
        </span>
      </div>
      {ans && <div className="answerbox">{ans}</div>}
    </div>
  );
}

function Dashboard({ rep, openFile }) {
  const h = rep.health;
  const [cycExp, setCycExp] = useState(false);
  const [deadExp, setDeadExp] = useState(false);
  const [layerExp, setLayerExp] = useState(false);
  const unsup = rep.unsupported_languages || {};
  const domLang = Object.entries(unsup).sort((a, b) => b[1] - a[1])[0];
  const mostlyUnsupported = domLang && domLang[1] > Math.max(10, rep.stats.files * 2);
  if (rep.stats.files === 0) {
    return (
      <div className="cycle" style={{ borderColor: "var(--warn)", background: "rgba(255,180,84,.06)", maxWidth: 860, margin: "12vh auto 0" }}>
        <span className="badge" style={{ color: "var(--warn)", borderColor: "var(--warn)" }}>
          NOTHING TO ANALYZE</span>{" "}
        No TypeScript/JavaScript source files were found in this repository
        {domLang ? <> — it appears to be a <b>{domLang[0]}</b> project ({domLang[1]} files skipped)</> : null}.
        GARI v1 analyzes TypeScript/JavaScript only; support for other languages
        is on the roadmap via parser plugins. No health score is shown because
        an empty analysis would be meaningless.
      </div>
    );
  }
  return (
    <>
      {mostlyUnsupported && (
        <div className="cycle" style={{ borderColor: "var(--warn)", background: "rgba(255,180,84,.06)" }}>
          <span className="badge" style={{ color: "var(--warn)", borderColor: "var(--warn)" }}>
            UNSUPPORTED LANGUAGE</span>{" "}
          This repository is mostly <b>{domLang[0]}</b> ({domLang[1]} files skipped).
          GARI v1 analyzes TypeScript/JavaScript only — the report below covers just
          the {rep.stats.files} JS/TS file(s) found. {domLang[0]} support is on the
          roadmap via parser plugins.
        </div>
      )}
      <Rail rep={rep} />
      <div className="statrow">
        {[["Files", rep.stats.files], ["Lines", rep.stats.loc.toLocaleString()],
          ["Symbols", rep.stats.symbols], ["Edges", rep.stats.edges],
          ["External deps", rep.stats.external_deps],
          ["Max depth", rep.stats.max_dependency_depth],
          ["Indexed in", rep.indexed_in_seconds + "s"]].map(([l, n]) => (
          <div className="stat" key={l}><div className="n">{n}</div><div className="l">{l}</div></div>
        ))}
      </div>

      <div className="grid">
        <div className="card">
          <h2>Health score</h2>
          <div className="score">{h.score}<small> /100</small></div>
          <ul className="ledger">
            <li className="base"><span>Baseline</span><span className="pts">+100</span></li>
            {h.deductions.map((d) => (
              <li key={d.reason}><span>{d.reason}</span><span className="pts">{d.points}</span></li>
            ))}
            {!h.deductions.length && <li><span className="empty good">No deductions — clean bill.</span></li>}
          </ul>
        </div>

        <div>
          <div className="card" style={{ marginBottom: 16 }}>
            <h2>Circular dependencies</h2>
            {rep.circular_dependencies.slice(0, cycExp ? undefined : 5).map((c, i) => (
              <CycleCard key={i} idx={i} cycle={c} openFile={openFile} />
            ))}
            <ShowMore shown={5} total={rep.circular_dependencies.length}
              expanded={cycExp} toggle={() => setCycExp(!cycExp)} />
            {rep.high_risk_clusters.map((c, i) => (
              <div className="cycle" key={"hr" + i}>
                <span className="badge alert">HIGH-RISK COUPLED CLUSTER · {c.length} files</span>{" "}
                {c.slice(0, 6).join(", ")}{c.length > 6 ? " …" : ""}
              </div>
            ))}
            {!rep.circular_dependencies.length && !rep.high_risk_clusters.length && (
              <div className="empty good">No cycles detected. The dependency graph is a clean DAG.</div>
            )}
          </div>

          <div className="grid" style={{ gridTemplateColumns: "1fr 1fr" }}>
            <FileTable title="Most critical modules" note="in-degree — edit with care"
              rows={rep.most_critical_modules} col="in_degree" openFile={openFile} />
            <FileTable title="Refactor candidates" note="out-degree — doing too much"
              rows={rep.refactor_candidates} col="out_degree" openFile={openFile} />
          </div>

          <div className="card" style={{ marginTop: 16 }}>
            <h2 style={{ display: "flex", justifyContent: "space-between" }}>
              <span>Dead exports {rep.dead_exports.length > 0 && `(${rep.dead_exports.length})`}</span>
              {rep.dead_exports.length > 0 && <CopyBtn getText={() =>
                rep.dead_exports.map((d) => `${d.name}  ${d.kind}  ${d.file}:${d.line}`).join("\n")} />}
            </h2>
            {rep.dead_exports.length ? (
              <table className="data"><thead>
                <tr><th>Symbol</th><th>Kind</th><th>File</th><th>Line</th></tr></thead>
                <tbody>{rep.dead_exports.slice(0, deadExp ? undefined : 10).map((d, i) => (
                  <tr key={i}><td>{d.name}</td><td><span className="badge">{d.kind}</span></td>
                    <td><span className="path" onClick={() => openFile(d.file)}>{d.file}</span></td>
                    <td className="num">{d.line}</td></tr>
                ))}</tbody></table>
            ) : <div className="empty good">Every export is imported somewhere.</div>}
            <ShowMore shown={10} total={rep.dead_exports.length}
              expanded={deadExp} toggle={() => setDeadExp(!deadExp)} />
          </div>

          <div className="card" style={{ marginTop: 16 }}>
            <h2>Layer violations</h2>
            {rep.layer_violations.length ? rep.layer_violations.slice(0, layerExp ? undefined : 6).map((v, i) => (
              <div className="cycle" key={i}>
                <span className="path" onClick={() => openFile(v.from)}>{v.from}</span>
                <span className="badge alert" style={{ margin: "0 8px" }}>{v.from_layer} → {v.to_layer}</span>
                <span className="path" onClick={() => openFile(v.to)}>{v.to}</span>
              </div>
            )) : <div className="empty good">Layer boundaries respected.</div>}
            <ShowMore shown={6} total={rep.layer_violations.length}
              expanded={layerExp} toggle={() => setLayerExp(!layerExp)} />
          </div>
        </div>
      </div>
    </>
  );
}

function FileTable({ title, note, rows, col, openFile }) {
  return (
    <div className="card">
      <h2>{title}</h2>
      {rows.length ? (
        <table className="data"><thead><tr><th>File</th><th style={{ textAlign: "right" }}>{note}</th></tr></thead>
          <tbody>{rows.slice(0, 8).map((r) => (
            <tr key={r.file}>
              <td><span className="path" onClick={() => openFile(r.file)}>{r.file}</span></td>
              <td className="num">{r[col]}</td>
            </tr>
          ))}</tbody></table>
      ) : <div className="empty">—</div>}
    </div>
  );
}

/* ---------- graph view ---------- */
function GraphView({ selected, setSelected }) {
  const ref = useRef(null);
  const cyRef = useRef(null);
  const [detail, setDetail] = useState(null);

  useEffect(() => {
    let dead = false;
    api("/api/graph").then((g) => {
      if (dead) return;
      setEdgeCount(g.edges.length);
      const css = getComputedStyle(document.documentElement);
      const C = (v) => css.getPropertyValue(v).trim();
      const N = g.nodes.length, E = g.edges.length;
      const big = N > 120;           // performance + readability mode
      const huge = E > 3000;
      const label = (id) => id.split("/").pop();
      const cy = cytoscape({
        container: ref.current,
        elements: [
          ...g.nodes.map((n) => ({ data: { id: n.id, loc: n.loc, name: n.id.split("/").pop() } })),
          ...g.edges.filter((e) => !e.viaBarrel).map((e, i) => ({
            data: { id: "e" + i, source: e.source, target: e.target, inCycle: e.inCycle ? 1 : 0 } })),
        ],
        style: [
          { selector: "node", style: {
              "background-color": C("--edge"), label: "data(name)",
              color: C("--dim"), "font-size": big ? 8 : 10, "font-family": "monospace",
              "text-valign": "bottom", "text-margin-y": 3,
              "text-opacity": big ? 0 : 1,             // big graphs: labels on demand
              "min-zoomed-font-size": 7,
              width: (e) => 12 + Math.min(26, e.degree(false)) * 1.8,
              height: (e) => 12 + Math.min(26, e.degree(false)) * 1.8,
              "border-width": 1, "border-color": C("--line") } },
          { selector: "node:selected", style: {
              "background-color": C("--signal"), color: C("--text"),
              "text-opacity": 1, "font-size": 11, "z-index": 10,
              label: "data(id)" } },                    // full path when selected
          { selector: ".hovered", style: { "text-opacity": 1, color: C("--text"), "z-index": 9 } },
          { selector: "edge", style: {
              width: huge ? 0.5 : 1.2, "line-color": C("--edge"),
              "line-opacity": huge ? 0.35 : 0.8,
              "curve-style": huge ? "haystack" : "bezier",
              "target-arrow-shape": huge ? "none" : "triangle",
              "target-arrow-color": C("--edge"), "arrow-scale": 0.7 } },
          { selector: "edge[inCycle = 1]", style: {
              "line-color": C("--alert"), "target-arrow-color": C("--alert"),
              "curve-style": "bezier", "target-arrow-shape": "triangle",
              width: 2, "line-opacity": 1, "z-index": 8 } },
        ],
        layout: N <= 60
          ? { name: "breadthfirst", directed: true, spacingFactor: 1.4, animate: false }
          : { name: "concentric", animate: false, minNodeSpacing: big ? 14 : 30,
              concentric: (n) => n.degree(false), levelWidth: () => 4 },
        wheelSensitivity: 0.2,
        pixelRatio: big ? 1 : "auto",
      });
      cy.on("mouseover", "node", (ev) => ev.target.addClass("hovered"));
      cy.on("mouseout", "node", (ev) => ev.target.removeClass("hovered"));
            cy.on("tap", "node", (ev) => setSelected(ev.target.id()));
      cyRef.current = cy;
    });
    return () => { dead = true; cyRef.current && cyRef.current.destroy(); };
  }, []);

  useEffect(() => {
    if (!selected) { setDetail(null); return; }
    api("/api/file?path=" + encodeURIComponent(selected)).then(setDetail).catch(() => setDetail(null));
    const cy = cyRef.current;
    if (cy) {
      cy.$("node:selected").unselect();
      const n = cy.$id(selected);
      if (n.length) { n.select(); cy.animate({ center: { eles: n }, duration: 250 }); }
    }
  }, [selected]);

  const [edgeCount, setEdgeCount] = useState(null);
  return (
    <div className="graphwrap">
      <div style={{ position: "relative" }}>
        {edgeCount === 0 && (
          <div style={{ position: "absolute", inset: 0, display: "flex", alignItems: "center",
            justifyContent: "center", zIndex: 5, pointerEvents: "none" }}>
            <div className="center-note" style={{ maxWidth: 420 }}>
              No module imports detected — these files don't import each other.
              This usually means the project loads scripts via HTML tags rather
              than ES modules, so there is no dependency graph to draw.
            </div>
          </div>
        )}
        <div id="cy" ref={ref} style={{ width: "100%", height: "100%" }} />
        <div className="legend">
          <span><i style={{ background: "var(--edge)" }} />module · size = coupling</span>
          <span><i style={{ background: "var(--alert)" }} />cycle edge</span>
          <span><i style={{ background: "var(--signal)" }} />selected</span>
        </div>
      </div>
      <div className="side card">
        <h2>{detail ? detail.path : "Select a module"}</h2>
        {detail && (
          <>
            <div className="statrow" style={{ marginBottom: 10 }}>
              <div className="stat"><div className="n">{detail.loc}</div><div className="l">LOC</div></div>
              <div className="stat"><div className="n">{detail.importedBy.length}</div><div className="l">Imported by</div></div>
              <div className="stat"><div className="n">{detail.imports.length}</div><div className="l">Imports</div></div>
            </div>
            {detail.symbols.map((s, i) => (
              <div className="sym" key={i}>
                <span className="k">{s.kind}{s.exported ? " · exported" : ""}</span>
                {s.parent ? s.parent + "." : ""}{s.name}
                <span className="k" style={{ float: "right" }}>L{s.startLine}</span>
              </div>
            ))}
          </>
        )}
        {!detail && <div className="empty">Tap any node to inspect its symbols and connections.</div>}
      </div>
    </div>
  );
}

/* ---------- ask console ---------- */
function AskView({ openFile, log, setLog }) {
  const [q, setQ] = useState("");
  const [busy, setBusy] = useState(false);

  const ask = () => {
    if (!q.trim() || busy) return;
    const question = q.trim();
    setQ(""); setBusy(true);
    api("/api/ask?q=" + encodeURIComponent(question))
      .then((d) => setLog((L) => [...L, { question, ...d }]))
      .catch(() => setLog((L) => [...L, { question, receipt: "Request failed.", found: false }]))
      .finally(() => setBusy(false));
  };

  return (
    <div style={{ maxWidth: 860, margin: "0 auto" }}>
      <div className="indexform" style={{ margin: "0 0 18px" }}>
        <input value={q} onChange={(e) => setQ(e.target.value)} aria-label="Ask about the codebase"
          placeholder='Try: who calls getToken · what breaks if I change api.ts · explain the auth flow'
          onKeyDown={(e) => e.key === "Enter" && ask()} />
        <button onClick={ask} disabled={busy || !q.trim()}>{busy ? "Working…" : "Ask"}</button>
      </div>
      {[...log].reverse().map((e, i) => (
        <div className="card" style={{ marginBottom: 14 }} key={log.length - i}>
          <h2>{e.question}</h2>
          <div style={{ marginBottom: 10, display: "flex", gap: 6, alignItems: "center" }}>
            <span className="badge">{e.intent || "?"} · tier {e.tier ?? "–"}</span>
            <span className="badge">{e.strategy}</span>
            <span style={{ marginLeft: "auto" }}>
              <CopyBtn getText={() => e.answer
                ? e.answer + "\n\n[" + (e.receipt || "") + "]"
                : JSON.stringify(e.facts, null, 2) + "\n\n[" + (e.receipt || "") + "]"} />
            </span>
          </div>
          {e.answer && <p style={{ whiteSpace: "pre-wrap", margin: "0 0 12px" }}>{e.answer}</p>}
          {!e.answer && e.found && <Facts f={e.facts} intent={e.intent} openFile={openFile} />}
          {!e.found && <div className="empty">{e.receipt}</div>}
          <div className="empty" style={{ borderTop: "1px dashed var(--line)", paddingTop: 8, marginTop: 10 }}>
            RECEIPT · {e.receipt}
            {e.llm_available === false && " · LLM offline — showing raw facts (start Ollama for narrated answers)"}
          </div>
        </div>
      ))}
      {!log.length && <div className="center-note">Structural questions are answered from the graph in
        milliseconds — no LLM required. The receipt under each answer shows exactly what was read.</div>}
    </div>
  );
}

function Facts({ f, intent, openFile }) {
  if (!f) return null;
  const P = ({ p }) => <span className="path" onClick={() => openFile(p)}>{p}</span>;
  if (intent === "WHO_CALLS") return (
    <table className="data"><thead><tr><th>Caller</th><th>Line</th><th>Code</th></tr></thead>
      <tbody>{f.callers.map((c, i) => (
        <tr key={i}><td><P p={c.file} /></td><td className="num">{c.line}</td><td>{c.text}</td></tr>
      ))}</tbody></table>);
  if (intent === "WHAT_IMPORTS") return (
    <div>{f.imported_by.map((x, i) => <div className="sym" key={i}><P p={x.file} /></div>)}</div>);
  if (intent === "WHERE_IS") return (
    <div>{(f.definitions || f.matches || []).map((d, i) => (
      <div className="sym" key={i}><span className="k">{d.kind}</span>
        <P p={d.file} /> <span className="k">L{d.line}</span></div>))}</div>);
  if (intent === "IMPACT") return (
    <div>
      <div className="stat" style={{ marginBottom: 8 }}><div className="n">{f.blast_radius}</div>
        <div className="l">files in blast radius</div></div>
      {f.levels.map((l) => (
        <div className="sym" key={l.depth}><span className="k">depth {l.depth}</span>
          {l.files.map((x, i) => <span key={i}><P p={x} />{i < l.files.length - 1 ? ", " : ""}</span>)}</div>
      ))}
    </div>);
  if (f.entry_points) return (
    <div>
      {f.entry_points.map((e, i) => (
        <div className="sym" key={i}><span className="k">{e.kind}</span>{e.name} · <P p={e.file} /></div>))}
      {f.import_chain?.length > 0 && (
        <div className="cycle" style={{ borderColor: "var(--line)", background: "none", marginTop: 10 }}>
          {f.import_chain.map((x, i) => (
            <span key={i}><P p={x} />{i < f.import_chain.length - 1 && <span className="arrow" style={{ color: "var(--signal)" }}>→</span>}</span>))}
        </div>)}
    </div>);
  return <pre style={{ font: "11px var(--mono)", overflow: "auto" }}>{JSON.stringify(f, null, 1)}</pre>;
}

/* ---------- shell ---------- */
function App() {
  const [rep, setRep] = useState(null);
  const [view, setView] = useState("dashboard");
  const [selected, setSelected] = useState(null);
  const [path, setPath] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);
  const [askLog, setAskLog] = useState([]);

  const load = () => api("/api/report").then(setRep).catch(() => setRep(null));
  useEffect(() => { load(); }, []);

  const runIndex = () => {
    setBusy(true); setErr(null);
    fetch("/api/index?path=" + encodeURIComponent(path), { method: "POST" })
      .then((r) => (r.ok ? r.json() : r.json().then((e) => Promise.reject(e.detail || "Index failed"))))
      .then(() => load())
      .catch((e) => setErr(String(e)))
      .finally(() => setBusy(false));
  };

  const openFile = (f) => { setSelected(f); setView("graph"); };

  return (
    <div className="shell">
      <div className="topbar">
        <span className="wordmark">GARI<small>MISSION CONTROL</small>
          <span className="sub">Graph-Augmented Repository Intelligence</span>
        </span>
        {rep && (
          <nav className="tabs">
            <button className={`tab ${view === "dashboard" ? "active" : ""}`} onClick={() => setView("dashboard")}>Dashboard</button>
            <button className={`tab ${view === "graph" ? "active" : ""}`} onClick={() => setView("graph")}>Graph</button>
            <button className={`tab ${view === "ask" ? "active" : ""}`} onClick={() => setView("ask")}>Ask</button>
          </nav>
        )}
        {rep && <span className="repoline">{rep.repo}</span>}
        {rep && <button className="iconbtn" style={{ marginLeft: 12, flex: "none" }}
          onClick={() => { setRep(null); setSelected(null); setAskLog([]); setView("dashboard"); }}>
          New repo</button>}
      </div>
      <div className="main">
        {!rep && (
          <>
            <div className="indexform">
              <input value={path} onChange={(e) => setPath(e.target.value)}
                placeholder="/absolute/path/to/your/typescript/repo"
                onKeyDown={(e) => e.key === "Enter" && path && runIndex()} aria-label="Repository path" />
              <button onClick={runIndex} disabled={busy || !path}>{busy ? "Indexing…" : "Index repository"}</button>
            </div>
            <div className="center-note">Everything runs locally. Nothing leaves this machine.</div>
            {err && <div className="errline">{err}</div>}
          </>
        )}
        {rep && view === "dashboard" && <Dashboard rep={rep} openFile={openFile} />}
        {rep && view === "graph" && <GraphView selected={selected} setSelected={setSelected} />}
        {rep && view === "ask" && <AskView openFile={openFile} log={askLog} setLog={setAskLog} />}
      </div>
    </div>
  );
}

createRoot(document.getElementById("root")).render(<App />);
