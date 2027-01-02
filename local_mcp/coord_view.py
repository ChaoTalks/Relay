"""Render a self-contained, read-only coordination snapshot. No live session data."""

import re
import unicodedata
from html import escape

from local_mcp.muse import SENSITIVE

# Render only selected, public fields. Never dump the source document into the HTML.
# The filter catches common accidental disclosures, not arbitrary private prose.
_PRIVATE = re.compile(
    r"[^\s@]+@[^\s@]+\.[^\s@]+|[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}|[0-9a-f]{64}",
    re.IGNORECASE,
)
_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u206f]")
_STATES = {
    "negotiating": ("In discussion", "协商中"),
    "needs_user": ("Your decision", "等你决定"),
    "decided": ("Decision made", "已决定"),
    "agreed": ("Agreed", "已达成一致"),
    "withdrawn": ("Withdrawn", "已撤回"),
    "closed": ("Closed", "已确认"),
    "ready": ("Ready to continue", "可继续"),
    "started": ("Next step started", "下一步已开始"),
    "blocked": ("Blocked", "暂时受阻"),
    "complete": ("Plan complete", "计划已完成"),
    "manual": ("Manual follow-up", "手动跟进"),
}

# Relay's two-way arrow mark, kept inline so the file works offline and in print.
_MARK = """<svg viewBox="0 0 96 96" width="34" height="34" fill="none" aria-hidden="true">
<rect x="2" y="2" width="92" height="92" rx="25" fill="#111d35"/>
<g stroke-width="9" stroke-linecap="round" stroke-linejoin="round">
<path d="M21 43v-3c0-6 5-11 11-11h36m-12-12 12 12-12 12" stroke="#69e4cc"/>
<path d="M75 53v3c0 6-5 11-11 11H28m12 12L28 67l12-12" stroke="#9bacff"/>
</g></svg>"""

_STYLE = """
:root{--ink:#182f30;--muted:#506562;--line:#d7dfd9;--jade:#096455;
--wash:#e5f3ed;--gold:#894209;--sand:#fff1da;--navy:#111d35}
*{box-sizing:border-box;min-width:0}
body{margin:0;color:var(--ink);background:#f6f8f5;overflow-wrap:anywhere;
font:1rem/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif}
main,header,footer{width:min(70rem,92%);margin:auto}
header,footer,.row,.brand,.meta{display:flex;align-items:center;gap:.65rem;flex-wrap:wrap}
header,footer,.row{justify-content:space-between}
header{padding:1.1rem 0;border-bottom:1px solid var(--line)}
footer{border-top:1px solid var(--line);margin-top:2rem;padding:1.2rem 0 2rem}
header,footer,.meta,small{font-size:.84rem;color:var(--muted);font-variant-numeric:tabular-nums}
.brand{color:var(--navy);font-size:1.32rem;font-weight:720;letter-spacing:-.03em}
h1,h2,h3,p,dl,dd,ul{margin:0}
h1{color:var(--navy);font-size:clamp(1.9rem,4vw,2.65rem);letter-spacing:-.036em}
h2{font-size:1.22rem;letter-spacing:-.016em;margin-bottom:.65rem}
h3{font-size:1.04rem;font-weight:650}
h1,h2,h3{line-height:1.36;text-wrap:pretty;break-after:avoid}
:lang(zh){letter-spacing:normal}
.title{padding-top:1.75rem;gap:.85rem}
.meta{gap:.55rem 1.05rem}
.badge{border-radius:1rem;padding:.16rem .68rem;color:var(--jade);background:var(--wash);
font-size:.82rem;font-weight:600;display:inline-block}
.warning{background:var(--sand);color:var(--gold)}
.slate{background:#edf0f1;color:#425955}
section{margin-top:1.65rem}
.grid{display:grid;grid-template-columns:minmax(0,1.6fr) minmax(0,1fr);gap:1.5rem}
.box,article{background:white;border:1px solid var(--line);border-radius: .85rem}
article,li,.empty{padding:1.15rem 1.3rem;break-inside:avoid}
article+article{margin-top:.85rem}
ul{list-style:none;padding:0}
li+li{border-top:1px solid var(--line)}
li p,.empty{font-size:.95rem;color:var(--muted)}
li p{margin-top:.35rem}
li .meta{display:block;margin-top:.35rem}
.count{margin-left:.5rem;font:500 .85rem ui-monospace,monospace;color:var(--muted)}
.ask{border-color:#ebca98;border-left:.35rem solid #cc7e26;background:#fffcf5}
.ask h3{font-size:1.28rem}
article h3{margin-top:.7rem;font-size:1.1rem}
dl{margin-top:.92rem;border-top:1px solid var(--line);font-size:.95rem}
dl div{display:grid;grid-template-columns:minmax(6rem,19%) 1fr;gap:1rem;margin-top:.65rem}
dt{color:var(--muted);font-weight:600}
.next{padding:.65rem .85rem;border-radius:.45rem;background:var(--wash);color:#144539}
.next dt{color:var(--jade)}
@media(max-width:48rem){
.grid{display:block}
.title{padding-top:1.25rem}
article,li,.empty{padding:1rem}
dl div{display:block}
dt{font-size:.85rem}
}
@media print{
@page{margin:13mm}
body{font-size:10pt;background:white}
header,main,footer{width:100%}
.grid{display:block}
article,li,.empty{padding:.65rem .8rem}
header,.title{padding-top:0}
section{margin-top:1rem}
h1{font-size:1.7rem}
.badge{border:1px solid currentColor}
}
"""


def render(snapshot, lang="en") -> str:
    """Return a portable HTML document from a public board snapshot."""
    if lang not in ("en", "zh"):
        raise ValueError("Expected en or zh")

    def tr(en, zh):
        return zh if lang == "zh" else en

    def text(value):
        value = _CONTROL.sub("�", str(value)) if isinstance(value, str | int) else ""
        normalized = unicodedata.normalize("NFKC", value)
        if SENSITIVE.search(normalized) or _PRIVATE.search(normalized):
            value = tr("[redacted]", "[已隐藏]")
        return f'<bdi dir="auto">{escape(value)}</bdi>'

    def stamp(value):
        if isinstance(value, str) and re.fullmatch(r"[0-9-]{10}T[0-9:.+-]+Z?", value):
            value = value.replace("T", " ").replace("Z", " UTC").replace("+00:00", " UTC")
        return text(value)

    def badge(label, kind=""):
        return f'<span class="badge {kind}">{label}</span>'

    def state_label(key):
        label = tr(*_STATES.get(key, ("Unknown", "未知")))
        return badge(label, "warning" if key in ("needs_user", "blocked") else "")

    def fields(pairs):
        return (
            "<dl>"
            + "".join(
                f'<div class="{style}"><dt>{label}</dt><dd>{value}</dd></div>'
                for label, value, style in pairs
            )
            + "</dl>"
        )

    def section(title, rows, empty="", listing=False):
        head = f'<h2>{title}<span class="count">{len(rows)}</span></h2>'
        content = "".join(rows)
        if not rows:
            content = f'<p class="box empty">{empty}</p>'
        elif listing:
            content = f'<ul class="box" role="list">{content}</ul>'
        return f"<section>{head}{content}</section>"

    def decision(item):
        rows = [(text(k), text(v), "") for k, v in item["positions"].items()]
        if item.get("approval") and item["state"] in ("negotiating", "needs_user"):
            rows.append((tr("Approval", "授权"), tr("Human approval required", "须由你授权"), ""))
        if item.get("reason"):
            rows.append((tr("Reason", "原因"), text(item["reason"]), ""))
        if item.get("turn"):
            rows.append((tr("Next reply", "等待回应"), text(item["turn"]), ""))
        if item.get("resolution"):
            rows.append((tr("Outcome", "结果"), text(item["resolution"]), "next"))
        if item.get("confirmed"):
            names = tr(", ", "、").join(map(text, item["confirmed"]))
            rows.append((tr("Confirmed by", "已确认"), names, ""))
        if item["state"] in ("agreed", "decided"):
            pending = [role for role in item["positions"] if role not in item["confirmed"]]
            names = tr(", ", "、").join(map(text, pending))
            rows.append((tr("Awaiting confirmation", "等待确认"), names, ""))
        kind = "ask" if item["state"] == "needs_user" else ""
        return (
            f'<article class="{kind}"><div class="row">{state_label(item["state"])}'
            f"<small>{text(item['id'])} · v{text(item['version'])}</small></div>"
            f"<h3>{text(item['question'])}</h3>{fields(rows)}</article>"
        )

    def progress(member):
        joined = member in snapshot["joined"]
        post = snapshot["posts"].get(member)
        content = ""
        if post:
            status = f"<small>v{text(post['version'])} · {stamp(post['at'])}</small>"
            content = f"<p>{text(post['text'])}</p>"
            replies = snapshot.get("replies", {}).get(member, {})
            current = [
                role for role in members if replies.get(role, {}).get("version") == post["version"]
            ]
            if current:
                names = tr(", ", "、").join(map(text, current))
                content += f"<small>{tr('Replies from', '已回复')} · {names}</small>"
        elif joined:
            status = badge(tr("Joined · No updates", "已加入，暂无进展"), "slate")
        else:
            status = badge(tr("Awaiting member", "等待加入"), "slate")
        return f'<li><div class="row"><h3>{text(member)}</h3>{status}</div>{content}</li>'

    def resource(name, item):
        if item["owner"] is None:
            status = badge(tr("Released", "已释放"))
        else:
            status = badge(tr("Reserved by ", "占用方 ") + text(item["owner"]), "warning")
        return (
            f'<li><div class="row"><h3>{text(name)}</h3>{status}</div>'
            f"<p>{text(item['text'])}</p>"
            f'<div class="meta">v{text(item["version"])} · {stamp(item["at"])}</div></li>'
        )

    def report(item):
        rows = [
            (tr("Evidence &amp; limits", "验证与局限"), text(item["evidence"]), ""),
            (tr("Dependencies", "依赖与配合"), text(item["dependency"]), ""),
            (tr("Next step", "下一步"), text(item["plan"]), "next"),
        ]
        return (
            f'<article><div class="row"><div class="meta"><strong>{text(item["role"])}</strong>'
            f"{text(item['id'])}<span>{stamp(item['at'])}</span></div>"
            f"{state_label(item['continuation'])}</div>"
            f"<h3>{text(item['conclusion'])}</h3>{fields(rows)}</article>"
        )

    title = tr("Session coordination", "会话协作")
    if snapshot.get("demo") is True:
        title = tr("Session coordination · Demo", "会话协作 · 示例")
    language = tr("en", "zh-CN")
    if snapshot["paused"]:
        mode = badge(tr("Paused", "已暂停"), "warning")
    elif snapshot["continuous"]:
        mode = badge(tr("Auto-continue on", "自动接续已开启"))
    else:
        mode = badge(tr("Manual mode", "手动模式"), "slate")
    coordinator = (
        tr("Coordinator linked", "协调会话已绑定")
        if snapshot["coordinator_bound"]
        else tr("No coordinator", "未绑定协调会话")
    )
    members = snapshot["members"]
    cases = list(snapshot["cases"].values())
    urgent = [decision(c) for c in cases if c["state"] == "needs_user"]
    other = [decision(c) for c in cases if c["state"] != "needs_user"]
    posts = [progress(member) for member in members]
    resources = [resource(k, v) for k, v in snapshot["resources"].items()]
    reports = [report(item) for item in snapshot["reports"]]
    decisions = section(
        tr("Decisions for you", "待你决定"),
        urgent,
        tr("No decisions needed.", "当前没有需要你决定的事项。"),
    )
    sessions = section(
        tr("Session updates", "会话进展"), posts, tr("No members yet.", "还没有成员。"), True
    )
    shared = section(
        tr("Shared resources", "共享资源"),
        resources,
        tr("No resource reservations recorded.", "暂无资源预留记录。"),
        True,
    )
    completed = section(
        tr("Completed work &amp; next steps", "完工结论与下一步"),
        reports,
        tr("No completion reports yet.", "还没有完工报告。"),
    )
    outcomes = section(tr("Discussions &amp; outcomes", "协商与结果"), other) if other else ""
    notice = tr(
        "This snapshot is read-only. Check the current version before acting.",
        "此快照仅供查看。行动前请核对最新版本。",
    )
    return f"""<!doctype html>
<html lang="{language}"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{title} · Relay</title><style>{_STYLE}</style>
</head><body>
<header><div class="brand">{_MARK}Relay</div>
<div class="meta"><span>{tr("Snapshot", "只读快照")} · {stamp(snapshot["at"])}</span>
<span>{tr("Revision", "版本")} {text(snapshot["revision"])}</span></div></header>
<main><div class="row title"><h1>{title}</h1>
<div class="meta"><span>{len(snapshot["joined"])}/{len(members)} {tr("joined", "已加入")}</span>
<span>{coordinator}</span>{mode}</div></div>
{decisions}
<div class="grid">{sessions}{shared}</div>
{completed}
{outcomes}
</main>
<footer>{notice}</footer>
</body></html>"""
