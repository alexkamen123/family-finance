const fs = require("fs");
const path = require("path");

const HEADER = ["ts", "project", "run_id", "metric_name",
                "metric_value", "param_version", "note"];

const esc = (v) => {
  const s = String(v ?? "");
  return /[",\n\r]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
};

function log_evolution(csv_path, project, metric_name, metric_value,
                       param_version = "", run_id = "", note = "") {
  const ts = new Date().toISOString().replace(/\.\d{3}Z$/, "Z");
  run_id = run_id || ts;
  const dir = path.dirname(csv_path);
  if (dir) fs.mkdirSync(dir, { recursive: true });
  const fresh = !fs.existsSync(csv_path) || fs.statSync(csv_path).size === 0;
  const row = [ts, project, run_id, metric_name,
               metric_value, param_version, note].map(esc).join(",");
  const out = (fresh ? HEADER.join(",") + "\n" : "") + row + "\n";
  fs.appendFileSync(csv_path, out, "utf8");
  return run_id;
}

module.exports = { log_evolution };
