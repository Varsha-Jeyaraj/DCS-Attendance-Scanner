"""Look and feel based on the Department of Computer Science website (csc.jfn.ac.lk).

Colours and font are in .streamlit/config.toml; this file adds the layout styling.
"""
import html

import streamlit as st

NAVY = "#08387f"
DARK_NAVY = "#003863"

_BASE_CSS = f"""
<style>
header[data-testid="stHeader"] {{ display: none; }}
/* The <style> blocks are elements too: keep them from adding blank space */
[data-testid="stElementContainer"]:has(style) {{ display: none; }}
/* Email addresses are auto-linked by Markdown: show them as plain text */
a[href^="mailto:"] {{ color: inherit !important; text-decoration: none !important; pointer-events: none; }}
.block-container {{ max-width: 920px; padding-top: 0 !important; padding-bottom: 4rem; }}

h1, h2, h3 {{ color: {NAVY} !important; letter-spacing: -0.01em; }}

/* Top bar: full-width navy band */
.st-key-topbar {{
    background: {NAVY};
    box-shadow: 0 0 0 100vmax {NAVY};
    clip-path: inset(0 -100vmax);
    padding: 0.7rem 0 0 0;
    margin-bottom: 2rem;
    gap: 0.35rem;
}}
.brand-title {{ display: block; color: #fff; font-weight: 600; font-size: 1.05rem; line-height: 1.2; white-space: nowrap; }}
.brand-sub {{ display: block; color: #aebfdc; font-size: 0.75rem; letter-spacing: 0.02em; white-space: nowrap; }}
/* Page links: a row along the bottom of the band, the active one underlined */
.st-key-topnav {{
    border-top: 1px solid rgba(255,255,255,0.12);
    flex-wrap: nowrap !important; overflow-x: auto; scrollbar-width: none;  /* scrolls sideways on phones */
}}
.st-key-topnav::-webkit-scrollbar {{ display: none; }}
/* Keep brand and account menu side by side on narrow screens (Streamlit stacks columns below 640px) */
.st-key-topbar [data-testid="stHorizontalBlock"] {{ flex-wrap: nowrap !important; }}
.st-key-topbar [data-testid="stColumn"] {{ min-width: 0 !important; }}
.st-key-topbar [data-testid="stColumn"]:first-child {{ flex: 1 1 0 !important; overflow: hidden; }}
.st-key-topbar [data-testid="stColumn"]:last-child {{ flex: 0 0 auto !important; width: auto !important; }}
.brand-title, .brand-sub {{ overflow: hidden; text-overflow: ellipsis; }}
.st-key-topnav [data-testid="stPageLink-NavLink"] {{
    background: transparent !important; border-radius: 0; margin: 0;
    padding: 0.55rem 0.15rem 0.5rem 0.15rem;
    border-bottom: 3px solid transparent; white-space: nowrap; min-height: 0;
}}
.st-key-topnav [data-testid="stPageLink-NavLink"] * {{ color: #c9d6ec !important; font-weight: 400; }}
.st-key-topnav [data-testid="stPageLink-NavLink"]:hover * {{ color: #fff !important; }}
.st-key-topnav [class*="st-key-navon_"] [data-testid="stPageLink-NavLink"] {{ border-bottom-color: #fff; }}
.st-key-topnav [class*="st-key-navon_"] [data-testid="stPageLink-NavLink"] * {{ color: #fff !important; }}
.st-key-topbar [data-testid="stPopover"] button {{
    background: transparent; color: #fff; border-color: rgba(255,255,255,0.45);
}}
.st-key-topbar [data-testid="stPopover"] button:hover {{ border-color: #fff; color: #fff; }}

/* Tabs (e.g. on Setup): a visible segmented bar, the open tab filled navy */
[data-testid="stTabs"] [role="tablist"] {{
    gap: 0.25rem; padding: 0.3rem;
    background: #f4f6fa; border: 1px solid #d5dbe5; border-radius: 8px;
}}
[data-testid="stTabs"] [role="tablist"]::after,
[data-testid="stTabs"] .react-aria-SelectionIndicator {{ display: none !important; }}
[data-testid="stTabs"] [data-testid="stTab"] {{
    height: auto; padding: 0.45rem 0.95rem;
    border-radius: 6px; color: #4b5563; font-weight: 500;
    transition: background 0.15s, color 0.15s;
}}
[data-testid="stTabs"] [data-testid="stTab"] p {{ color: inherit; font-weight: inherit; }}
[data-testid="stTabs"] [data-testid="stTab"][data-hovered] {{ background: #e6ebf4; color: {NAVY}; }}
[data-testid="stTabs"] [data-testid="stTab"][data-selected] {{
    background: {NAVY}; color: #fff; font-weight: 600;
    box-shadow: 0 1px 3px rgba(8, 56, 127, 0.25);
}}

/* Narrow column for simple forms: any container whose key starts with "narrow" */
[class*="st-key-narrow"] {{ max-width: 640px; }}

.page-sub {{ color: #6b7280; margin: -0.6rem 0 1.4rem 0; font-size: 0.95rem; }}
</style>
"""

_CARD_CSS = f"""
<style>
.stApp {{ background: #f3f5f9; }}
.stApp::before {{
    content: ""; position: fixed; top: 0; left: 0; right: 0; height: 5px;
    background: {NAVY}; z-index: 1000;
}}
.st-key-card {{
    max-width: 400px; margin: 10vh auto 0 auto;
    background: #fff; border: 1px solid #e3e7ee; border-radius: 10px;
    padding: 2.2rem 2rem 1.6rem 2rem;
    box-shadow: 0 4px 18px rgba(16, 24, 40, 0.06);
}}
.card-eyebrow {{
    color: {NAVY}; font-size: 0.72rem; font-weight: 600;
    letter-spacing: 0.12em; text-transform: uppercase;
}}
.card-title {{ font-size: 1.6rem; font-weight: 600; color: #111827; margin: 0.15rem 0 0.25rem 0; }}
.card-sub {{ color: #6b7280; font-size: 0.9rem; margin-bottom: 0.4rem; }}
</style>
"""


def apply_theme():
    st.markdown(_BASE_CSS, unsafe_allow_html=True)


def card_page(title: str, subtitle: str, department: str = "Computer Science"):
    """Grey page with a centred white card. Returns the card container."""
    st.markdown(_CARD_CSS, unsafe_allow_html=True)
    card = st.container(key="card")
    card.markdown(
        f'<div class="card-eyebrow">Department of {html.escape(department)}</div>'
        f'<div class="card-title">{title}</div>'
        f'<div class="card-sub">{subtitle}</div>',
        unsafe_allow_html=True,
    )
    return card


def page_title(title: str, subtitle: str = ""):
    st.subheader(title)
    if subtitle:
        st.markdown(f'<div class="page-sub">{subtitle}</div>', unsafe_allow_html=True)


def brand_html(department: str = "Computer Science") -> str:
    return (
        '<span class="brand-title">Attendance Scanner</span>'
        f'<span class="brand-sub">Department of {html.escape(department)}</span>'
    )
