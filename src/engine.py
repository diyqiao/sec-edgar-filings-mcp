from __future__ import annotations

import gzip
import json
import os
import re
import time
import urllib.request
import zlib
from datetime import date, datetime, timezone
from typing import Any

UA = "QuantEdgeLab Research support@fundingedgetools.com"
SEC_TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SEC_SUBMISSIONS_TMPL = "https://data.sec.gov/submissions/CIK{cik}.json"
SEC_COMPANYFACTS_TMPL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"

TICKER_CACHE_TTL_SEC = 3600.0
_TICKER_CACHE: dict[str, Any] = {"ts": 0.0, "rows": []}

ANNUAL_FORMS = frozenset({"10-K", "10-K/A", "20-F", "20-F/A", "40-F", "40-F/A"})
QUARTERLY_FORMS = frozenset({"10-Q", "10-Q/A"})

METRIC_TAG_MAP: dict[str, tuple[tuple[str, ...], str, bool]] = {
    "revenue": (
        (
            "RevenueFromContractWithCustomerExcludingAssessedTax",
            "Revenues",
            "SalesRevenueNet",
            "RevenueFromContractWithCustomerIncludingAssessedTax",
        ),
        "USD",
        True,
    ),
    "net_income": (("NetIncomeLoss", "ProfitLoss"), "USD", True),
    "operating_income": (("OperatingIncomeLoss",), "USD", True),
    "assets": (("Assets",), "USD", False),
    "liabilities": (("Liabilities",), "USD", False),
    "stockholders_equity": (
        (
            "StockholdersEquity",
            "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest",
        ),
        "USD",
        False,
    ),
    "cash_and_equivalents": (
        (
            "CashAndCashEquivalentsAtCarryingValue",
            "CashCashEquivalentsRestrictedCashAndRestrictedCashEquivalents",
        ),
        "USD",
        False,
    ),
    "eps_diluted": (("EarningsPerShareDiluted",), "USD/shares", True),
    "operating_cash_flow": (
        ("NetCashProvidedByUsedInOperatingActivities",),
        "USD",
        True,
    ),
    "long_term_debt": (
        (
            "LongTermDebtNoncurrent",
            "LongTermDebt",
            "LongTermDebtAndCapitalLeaseObligations",
        ),
        "USD",
        False,
    ),
}


def _resolve_proxy(explicit_proxy: str | None = None) -> str | None:
    px = explicit_proxy
    if px is None:
        px = os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or os.environ.get("http_proxy") or ""
    px = (px or "").strip()
    if ":7907" in px:
        raise ValueError("Refusing to route SEC EDGAR traffic through :7907")
    return px or None


def _decode_body(raw: bytes, content_encoding: str) -> bytes:
    enc = (content_encoding or "").lower()
    if "gzip" in enc or raw[:2] == b"\x1f\x8b":
        return gzip.decompress(raw)
    if "deflate" in enc:
        try:
            return zlib.decompress(raw)
        except zlib.error:
            return zlib.decompress(raw, -zlib.MAX_WBITS)
    return raw


def _http_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    proxy: str | None = None,
    timeout: float = 20.0,
) -> Any:
    px = _resolve_proxy(proxy)
    handler = urllib.request.ProxyHandler({"http": px, "https": px}) if px else urllib.request.ProxyHandler({})
    opener = urllib.request.build_opener(handler)
    hdrs = {
        "User-Agent": UA,
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
    }
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs, method="GET")
    with opener.open(req, timeout=timeout) as resp:
        raw = _decode_body(resp.read(), resp.headers.get("Content-Encoding", ""))
    return json.loads(raw.decode("utf-8", errors="replace"))


def _pad_cik(raw_cik: str | int) -> str:
    digits = re.sub(r"\D+", "", str(raw_cik or ""))
    if not digits:
        raise ValueError(f"Invalid CIK: {raw_cik!r}")
    if len(digits) > 10:
        raise ValueError(f"CIK exceeds 10 digits: {raw_cik!r}")
    return digits.zfill(10)


def _load_ticker_directory(proxy: str | None = None, *, force_refresh: bool = False) -> list[dict[str, str]]:
    now = time.time()
    if not force_refresh and _TICKER_CACHE["rows"] and (now - _TICKER_CACHE["ts"]) < TICKER_CACHE_TTL_SEC:
        return _TICKER_CACHE["rows"]
    payload = _http_json(SEC_TICKERS_URL, proxy=proxy, timeout=20.0)
    rows: list[dict[str, str]] = []
    items = payload.values() if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
    for rec in items:
        if not isinstance(rec, dict):
            continue
        cik_raw = rec.get("cik_str")
        ticker = str(rec.get("ticker") or "").strip().upper()
        title = str(rec.get("title") or "").strip()
        if cik_raw is None or not ticker:
            continue
        rows.append({"cik": str(cik_raw).zfill(10), "ticker": ticker, "title": title})
    _TICKER_CACHE["ts"] = now
    _TICKER_CACHE["rows"] = rows
    return rows


def search_sec_company(
    *,
    query: str,
    max_results: int = 10,
    proxy: str | None = None,
) -> dict[str, Any]:
    q = str(query or "").strip()
    if not q:
        raise ValueError("query is required")
    max_n = max(1, min(100, int(max_results)))
    q_up = q.upper()
    q_digits = re.sub(r"\D+", "", q) if re.fullmatch(r"[\d\s\-]+", q) else ""
    q_cik = q_digits.zfill(10) if q_digits and len(q_digits) <= 10 else ""
    rows = _load_ticker_directory(proxy=proxy)

    scored: list[tuple[int, int, dict[str, str]]] = []
    for r in rows:
        tkr = r["ticker"]
        ttl = r["title"].upper()
        cik = r["cik"]
        rank = 99
        if q_cik and cik == q_cik:
            rank = 0
        elif tkr == q_up:
            rank = 0
        elif tkr.startswith(q_up):
            rank = 1
        elif ttl.startswith(q_up):
            rank = 2
        elif q_up in tkr:
            rank = 3
        elif q_up in ttl:
            rank = 4
        if rank < 99:
            scored.append((rank, len(tkr), r))
    scored.sort(key=lambda item: (item[0], item[1], item[2]["ticker"]))
    matches = [item[2] for item in scored[:max_n]]
    return {
        "ok": True,
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "query": q,
        "directory_size": len(rows),
        "matched_count": len(scored),
        "matches": matches,
    }


def _resolve_cik(ticker_or_cik: str, proxy: str | None = None) -> tuple[str, str | None]:
    raw = str(ticker_or_cik or "").strip()
    if not raw:
        raise ValueError("tickerOrCik is required")
    cleaned = raw.upper().removeprefix("CIK").strip()
    if re.fullmatch(r"\d{1,10}", cleaned):
        return _pad_cik(cleaned), None
    rows = _load_ticker_directory(proxy=proxy)
    for r in rows:
        if r["ticker"] == cleaned:
            return r["cik"], r["ticker"]
    for r in rows:
        if cleaned in r["title"].upper():
            return r["cik"], r["ticker"]
    raise ValueError(f"Company ticker or CIK not found: {raw}")


def _build_archive_url(cik: str, accession_number: str, primary_document: str) -> str:
    if not accession_number or not primary_document:
        return ""
    int_cik = str(int(cik))
    acc_nodash = accession_number.replace("-", "")
    return f"https://www.sec.gov/Archives/edgar/data/{int_cik}/{acc_nodash}/{primary_document}"


def get_sec_filings(
    *,
    ticker_or_cik: str,
    forms: list[str] | None = None,
    max_results: int = 15,
    include_items: bool = True,
    proxy: str | None = None,
) -> dict[str, Any]:
    max_n = max(1, min(100, int(max_results)))
    cik, resolved_ticker = _resolve_cik(ticker_or_cik, proxy=proxy)
    sub = _http_json(SEC_SUBMISSIONS_TMPL.format(cik=cik), proxy=proxy, timeout=20.0)
    form_filter = {str(f).strip().upper() for f in (forms or []) if str(f).strip()}
    recent = ((sub.get("filings") or {}).get("recent") or {}) if isinstance(sub, dict) else {}

    form_list = recent.get("form") or []
    acc_list = recent.get("accessionNumber") or []
    fdate_list = recent.get("filingDate") or []
    rdate_list = recent.get("reportDate") or []
    doc_list = recent.get("primaryDocument") or []
    desc_list = recent.get("primaryDocDescription") or []
    items_list = recent.get("items") or []
    accept_list = recent.get("acceptanceDateTime") or []

    filings: list[dict[str, Any]] = []
    n_total = len(form_list)
    for i in range(n_total):
        form = str(form_list[i] or "").strip().upper()
        if form_filter and form not in form_filter:
            continue
        acc = str(acc_list[i] if i < len(acc_list) else "")
        pdoc = str(doc_list[i] if i < len(doc_list) else "")
        rec: dict[str, Any] = {
            "form": form,
            "filing_date": str(fdate_list[i] if i < len(fdate_list) else ""),
            "report_date": str(rdate_list[i] if i < len(rdate_list) else ""),
            "acceptance_datetime": str(accept_list[i] if i < len(accept_list) else ""),
            "accession_number": acc,
            "primary_document": pdoc,
            "description": str(desc_list[i] if i < len(desc_list) else ""),
            "filing_url": _build_archive_url(cik, acc, pdoc),
        }
        if include_items:
            raw_items = items_list[i] if i < len(items_list) else []
            rec["items"] = raw_items if isinstance(raw_items, list) else ([raw_items] if raw_items else [])
        filings.append(rec)
        if len(filings) >= max_n:
            break

    tickers = sub.get("tickers") if isinstance(sub.get("tickers"), list) else []
    return {
        "ok": True,
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "cik": cik,
        "ticker": resolved_ticker or (str(tickers[0]) if tickers else ""),
        "tickers": [str(t) for t in tickers],
        "company_name": str(sub.get("name") or ""),
        "sic": str(sub.get("sic") or ""),
        "sic_description": str(sub.get("sicDescription") or ""),
        "exchange": (sub.get("exchanges") or [""])[0] if isinstance(sub.get("exchanges"), list) and sub.get("exchanges") else "",
        "fiscal_year_end": str(sub.get("fiscalYearEnd") or ""),
        "forms_filter": sorted(form_filter),
        "returned_count": len(filings),
        "filings": filings,
    }


def _duration_days(entry: dict[str, Any]) -> int | None:
    s = str(entry.get("start") or "")
    e = str(entry.get("end") or "")
    if not s or not e:
        return None
    try:
        return (date.fromisoformat(e) - date.fromisoformat(s)).days
    except ValueError:
        return None


def _matches_period(entry: dict[str, Any], period: str, is_flow: bool) -> bool:
    form = str(entry.get("form") or "").upper()
    dur = _duration_days(entry)
    if period == "annual":
        if form not in ANNUAL_FORMS:
            return False
        if is_flow and dur is not None:
            return 300 <= dur <= 400
        return True
    if period == "quarterly":
        if form not in QUARTERLY_FORMS:
            return False
        if is_flow and dur is not None:
            return 70 <= dur <= 120
        return True
    return form in ANNUAL_FORMS or form in QUARTERLY_FORMS


def _extract_metric_series(
    us_gaap: dict[str, Any],
    candidate_tags: tuple[str, ...],
    unit_key: str,
    is_flow: bool,
    period: str,
) -> dict[str, Any] | None:
    best_by_end: dict[str, dict[str, Any]] = {}
    for tag in candidate_tags:
        node = us_gaap.get(tag)
        if not isinstance(node, dict):
            continue
        units = node.get("units") or {}
        entries = units.get(unit_key) or []
        for ent in entries:
            if not isinstance(ent, dict) or ent.get("val") is None:
                continue
            if not _matches_period(ent, period, is_flow):
                continue
            end = str(ent.get("end") or "")
            if not end:
                continue
            filed = str(ent.get("filed") or "")
            cur = best_by_end.get(end)
            # Prefer most recently filed value for a given period end; break ties by tag priority
            cand = {
                "tag": tag,
                "unit": unit_key,
                "val": ent.get("val"),
                "start": str(ent.get("start") or ""),
                "end": end,
                "fy": ent.get("fy"),
                "fp": str(ent.get("fp") or ""),
                "form": str(ent.get("form") or ""),
                "filed": filed,
            }
            if cur is None or filed > cur["filed"]:
                best_by_end[end] = cand
    if not best_by_end:
        return None
    ordered = [best_by_end[k] for k in sorted(best_by_end.keys(), reverse=True)]
    latest = ordered[0]
    prior = ordered[1] if len(ordered) > 1 else None
    yoy_pct: float | None = None
    if prior is not None:
        try:
            lv = float(latest["val"])
            pv = float(prior["val"])
            if abs(pv) > 1e-9:
                yoy_pct = round(((lv - pv) / abs(pv)) * 100.0, 2)
        except (TypeError, ValueError):
            yoy_pct = None
    return {
        "latest": latest,
        "prior": prior,
        "yoy_pct": yoy_pct,
        "history_points": len(ordered),
    }


def _safe_ratio_pct(num: dict[str, Any] | None, den: dict[str, Any] | None) -> float | None:
    if not num or not den:
        return None
    try:
        n = float(num["latest"]["val"])
        d = float(den["latest"]["val"])
        if abs(d) < 1e-9:
            return None
        return round((n / d) * 100.0, 2)
    except (TypeError, ValueError, KeyError):
        return None


def get_company_xbrl_metrics(
    *,
    ticker_or_cik: str,
    metrics: list[str] | None = None,
    period: str = "annual",
    proxy: str | None = None,
) -> dict[str, Any]:
    per = str(period or "annual").strip().lower()
    if per not in ("annual", "quarterly", "all"):
        raise ValueError("period must be annual, quarterly, or all")
    cik, resolved_ticker = _resolve_cik(ticker_or_cik, proxy=proxy)
    facts_payload = _http_json(SEC_COMPANYFACTS_TMPL.format(cik=cik), proxy=proxy, timeout=25.0)
    us_gaap = ((facts_payload.get("facts") or {}).get("us-gaap") or {}) if isinstance(facts_payload, dict) else {}

    req_metrics = [str(m).strip().lower() for m in (metrics or []) if str(m).strip()]
    if req_metrics:
        unknown = [m for m in req_metrics if m not in METRIC_TAG_MAP]
        if unknown:
            raise ValueError(f"Unsupported metrics: {unknown}. Allowed: {sorted(METRIC_TAG_MAP.keys())}")
        keys = req_metrics
    else:
        keys = list(METRIC_TAG_MAP.keys())

    extracted: dict[str, dict[str, Any]] = {}
    for key in keys:
        tags, unit, is_flow = METRIC_TAG_MAP[key]
        res = _extract_metric_series(us_gaap, tags, unit, is_flow, per)
        if res is not None:
            extracted[key] = res

    ratios: dict[str, float | None] = {}
    if "revenue" in extracted and "net_income" in extracted:
        ratios["net_margin_pct"] = _safe_ratio_pct(extracted["net_income"], extracted["revenue"])
    if "revenue" in extracted and "operating_income" in extracted:
        ratios["operating_margin_pct"] = _safe_ratio_pct(extracted["operating_income"], extracted["revenue"])
    if "stockholders_equity" in extracted and "net_income" in extracted:
        ratios["roe_pct"] = _safe_ratio_pct(extracted["net_income"], extracted["stockholders_equity"])
    if "stockholders_equity" in extracted and "long_term_debt" in extracted:
        de = _safe_ratio_pct(extracted["long_term_debt"], extracted["stockholders_equity"])
        ratios["debt_to_equity_ratio"] = round(de / 100.0, 3) if de is not None else None

    return {
        "ok": True,
        "ts_utc": datetime.now(timezone.utc).isoformat(),
        "cik": cik,
        "ticker": resolved_ticker or "",
        "entity_name": str(facts_payload.get("entityName") or ""),
        "period": per,
        "metrics_found": sorted(extracted.keys()),
        "metrics": extracted,
        "ratios": ratios,
    }
