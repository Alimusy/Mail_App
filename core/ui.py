"""Styling and small HTML helpers. Every value shown through html() is escaped."""
from html import escape

import streamlit as st

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500&display=swap');
#MainMenu, footer, .stDeployButton, [data-testid="stToolbar"], [data-testid="stDecoration"] { display: none !important; }
header[data-testid="stHeader"] { background: transparent; height: 0; }
[data-testid="stImage"] img { border-radius: 12px; }
.block-container { padding-top: 1.6rem; padding-bottom: 3rem; max-width: 1240px; }

h1, h2, h3, h4 { font-weight: 600 !important; letter-spacing: -0.015em; color: #18181b; }
h3 { font-size: 1.05rem !important; }

/* tabs as a quiet underline nav */
.stTabs [data-baseweb="tab-list"] { gap: 26px; border-bottom: 1px solid #e7e5e4; }
.stTabs [data-baseweb="tab"] { padding: 6px 0 10px; height: auto; background: none; }
.stTabs [data-baseweb="tab"] p { font-size: 14px; font-weight: 500; color: #78716c; }
.stTabs [aria-selected="true"] p { color: #18181b; }
.stTabs [data-baseweb="tab-highlight"] { background: #18181b; height: 2px; }

/* buttons */
[data-testid="stBaseButton-primary"], [data-testid="stBaseButton-primaryFormSubmit"] {
  background: #18181b; border: 1px solid #18181b; border-radius: 7px; font-weight: 500;
}
[data-testid="stBaseButton-primary"]:hover, [data-testid="stBaseButton-primaryFormSubmit"]:hover {
  background: #3f3f46; border-color: #3f3f46;
}
[data-testid="stBaseButton-secondary"], [data-testid="stBaseButton-secondaryFormSubmit"] {
  border-radius: 7px; border: 1px solid #e7e5e4; font-weight: 500; color: #18181b;
}
[data-testid="stSidebar"] { background: #fafaf9; border-right: 1px solid #f0efed; }
[data-testid="stVerticalBlockBorderWrapper"] { border-color: #ecebe9 !important; border-radius: 10px !important; }
.row code { color: #18181b !important; background: #f5f5f4; }

/* app pieces */
.brand { font-weight: 600; font-size: 15px; letter-spacing: -0.01em; color: #18181b; }
.brand span { color: #a8a29e; font-weight: 500; }
.stats { display: flex; flex-wrap: wrap; gap: 6px 30px; font-size: 13.5px; color: #78716c;
         padding: 2px 0 16px; }
.stats b { color: #18181b; font-weight: 600; font-variant-numeric: tabular-nums; margin-right: 4px; }
.stats .warn b { color: #b45309; }
.eyebrow { text-transform: uppercase; font-size: 11px; letter-spacing: .07em; color: #a8a29e;
           font-weight: 600; margin: 4px 0 6px; }
.meta { color: #78716c; font-size: 13px; line-height: 1.6; }
.meta b { color: #44403c; font-weight: 500; }
.addr { font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 15px; color: #18181b;
        word-break: break-all; }
.otp { font-family: 'JetBrains Mono', ui-monospace, monospace; font-size: 30px; letter-spacing: 6px;
       font-weight: 500; color: #18181b; padding: 10px 0 2px; }
.row { display: flex; justify-content: space-between; align-items: baseline; gap: 12px;
       padding: 9px 0; border-bottom: 1px solid #f2f1ef; font-size: 14px; }
.row:last-child { border-bottom: 0; }
.row .r { color: #78716c; font-size: 13px; white-space: nowrap; }
.empty { color: #a8a29e; font-size: 14px; padding: 18px 0; }
.pill { display: inline-block; font-size: 12px; font-weight: 500; padding: 1px 9px; border-radius: 999px;
        border: 1px solid; line-height: 1.6; }
.pill.available { color: #166534; background: #f0fdf4; border-color: #dcfce7; }
.pill.delivered, .pill.cooling { color: #1e40af; background: #eff6ff; border-color: #dbeafe; }
.pill.pending_deactivation { color: #92400e; background: #fffbeb; border-color: #fde68a; }
.pill.folder { color: #9a3412; background: #fff7ed; border-color: #fed7aa; }
.bar { height: 4px; background: #f0efed; border-radius: 4px; overflow: hidden; margin-top: 6px; }
.bar div { height: 100%; background: #18181b; }

/* phones */
@media (max-width: 640px) {
  .block-container { padding: 0.9rem 0.85rem 3rem; }
  .stTabs [data-baseweb="tab-list"] { gap: 18px; overflow-x: auto; flex-wrap: nowrap; scrollbar-width: none; }
  .stTabs [data-baseweb="tab-list"]::-webkit-scrollbar { display: none; }
  .stTabs [data-baseweb="tab"] p { font-size: 13.5px; white-space: nowrap; }
  .stats { gap: 2px 14px; font-size: 12.5px; padding-bottom: 10px; }
  .addr { font-size: 13.5px; }
  .row { font-size: 13.5px; }
  [data-testid="stImage"] img { max-height: 210px; object-fit: cover; }
  [data-testid="stSidebarCollapsedControl"] { top: 0.6rem; }
  [data-testid="stExpander"] summary p { font-size: 13.5px; }
}
</style>
"""

LABELS = {"available": "Available", "delivered": "Delivered", "cooling": "Cooling",
          "pending_deactivation": "Deactivate"}


def apply():
    st.html(CSS)


def html(markup: str, where=None):
    """Render trusted markup. st.html works the same across Streamlit versions."""
    (where or st).html(markup)


def e(value) -> str:
    return escape(str(value if value is not None else ""))


def pill(status: str) -> str:
    return f'<span class="pill {e(status)}">{e(LABELS.get(status, status))}</span>'


def bar(fraction: float) -> str:
    pct = max(0, min(100, round((fraction or 0) * 100)))
    return f'<div class="bar"><div style="width:{pct}%"></div></div>'
