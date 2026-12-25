"""Render a self-contained release comparison with no scripts or remote resources."""

from html import escape

STYLES = """
*{box-sizing:border-box}
body{margin:0;background:#f8f8f3;color:#102e29;font:16px/1.5 system-ui,sans-serif}
main{margin:auto;width:min(92%,900px);padding:48px 0}
header,article{padding:clamp(18px,4vw,36px);border-radius:18px}
header{background:#102e29;color:white}
h1,h2,p{margin:0;overflow-wrap:anywhere}
header b,.badge,.eyebrow{font:600 12px/1.4 ui-monospace,monospace;letter-spacing:.08em;text-transform:uppercase}
header b{color:#cefc95}
h1{font-size:clamp(32px,6vw,52px);line-height:1.12;letter-spacing:-.05em;margin:18px 0 12px}
header p{color:#d4e4da;margin-top:8px}
.summary{padding-top:16px;margin-top:22px;border-top:1px solid #4b6961;font-weight:600;word-spacing:.12em}
fieldset{border:0;margin:28px 0 0;min-width:0;padding:0}
legend{font-weight:650;padding:0}
label{display:inline-flex;gap:6px;align-items:center;padding:8px 12px 8px 0;cursor:pointer}
input{accent-color:#174836;width:17px;height:17px;margin:0}
fieldset:has(#attention:checked) article.pass{display:none}
article{border:1px solid #ccd6ce;background:white;margin-top:16px;break-inside:avoid;--color:#226445}
.fail{--color:#ae391c}.review{--color:#835100}
.name{display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap}
h2{font:650 clamp(17px,3vw,23px)/1.3 ui-monospace,monospace;letter-spacing:-.04em;min-width:0}
.badge{border-radius:5px;color:white;background:var(--color);padding:5px 10px}
.reason{color:var(--color);font-weight:600;margin:9px 0 18px}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:7%}
.eyebrow,footer,.limits,.stats{color:#425d57}
.latency{font-size:clamp(20px,3.5vw,29px);letter-spacing:-.04em;font-weight:630;margin:4px 0;overflow-wrap:anywhere}
.track{background:#e2ebe6;height:9px;border-radius:4px;overflow:hidden;margin:8px 0 10px}
.fill{background:#68867f;height:100%}.candidate .fill{background:var(--color)}
.limits,.stats,footer{font-size:14px}
.limits{border-top:1px solid #d5ded8;padding-top:15px;margin-top:18px}
footer{padding:22px 0}
@media(max-width:500px){main{padding:18px 0}.summary{font-size:14px}.pair{gap:14px}.stats span{display:block}}
@media print{body{background:white}main{width:100%;padding:0}header{background:white;color:#102e29;padding:0}
header p,header b{color:#102e29}fieldset{display:contents}legend,label{display:none}
fieldset:has(#attention:checked) article.pass{display:block}.badge{background:white;color:var(--color);border:1px solid}article{padding:18px}}
"""

REASONS = {
    "missing route": "Missing from candidate",
    "new route": "No baseline for this route",
    "p95 increase": "p95 increased beyond tolerance",
    "5xx increase": "5xx rate increased beyond tolerance",
    "p95 budget": "p95 above limit",
    "5xx budget": "5xx rate above limit",
    "insufficient samples": "Too few calls to compare",
}


def sample(label, stats, peak):
    title = f'<p class="eyebrow">{label}</p>'
    if not stats:
        return f"<div>{title}<p class='latency'>No data</p></div>"
    width = stats["p95_ms"] / peak * 100 if peak else 0
    return f"""<div class="{label.lower()}">{title}
<p class="latency">{stats["p95_ms"]:g} ms</p>
<div class="track" aria-hidden="true"><div class="fill" style="width:{width:.3f}%"></div></div>
<p class="stats">{stats["count"]:,} calls <span>· {stats["server_error_pct"]:.2f}% 5xx</span></p></div>"""


def card(row, minimum):
    budget = row.get("budget", {})
    required = max(minimum, budget.get("min_samples", 1))
    limits = [f"At least {required} calls per file"]
    if "p95_ms" in budget:
        limits.append(f"p95 ≤ {budget['p95_ms']:g} ms")
    if "server_error_pct" in budget:
        limits.append(f"5xx ≤ {budget['server_error_pct']:g}%")
    before, after = row["before"], row["after"]
    peak = max((s["p95_ms"] for s in (before, after) if s), default=0)
    state = row["state"]
    reasons = list(row["reasons"])
    messages = []
    for metric in ("p95", "5xx"):
        if f"{metric} increase" in reasons and f"{metric} budget" in reasons:
            reasons.remove(f"{metric} increase")
            reasons.remove(f"{metric} budget")
            messages.append(f"{metric} exceeded both limits")
    messages.extend(REASONS[r] for r in reasons)
    reason = " · ".join(messages) or "Within limits"
    return f"""<article class="{state}">
<div class="name"><h2>{escape(row["route"])}</h2><span class="badge">{state}</span></div>
<p class="reason">{reason}</p>
<div class="pair">{sample("Baseline", before, peak)}{sample("Candidate", after, peak)}</div>
<p class="limits">{" · ".join(limits)}</p>
</article>"""


def render(rows, minimum, slowdown, errors, label=None):
    """Display failures first. The comparison engine owns the verdicts."""
    groups = {key: [] for key in ("fail", "review", "pass")}
    for row in rows:
        groups[row["state"]].append(card(row, minimum))
    failed, review, passed = map(len, groups.values())
    title = (
        "Release check failed"
        if failed
        else "Review needed"
        if review
        else "Release check passed"
    )
    subtitle = f"<p>{escape(label)}</p>" if label else ""
    articles = "\n".join(article for group in groups.values() for article in group)
    filters = ""
    if passed and (failed or review):
        filters = """<legend>Show routes</legend>
<label><input type="radio" name="view" checked>All routes</label>
<label><input type="radio" name="view" id="attention">Failed or under review</label>"""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>{title} · Routecheck</title>
<style>{STYLES}</style>
</head>
<body>
<main>
<header>
<b>Routecheck / HTTP comparison</b>
<h1>{title}</h1>
{subtitle}
<p>Allowed increase from baseline · {slowdown:g}% for p95 latency · {errors:g} percentage points for 5xx</p>
<div class="summary">{failed} failed · {review} to review · {passed} passed</div>
</header>
<fieldset>
{filters}
{articles}
</fieldset>
<footer>p95 is the time within which at least 95% of calls finished. Each pair of bars uses its own scale. The 5xx rate counts HTTP 500–599 responses. Absolute limits apply to the candidate once it has enough samples.</footer>
</main>
</body>
</html>"""
