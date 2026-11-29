"""Shared look and Monty pools for both pages."""

import html
import importlib.metadata

import streamlit as st
from pydantic_monty import Monty
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import PythonLexer

from lab.config import MAX_WORKERS, REPO_URL
from lab.sandbox.stateful import CHECKOUT_TIMEOUT_SECS, new_pool

MONTY_VERSION = importlib.metadata.version("pydantic-monty")
STRANDS_VERSION = importlib.metadata.version("strands-agents")


@st.cache_resource
def agent_pool() -> Monty:
    pool = new_pool()
    pool.__enter__()
    return pool


@st.cache_resource
def playground_pool() -> Monty:
    # A fresh worker process for every checkout, so "move to a new worker" really changes process.
    # pre_warm keeps one spare process ready so that's still instant.
    pool = Monty(request_timeout=15, max_checkouts_per_worker=1, pre_warm=1, max_processes=MAX_WORKERS,
                 checkout_timeout=CHECKOUT_TIMEOUT_SECS)
    pool.__enter__()
    return pool


_CODE_STYLE = HtmlFormatter(style="friendly").get_style_defs(".mcode")

CSS = """
<style>
.block-container { padding-top: 3.2rem; max-width: 1500px; }
.stTextArea textarea { font-family: 'JetBrains Mono', 'SF Mono', Menlo, Consolas, monospace !important;
                       font-size: .86rem !important; line-height: 1.55 !important; background: #FAF9FF; }
h1, h2, h3 { letter-spacing: -0.02em; }

.hero { display: flex; align-items: center; gap: 1rem; margin-bottom: .2rem; }
.hero .logo { font-size: 2.6rem; line-height: 1; }
.hero h1 { margin: 0; padding: 0; font-size: 2.1rem; }
.hero p { margin: .15rem 0 0; color: #5B5675; font-size: 1rem; }
.chips { display: flex; gap: .4rem; flex-wrap: wrap; margin: .5rem 0 1rem; }
.chip { font-size: .75rem; padding: .15rem .6rem; border-radius: 999px; background: #F1EDFD;
        color: #4C1D95; border: 1px solid #E2D9FB; font-weight: 600; }
a.chip { text-decoration: none; }
a.chip:hover { background: #E4DBFC; }
.chip.green { background: #ECFDF3; color: #166534; border-color: #C7F0D5; }

.blurb { background: linear-gradient(135deg, #F6F3FF, #FDF7FF); border: 1px solid #E6E1F5;
         border-radius: .8rem; padding: .7rem 1rem; color: #352F4D; font-size: .95rem; margin: .3rem 0 .8rem; }
.blurb code { background: #EDE7FD; color: #4C1D95; padding: .05rem .3rem; border-radius: .3rem; }

/* code view with the paused line highlighted */
.mcode { border: 1px solid #E6E1F5; border-radius: .7rem; background: #FAF9FF; overflow: auto;
         font-size: .86rem; line-height: 1.55; max-height: 460px; }
.mcode pre { margin: 0; padding: .7rem 0; background: transparent !important;
             font-family: 'JetBrains Mono', 'SF Mono', Menlo, Consolas, monospace; }
.mcode .ln { display: inline-block; width: 2.6em; padding-right: .8em; text-align: right; color: #B3AECB;
             user-select: none; }
.mcode .row { display: block; padding-right: 1rem; border-left: 3px solid transparent;
              white-space: pre-wrap; padding-left: 3.4em; text-indent: -3.4em; }
.mcode .row.hl { background: #FFF4D6; border-left-color: #F59E0B; }
.mcode .row.hl.os { background: #FFE9E9; border-left-color: #EF4444; }
.mcode .row.hl.approval { background: #E8F1FF; border-left-color: #3B82F6; }
.mcode .row.hl .ln { color: #B45309; font-weight: 700; }
""" + _CODE_STYLE + """

/* how Monty and the host take turns */
.flow { display: grid; grid-template-columns: 1fr 64px 1fr 64px 1fr; align-items: stretch;
        margin: .2rem 0 .9rem; }
.node { border: 1.5px solid #E6E1F5; border-radius: .9rem; padding: .65rem .7rem; background: #fff;
        text-align: center; transition: all .25s ease; min-height: 104px; }
.node .icon { font-size: 1.5rem; }
.node .name { font-weight: 700; font-size: .92rem; color: #1E1B2E; }
.node .sub { font-size: .72rem; color: #7A7494; margin-top: .1rem; }
.node .state { margin-top: .45rem; font-size: .74rem; font-weight: 600; padding: .15rem .45rem;
               border-radius: 999px; display: inline-block; background: #F3F1F9; color: #5B5675; }
.node.active { border-color: #7C3AED; box-shadow: 0 0 0 4px #EDE7FD; }
.node.active .state { background: #7C3AED; color: #fff; }
.node.waiting { border-color: #F59E0B; box-shadow: 0 0 0 4px #FEF3C7; }
.node.waiting .state { background: #F59E0B; color: #fff; }
.node.ok { border-color: #22C55E; box-shadow: 0 0 0 4px #DCFCE7; }
.node.ok .state { background: #16A34A; color: #fff; }
.node.bad { border-color: #EF4444; box-shadow: 0 0 0 4px #FEE2E2; }
.node.bad .state { background: #DC2626; color: #fff; }
.node.human { border-color: #3B82F6; box-shadow: 0 0 0 4px #DBEAFE; }
.node.human .state { background: #2563EB; color: #fff; }
.edge { display: flex; flex-direction: column; justify-content: center; align-items: center;
        color: #C9C3DD; font-size: 1.3rem; }
.edge .lbl { font-size: .66rem; color: #8A84A3; text-align: center; line-height: 1.15; margin-top: .1rem; }
.edge.on { color: #7C3AED; }
.edge.on .lbl { color: #5B21B6; font-weight: 600; }
.edge.deny { color: #EF4444; }
.edge.deny .lbl { color: #B91C1C; font-weight: 600; }

/* execution trace */
.trace { display: flex; flex-direction: column; gap: .4rem; }
.ev { display: grid; grid-template-columns: 1.7rem 1fr auto; gap: .5rem; align-items: start;
      border: 1px solid #EEEAF8; border-left: 4px solid #CFC8E6; border-radius: .6rem;
      padding: .45rem .6rem; background: #fff; font-size: .85rem; }
.ev .i { font-size: 1rem; line-height: 1.3; }
.ev .t { font-weight: 600; color: #1E1B2E; word-break: break-word; }
.ev .t code { font-size: .8rem; background: #F3F0FC; padding: .05rem .3rem; border-radius: .3rem; color: #4C1D95; }
.ev .d { color: #6B6585; font-size: .79rem; margin-top: .1rem; white-space: pre-wrap; word-break: break-word; }
.ev .d.out { font-family: 'JetBrains Mono', 'SF Mono', Menlo, monospace; color: #334155; background: #F8FAFC;
             border-radius: .4rem; padding: .3rem .45rem; margin-top: .25rem; font-size: .76rem; }
.ev .m { font-size: .72rem; color: #8A84A3; white-space: nowrap; }
.ev .m .ln { background: #FEF3C7; color: #92400E; border-radius: .3rem; padding: 0 .3rem; font-weight: 700; }
.ev.start { border-left-color: #A78BFA; }
.ev.call { border-left-color: #F59E0B; }
.ev.os { border-left-color: #EF4444; }
.ev.approval { border-left-color: #3B82F6; }
.ev.print { border-left-color: #94A3B8; }
.ev.moved { border-left-color: #EC4899; background: #FFF7FB; }
.ev.done { border-left-color: #22C55E; background: #F7FEF9; }
.ev.error { border-left-color: #DC2626; background: #FFF8F8; }
.ev.pending { border-style: dashed; border-left-style: solid; border-left-color: #F59E0B; background: #FFFCF3; }

.pausecard { border: 1.5px solid #F59E0B; background: #FFFBEB; border-radius: .8rem; padding: .7rem .9rem;
             margin: .6rem 0 .5rem; font-size: .92rem; }
.pausecard.os { border-color: #EF4444; background: #FEF2F2; }
.pausecard.approval { border-color: #3B82F6; background: #EFF6FF; }
.pausecard .h { font-weight: 700; }
.pausecard code { font-size: .85rem; }
.pausecard .s { color: #57534E; font-size: .82rem; margin-top: .2rem; }

.empty { color: #8A84A3; font-size: .88rem; border: 1px dashed #DCD6EE; border-radius: .7rem;
         padding: 1rem; text-align: center; }
[data-testid="stMetricValue"] { font-size: 1.35rem; }
</style>
"""


def inject_css() -> None:
    st.html(CSS)


def hero(icon: str, title: str, subtitle: str) -> None:
    st.html(f"""
    <div class="hero"><div class="logo">{icon}</div>
      <div><h1>{html.escape(title)}</h1><p>{subtitle}</p></div></div>
    <div class="chips">
      <span class="chip">pydantic-monty {MONTY_VERSION}</span>
      <span class="chip">strands-agents {STRANDS_VERSION}</span>
      <span class="chip green">🔒 no network · no files · no env</span>
      <a class="chip" href="{REPO_URL}" target="_blank">⭐ Source on GitHub</a>
    </div>""")


def code_view(code: str, line: int | None = None, kind: str = "call") -> None:
    """Syntax-highlighted code with line numbers, and `line` marked as where Monty is paused."""
    body = highlight(code, PythonLexer(), HtmlFormatter(nowrap=True))
    rows = body.rstrip("\n").split("\n")
    out = []
    for n, row in enumerate(rows, 1):
        hl = f" hl {kind}" if n == line else ""
        marker = "⏸" if n == line else str(n)
        out.append(f'<span class="row{hl}"><span class="ln">{marker}</span>{row or " "}</span>')
    st.html(f'<div class="mcode"><pre>{"".join(out)}</pre></div>')
