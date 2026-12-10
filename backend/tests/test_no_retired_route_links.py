"""Server-emitted links (Copilot insights, emails) must not point at pages
that now only redirect. /score redirects too, for anyone signed in, and every
server-emitted link is for a signed-in user. The frontend has the matching check for its own code.
"""

import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "app"
# href="/risk", href="{site}/quant", href='/scenarios?x' ... but not
# /risk-today, /api/v1/risk/..., or /portfolios/<id>/risk.
RETIRED_LINK = re.compile(
    r"""href\s*=\s*["'](?:\{site\})?/(risk|scenarios|quant|score)(?=["'?#/])"""
)


def test_pattern_matches_links_and_only_links():
    for hit in [
        'href="/risk"',
        'href="{site}/risk"',
        "href='/quant?x=1'",
        'href="/score"',
        'href = "/scenarios/"',
    ]:
        assert RETIRED_LINK.search(hit), hit
    for miss in [
        'href="/risk-today"',
        'href="{site}/analyze?view=drivers"',
        '"/api/v1/risk/scenarios"',
    ]:
        assert not RETIRED_LINK.search(miss), miss


def test_no_server_emitted_link_targets_a_retired_page():
    offenders = [
        f"{path.relative_to(APP)}:{n}"
        for path in sorted(APP.rglob("*.py"))
        for n, line in enumerate(path.read_text().splitlines(), 1)
        if RETIRED_LINK.search(line)
    ]
    assert offenders == []
