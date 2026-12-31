"""Web page for Machine-Failure Triage, same model as the CLI.

Score one machine run, or paste a batch of runs and get them ranked
for inspection. The model weights below were trained on all 10,000
AI4I 2020 rows (synthetic, CC BY 4.0) with the same code as
triage.py; the reported evaluation comes from the held-out split
there, not from this page. The score ranks runs — because failures
were weighted up in training it is not a calibrated probability.

Nothing is stored. Local run: `python3 web.py`, then open
http://127.0.0.1:8000. On a host, set PORT and it binds 0.0.0.0.
Plain WSGI, no dependencies, like Dukaan.
"""

import csv
import html
import io
import math
import os
from socketserver import ThreadingMixIn
from urllib.parse import parse_qs
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

from triage import FORBIDDEN_COLUMNS, add_interactions, row_to_features

import saas

MAX_BODY_BYTES = 1024 * 1024
MAX_BATCH_ROWS = 2000
MAX_TABLE_ROWS = 50

# Trained 2026-12-22 on all 10,000 AI4I rows. Feature order matches
# add_interactions(row_to_features(...)): type L/M/H one-hot, the five
# numeric inputs, then their fifteen pairwise products. Regenerate
# with triage.py's load_rows + add_interactions + standardise +
# train_logistic on the full file.
MEANS = [0.6, 0.2997, 0.1003, 300.0049, 310.0056, 1538.7761, 39.9869, 107.951, 90.007, 93.0058, 461.6485, 11.996, 32.3876, 96.1056, 477.0343, 12.396, 33.4667, 2399.9715, 59.9671, 166.115, 1.6983, 4.3147, 15.7049]
SCALES = [0.4899, 0.4581, 0.3004, 2.0002, 1.4837, 179.2751, 9.9684, 63.651, 1.2006, 1.0327, 53.9621, 2.9912, 19.1016, 0.9199, 55.6751, 3.0902, 19.7359, 620.3055, 10.1926, 100.5554, 0.8085, 2.8264, 14.3377]
WEIGHTS = [0.0851, -0.0495, -0.0633, 0.6585, -0.5115, 0.1117, 0.4393, -0.0421, 0.6637, 0.1736, 0.119, 0.4799, -0.0557, -0.515, 0.0811, 0.4361, -0.0546, 0.8384, -0.6403, 0.0297, 1.1602, -0.1235, 1.0597]
BIAS = -1.483

# Score cutoffs from the 10,000 training runs, so a band means
# "ranked like the riskiest X% of those synthetic runs".
TOP_5_SCORE = 0.805
TOP_20_SCORE = 0.452

FIELDS = [
    # form name, dataset column, label, default, low, high, unit
    ("air", "Air temperature [K]", "Air temperature", "298", 290, 310, "K"),
    ("process", "Process temperature [K]", "Process temperature",
     "310", 295, 320, "K"),
    ("rpm", "Rotational speed [rpm]", "Rotational speed",
     "1500", 500, 3000, "rpm"),
    ("torque", "Torque [Nm]", "Torque", "40", 0, 100, "Nm"),
    ("wear", "Tool wear [min]", "Tool wear", "100", 0, 300, "min"),
]
ALIASES = {field[0]: field[1] for field in FIELDS}
ALIASES["type"] = "Type"

SECURITY_HEADERS = [
    ("Content-Security-Policy",
     "default-src 'self'; style-src 'unsafe-inline'; img-src 'self'; "
     "form-action 'self'; base-uri 'none'; frame-ancestors 'none'; "
     "object-src 'none'"),
    ("X-Frame-Options", "DENY"),
    ("X-Content-Type-Options", "nosniff"),
    ("Referrer-Policy", "no-referrer"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=()"),
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Server", "Machine-Failure Triage"),
]


def esc(value):
    return html.escape(str(value))


def score_run(run):
    """Risk score for one run dict with dataset column names."""
    features = add_interactions(row_to_features(run))
    scaled = [(x - MEANS[i]) / SCALES[i] for i, x in enumerate(features)]
    total = BIAS + sum(w * x for w, x in zip(WEIGHTS, scaled))
    return 1.0 / (1.0 + math.exp(-total))


def band_for(score):
    if score >= TOP_5_SCORE:
        return "Inspect first", "ranked like the riskiest 5% of AI4I runs"
    if score >= TOP_20_SCORE:
        return "Watch", "ranked like the riskiest 20% of AI4I runs"
    return "Lower risk", "outside the riskiest 20% of AI4I runs"


def check_run(run):
    """Return a plain error message, or None if the run is usable."""
    if run.get("Type") not in ("L", "M", "H"):
        return "Product type must be L, M or H."
    for _, column, label, _, low, high, unit in FIELDS:
        try:
            value = float(run[column])
        except (KeyError, TypeError, ValueError):
            return f"{label} must be a number."
        if not low <= value <= high:
            return f"{label} must be between {low} and {high} {unit}."
    return None


def run_from_form(form):
    run = {"Type": form.get("type", ["M"])[0]}
    for name, column, *_ in FIELDS:
        run[column] = form.get(name, [""])[0]
    return run


def parse_batch(text):
    """Parse pasted CSV into (ranked runs, ignored columns, error)."""
    reader = csv.DictReader(io.StringIO(text.strip()))
    if not reader.fieldnames:
        return [], [], "Paste CSV with a header row first."
    columns = {}
    ignored = []
    for name in reader.fieldnames:
        key = (name or "").strip()
        if key in FORBIDDEN_COLUMNS:
            ignored.append(key)  # label-defining columns never score
        elif key in ALIASES:
            columns[ALIASES[key]] = key
        elif key == "Type" or key in [f[1] for f in FIELDS]:
            columns[key] = key
    needed = ["Type"] + [f[1] for f in FIELDS]
    missing = [c for c in needed if c not in columns]
    if missing:
        return [], ignored, f"Missing columns: {', '.join(missing)}."
    ranked = []
    for line, row in enumerate(reader, start=2):
        if len(ranked) >= MAX_BATCH_ROWS:
            return [], ignored, f"Batch is capped at {MAX_BATCH_ROWS} rows."
        run = {column: (row[columns[column]] or "").strip()
               for column in needed}
        problem = check_run(run)
        if problem:
            return [], ignored, f"Line {line}: {problem}"
        ranked.append((score_run(run), run))
    if not ranked:
        return [], ignored, "No data rows found under the header."
    ranked.sort(key=lambda item: item[0], reverse=True)
    return ranked, ignored, None



def logic_section():
    """Plain-English logic, shown on every page so the score is never
    a mystery number. Keep these words in sync with the README."""
    return """<section class="card logic" aria-labelledby="logic-h">
<h2 id="logic-h">How the ranking works</h2>
<ol class="steps">
<li><strong>Six inputs only.</strong> Product type, air and process
temperature, rotational speed, torque and tool wear — what you know
before a run fails.</li>
<li><strong>Answer columns are banned.</strong> TWF, HDF, PWF, OSF and
RNF say <em>which</em> failure happened, so using them would be copying
the answer (leakage). They are excluded, and a test fails if they ever
enter the model. Pasted batches have them ignored, never scored.</li>
<li><strong>Combinations matter.</strong> Besides the inputs, the model
uses their fifteen pairwise products (speed × torque, wear × torque,
and so on), because failures come from combinations — power is speed
with torque, heat trouble is a small temperature gap at low speed.
That raised held-out recall from 61.2% to 67.2%.</li>
<li><strong>The score only ranks.</strong> Higher means "inspect
earlier". It is not a calibrated probability: 0.80 does not mean an
80% chance of failure, because failures were weighted up in training.</li>
<li><strong>Judge it by the inspection budget.</strong> Nobody can
inspect every run. Inspecting the riskiest 5% of held-out runs caught
45 of 67 failures (recall 67.2%, versus about 5% by random choice).
Average precision 0.569 summarises ranking quality at every budget.</li>
<li><strong>Known weak spot.</strong> Heat-dissipation failures were
caught only 16 of 28 times at that budget, so a low score does not
clear a run that looks hot and slow.</li>
</ol>
<p class="note"><strong>Honest limit:</strong> AI4I 2020 is 10,000
synthetic runs, not a real factory. This proves the method on
synthetic data; it must be retrained and rechecked on real machine
data before anyone trusts it with real inspections.</p>
</section>"""


def page(body):
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Rank machine runs by failure risk so a small inspection budget catches as many failures as possible.">
<title>Machine-Failure Triage</title>
<style>
:root{{--ink:#17201d;--muted:#52615b;--line:#d8e0dc;--bg:#eef2f0;
--card:#fff;--teal:#0b6e63;--teal-dark:#084f47;--amber:#b45309;
--red:#b42318;--soft:#e6f2ef}}
*{{box-sizing:border-box}}
body{{font-family:system-ui,-apple-system,"Segoe UI",sans-serif;margin:0;
background:var(--bg);color:var(--ink);line-height:1.55}}
main{{max-width:62rem;margin:0 auto;padding:1.25rem 1rem 3rem}}
.skip{{position:absolute;left:-999px}}.skip:focus{{left:1rem;top:1rem;
background:#fff;padding:.5rem;z-index:2}}
.hero{{background:linear-gradient(135deg,#0b3b35,#0b6e63);color:#fff;
border-radius:1rem;padding:1.75rem 1.5rem;box-shadow:0 10px 28px #0b3b3526}}
.eyebrow{{text-transform:uppercase;letter-spacing:.12em;font-size:.75rem;
font-weight:700;opacity:.85;margin:0}}
h1{{font-size:clamp(1.9rem,5vw,3rem);line-height:1.05;margin:.4rem 0}}
.lede{{max-width:42rem;margin:.5rem 0 0;color:#e2f0ec}}
.stats{{display:grid;grid-template-columns:repeat(auto-fit,minmax(9.5rem,1fr));
gap:.75rem;margin-top:1.25rem}}
.stat{{background:#ffffff1f;border:1px solid #ffffff33;border-radius:.75rem;
padding:.8rem}}.stat b{{display:block;font-size:1.45rem;line-height:1.1}}
.stat span{{font-size:.82rem;color:#e2f0ec}}
.grid{{display:grid;grid-template-columns:1fr 1fr;gap:1rem;align-items:start}}
.card{{background:var(--card);border:1px solid var(--line);
border-radius:1rem;padding:1.35rem;margin-top:1rem;
box-shadow:0 4px 18px #17201d0d}}
h2{{margin:.1rem 0 .6rem;font-size:1.3rem}}
label{{display:block;font-size:.9rem;font-weight:600;margin-top:.85rem}}
.hint{{display:block;font-weight:400;color:var(--muted);font-size:.8rem}}
input,select,textarea{{width:100%;padding:.65rem .7rem;margin-top:.3rem;
border:1px solid #b9c6c0;border-radius:.55rem;font:inherit;background:#fff}}
textarea{{font-family:ui-monospace,monospace;font-size:.88rem}}
input:focus,select:focus,textarea:focus,button:focus-visible{{
outline:3px solid #f2b544;outline-offset:2px}}
button{{margin-top:1.1rem;padding:.75rem 1.25rem;border:0;border-radius:.6rem;
background:var(--teal);color:#fff;font:inherit;font-weight:700;cursor:pointer;
width:100%}}
button:hover{{background:var(--teal-dark)}}
.fields{{display:grid;grid-template-columns:1fr 1fr;gap:0 .9rem}}
.table-wrap{{overflow-x:auto}}
table{{width:100%;border-collapse:collapse;font-size:.9rem;min-width:30rem}}
caption{{text-align:left;font-weight:700;padding-bottom:.5rem}}
th,td{{text-align:right;padding:.5rem;border-bottom:1px solid var(--line)}}
th:first-child,td:first-child{{text-align:left}}
tr.inspect td{{background:#fff7e8;font-weight:600}}
.result{{border-left:.45rem solid var(--teal)}}
.result.watch{{border-left-color:var(--amber)}}
.result.lower{{border-left-color:#7a8a83}}
.score{{font-size:3rem;font-weight:800;line-height:1;margin:.4rem 0}}
.meter{{height:.65rem;background:#e3eae6;border-radius:99px;overflow:hidden}}
.meter i{{display:block;height:100%;background:var(--teal)}}
.watch .meter i{{background:var(--amber)}}
.note{{color:var(--muted);font-size:.92rem}}
.error{{color:var(--red);font-weight:700;margin:0}}
.steps{{padding-left:1.25rem}}.steps li{{margin:.65rem 0}}
footer{{color:var(--muted);font-size:.88rem;margin-top:1.5rem;text-align:center}}
@media (max-width:44rem){{.grid{{grid-template-columns:1fr}}
.fields{{grid-template-columns:1fr 1fr}}.hero{{padding:1.35rem 1.1rem}}}}
@media (max-width:24rem){{.fields{{grid-template-columns:1fr}}}}
@media (prefers-reduced-motion:reduce){{*{{transition:none!important}}}}
</style></head><body>
<a class="skip" href="#main">Skip to the tool</a>
<main id="main">
<header class="hero">
<p class="eyebrow">Predictive maintenance · AI4I 2020 synthetic data</p>
<h1>Inspect the riskiest runs first.</h1>
<p class="lede">Machine-Failure Triage ranks runs by failure risk, so a
small inspection budget catches as many real failures as possible.
The score is a ranking, not a calibrated probability.</p>
<div class="stats">
<div class="stat"><b>45 / 67</b><span>held-out failures caught by inspecting the riskiest 5%</span></div>
<div class="stat"><b>67.2%</b><span>recall at that budget, versus about 5% at random</span></div>
<div class="stat"><b>0.569</b><span>average precision across all budgets</span></div>
<div class="stat"><b>16 / 28</b><span>heat-dissipation failures caught — the weak spot</span></div>
</div></header>
{body}
{logic_section()}
<footer>Nothing you enter is stored. Synthetic data only — retrain on
real machine data before real-world use.</footer>
</main></body></html>"""


def single_form(values=None):
    values = values or {}
    options = "".join(
        f'<option value="{t}"{" selected" if values.get("type", "M") == t else ""}>'
        f"Type {t}</option>" for t in "LMH")
    hints = {
        "air": "Workshop air, in kelvin",
        "process": "Machine process temperature, in kelvin",
        "rpm": "How fast it spins",
        "torque": "Twisting force on the tool",
        "wear": "Minutes of tool use so far",
    }
    inputs = "".join(
        f'<label>{label} ({unit})'
        f'<span class="hint">{hints[name]} · {low}–{high}</span>'
        f'<input name="{name}" inputmode="decimal" required '
        f'value="{esc(values.get(name, default))}"></label>'
        for name, _, label, default, low, high, unit in FIELDS)
    return f"""<section class="card" aria-labelledby="one-h">
<h2 id="one-h">Score one run</h2>
<p class="note">Enter what you know before the run. The five
failure-mode columns are never asked for — they would leak the answer.</p>
<form method="post" action="/score">
<label>Product type<span class="hint">L, M or H quality variant</span>
<select name="type">{options}</select></label>
<div class="fields">{inputs}</div>
<button type="submit">Score this run</button></form></section>"""


def batch_form():
    sample = ("type,air,process,rpm,torque,wear\n"
              "M,298,310,1500,40,100\nL,300,307,1200,65,220")
    return f"""<section class="card" aria-labelledby="batch-h">
<h2 id="batch-h">Rank a batch</h2>
<p class="note">Paste CSV with columns type, air, process, rpm, torque,
wear (or the dataset's own names). The riskiest 5% are marked
<strong>inspect</strong>. Failure-mode columns are ignored if present —
they define the label, so scoring with them would be leakage.</p>
<form method="post" action="/batch">
<label>Runs, one per line<textarea name="csv" rows="7" required
>{esc(sample)}</textarea></label>
<button type="submit">Rank these runs</button></form></section>"""


def forms(values=None):
    return f'<div class="grid">{single_form(values)}{batch_form()}</div>'


def result_card(run, score):
    band, meaning = band_for(score)
    kind = {"Inspect first": "inspect", "Watch": "watch"}.get(band, "lower")
    gap = float(run["Process temperature [K]"]) - float(run["Air temperature [K]"])
    power = float(run["Torque [Nm]"]) * float(run["Rotational speed [rpm]"]) \
        * 2 * math.pi / 60
    return f"""<section class="card result {kind}" aria-live="polite">
<p class="eyebrow">Result</p><h2>{esc(band)}</h2>
<p class="score">{score:.2f}</p>
<div class="meter" aria-hidden="true"><i style="width:{score * 100:.0f}%"></i></div>
<p class="note">Risk score — {esc(meaning)}. Temperature gap
{gap:.1f} K and mechanical power about {power:,.0f} W feed the
combination features. A high score is a reason to inspect first, not
proof of failure; a low score does not clear a hot, slow run, because
heat-dissipation failures are the model's weak spot.</p></section>"""


def batch_card(ranked, ignored):
    inspect = max(1, round(len(ranked) * 0.05))
    rows = "".join(
        f'<tr{" class=inspect" if i <= inspect else ""}>'
        f"<td>{i}{' · inspect' if i <= inspect else ''}</td>"
        f"<td>{score:.2f}</td><td>{esc(run['Type'])}</td>"
        f"<td>{esc(run['Rotational speed [rpm]'])}</td>"
        f"<td>{esc(run['Torque [Nm]'])}</td>"
        f"<td>{esc(run['Tool wear [min]'])}</td></tr>"
        for i, (score, run) in enumerate(ranked[:MAX_TABLE_ROWS], start=1))
    note = (f" Ignored label columns: {', '.join(ignored)}."
            if ignored else "")
    shown = (f" Showing the riskiest {MAX_TABLE_ROWS}."
             if len(ranked) > MAX_TABLE_ROWS else "")
    return f"""<section class="card" aria-live="polite">
<h2>Inspection order</h2>
<p class="note">{len(ranked)} runs ranked riskiest first. A 5%
inspection budget means checking the first {inspect} highlighted
runs.{esc(note)}{esc(shown)}</p>
<div class="table-wrap"><table>
<caption>Runs ranked by risk score</caption>
<tr><th scope="col">Rank</th><th scope="col">Score</th>
<th scope="col">Type</th><th scope="col">rpm</th>
<th scope="col">Torque</th><th scope="col">Wear</th></tr>
{rows}</table></div></section>"""


def error_card(message):
    return (f'<section class="card" role="alert">'
            f'<p class="error">{esc(message)}</p></section>')


def dispatch(method, path, form, environ=None, raw_body=b""):
    # SaaS routes first; the original public scorer stays at /score
    # and /batch so old links keep working.
    if path not in ("/score", "/batch", "/healthz"):
        result = saas.handle(method, path, form, environ or {}, raw_body)
        if result is not None:
            return result
    if method == "GET" and path == "/healthz":
        return 200, '{"status":"ok"}'
    if method == "GET" and path == "/":
        return 200, page(forms())
    if method == "POST" and path == "/score":
        run = run_from_form(form)
        problem = check_run(run)
        values = {name: form.get(name, [""])[0]
                  for name in ["type"] + [f[0] for f in FIELDS]}
        body = forms(values)
        if problem:
            return 400, page(error_card(problem) + body)
        return 200, page(result_card(run, score_run(run)) + body)
    if method == "POST" and path == "/batch":
        ranked, ignored, problem = parse_batch(form.get("csv", [""])[0])
        body = forms()
        if problem:
            return 400, page(error_card(problem) + body)
        return 200, page(batch_card(ranked, ignored) + body)
    return 404, page(error_card("Not found."))


def parse_multipart(raw, content_type):
    """Small multipart reader for the CSV upload form.

    Only text fields and one .csv file are expected; the file content
    lands in the csv field so import has one code path. Anything
    oversized was already rejected by the body cap.
    """
    boundary = content_type.split("boundary=", 1)[-1].strip().strip('"')
    form = {}
    if not boundary:
        return form
    for part in raw.split(("--" + boundary).encode()):
        if b"\r\n\r\n" not in part:
            continue
        head, value = part.split(b"\r\n\r\n", 1)
        value = value.rstrip(b"\r\n-")
        name = ""
        for token in head.decode("utf-8", "replace").split(";"):
            token = token.strip()
            if token.startswith('name="'):
                name = token[6:-1]
        if not name:
            continue
        if name == "file":
            if value.strip():
                form["csv"] = [value.decode("utf-8", "replace")]
        else:
            form[name] = [value.decode("utf-8", "replace")]
    return form


# HEAD mirrors GET on the public read-only pages, so uptime
# checkers get the same status and headers with no body. Routes
# with side effects (/demo signs you in) stay GET-only.
HEAD_PATHS = {"/", "/pricing", "/evaluation", "/login", "/signup",
              "/healthz"}


def application(environ, start_response):
    method = (environ.get("REQUEST_METHOD") or "GET").upper()
    path = environ.get("PATH_INFO") or "/"
    head_only = method == "HEAD"
    if head_only and path in HEAD_PATHS:
        method = "GET"
    form = {}
    raw_bytes = b""
    if method == "POST":
        try:
            length = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            length = 0
        if length > MAX_BODY_BYTES:
            status, text = 413, page(error_card("That upload is too large."))
            return respond(start_response, status, text)
        raw_bytes = environ["wsgi.input"].read(length)
        content_type = environ.get("CONTENT_TYPE", "")
        if content_type.startswith("multipart/form-data"):
            form = parse_multipart(raw_bytes, content_type)
        elif content_type.startswith("application/json"):
            form = {}
        else:
            form = parse_qs(raw_bytes.decode("utf-8", "replace"))
    result = dispatch(method, path, form, environ, raw_bytes if method == "POST" else b"")
    if len(result) == 2:
        status, text = result
        return respond(start_response, status, text, head_only=head_only)
    status, text, headers, content_type = result
    return respond(start_response, status, text, headers, content_type,
                   head_only=head_only)


def respond(start_response, status, text, extra_headers=None,
            content_type="text/html; charset=utf-8", head_only=False):
    body = text.encode("utf-8")
    headers = SECURITY_HEADERS + list(extra_headers or []) + [
        ("Content-Type", content_type),
        ("Cache-Control", "no-store"),
        ("Content-Length", str(len(body))),
    ]
    reasons = {200: "OK", 303: "See Other", 400: "Bad Request",
               401: "Unauthorized", 403: "Forbidden", 404: "Not Found",
               413: "Payload Too Large", 429: "Too Many Requests"}
    start_response(f"{status} {reasons.get(status, 'Error')}", headers)
    # HEAD keeps the GET Content-Length but sends no body.
    return [b""] if head_only else [body]


class Handler(WSGIRequestHandler):
    server_version = "Machine-Failure Triage"
    sys_version = ""

    def log_message(self, *args):
        pass  # never log submitted runs


class ThreadingWSGIServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def main():
    port = int(os.environ.get("PORT", "8000"))
    host = "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"
    print(f"Machine-Failure Triage at http://{host}:{port}")
    with make_server(host, port, application,
                     server_class=ThreadingWSGIServer,
                     handler_class=Handler) as server:
        server.serve_forever()


if __name__ == "__main__":
    main()
