"""The public leaderboard: a snapshot of recorded runs, and the static page built from it.

`export` reads one or more runs.sqlite files and keeps, per suite and model, the newest run with an
accepted label. The snapshot (verdict per case, no answers) is committed, so the page can be rebuilt
in CI without the databases or any credential.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from html import escape
from math import sqrt
from pathlib import Path
from statistics import median

import yaml

from evalgate.diff import ALPHA, Z, mcnemar_worse
from evalgate.store import Store


def export(dbs: list[Path], labels: list[str]) -> dict:
    """{suite: {"version": ..., "models": {model: {run, git_sha, date, cases}}}}"""
    suites: dict = {}
    for db in dbs:
        store = Store(db)
        for run in store.runs():  # oldest first, so a newer run replaces an older one
            if run["label"] not in labels:
                continue
            name, _, version = run["suite"].partition("@")
            suite = suites.setdefault(name, {"version": version, "models": {}})
            if version != suite["version"]:  # another golden set: scores are not comparable
                suite.update(version=version, models={})
            suite["models"][run["model"]] = {
                "run": run["run_id"],
                "git_sha": run["git_sha"],
                "date": run["created_at"][:10],
                "cases": {
                    i: [r["correct"], r["latency_ms"]]
                    for i, r in sorted(store.results(run["run_id"]).items())
                },
            }
    for name, suite in suites.items():
        sizes = {m: len(x["cases"]) for m, x in suite["models"].items()}
        if len(set(sizes.values())) > 1:
            raise ValueError(f"{name}: runs cover different numbers of cases: {sizes}")
    return suites


def wilson(correct: int, n: int) -> tuple[float, float]:
    """95% interval for a proportion; behaves near 0 and 1, unlike the normal one."""
    p, z2 = correct / n, Z * Z
    mid, half = p + z2 / (2 * n), Z * sqrt(p * (1 - p) / n + z2 / (4 * n * n))
    return (mid - half) / (1 + z2 / n), (mid + half) / (1 + z2 / n)


def holm(ps: dict[str, float]) -> dict[str, float]:
    """Adjusts several p-values taken together, so one of them is not low by chance alone."""
    out, worst = {}, 0.0
    for k, (name, p) in enumerate(sorted(ps.items(), key=lambda x: x[1])):
        worst = max(worst, min(1.0, p * (len(ps) - k)))
        out[name] = worst
    return out


@dataclass
class Row:
    model: str
    correct: int
    n: int
    unanswered: int
    seconds: float | None  # median model time per question
    ci: tuple[float, float]
    p: float | None = None  # against the leader, Holm-adjusted; None for the leader

    @property
    def accuracy(self) -> float:
        return self.correct / self.n


def rank(suite: dict) -> list[Row]:
    rows, right = [], {}
    for model, run in suite["models"].items():
        cases = run["cases"]
        right[model] = {i for i, (ok, _) in cases.items() if ok}
        ms = [t for _, t in cases.values() if t]
        rows.append(
            Row(
                model=model,
                correct=len(right[model]),
                n=len(cases),  # a question without an answer is a miss here
                unanswered=sum(ok is None for ok, _ in cases.values()),
                seconds=median(ms) / 1000 if ms else None,
                ci=wilson(len(right[model]), len(cases)),
            )
        )
    rows.sort(key=lambda r: (-r.correct, r.seconds or 0))
    top = right[rows[0].model]
    ps = holm(
        {
            r.model: mcnemar_worse(len(top - right[r.model]), len(right[r.model] - top))
            for r in rows[1:]
        }
    )
    for r in rows[1:]:
        r.p = ps[r.model]
    return rows


def overall(ranks: dict[str, list[Row]]) -> list[tuple[str, float]]:
    """Mean accuracy over the suites (each weighs the same), for models that ran all of them."""
    by_model: dict[str, list[float]] = {}
    for rows in ranks.values():
        for r in rows:
            by_model.setdefault(r.model, []).append(r.accuracy)
    full = {m: sum(a) / len(a) for m, a in by_model.items() if len(a) == len(ranks)}
    return sorted(full.items(), key=lambda x: -x[1])


def short(model: str) -> str:
    return model.partition("/")[2].removeprefix("databricks-").removeprefix("meta-")


TEXT = {
    "pt": {
        "lang": "pt-BR",
        "title": "Qual modelo gratuito resolve?",
        "lead": "{n} modelos gratuitos em duas tarefas reais em português, com respostas "
        "conferidas por regras fixas: número, citação e desfecho.",
        "headline": "O <strong>{second}</strong> chega a <strong>{share}%</strong> da acurácia do "
        "melhor modelo testado, o <strong>{best}</strong>, na média das duas tarefas.",
        "cols": (
            "Modelo",
            "Acurácia, de 0 a 100%, e intervalo de 95%",
            "Acertos",
            "Contra o líder",
            "Tempo",
        ),
        "leader": "líder",
        "worse": "pior",
        "tie": "sem diferença comprovada",
        "none": "sem resposta",
        "source": "projeto e perguntas",
        "notes_title": "Como ler",
        "notes": (
            "<strong>Intervalo de 95%:</strong> com {sizes} perguntas por tarefa, poucos acertos a "
            "mais ou a menos são ruído. A barra mostra a faixa plausível.",
            "<strong>Contra o líder:</strong> teste de McNemar exato, nas mesmas perguntas, "
            "ajustado por Holm para as várias comparações. “Sem diferença comprovada” não quer "
            "dizer que os modelos empatam: quer dizer que estas perguntas não bastam para decidir.",
            "<strong>Tempo:</strong> mediana, por pergunta, do tempo gasto nas chamadas ao modelo. "
            "Inclui a espera quando o plano gratuito limita as chamadas, e as rodadas não foram "
            "feitas em condições idênticas. Serve como ordem de grandeza.",
            "<strong>Uma rodada por modelo.</strong> Os modelos variam um pouco entre rodadas, e "
            "os prompts foram desenvolvidos com o modelo que lidera, o que pode favorecê-lo.",
        ),
        "retired": "<strong>{model}:</strong> o Databricks desliga este modelo em {date}. O "
        "resultado fica como registro; depois dessa data não dá para repetir a medição.",
        "gate_title": "E este PR piorou?",
        "gate": "As mesmas perguntas rodam em cada pull request dos dois projetos que possa mudar "
        "as respostas, e o portão bloqueia a piora. Um prompt que mandava “sempre responder” "
        "perdeu só um acerto no total, mas parou de pedir esclarecimento e "
        '<a href="https://github.com/victorpinheiroo/macro-sql-br/pull/3">foi bloqueado</a>. Em 6 '
        "repetições do mesmo prompt no projeto de dados econômicos, nenhuma das 30 comparações "
        "entre elas teria sido bloqueada.",
        "foot": "Medido em {date}, no plano gratuito do Databricks. ",
        "code": "Código, dados e método",
        "other": '<a href="en/" lang="en" hreflang="en">English</a>',
    },
    "en": {
        "lang": "en",
        "title": "Which free model gets it right?",
        "lead": "{n} free models on two real tasks in Portuguese, with answers checked by fixed "
        "rules: number, citation and outcome.",
        "headline": "<strong>{second}</strong> reaches <strong>{share}%</strong> of the accuracy "
        "of the best model tested, <strong>{best}</strong>, averaged over the two tasks.",
        "cols": (
            "Model",
            "Accuracy, 0 to 100%, and 95% interval",
            "Correct",
            "Against the leader",
            "Time",
        ),
        "leader": "leader",
        "worse": "worse",
        "tie": "no proven difference",
        "none": "unanswered",
        "source": "project and questions",
        "notes_title": "How to read this",
        "notes": (
            "<strong>95% interval:</strong> with {sizes} questions per task, a few more or fewer "
            "correct answers are noise. The bar shows the plausible range.",
            "<strong>Against the leader:</strong> exact McNemar test on the same questions, "
            "Holm-adjusted for the several comparisons. “No proven difference” does not mean the "
            "models are equal: it means these questions are not enough to tell.",
            "<strong>Time:</strong> median time per question spent on model calls. It includes "
            "waiting when the free tier limits calls, and the runs were not made under identical "
            "conditions. Read it as an order of magnitude.",
            "<strong>One run per model.</strong> Models vary a little between runs, and the "
            "prompts were developed with the leading model, which may favour it.",
        ),
        "retired": "<strong>{model}:</strong> Databricks retires this model on {date}. Its result "
        "stays as a record; it cannot be measured again after that.",
        "gate_title": "Did this pull request make it worse?",
        "gate": "The same questions run on every pull request of the two projects that could "
        "change the answers, and the gate blocks a regression. A prompt saying “always answer” "
        "lost only one correct answer overall, but stopped asking the user to clarify and "
        '<a href="https://github.com/victorpinheiroo/macro-sql-br/pull/3">was blocked</a>. Across '
        "6 repeats of an unchanged prompt on the economic-data project, none of the 30 comparisons "
        "between them would have been blocked.",
        "foot": "Measured on {date}, on the Databricks free tier. ",
        "code": "Code, data and method",
        "other": '<a href="../" lang="pt-BR" hreflang="pt-BR">Português</a>',
    },
}

CSS = """
:root{color-scheme:light dark;--bg:#fbfbf9;--ink:#1c1f23;--soft:#5b626b;--line:#dcdfe2;
--track:#eceef0;--mark:#1f66c1;--band:#a9c8ee}
@media (prefers-color-scheme:dark){:root{--bg:#15181b;--ink:#e9ebed;--soft:#a3abb4;--line:#343a40;
--track:#23282d;--mark:#6ea8f0;--band:#2f5688}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 system-ui,"Segoe UI",sans-serif}
main{max-width:58rem;margin:0 auto;padding:1.5rem 1.25rem 4rem}
nav{display:flex;justify-content:flex-end;font-size:.9rem}
h1{font-size:clamp(1.9rem,5vw,2.8rem);line-height:1.1;letter-spacing:-.02em;margin:1.5rem 0 .75rem;
text-wrap:balance}
h2{font-size:1.35rem;line-height:1.25;margin:3.25rem 0 .4rem}
p{max-width:44rem;margin:.4rem 0}
.lead{color:var(--soft);font-size:1.1rem}
.headline{font-size:1.25rem;line-height:1.45;margin-top:1.5rem}
a{color:var(--mark);text-underline-offset:.15em}
a:focus-visible{outline:2px solid var(--mark);outline-offset:3px}
table{width:100%;border-collapse:collapse;margin-top:1.25rem;font-variant-numeric:tabular-nums}
th,td{text-align:left;padding:.5rem .75rem .5rem 0;border-bottom:1px solid var(--line);
vertical-align:middle}
thead th{font-size:.82rem;font-weight:500;color:var(--soft);vertical-align:bottom}
tbody th{font-weight:500;white-space:nowrap}
td.num{white-space:nowrap}
td.plot{width:38%}
.plot div{display:flex;align-items:center;gap:.6rem}
.plot b{font-weight:600;min-width:2.8rem;text-align:right}
svg{display:block;width:100%;height:18px}
.soft,.of{color:var(--soft);font-size:.9rem}
ul{padding-left:1.1rem;max-width:44rem}
li{margin:.5rem 0}
footer{margin-top:3rem;padding-top:1rem;border-top:1px solid var(--line);color:var(--soft);
font-size:.92rem}
@media (max-width:44rem){
thead{position:absolute;clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
tbody tr{display:grid;grid-template-columns:1fr auto;padding:.7rem 0;border-bottom:1px solid
var(--line);gap:.1rem .75rem}
tbody th,td{border:0;padding:0}
td.plot{grid-column:1/-1;width:auto;order:1}
td.vs{order:2}td.time{order:3;text-align:right}
}
"""


def _num(x: float, lang: str, digits: int = 0) -> str:
    s = f"{x:.{digits}f}"
    return s.replace(".", ",") if lang == "pt" else s


def _plot(r: Row, lang: str) -> str:
    lo, hi, at = (100 * v for v in (*r.ci, r.accuracy))
    label = f"{_num(at, lang)}% ({_num(lo, lang)}–{_num(hi, lang)}%)"
    return (
        f'<div><b>{_num(at, lang)}%</b><svg role="img" aria-label="{label}"><title>{label}</title>'
        '<rect x="0" y="8" width="100%" height="2" fill="var(--track)"/>'
        f'<rect x="{lo:.2f}%" y="5" width="{hi - lo:.2f}%" height="8" rx="4" fill="var(--band)"/>'
        f'<circle cx="{at:.2f}%" cy="9" r="5" fill="var(--mark)" stroke="var(--bg)" '
        'stroke-width="2"/></svg></div>'
    )


def _table(rows: list[Row], lang: str) -> str:
    t = TEXT[lang]
    out = ["<table><thead><tr>", *(f'<th scope="col">{c}</th>' for c in t["cols"])]
    out.append("</tr></thead><tbody>")
    for r in rows:
        if r.p is None:
            versus = t["leader"]
        elif r.p < ALPHA:
            versus = f"<strong>{t['worse']}</strong>"
        else:
            versus = t["tie"]
        none = f' <span class="of">({r.unanswered} {t["none"]})</span>' if r.unanswered else ""
        time = f"{_num(r.seconds, lang, 1)} s" if r.seconds else "–"
        out.append(
            f'<tr><th scope="row">{escape(short(r.model))}</th>'
            f'<td class="plot">{_plot(r, lang)}</td>'
            f'<td class="num">{r.correct}<span class="of">/{r.n}</span>{none}</td>'
            f'<td class="vs soft">{versus}</td><td class="time num soft">{time}</td></tr>'
        )
    return "".join(out) + "</tbody></table>"


def _date(iso: str, lang: str) -> str:
    return "/".join(reversed(iso.split("-"))) if lang == "pt" else iso


def page(results: dict, config: dict, lang: str) -> str:
    t = TEXT[lang]
    ranks = {name: rank(results[name]) for name in config["suites"]}
    (best, top), (second, runner_up) = overall(ranks)[:2]
    dates = [m["date"] for s in results.values() for m in s["models"].values()]
    date = _date(max(dates), lang)
    sizes = (" e " if lang == "pt" else " and ").join(str(r[0].n) for r in ranks.values())
    sections = []
    for name, rows in ranks.items():
        s = config["suites"][name]
        sections.append(
            f"<section><h2>{escape(s[lang]['title'])}</h2><p>{escape(s[lang]['about'])} "
            f'<a href="{s["url"]}">{escape(name)}: {t["source"]}</a></p>'
            f"{_table(rows, lang)}</section>"
        )
    headline = t["headline"].format(
        second=escape(short(second)), best=escape(short(best)), share=f"{100 * runner_up / top:.0f}"
    )
    notes = [n.format(sizes=sizes) for n in t["notes"]]
    notes += [
        t["retired"].format(model=escape(short(m)), date=_date(day, lang))
        for m, day in config.get("retired", {}).items()
    ]
    notes = "".join(f"<li>{n}</li>" for n in notes)
    lead = t["lead"].format(n=max(len(r) for r in ranks.values()))
    return f"""<!doctype html>
<html lang="{t["lang"]}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{t["title"]} · evalgate-br</title><meta name="description" content="{escape(lead)}">
<style>{CSS}</style></head><body><main>
<nav>{t["other"]}</nav>
<h1>{t["title"]}</h1><p class="lead">{lead}</p><p class="headline">{headline}</p>
{"".join(sections)}
<section><h2>{t["notes_title"]}</h2><ul>{notes}</ul></section>
<section><h2>{t["gate_title"]}</h2><p>{t["gate"]}</p></section>
<footer>{t["foot"].format(date=date)}<a href="{config["url"]}">{t["code"]}</a></footer>
</main></body></html>
"""


def build(source: Path, out: Path) -> list[Path]:
    """Write index.html (Portuguese) and en/index.html from results.json and page.yml."""
    results = json.loads((source / "results.json").read_text(encoding="utf-8"))
    config = yaml.safe_load((source / "page.yml").read_text(encoding="utf-8"))
    files = {"pt": out / "index.html", "en": out / "en" / "index.html"}
    for lang, path in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(page(results, config, lang), encoding="utf-8", newline="\n")
    return list(files.values())
