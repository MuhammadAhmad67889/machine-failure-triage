"""SaaS layer: workspaces, roles, queue, work orders, API.

Server-rendered pages on the same zero-dependency WSGI app as the
public scorer in web.py. Authorisation is checked here on the
server for every route; hiding a button is never the check.
"""

import html
import json
import sqlite3
import time
from http.cookies import SimpleCookie

import store

RATE_LIMIT = {}
RATE_MAX = 60  # requests per minute per IP on auth and API routes


def esc(value):
    return html.escape(str(value if value is not None else ""))


def scoring():
    import web  # lazy: web.py imports this module for dispatch
    return web


def rate_limited(ip):
    now = time.time()
    hits = [t for t in RATE_LIMIT.get(ip, []) if now - t < 60]
    hits.append(now)
    RATE_LIMIT[ip] = hits
    return len(hits) > RATE_MAX


CSS = """
:root{--ink:#16211d;--muted:#54655e;--line:#d9e2dd;--bg:#edf2ef;
--card:#fff;--teal:#0b6e63;--dark:#0b3b35;--amber:#b45309;--red:#b42318}
*{box-sizing:border-box}body{font-family:system-ui,-apple-system,"Segoe UI",
sans-serif;margin:0;background:var(--bg);color:var(--ink);line-height:1.55}
a{color:var(--teal);font-weight:600}
.top{background:var(--dark);color:#fff}
.top .wrap{display:flex;flex-wrap:wrap;gap:.6rem 1.2rem;align-items:center;
justify-content:space-between;padding:.8rem 1rem}
.brand{color:#fff;text-decoration:none;font-weight:800;font-size:1.05rem}
nav{display:flex;flex-wrap:wrap;gap:.9rem}nav a{color:#d7ebe5;
text-decoration:none;font-size:.92rem}nav a:hover{color:#fff}
.wrap{max-width:70rem;margin:0 auto;padding:0 1rem}
main{padding:1.4rem 0 3rem}
.hero{background:linear-gradient(135deg,#0b3b35,#0b6e63);color:#fff;
border-radius:1rem;padding:2.2rem 1.6rem}
.hero h1{font-size:clamp(2rem,5vw,3.2rem);line-height:1.05;margin:.4rem 0}
.eyebrow{text-transform:uppercase;letter-spacing:.12em;font-size:.75rem;
font-weight:700;opacity:.85;margin:0}
.lede{max-width:44rem;color:#e2f0ec}
.btn{display:inline-block;background:var(--teal);color:#fff;border:0;
border-radius:.6rem;padding:.7rem 1.2rem;font:inherit;font-weight:700;
cursor:pointer;text-decoration:none}
.btn:hover{background:#084f47}.btn.ghost{background:#fff;color:var(--dark);
border:1px solid var(--line)}.btn.small{padding:.4rem .8rem;font-size:.9rem}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(15rem,1fr));
gap:1rem}.card{background:var(--card);border:1px solid var(--line);
border-radius:1rem;padding:1.3rem;margin-top:1rem;
box-shadow:0 4px 18px #16211d0d}
.kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(9rem,1fr));
gap:.8rem}.kpi{background:#fff;border:1px solid var(--line);
border-radius:.9rem;padding:1rem}.kpi b{display:block;font-size:1.8rem}
.kpi span{color:var(--muted);font-size:.85rem}
label{display:block;font-weight:600;font-size:.92rem;margin-top:.9rem}
.hint{display:block;font-weight:400;color:var(--muted);font-size:.82rem}
input,select,textarea{width:100%;padding:.65rem .7rem;margin-top:.3rem;
border:1px solid #b9c6c0;border-radius:.55rem;font:inherit;background:#fff}
textarea{font-family:ui-monospace,monospace;font-size:.88rem}
input:focus,select:focus,textarea:focus,button:focus-visible,a:focus-visible{
outline:3px solid #f2b544;outline-offset:2px}
form .btn{margin-top:1.1rem}
.table-wrap{overflow-x:auto}table{width:100%;border-collapse:collapse;
font-size:.92rem;min-width:34rem}caption{text-align:left;font-weight:700;
padding-bottom:.5rem}th,td{text-align:left;padding:.55rem .5rem;
border-bottom:1px solid var(--line);vertical-align:top}
.pill{display:inline-block;padding:.1rem .55rem;border-radius:99px;
font-size:.78rem;font-weight:700;background:#e6f2ef;color:var(--dark)}
.pill.hot{background:#fde8e0;color:var(--red)}
.pill.watch{background:#fef3c7;color:var(--amber)}
.note{color:var(--muted);font-size:.92rem}.error{color:var(--red);
font-weight:700}.ok{color:var(--teal);font-weight:700}
.price{font-size:2rem;font-weight:800}
footer{color:var(--muted);font-size:.88rem;text-align:center;padding:1.5rem}
.skip{position:absolute;left:-999px}.skip:focus{left:1rem;top:1rem;
background:#fff;padding:.5rem;z-index:2}
@media (prefers-reduced-motion:reduce){*{transition:none!important}}
"""


def shell(title, body, user=None):
    if user:
        links = [("/app", "Dashboard"), ("/app/queue", "Inspection queue"),
                 ("/app/work-orders", "Work orders"),
                 ("/app/machines", "Machines"), ("/app/import", "Import runs"),
                 ("/app/history", "History"), ("/app/settings", "Settings"),
                 ("/evaluation", "Evaluation")]
        nav = "".join(f'<a href="{href}">{label}</a>' for href, label in links)
        account = (f'<span>{esc(user["email"])} · {esc(user["role"])}</span>'
                   '<form method="post" action="/logout" style="display:inline">'
                   f'<input type="hidden" name="csrf" value="{esc(user["csrf"])}">'
                   '<button class="btn small ghost" type="submit">Log out'
                   "</button></form>")
    else:
        nav = ('<a href="/#how">How it works</a><a href="/evaluation">'
               'Evaluation</a><a href="/pricing">Pricing</a>'
               '<a href="/login">Log in</a>')
        account = '<a class="btn small" href="/signup">Start free demo</a>'
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="description" content="Rank machine runs by failure risk and
turn the riskiest into inspection work orders.">
<title>{esc(title)} · Machine-Failure Triage</title>
<style>{CSS}</style></head><body>
<a class="skip" href="#main">Skip to content</a>
<header class="top"><div class="wrap">
<a class="brand" href="/">Machine-Failure Triage</a>
<nav aria-label="Main">{nav}</nav>{account}
</div></header>
<main id="main"><div class="wrap">{body}</div></main>
<footer>Demo product on synthetic AI4I data. No customers yet, no live
payments. Scores rank runs; they are not calibrated probabilities.</footer>
</body></html>"""


def csrf_field(user):
    return f'<input type="hidden" name="csrf" value="{esc(user["csrf"])}">'


def landing(user):
    body = """
<section class="hero">
<p class="eyebrow">Predictive maintenance for small and mid-size plants</p>
<h1>Inspect the riskiest machine runs first.</h1>
<p class="lede">Your team cannot inspect every run. Triage scores each
run from temperature, speed, torque and tool wear, queues the riskiest
first, and turns them into work orders your operators can close with
an outcome.</p>
<p><a class="btn" href="/demo">Open the demo workspace</a>
<a class="btn ghost" href="/evaluation">See the evaluation</a></p>
<p class="lede">Demo login: admin@demo.local / demo1234. Seeded runs are
synthetic and labelled as such.</p>
</section>
<section class="grid" id="how">
<div class="card"><h2>1. Runs come in</h2><p>Paste a CSV batch or send
runs to the API with your workspace key. Failure-mode columns are
ignored, never scored — they would leak the answer.</p></div>
<div class="card"><h2>2. Queue by risk</h2><p>Every run is scored on
arrival and ranked riskiest first, per workspace. Other workspaces
cannot see your machines, runs or orders.</p></div>
<div class="card"><h2>3. Work orders close the loop</h2><p>Operators
create an inspection order from the queue, work it, and record the
outcome. Admins manage members and keys; viewers are read-only.</p></div>
</section>
<section class="card"><h2>Proof, not promises</h2>
<p>On held-out synthetic AI4I runs, inspecting the riskiest 5% caught
45 of 67 failures (67.2% recall, versus about 5% at random). Heat
dissipation is the weak spot at 16 of 28, and the evaluation page says
so plainly. Retrain on your own machine data before trusting it on a
real line.</p>
<p><a href="/pricing">Pricing</a> is shown for planning; checkout is
paused and no payment is taken today.</p></section>"""
    return shell("Inspect the riskiest runs first", body, user)


def pricing(user):
    cards = ""
    for name, (machines, runs, label) in store.PLANS.items():
        cards += f"""<div class="card"><h2>{name.title()}</h2>
<p class="price">{esc(label)}</p>
<p>{machines} machines · {runs:,} runs kept<br>
Inspection queue and work orders<br>API access with workspace key</p>
<p class="note">Checkout is paused. This plan is not sold yet and no
card is asked for.</p>
<a class="btn" href="/signup">Start with the demo</a></div>"""
    return shell("Pricing", f"<h1>Pricing, honestly</h1>"
                 "<p class='note'>Limits below are enforced by the server "
                 "today. Prices are not final and billing is not live.</p>"
                 f"<section class='grid'>{cards}</section>", user)


def evaluation(user):
    web = scoring()
    body = f"""<h1>Evaluation</h1>
<section class="card"><h2>Held-out result</h2>
<p>Stratified 80/20 split of 10,000 synthetic AI4I runs, seed 42.
Inspecting the riskiest 5% of test runs (100 of 1,999) caught 45 of 67
failures: recall 67.2%, average precision 0.569. Random inspection
catches about 5%. Accuracy is not reported, because always saying
"no failure" scores 96.6% and catches nothing.</p>
<div class="table-wrap"><table><caption>Recall by inspection budget</caption>
<tr><th scope="col">Budget</th><th scope="col">Caught</th>
<th scope="col">Recall</th></tr>
<tr><td>Riskiest 1%</td><td>17/67</td><td>25.4%</td></tr>
<tr><td>Riskiest 5%</td><td>45/67</td><td>67.2%</td></tr>
<tr><td>Riskiest 10%</td><td>50/67</td><td>74.6%</td></tr>
<tr><td>Riskiest 20%</td><td>59/67</td><td>88.1%</td></tr></table></div>
<p>By failure mode at 5%: overstrain 22/23, power 12/15, heat
dissipation 16/28 (the weak spot), tool wear 2/5.</p></section>
{web.logic_section()}"""
    return shell("Evaluation", body, user)


def auth_page(title, action, fields, note, user=None, error=None):
    error_html = f'<p class="error" role="alert">{esc(error)}</p>' if error else ""
    return shell(title, f"""<section class="card" style="max-width:30rem;
margin:2rem auto"><h1>{esc(title)}</h1>{error_html}
<form method="post" action="{action}">{fields}
<button class="btn" type="submit">{esc(title)}</button></form>
<p class="note">{note}</p></section>""", user)


def login_page(error=None):
    fields = ('<label>Email<input name="email" type="email" required '
              'autocomplete="email" value="admin@demo.local"></label>'
              '<label>Password<input name="password" type="password" '
              'required autocomplete="current-password"></label>')
    return auth_page("Log in", "/login", fields,
                     "Demo accounts: admin@, operator@ and viewer@demo.local, "
                     "password demo1234. Or open the "
                     '<a href="/demo">demo workspace</a> directly.',
                     error=error)


def signup_page(error=None):
    fields = ('<label>Workspace name<input name="workspace" required '
              'placeholder="Your plant"></label>'
              '<label>Email<input name="email" type="email" required '
              'autocomplete="email"></label>'
              '<label>Password<span class="hint">At least 8 characters'
              '</span><input name="password" type="password" required '
              'minlength="8" autocomplete="new-password"></label>')
    return auth_page("Create workspace", "/signup", fields,
                     "Free demo workspace. Data on the hosted demo resets; "
                     "do not store real plant data here yet.", error=error)


def pill(band):
    kind = {"Inspect first": "hot", "Watch": "watch"}.get(band, "")
    return f'<span class="pill {kind}">{esc(band)}</span>'


def queue_table(rows, user, show_action=True):
    can_act = user and user["role"] in ("admin", "operator")
    body_rows = ""
    for row in rows:
        action = ""
        if show_action and can_act and not row["work_order_id"]:
            action = (f'<form method="post" action="/app/work-orders">'
                      f'{csrf_field(user)}'
                      f'<input type="hidden" name="run_id" value="{row["id"]}">'
                      '<button class="btn small" type="submit">'
                      "Create work order</button></form>")
        elif row["work_order_id"]:
            action = f'Order #{row["work_order_id"]} ({esc(row["work_order_status"])})'
        body_rows += (f"<tr><td>{row['score']:.2f}</td><td>{pill(row['band'])}</td>"
                      f"<td>{esc(row['machine_name'] or '—')}</td>"
                      f"<td>{esc(row['type'])}</td><td>{row['rpm']:.0f}</td>"
                      f"<td>{row['torque']:.0f}</td><td>{row['wear']:.0f}</td>"
                      f"<td>{action}</td></tr>")
    if not body_rows:
        body_rows = '<tr><td colspan="8">No runs yet. Import a batch.</td></tr>'
    return f"""<div class="table-wrap"><table>
<caption>Runs ranked riskiest first</caption>
<tr><th scope="col">Score</th><th scope="col">Band</th>
<th scope="col">Machine</th><th scope="col">Type</th>
<th scope="col">rpm</th><th scope="col">Torque</th>
<th scope="col">Wear</th><th scope="col">Action</th></tr>
{body_rows}</table></div>"""


def dashboard(conn, user):
    counts = store.dashboard_counts(conn, user["workspace_id"])
    kpis = "".join(
        f'<div class="kpi"><b>{counts[key]}</b><span>{label}</span></div>'
        for key, label in [("machines", "Machines"), ("runs", "Runs scored"),
                           ("inspect_first", "Inspect-first runs"),
                           ("open_orders", "Open work orders"),
                           ("done_orders", "Closed work orders")])
    rows = store.queue(conn, user["workspace_id"], limit=10)
    body = f"""<h1>{esc(user['workspace_name'])}</h1>
<p class="note">Plan: {esc(user['plan'])} · Role: {esc(user['role'])}.
Scores rank runs inside this workspace only.</p>
<section class="kpis">{kpis}</section>
<section class="card"><h2>Riskiest runs</h2>{queue_table(rows, user)}
<p><a href="/app/queue">Full inspection queue</a> ·
<a href="/app/import">Import more runs</a></p></section>"""
    return shell("Dashboard", body, user)


def machines_page(conn, user, error=None):
    rows = "".join(f"<tr><td>{esc(m['name'])}</td><td>{esc(m['line'])}</td></tr>"
                   for m in store.list_machines(conn, user["workspace_id"]))
    form = ""
    if user["role"] in ("admin", "operator"):
        form = f"""<form method="post" action="/app/machines">
{csrf_field(user)}<label>Machine name<input name="name" required></label>
<label>Line or area<input name="line"></label>
<button class="btn" type="submit">Add machine</button></form>"""
    error_html = f'<p class="error" role="alert">{esc(error)}</p>' if error else ""
    return shell("Machines", f"""<h1>Machines</h1>{error_html}
<section class="card"><div class="table-wrap"><table>
<caption>Your workspace machines</caption>
<tr><th scope="col">Name</th><th scope="col">Line</th></tr>{rows}
</table></div>{form}</section>""", user)


def import_page(conn, user, error=None, message=None):
    options = "".join(f'<option value="{m["id"]}">{esc(m["name"])}</option>'
                      for m in store.list_machines(conn, user["workspace_id"]))
    sample = ("type,air,process,rpm,torque,wear\n"
              "M,298,310,1500,40,100\nL,300,307,1200,65,220")
    note = ""
    if error:
        note = f'<p class="error" role="alert">{esc(error)}</p>'
    if message:
        note = f'<p class="ok">{esc(message)}</p>'
    return shell("Import runs", f"""<h1>Import runs</h1>{note}
<section class="card"><p>Paste CSV, or upload a .csv file. Columns:
type, air, process, rpm, torque, wear (dataset names also work).
Failure-mode columns are ignored, never scored. Runs are scored on
arrival and added to your queue.</p>
<form method="post" action="/app/import" enctype="multipart/form-data">
{csrf_field(user)}
<label>Machine<select name="machine_id">{options}</select></label>
<label>CSV file<input type="file" name="file" accept=".csv,text/csv"></label>
<label>Or paste CSV<textarea name="csv" rows="8">{esc(sample)}</textarea>
</label><button class="btn" type="submit">Score and queue runs</button>
</form></section>""", user)


def work_orders_page(conn, user):
    rows = ""
    for order in store.list_work_orders(conn, user["workspace_id"]):
        update = ""
        if user["role"] in ("admin", "operator"):
            update = f"""<form method="post" action="/app/work-orders/update">
{csrf_field(user)}<input type="hidden" name="order_id" value="{order['id']}">
<label>Status<select name="status">
<option value="open">Open</option>
<option value="in_progress">In progress</option>
<option value="done">Done</option></select></label>
<label>Outcome note<input name="outcome"
value="{esc(order['outcome'])}" placeholder="What did inspection find?">
</label><button class="btn small" type="submit">Save</button></form>"""
        rows += (f"<tr><td>#{order['id']}</td><td>{esc(order['title'])}</td>"
                 f"<td>{order['score']:.2f} {pill(order['band'])}</td>"
                 f"<td>{esc(order['status'])}</td>"
                 f"<td>{esc(order['assignee'])}</td><td>{update}</td></tr>")
    if not rows:
        rows = '<tr><td colspan="6">No work orders yet.</td></tr>'
    return shell("Work orders", f"""<h1>Work orders</h1>
<section class="card"><div class="table-wrap"><table>
<caption>Inspection work orders, riskiest first</caption>
<tr><th scope="col">ID</th><th scope="col">Title</th>
<th scope="col">Run risk</th><th scope="col">Status</th>
<th scope="col">Assignee</th><th scope="col">Update</th></tr>
{rows}</table></div></section>""", user)


def history_page(conn, user):
    rows = "".join(
        f"<tr><td>{time.strftime('%Y-%m-%d %H:%M', time.gmtime(h['created_at']))}"
        f"</td><td>{esc(h['actor'])}</td><td>{esc(h['action'])}</td>"
        f"<td>{esc(h['detail'])}</td></tr>"
        for h in store.history(conn, user["workspace_id"]))
    return shell("History", f"""<h1>History</h1>
<section class="card"><div class="table-wrap"><table>
<caption>Audit history for this workspace (UTC)</caption>
<tr><th scope="col">When</th><th scope="col">Who</th>
<th scope="col">Action</th><th scope="col">Detail</th></tr>
{rows}</table></div></section>""", user)


def settings_page(conn, user, message=None, new_key=None):
    members = "".join(f"<tr><td>{esc(m['email'])}</td><td>{esc(m['role'])}"
                      "</td></tr>"
                      for m in store.list_members(conn, user["workspace_id"]))
    admin_tools = ""
    if user["role"] == "admin":
        admin_tools = f"""<section class="card"><h2>Add member</h2>
<form method="post" action="/app/settings/members">{csrf_field(user)}
<label>Email<input name="email" type="email" required></label>
<label>Temporary password<input name="password" type="password" required
minlength="8"></label>
<label>Role<select name="role"><option>operator</option>
<option>viewer</option><option>admin</option></select></label>
<button class="btn" type="submit">Add member</button></form></section>
<section class="card"><h2>API key</h2>
<p>Send it as the <code>X-API-Key</code> header to
<code>POST /api/v1/score</code>, <code>POST /api/v1/runs</code> and
<code>GET /api/v1/queue</code>. Rotating replaces the old key at once.</p>
<form method="post" action="/app/settings/api-key">{csrf_field(user)}
<button class="btn" type="submit">Rotate API key</button></form>
<p class="note">Demo workspace key:
<code>{esc(store.DEMO_API_KEY)}</code></p></section>"""
    note = f'<p class="ok">{esc(message)}</p>' if message else ""
    if new_key:
        note += (f'<p class="ok">New API key, shown once: '
                 f"<code>{esc(new_key)}</code></p>")
    return shell("Settings", f"""<h1>Settings</h1>{note}
<section class="card"><h2>{esc(user['workspace_name'])}</h2>
<p>Plan {esc(user['plan'])} · your role {esc(user['role'])}.
Billing is paused; no payment method is stored.</p>
<div class="table-wrap"><table><caption>Members</caption>
<tr><th scope="col">Email</th><th scope="col">Role</th></tr>
{members}</table></div></section>{admin_tools}""", user)


def json_reply(status, payload):
    return status, json.dumps(payload), [], "application/json"


def redirect(location, cookie=None):
    headers = [("Location", location)]
    if cookie:
        headers.append(("Set-Cookie", cookie))
    return 303, "", headers, "text/html; charset=utf-8"


def session_cookie(token, secure):
    flags = "; HttpOnly; SameSite=Lax; Path=/; Max-Age=604800"
    return f"triage_session={token}{flags}" + ("; Secure" if secure else "")


def run_dict(data):
    """Accept short or dataset column names from JSON clients."""
    web = scoring()
    run = {"Type": str(data.get("type", data.get("Type", "")))}
    for name, column, *_ in web.FIELDS:
        run[column] = data.get(name, data.get(column, ""))
    return run


def handle(method, path, form, environ, raw_body=b""):
    """Route one request. Returns (status, text, headers, content type)."""
    web = scoring()
    conn = store.connect()
    try:
        store.seed_demo(conn, web.score_run, web.band_for)
        cookies = SimpleCookie(environ.get("HTTP_COOKIE", ""))
        token = cookies["triage_session"].value if "triage_session" in cookies else ""
        user = store.read_session_token(conn, token)
        secure = environ.get("HTTP_X_FORWARDED_PROTO") == "https"
        ip = environ.get("REMOTE_ADDR", "unknown")

        def need_login():
            return redirect("/login")

        def csrf_ok():
            return user and form.get("csrf", [""])[0] == user["csrf"]

        def forbid(message="Your role cannot do that."):
            return 403, shell("Not allowed",
                              f'<p class="error">{esc(message)}</p>', user), \
                [], "text/html; charset=utf-8"

        # Public pages
        if method == "GET" and path == "/":
            return 200, landing(user), [], "text/html; charset=utf-8"
        if method == "GET" and path == "/pricing":
            return 200, pricing(user), [], "text/html; charset=utf-8"
        if method == "GET" and path == "/evaluation":
            return 200, evaluation(user), [], "text/html; charset=utf-8"
        if method == "GET" and path == "/login":
            return 200, login_page(), [], "text/html; charset=utf-8"
        if method == "GET" and path == "/signup":
            return 200, signup_page(), [], "text/html; charset=utf-8"
        if method == "GET" and path == "/demo":
            demo = store.find_user(conn, "admin@demo.local")
            token, _ = store.make_session_token(demo["id"])
            return redirect("/app", session_cookie(token, secure))

        if method == "POST" and path in ("/login", "/signup"):
            if rate_limited(ip):
                return 429, login_page("Too many attempts. Wait a minute."), \
                    [], "text/html; charset=utf-8"
            email = form.get("email", [""])[0].strip().lower()
            password = form.get("password", [""])[0]
            if path == "/signup":
                workspace = form.get("workspace", [""])[0].strip()
                if not workspace or "@" not in email or len(password) < 8:
                    return 400, signup_page(
                        "Workspace, a valid email and 8+ character "
                        "password are required."), [], "text/html; charset=utf-8"
                try:
                    user_id = store.create_workspace(
                        conn, workspace, email, password)
                except sqlite3.IntegrityError:
                    return 400, signup_page("That email already has an "
                                            "account."), [], \
                        "text/html; charset=utf-8"
            else:
                found = store.find_user(conn, email)
                if not found or not store.check_password(
                        password, found["password_hash"]):
                    return 401, login_page("Email or password is wrong."), \
                        [], "text/html; charset=utf-8"
                user_id = found["id"]
            token, _ = store.make_session_token(user_id)
            return redirect("/app", session_cookie(token, secure))

        if method == "POST" and path == "/logout":
            # Stateless token: clearing the cookie ends the session
            # in this browser; the token itself expires in 7 days.
            return redirect("/", "triage_session=; HttpOnly; SameSite=Lax; "
                                 "Path=/; Max-Age=0")

        # JSON API, keyed per workspace
        if path.startswith("/api/v1/"):
            if rate_limited(ip):
                return json_reply(429, {"error": "rate limited"})
            workspace_id = store.workspace_for_api_key(
                conn, environ.get("HTTP_X_API_KEY", ""))
            if workspace_id is None:
                return json_reply(401, {"error": "valid X-API-Key required"})
            if method == "GET" and path == "/api/v1/queue":
                rows = store.queue(conn, workspace_id, limit=50)
                return json_reply(200, {"runs": [
                    {"id": r["id"], "score": round(r["score"], 4),
                     "band": r["band"], "machine": r["machine_name"]}
                    for r in rows]})
            if method == "POST" and path in ("/api/v1/score", "/api/v1/runs"):
                try:
                    data = json.loads(raw_body or b"{}")
                except ValueError:
                    return json_reply(400, {"error": "JSON body required"})
                items = data.get("runs", [data]) if path.endswith("/runs") \
                    else [data]
                if not isinstance(items, list) or len(items) > 500:
                    return json_reply(400, {"error": "runs must be a list "
                                                    "of at most 500"})
                results = []
                for item in items:
                    run = run_dict(item if isinstance(item, dict) else {})
                    problem = web.check_run(run)
                    if problem:
                        return json_reply(400, {"error": problem})
                    score = web.score_run(run)
                    band = web.band_for(score)[0]
                    entry = {"score": round(score, 4), "band": band,
                             "note": "ranking only, not a probability"}
                    if path.endswith("/runs"):
                        entry["id"] = store.add_run(
                            conn, workspace_id, None, run, score, band,
                            "api", "api-key")
                    results.append(entry)
                if path.endswith("/runs"):
                    store.audit(conn, workspace_id, "api-key", "runs.imported",
                                f"{len(results)} runs via API")
                    conn.commit()
                return json_reply(200, {"results": results})
            return json_reply(404, {"error": "not found"})

        # Signed-in app
        if path.startswith("/app"):
            if not user:
                return need_login()
            workspace_id = user["workspace_id"]
            if method == "GET" and path == "/app":
                return 200, dashboard(conn, user), [], "text/html; charset=utf-8"
            if method == "GET" and path == "/app/queue":
                rows = store.queue(conn, workspace_id)
                return 200, shell("Inspection queue",
                                  "<h1>Inspection queue</h1>"
                                  "<section class='card'>"
                                  + queue_table(rows, user) + "</section>",
                                  user), [], "text/html; charset=utf-8"
            if method == "GET" and path == "/app/machines":
                return 200, machines_page(conn, user), [], \
                    "text/html; charset=utf-8"
            if method == "GET" and path == "/app/import":
                return 200, import_page(conn, user), [], \
                    "text/html; charset=utf-8"
            if method == "GET" and path == "/app/work-orders":
                return 200, work_orders_page(conn, user), [], \
                    "text/html; charset=utf-8"
            if method == "GET" and path == "/app/history":
                return 200, history_page(conn, user), [], \
                    "text/html; charset=utf-8"
            if method == "GET" and path == "/app/settings":
                return 200, settings_page(conn, user), [], \
                    "text/html; charset=utf-8"

            if method == "POST":
                if not csrf_ok():
                    return forbid("Session check failed. Reload and retry.")
                if user["role"] == "viewer":
                    return forbid("Viewers are read-only.")
                try:
                    if path == "/app/machines":
                        store.add_machine(
                            conn, workspace_id,
                            form.get("name", [""])[0].strip() or "Machine",
                            form.get("line", [""])[0].strip(), user["email"])
                        return redirect("/app/machines")
                    if path == "/app/import":
                        text = form.get("csv", [""])[0]
                        machine_id = form.get("machine_id", [""])[0]
                        machine = store.get_machine(
                            conn, workspace_id, int(machine_id)) \
                            if machine_id.isdigit() else None
                        if machine is None:
                            return 400, import_page(
                                conn, user, error="Add a machine first, "
                                "then import runs for it."), [], \
                                "text/html; charset=utf-8"
                        ranked, ignored, problem = web.parse_batch(text)
                        if problem:
                            return 400, import_page(conn, user, error=problem), \
                                [], "text/html; charset=utf-8"
                        for score, run in ranked:
                            store.add_run(conn, workspace_id, machine["id"],
                                          run, score, web.band_for(score)[0],
                                          "csv import", user["email"])
                        store.audit(conn, workspace_id, user["email"],
                                    "runs.imported",
                                    f"{len(ranked)} runs for {machine['name']}")
                        conn.commit()
                        return redirect("/app/queue")
                    if path == "/app/work-orders":
                        run_id = int(form.get("run_id", ["0"])[0])
                        run = store.get_run(conn, workspace_id, run_id)
                        if run is None:
                            return forbid("That run is not in your workspace.")
                        store.create_work_order(
                            conn, workspace_id, run_id,
                            f"Inspect run #{run_id} (score {run['score']:.2f})",
                            user["email"], user["email"])
                        return redirect("/app/work-orders")
                    if path == "/app/work-orders/update":
                        store.update_work_order(
                            conn, workspace_id,
                            int(form.get("order_id", ["0"])[0]),
                            form.get("status", ["open"])[0],
                            form.get("outcome", [""])[0].strip(),
                            user["email"])
                        return redirect("/app/work-orders")
                    if path in ("/app/settings/members",
                                "/app/settings/api-key"):
                        if user["role"] != "admin":
                            return forbid("Only admins manage members and keys.")
                        if path.endswith("/members"):
                            store.add_member(
                                conn, workspace_id,
                                form.get("email", [""])[0].strip(),
                                form.get("password", [""])[0],
                                form.get("role", ["viewer"])[0], user["email"])
                            return 200, settings_page(
                                conn, user, message="Member added."), [], \
                                "text/html; charset=utf-8"
                        key = store.set_api_key(conn, workspace_id,
                                                user["email"])
                        return 200, settings_page(conn, user, new_key=key), \
                            [], "text/html; charset=utf-8"
                except (ValueError, sqlite3.IntegrityError) as error:
                    return 400, shell("Check that", f'<p class="error">'
                                      f"{esc(error)}</p>", user), [], \
                        "text/html; charset=utf-8"
        return None
    finally:
        conn.close()
