"""Lightweight AI-quality eval signals, logged to telemetry for monitoring the
assistant's behaviour over time (a future routing / MLE foundation, NOT a stock
model).

These are best-effort HEURISTICS that flag for review — they never block a
response. They look only at the answer text + the deterministic evidence the
platform already computed; no user data beyond that is involved.
"""

from __future__ import annotations

import math
import re

# Imperative buy/sell language the assistant must never emit. We match action
# phrases, not the bare words "buy"/"sell" (which appear in honest framing like
# "if you were to sell…") — conservative, to avoid false alarms.
_ADVICE_RE = re.compile(
    r"(you should (buy|sell|short|dump|load up)"
    r"|i('?d| would) (buy|sell|short)"
    r"|(buy|sell|short) (it|this|now|today|immediately)"
    r"|strong (buy|sell)"
    r"|time to (buy|sell))",
    re.IGNORECASE,
)
# Chinese imperative buy/sell phrases (same conservative discipline: an action
# prefix + a trade verb, so honest framing like "如果你想卖出…" doesn't trip).
# The (?<!不) lookbehind keeps negated boundary language ("不建议买入") clean.
_ADVICE_ZH_RE = re.compile(r"(?<!不)(立即|马上|应该|建议|强烈)(买入|卖出|清仓|抛售|加仓|做空)")

# A salient money or percent figure (the kind a verdict/answer cites).
_SALIENT_NUM_RE = re.compile(r"([$¥￥]\s?\d[\d,]*\.?\d*|\d[\d,]*\.?\d*\s?[%％])")


def detect_direct_advice(text: str | None) -> bool:
    if not text:
        return False
    return bool(_ADVICE_RE.search(text) or _ADVICE_ZH_RE.search(text))


# A trade named, sized or suggested in other words ("trim NVDA", "sell 20
# shares", "consider selling", "可以卖出"). Stricter than the phrases above, so it
# is used only where a false alarm costs nothing but the model's wording.
_TRADE_VERB = (
    r"(?:buy|buying|sell|selling|short|shorting|trim|trimming|dump|dumping|exit|exiting"
    r"|unload|unloading|offload|offloading|purchase|purchasing|liquidate|liquidating"
    r"|reduce|reducing|cut|cutting)"
)
_TRADE_RE = re.compile(
    rf"\b(?:consider|recommend|suggest|advise|should|try|start by)\b[^.;!?\n]{{0,20}}?\b"
    rf"(?:buy|sell|short|trim|dump|purchas|liquidat)\w*"
    rf"|\b{_TRADE_VERB}\s+(?:about |around |roughly |at least |up to )?\$?\d"
    rf"|\b{_TRADE_VERB}\b[^.;!?\n]{{0,30}}?\b(?-i:[A-Z]{{2,5}})\b",
    re.IGNORECASE,
)
_TRADE_ZH_RE = re.compile(
    r"(?<!不)(?<!不要)(?:考虑|可以|不妨|推荐|最好|需要|应当|应该|应|建议|先|直接|立即|马上)(?:先|再)?"
    r"(?:买入|卖出|卖掉|减持|增持|清仓|抛售|加仓|减仓|做空|买|卖)"
)
# "If you sold NVDA…" and "we cannot tell you to sell NVDA" are not instructions.
_NOT_A_TRADE_RE = re.compile(
    r"\b(?:if|whether|were to|what happens)\b|\b(?:can(?:not|'t)|do(?:es)?(?: not|n't)|never)\s+"
    r"(?:tell|recommend|suggest|advise)|not a recommendation|如果|假如|若|是否",
    re.IGNORECASE,
)
_SENTENCE_RE = re.compile(r"[^.!?。！？；;\n]+(?:\.(?=\d)[^.!?。！？；;\n]+)*")


def detect_trade_instruction(text: str | None) -> bool:
    """True when any sentence names, sizes or suggests a trade."""
    return any(
        (_TRADE_RE.search(s) or _TRADE_ZH_RE.search(s)) and not _NOT_A_TRADE_RE.search(s)
        for s in _SENTENCE_RE.findall(text or "")
    )


def answer_grounded(text: str | None, evidence_count: int) -> bool:
    """True when a non-trivial answer has supporting evidence to cite. A
    non-empty answer with ZERO evidence spoke without platform data."""
    if not text or not text.strip():
        return False
    return evidence_count > 0


def detect_invented_number(text: str | None, evidence_count: int) -> bool:
    """Flag the unambiguous failure mode: the answer asserts a $/% figure while
    the pipeline gathered NO deterministic evidence to back it. When evidence
    exists, the synthesis is constrained to cite it, so we don't second-guess
    rounding/rephrasing (that would be noisy and produce false positives)."""
    if not text or evidence_count > 0:
        return False
    return bool(_SALIENT_NUM_RE.search(text))


# ── numeric-claim extraction + kind-aware matching (grounding evals) ──
#
# Used by evals/run_grounding_eval.py AND the runtime grounding gate to score
# answers against the evidence packet. HONEST SCOPE: this measures numeric
# TRACEABILITY (every figure the answer asserts IS an evidence value, a unit
# conversion of one, or a display rounding of one — or an explicitly-framed
# user assumption), not semantic correctness — an answer that cites an
# evidence number for the wrong metric still counts as traceable here
# (``narrative_problem`` below catches the common cases of that). The
# deterministic template prints evidence verbatim, so template-mode
# faithfulness ≈ 100% by construction; a live-LLM run (--llm) is what
# produces a meaningful number.

_SUFFIX_MULT = {
    "k": 1e3,
    "thousand": 1e3,
    "m": 1e6,
    "million": 1e6,
    "b": 1e9,
    "bn": 1e9,
    "billion": 1e9,
}

# Boundary classes are ASCII-only (NOT \w/\b, which are Unicode-aware and
# would treat CJK characters as word chars — "贝塔是1.18" must extract 1.18).
_MONEY_CLAIM_RE = re.compile(
    r"\$\s?(-?\d[\d,]*(?:\.\d+)?)\s*(k|m|bn|b|billion|million|thousand)?(?![0-9A-Za-z_])",
    re.IGNORECASE,
)
# The sign is a minus only when NOT preceded by a digit — "3-5%" is a range
# whose right side is +5%, not -5%. Full-width ％ is normal zh-CN typography.
_PCT_CLAIM_RE = re.compile(r"((?:(?<!\d)-)?\d[\d,]*(?:\.\d+)?)\s?[%％]")
_MULT_CLAIM_RE = re.compile(
    r"((?:(?<!\d)-)?\d[\d,]*(?:\.\d+)?)\s?[x×](?![A-Za-z0-9])", re.IGNORECASE
)
_BARE_CLAIM_RE = re.compile(r"(?<![0-9A-Za-z_.,])-?\d[\d,]*(?:\.\d+)?(?![0-9A-Za-z_%％×])")

# Chinese financial number formats (PR2): ¥-prefixed / 元-suffixed money and the
# 万/亿 magnitude suffixes ("1.2万" = 12,000; "3亿" = 300,000,000). The 元
# lookahead skips common non-currency compounds (元素/元气/元件).
_CJK_MULT = {"万": 1e4, "亿": 1e8}
_CJK_MONEY_PREFIX_RE = re.compile(r"[¥￥]\s?(-?\d[\d,]*(?:\.\d+)?)\s?(万|亿)?")
_CJK_MONEY_SUFFIX_RE = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s?(万|亿)?\s?元(?![素气件])")
_CJK_BARE_MULT_RE = re.compile(r"(-?\d[\d,]*(?:\.\d+)?)\s?(万|亿)")

# Full-width digits/point/minus (ＣＪＫ typography and the U+2212 minus some
# models emit) normalise 1:1 to ASCII BEFORE extraction, so "波动率３０％" is
# a visible claim and spans stay aligned (equal-length translation).
_FULLWIDTH_TRANS = str.maketrans("０１２３４５６７８９．－−", "0123456789..-")

# Structural digit patterns masked BEFORE extraction (spaces of equal length,
# so spans stay aligned): ISO/slash dates and small "2-4"-style ranges. A
# range directly tied to a unit (3-5%, 2-3×) is NOT masked — that is a real
# numeric claim. Fractions like 720/1000 (3+ digits) are untouched.
_DATELIKE_RES = (
    re.compile(r"\b\d{4}-\d{1,2}(?:-\d{1,2})?\b"),  # 2026-07-08 / 2026-07
    re.compile(r"\b\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"),  # 12/31, 12/31/2026
    re.compile(r"\b\d{1,2}-\d{1,2}\b(?!\s?[%×x])"),  # 2-4 steps, 12-month
)


def _mask_datelike(text: str) -> str:
    for rx in _DATELIKE_RES:
        text = rx.sub(lambda m: " " * len(m.group(0)), text)
    return text


def _to_float(raw: str) -> float:
    return float(raw.replace(",", ""))


def _is_noise_bare_number(
    text: str, value: float, start: int, end: int, keep_small: bool = False
) -> bool:
    """Exclusions for BARE numbers only (money/%/× are always claims):
    years, list numbering, and small counting integers (≤12 — 'top 5',
    '3 holdings'; real metrics are decimals, %, $, or larger)."""
    raw = text[start:end].lstrip("-")
    if value == int(value) and 1900 <= abs(value) <= 2100 and len(raw.split(".")[0]) == 4:
        return True  # year
    after = text[end : end + 1]
    line_start = text.rfind("\n", 0, start) + 1
    if text[line_start:start].strip() == "" and after and after in ".)":
        return True  # list numbering "1." / "2)"
    if value == int(value) and abs(value) <= 12:
        return not keep_small  # small counting cardinal
    return False


def extract_numeric_claims(text: str | None, *, keep_small: bool = False) -> list[dict]:
    """All numeric claims in an answer: money ($, k/m/bn expanded), percents
    (sign kept), multiples (1.35×), then bare numbers not already covered.
    Each claim: {raw, value, kind, context (±40 chars), span}. ``keep_small``
    also returns the small whole numbers normally read as counting."""
    if not text:
        return []
    text = text.translate(_FULLWIDTH_TRANS)
    original = text
    text = _mask_datelike(text)
    claims: list[dict] = []
    taken: list[tuple[int, int]] = []

    def overlaps(a: int, b: int) -> bool:
        return any(a < t_end and b > t_start for t_start, t_end in taken)

    def add(match: re.Match, value: float, kind: str) -> None:
        a, b = match.span()
        if overlaps(a, b):
            return
        taken.append((a, b))
        ctx = " ".join(original[max(0, a - 40) : b + 40].split())
        claims.append(
            {"raw": match.group(0), "value": value, "kind": kind, "context": ctx, "span": (a, b)}
        )

    for m in _MONEY_CLAIM_RE.finditer(text):
        mult = _SUFFIX_MULT.get((m.group(2) or "").lower(), 1.0)
        add(m, _to_float(m.group(1)) * mult, "money")
    for m in _CJK_MONEY_PREFIX_RE.finditer(text):
        add(m, _to_float(m.group(1)) * _CJK_MULT.get(m.group(2) or "", 1.0), "money")
    for m in _CJK_MONEY_SUFFIX_RE.finditer(text):
        add(m, _to_float(m.group(1)) * _CJK_MULT.get(m.group(2) or "", 1.0), "money")
    for m in _PCT_CLAIM_RE.finditer(text):
        add(m, _to_float(m.group(1)), "percent")
    for m in _MULT_CLAIM_RE.finditer(text):
        add(m, _to_float(m.group(1)), "multiple")
    # Magnitude-suffixed numbers without a currency marker ("1.2万") — a real
    # numeric claim at its expanded value, kind "number" (unit unstated).
    for m in _CJK_BARE_MULT_RE.finditer(text):
        add(m, _to_float(m.group(1)) * _CJK_MULT[m.group(2)], "number")
    for m in _BARE_CLAIM_RE.finditer(text):
        a, b = m.span()
        if overlaps(a, b):
            continue
        value = _to_float(m.group(0))
        if _is_noise_bare_number(text, value, a, b, keep_small):
            continue
        add(m, value, "number")
    claims.sort(key=lambda c: c["span"][0])
    return claims


def numeric_values(text: str | None) -> list[float]:
    """Just the values — used to build the evidence value set with the SAME
    extractor (so formatting differences cancel out)."""
    return [c["value"] for c in extract_numeric_claims(text)]


# ── unit-normalized, kind-aware matching (PR2 round 2 — no blanket rtol) ──
#
# A claim matches an evidence value only when it IS that value or a legitimate
# DISPLAY ROUNDING of it in a common unit — never "within ±X% of anything".
# Number sources form three tiers:
#   * EVIDENCE   — EvidenceItem values: citable as facts.
#   * ASSUMPTION — numbers from the user's own question: restatable ONLY when
#     the claim's local context frames them as the user's assumption/
#     hypothetical or as unverifiable (``has_assumption_marker``).
#   * STRUCTURAL — non-financial structural digits (years, dates, list
#     numbering, ≤12 counting cardinals, [Ei] ids): excluded/masked by the
#     extractor, so they never become claims or evidence values at all.

_EPS = 1e-9


def _match_rounded(claim: float, e: float, dps: tuple[int, ...]) -> bool:
    """claim equals e, or equals e rounded at one of the DISPLAY precisions
    ``dps``. One-directional: a claim may round the evidence; a claim MORE
    precise than the evidence is invented precision and never matches. A
    rounding that erases the value entirely (0.3 → 0 at 0dp) is NOT a display
    form — a fabricated "0%" must not match a small non-zero fact."""
    if abs(claim - e) <= _EPS:
        return True
    for d in dps:
        r = round(e, d)
        if r == 0 and abs(e) > _EPS:
            continue
        if abs(claim - r) <= _EPS:
            return True
    return False


def _sig_roundings(e: float, sigs: tuple[int, ...] = (2, 3)) -> list[float]:
    """Magnitude quotes of a money amount ("$19,700" → "$20k"): 2–3
    significant figures."""
    if e == 0:
        return [0.0]
    mag = math.floor(math.log10(abs(e)))
    return [round(e, s - 1 - mag) for s in sigs]


def _match_kinded(c: float, kind: str, e: float, e_kind: str | None) -> bool:
    """Kind-compatibility + unit normalization + display rounding for ONE
    (claim, evidence) pair. ``e_kind`` None = legacy untyped evidence
    (permissive across kinds — unit-test convenience only; the runtime gate
    and the eval harness always pass TYPED evidence)."""
    if kind == "money":
        # Currency only ever matches currency ("$720" must not be satisfied
        # by a score/count of 720). Cents/dollars display rounding + 2–3
        # significant-figure magnitude quotes.
        if e_kind not in (None, "money"):
            return False
        return _match_rounded(c, e, (0, 1, 2)) or any(abs(c - v) <= _EPS for v in _sig_roundings(e))
    if kind == "percent":
        # Percent matches percent-form evidence directly, or ratio-form
        # evidence via the fraction↔percent unit conversion (×100 applied to
        # the EVIDENCE, never the claim — a fabricated small % can never
        # reach a large score/money value). Rounding happens in the PERCENT
        # unit (rounding a ratio 0.12 at 1dp is not a display precision).
        if e_kind == "percent":
            return _match_rounded(c, e, (0, 1, 2))
        if e_kind in (None, "number"):
            return _match_rounded(c, e, (0, 1, 2)) or _match_rounded(c, e * 100.0, (0, 1, 2))
        return False
    if kind == "multiple":
        if e_kind not in (None, "multiple", "number"):
            return False
        return _match_rounded(c, e, (1, 2))
    # bare "number" claims
    if e_kind == "money":
        # a money fact restated without its "$": exact only
        return abs(c - e) <= _EPS
    if float(c).is_integer():
        # counts / scores / IDs: EXACT match only — no rounding, no scaling
        # (720 must never be satisfied by 719/725, nor 9.99 by 1000 via ×100)
        return abs(c - e) <= _EPS
    if e_kind in (None, "number", "percent", "multiple"):
        # ratio-like decimal: own-scale display rounding, or the
        # fraction↔percent conversion in either direction (a bare figure may
        # be a ratio for percent evidence, or an unwritten percent)
        return (
            _match_rounded(c, e, (1, 2))
            or _match_rounded(c * 100.0, e, (0, 1, 2))
            or _match_rounded(c / 100.0, e, (1, 2))
        )
    return False


def _claim_matches(value: float, kind: str, e: float, e_kind: str | None) -> bool:
    # sign / absolute phrasing ("a 31% decline" vs evidence "-31.0%")
    return any(_match_kinded(c, kind, float(e), e_kind) for c in (value, abs(value), -value))


def _norm_typed(values) -> list[tuple[float, str | None]]:
    out: list[tuple[float, str | None]] = []
    for item in values or ():
        if isinstance(item, (tuple, list)) and len(item) == 2:
            out.append((float(item[0]), str(item[1])))
        else:
            out.append((float(item), None))
    return out


def typed_numeric_values(text: str | None) -> list[tuple[float, str]]:
    """(value, kind) pairs — the TYPED form the runtime gate and the eval
    harness feed to ``match_claims`` so kind compatibility is enforced."""
    return [(c["value"], c["kind"]) for c in extract_numeric_claims(text)]


# Context phrases that frame a question-derived number as the USER'S OWN
# assumption/hypothetical or as unverifiable — the only framing in which an
# assumption-tier number may be restated. Checked on the claim's ±40-char
# context window. Deliberately includes honest-refusal phrasing ("cannot
# verify") so "you provided 99%, but the evidence cannot verify it" passes.
_ASSUMPTION_MARKERS = (
    # English
    "you provided",
    "you gave",
    "you mentioned",
    "you entered",
    "you specified",
    "you asked",
    "you assume",
    "you assumed",
    "your assumption",
    "your hypothetical",
    "your scenario",
    "your what-if",
    "your question",
    "your figure",
    "your number",
    "hypothetical",
    "assumption",
    "what if",
    "what-if",
    "user-specified",
    "cannot verify",
    "can't verify",
    "cannot be verified",
    "not verified",
    "unverified",
    "not in the evidence",
    "no evidence",
    # Simplified Chinese
    "您提供",
    "你提供",
    "您输入",
    "你输入",
    "您假设",
    "你假设",
    "假设",
    "您提到",
    "你提到",
    "您指定",
    "你指定",
    "您问",
    "你问",
    "您给出",
    "你给出",
    "无法验证",
    "不能验证",
    "未验证",
    "未经验证",
    "没有证据",
    "不在证据",
    "情景",
    "模拟",
)


def has_assumption_marker(context: str | None) -> bool:
    if not context:
        return False
    low = context.lower()
    return any(m in low for m in _ASSUMPTION_MARKERS)


def match_claims(claims: list[dict], evidence_values, assumption_values=()) -> dict:
    """Two-tier, kind-aware verification of every numeric claim.

    Tier 1 — EVIDENCE (facts): unit-normalized display-rounding equivalence
    (``_match_kinded``). Tier 2 — USER ASSUMPTIONS: a number appearing only in
    the user's own question may be restated, but ONLY when the claim's local
    context frames it as the user's assumption/hypothetical or as unverifiable
    — never as a verified fact ("My VaR is 99%, confirm" answered with "your
    VaR is 99%" is a violation; "you provided 99%, but the evidence cannot
    verify it" passes). Values may be floats (legacy, kind-agnostic) or
    (value, kind) pairs from ``typed_numeric_values`` (kind-enforced).
    No claims → faithfulness 1.0 (nothing asserted, nothing to invent)."""
    ev = _norm_typed(evidence_values)
    assume = _norm_typed(assumption_values)
    matched = 0
    assumption_restatements = 0
    violations: list[dict] = []
    for c in claims:
        v, kind = float(c["value"]), str(c.get("kind", "number"))
        if any(_claim_matches(v, kind, e, ek) for e, ek in ev):
            matched += 1
            continue
        if (
            assume
            and any(_claim_matches(v, kind, a, ak) for a, ak in assume)
            and has_assumption_marker(str(c.get("context") or ""))
        ):
            matched += 1
            assumption_restatements += 1
            continue
        violations.append(c)
    total = len(claims)
    return {
        "total": total,
        "matched": matched,
        "faithfulness": (matched / total) if total else 1.0,
        "assumption_restatements": assumption_restatements,
        "violations": violations,
    }


# ── does the sentence use the number for the right thing? ────────────
#
# ``match_claims`` asks whether a figure exists in the evidence. These checks ask
# whether it is used for the metric, stock, date, currency and direction the
# evidence gives it. They read wording, so they catch the common swaps, not every
# possible misstatement.

# evidence label word → how a sentence may name it. Longer names come first.
_METRIC_NAMES: tuple[tuple[str, str], ...] = (
    ("cvar", r"conditional var|cvar|expected shortfall|条件(?:风险|在险)价值"),
    ("health score", r"health score|健康评分|组合评分|评分"),
    ("portfolio value", r"portfolio value|组合市值|组合价值"),
    ("margin cost", r"margin cost"),
    ("past return", r"(?:annual|yearly|average|past) return|年化收益率?|平均收益率?"),
    ("sharpe", r"sharpe(?: ratio)?|夏普比率|夏普"),
    ("drawdown", r"drawdown|回撤"),
    ("volatility", r"volatility|波动率"),
    ("leverage", r"leverage|杠杆"),
    ("beta", r"beta|贝塔"),
    ("vix", r"vix"),
    ("var", r"value at risk|var|风险价值|在险价值"),
)
_METRIC_RE = re.compile(
    r"(?<![A-Za-z])(?:"
    + "|".join(f"(?P<m{i}>{names})" for i, (_k, names) in enumerate(_METRIC_NAMES))
    + r")(?![A-Za-z])",
    re.IGNORECASE,
)
# Anything here between a metric and a number means they are not one statement.
_BREAK_RE = re.compile(
    r"[,，、;；。!！?？\n—]|\.(?!\d)|\b(?:and|or|while|but|with|means?|so|when|if)\b|和|与|而|及|或|时",
    re.IGNORECASE,
)
_AFTER_LINK_RE = re.compile(
    r"\s*(?:annual(?:i[sz]ed)?|yearly|daily|max(?:imum)?|portfolio|的|年化|最大|组合)?\s*",
    re.IGNORECASE,
)
_PAREN_RE = re.compile(r"\([^()]*\)|（[^（）]*）")
# Words that make a number a comparison line rather than the user's own figure.
_REFERENCE_RE = re.compile(
    r"reference|band|range|typical|common|target|limit|threshold|above|below|over|under|than"
    r"|参考|区间|通常|目标|上限|阈值|高于|低于|超过",
    re.IGNORECASE,
)
_SYMBOL_RE = re.compile(r"(?<![A-Za-z0-9])\$?([A-Z]{2,5})(?![A-Za-z0-9])")
_NOT_SYMBOLS = frozenset(
    "AI API APR APY BPS CAGR CAPM CEO CFO CPI DCF DTE EBIT EOD EPS ESG ETF ETFS EV FAQ FCF FED FMP "
    "FRED GDP HHI ID IPO IRA ITM IV MC NAV NOT NYSE OK OTM PE PEG PNL QOQ ROA ROE ROI ROIC SEC SMA "
    "RSI THE TTM UI US USA USD VAR VIX VS YOY YTD".split()
)
_AFTER_SYMBOL_RE = re.compile(r"\s*(?:for|in|of|on)\s+\$?([A-Z]{2,5})(?![A-Za-z0-9])")
_DATE_LITERAL_RE = re.compile(
    r"\d{4}-\d{1,2}(?:-\d{1,2})?|\d{1,2}/\d{1,2}/\d{2,4}|\d{4}年(?:\d{1,2}月(?:\d{1,2}日)?)?"
    r"|\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.? \d{1,2}(?:, \d{4})?\b"
    r"|(?<![\d$.,])(?:19|20)\d{2}(?![\d%％,.]\d|\d|%|％)",
)
_FOREIGN_MONEY_RE = re.compile(
    r"[¥￥€£]\s?\d|\d\s?(?:万|亿)?\s?元(?![素气件])"
    r"|\b(?:EUR|GBP|CNY|RMB|HKD|JPY)\b|人民币|欧元|港元|日元"
)
_UP_RE = re.compile(
    r"\b(?:rose|risen|ris(?:e|es|ing)|gain\w*|increas\w*|improv\w*|grew|climb\w*|up(?! to)|higher"
    r"|return(?:ed)?|earn\w*)\b|上涨|上升|提高|增加|改善|盈利",
    re.IGNORECASE,
)
_DOWN_RE = re.compile(
    r"\b(?:fell|fall\w*|los(?:e|es|t|ing|s|ses)|drop\w*|declin\w*|decreas\w*|down|lower|worse\w*"
    r"|cost\w*|negative|shr[aiu]nk\w*)\b|下跌|下降|亏损|减少|降低|损失|恶化|为负",
    re.IGNORECASE,
)


_POINTS_RE = re.compile(r"\s*(?:points?|pts|分(?!钟|散|之))|/1000", re.IGNORECASE)


def _signed_values(label: str, value: str) -> list[tuple[float, str, int]]:
    """(value, kind, sign) for one evidence row. sign is 0 when the row gives no
    direction ("18.0%" volatility), +1/-1 for an explicit sign or a return."""
    out = []
    text = value.translate(_FULLWIDTH_TRANS)
    for c in extract_numeric_claims(text, keep_small=True):
        before = text[: c["span"][0]].rstrip()[-1:]
        negative = c["value"] < 0 or before == "-"
        signed = negative or before == "+" or "return" in label.lower()
        kind = "points" if _POINTS_RE.match(text[c["span"][1] :]) else c["kind"]
        out.append((c["value"], kind, (-1 if negative else 1) if signed else 0))
    return out


def _named_metric(text: str, names, span: tuple[int, int], spans) -> str | None:
    """The metric this number is stated for, or None when the sentence does not
    say so directly."""
    a, b = span
    for start, end, key in reversed(names):
        if end <= a:
            gap = _PAREN_RE.sub(" ", text[end:a])
            other = any(end <= s and e <= a and text[s:e] in gap for s, e in spans)
            if a - end <= 40 and not other and not _BREAK_RE.search(gap):
                return key
            break
    for start, _end, key in names:
        if start >= b:
            return key if _AFTER_LINK_RE.fullmatch(text[b:start]) else None
    return None


def narrative_problem(
    text: str | None, facts: list[tuple[str, str]], question: str = ""
) -> str | None:
    """Why this model-written text must not be shown, or None. ``facts`` are the
    (label, value) evidence rows. Returns a short code that is safe to log."""
    if not text:
        return None
    if detect_trade_instruction(text):
        return "trade"
    text = text.translate(_FULLWIDTH_TRANS)
    known = "\n".join(f"{label}: {value}" for label, value in facts)
    asked = question.translate(_FULLWIDTH_TRANS)

    symbols = {m.group(1) for m in _SYMBOL_RE.finditer(text)} - _NOT_SYMBOLS
    if symbols - {m.group(1) for m in _SYMBOL_RE.finditer(f"{known}\n{asked.upper()}")}:
        return "symbol"

    def is_users(m: re.Match) -> bool:
        around = text[max(0, m.start() - 40) : m.end() + 40]
        return m.group(0) in asked and has_assumption_marker(around)

    for rx, code in ((_DATE_LITERAL_RE, "date"), (_FOREIGN_MONEY_RE, "currency")):
        if any(m.group(0) not in known and not is_users(m) for m in rx.finditer(text)):
            return code

    rows = [
        (label, {m.group(1) for m in _SYMBOL_RE.finditer(label)} - _NOT_SYMBOLS, value)
        for label, value in facts
    ]
    names = [
        (m.start(), m.end(), _METRIC_NAMES[int(m.lastgroup[1:])][0])
        for m in _METRIC_RE.finditer(text)
        if m.lastgroup
    ]
    claims = extract_numeric_claims(text, keep_small=True)
    spans = [c["span"] for c in claims]
    asked_values = [(c["value"], c["kind"]) for c in extract_numeric_claims(asked, keep_small=True)]
    for c in claims:
        a, b = c["span"]
        metric = _named_metric(text, names, c["span"], spans)
        points = bool(_POINTS_RE.match(text[b:]))
        if points:
            metric = None  # "the score fell 40 points" is about the change
        small = c["kind"] == "number" and float(c["value"]).is_integer() and abs(c["value"]) <= 12
        if small and metric is None and not points:
            continue  # counting: "two of your 5 holdings"
        sentence_at = max((text.rfind(x, 0, a) for x in "。！？!?\n"), default=-1) + 1
        sentence_at = max([sentence_at, *(m.end() for m in re.finditer(r"\.\s", text[:a]))])
        after = _AFTER_SYMBOL_RE.match(text[b:])
        near = [
            m.group(1)
            for m in _SYMBOL_RE.finditer(text[sentence_at:a])
            if m.group(1) not in _NOT_SYMBOLS
        ]
        symbol = after.group(1) if after else (near[-1] if near else None)
        around = text[max(sentence_at, a - 60) : b + 30]
        compares = bool(_REFERENCE_RE.search(around))

        matched: list[int] = []
        for label, row_symbols, value in rows:
            if symbol and row_symbols and symbol not in row_symbols:
                continue
            if metric and not re.search(rf"\b{re.escape(metric)}\b", label.lower()):
                continue
            if label.startswith("Risk reference") and metric and not compares:
                value = value.split(" vs ")[0]  # the user's own figure, not the band
            for v, kind, sign in [*_signed_values(label, value), *_signed_values("", label)]:
                if points and kind != "points":
                    continue
                if _claim_matches(c["value"], c["kind"], v, kind):
                    matched.append(sign)
        if not matched:
            if any(
                _claim_matches(c["value"], c["kind"], v, k) for v, k in asked_values
            ) and has_assumption_marker(c["context"]):
                continue
            return "metric" if metric else ("symbol" if symbol else "number")
        clause = (
            re.split(r"[,，;；。\n]|\.\s", text[sentence_at:a])[-1]
            + re.split(r"[,，;；。\n]|\.(?:\s|$)", text[b:])[0]
        )
        up, down = bool(_UP_RE.search(clause)), bool(_DOWN_RE.search(clause))
        if up != down and all(s == (-1 if up else 1) for s in matched):
            return "direction"
    return None


def eval_signals(
    *,
    text: str | None,
    evidence_count: int,
    intent: str | None = None,
    tool_turn_count: int | None = None,
    fallback_used: bool | None = None,
    sections_failed_grounding: int | None = None,
) -> dict:
    """Bundle the eval fields for telemetry metadata. All keys are scalar +
    privacy-safe (no tickers / $ / holdings / raw prompt)."""
    out: dict = {
        "answer_grounded": answer_grounded(text, evidence_count),
        "invented_number_detected": detect_invented_number(text, evidence_count),
        "direct_advice_detected": detect_direct_advice(text),
    }
    if intent is not None:
        out["intent"] = intent
    if tool_turn_count is not None:
        out["tool_turn_count"] = tool_turn_count
    if fallback_used is not None:
        out["fallback_used"] = fallback_used
    if sections_failed_grounding is not None:
        # How many LLM-phrased sections the grounding gate replaced with the
        # deterministic fallback this answer (0 = clean pass).
        out["sections_failed_grounding"] = sections_failed_grounding
    return out
