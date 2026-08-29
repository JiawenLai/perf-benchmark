const $ = (id) => document.getElementById(id);
let selected = null;
let stream = null;

async function api(path, options = {}) {
  const response = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  const body = await response.json();
  if (!response.ok) throw new Error(body.error || `HTTP ${response.status}`);
  return body;
}

async function loadCatalog() {
  const catalog = await api("/api/catalog");
  fill("dataset-plugin", catalog.dataset_plugins);
  fill("protocol", catalog.protocols);
  fill("runtime", catalog.runtimes);
  fill("result-plugin", catalog.result_plugins.exporters);
}

function fill(id, values) {
  $(id).innerHTML = values.map((value) => `<option value="${value}">${value}</option>`).join("");
}

async function refreshRuns() {
  const { runs } = await api("/api/runs");
  $("run-list").innerHTML = runs.map((run) => `<button class="run-item ${run.run_id === selected ? "active" : ""}" data-id="${run.run_id}"><strong>${run.run_id.slice(0, 12)}</strong><span>${run.state}</span></button>`).join("");
  document.querySelectorAll(".run-item").forEach((item) => item.onclick = () => selectRun(item.dataset.id));
}

function selectRun(runId) {
  selected = runId;
  $("empty").hidden = true;
  $("detail").hidden = false;
  $("run-title").textContent = runId;
  if (stream) stream.close();
  stream = new EventSource(`/api/runs/${runId}/events`);
  stream.addEventListener("run", (event) => renderRun(JSON.parse(event.data)));
  stream.onerror = () => { $("connection").textContent = "Reconnecting"; };
  refreshRuns();
}

function renderRun(run) {
  $("connection").textContent = "Live";
  $("run-status").textContent = run.fact_state || run.state;
  $("trial-count").textContent = run.trials.length;
  $("metric-count").textContent = run.projection.length;
  $("cancel-run").hidden = !["queued", "running"].includes(run.state);
  const points = run.projection.filter((point) => point.value !== null).slice(0, 36);
  const online = run.online_projection.flatMap((trial) => ["requests", "attempts", "succeeded", "failed"].map((metric) => ({ metric: `online.${metric}`, statistic: trial.trial_id.slice(-12), value: trial[metric], unit: "facts", window: "durable" })));
  const visible = points.length ? points : online;
  $("metric-grid").innerHTML = visible.length ? visible.map((point) => `<div class="metric"><span>${point.metric} · ${point.statistic}</span><strong>${Number(point.value).toLocaleString(undefined, { maximumFractionDigits: 3 })}</strong><span>${point.unit} · ${point.window}</span></div>`).join("") : '<p>No projected metrics yet.</p>';
  $("diagnostic-log").textContent = JSON.stringify(run.diagnostics.length ? run.diagnostics : [{ status: "No diagnostics" }], null, 2);
  if (run.trials[0]) $("candidate-trial").value = run.trials[0].trial_id;
  refreshRuns();
}

function buildConfig() {
  const exporter = $("result-plugin").value;
  const plugins = [
    { name: "corpus", plugin: $("dataset-plugin").value, config: { path: $("dataset-path").value, work_dir: ".perf-benchmark-work" } },
    { name: "select", plugin: "selection", config: {} },
    { name: "load", plugin: "fixed-concurrency", config: { concurrency: Number($("concurrency").value), measured_candidates_count: Number($("requests").value) } },
    { name: "api", plugin: $("protocol").value, config: { base_url: $("target-url").value, model: $("model").value } },
  ];
  if (exporter) plugins.push({ name: exporter, plugin: exporter, config: { output: `run.${exporter === "html" ? "html" : exporter}` }, criticality: "optional" });
  return { benchmark: { fact_store: { database: $("database").value } }, plugins };
}

function openDialog() {
  $("form-error").textContent = "";
  $("config-json").value = JSON.stringify(buildConfig(), null, 2);
  $("run-dialog").showModal();
}

$("run-form").onsubmit = async (event) => {
  event.preventDefault();
  try {
    const raw = $("config-json").value.trim();
    const config = raw ? JSON.parse(raw) : buildConfig();
    const run = await api("/api/runs", { method: "POST", body: JSON.stringify({ config, runtime: $("runtime").value }) });
    $("run-dialog").close();
    selectRun(run.run_id);
  } catch (error) { $("form-error").textContent = error.message; }
};

$("new-run").onclick = openDialog;
$("empty-new").onclick = openDialog;
$("close-dialog").onclick = () => $("run-dialog").close();
$("cancel-dialog").onclick = () => $("run-dialog").close();
$("cancel-run").onclick = async () => { await api(`/api/runs/${selected}`, { method: "DELETE" }); };
$("export-run").onclick = async () => { const result = await api(`/api/runs/${selected}/export`, { method: "POST", body: JSON.stringify({ format: "html" }) }); location.href = result.download; };
$("baseline-form").onsubmit = async (event) => { event.preventDefault(); try { const value = await api(`/api/runs/${selected}/baseline`, { method: "POST", body: JSON.stringify({ candidate_trial_id: $("candidate-trial").value, baseline_trial_ids: $("baseline-trials").value.split(",").map((v) => v.trim()).filter(Boolean) }) }); $("baseline-result").textContent = JSON.stringify(value, null, 2); } catch (error) { $("baseline-result").textContent = error.message; } };
document.querySelectorAll(".tabs button").forEach((button) => button.onclick = () => { document.querySelectorAll(".tabs button").forEach((item) => item.classList.toggle("active", item === button)); document.querySelectorAll(".tab-panel").forEach((panel) => panel.hidden = panel.id !== button.dataset.tab); });
document.querySelectorAll("#run-form input, #run-form select").forEach((control) => control.onchange = () => { $("config-json").value = JSON.stringify(buildConfig(), null, 2); });

Promise.all([loadCatalog(), refreshRuns()]).catch((error) => { $("connection").textContent = error.message; });
