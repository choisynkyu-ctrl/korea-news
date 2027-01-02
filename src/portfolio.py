"""연금 포트폴리오: 전날 종가로 A안 비중을 계산해 공개용(비중 %만) 대시보드와 비공개 카톡용 매수 수량을 만든다.

보유 수량·평단·예수금은 저장소(공개)에 두지 않는다. PC의 portfolio.xlsx 를 base64 로 바꿔
GitHub Secret PORTFOLIO_XLSX_B64 에 올려 두고(주식(연금)\\upload_github.bat), 실행할 때만 임시 폴더에 풀어 쓴다.

공개 파일(docs/portfolio/)에는 금액·수량을 쓰지 않는다: 비중(%), 수익률(%), 목표 대비 %p 만.
매수 수량(비공개)은 RUNNER_TEMP 의 portfolio_private.json 에만 쓰고 카톡으로만 보낸다.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import tempfile
from datetime import date, datetime
from pathlib import Path

from .config import DOCS, KR_CLOSE_SETTLED, KST

ROOT = Path(__file__).resolve().parent.parent
PENSION = ROOT / "pension"
OUT_DIR = DOCS / "portfolio"
TEMPLATE = ROOT / "src" / "portfolio_page.html"

# A안 가계 목표 (위험 70 = S&P500 41 + 미국배당 12 + 국내고배당 13 + 리츠 4 / 안전 30 = 국고채 25 + 금 5)
SECTORS = [  # (섹터, 위험 여부, A안 목표 %, 종목코드)
    ("미국 대형주", True, 41, "360750"),
    ("미국 배당주", True, 12, "458730"),
    ("국내 고배당주", True, 13, "161510"),
    ("리츠·인프라", True, 4, "329200"),
    ("국내 채권", False, 25, "365780"),
    ("금", False, 5, "411060"),
]
CASH = "대기현금"
CODE2SEC = {c: s for s, _, _, c in SECTORS}
SHORT_ACCT = {"연금저축①(회사)": "연금저축①"}


def private_path() -> Path:
    return Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "portfolio_private.json"


def _xlsx_path() -> Path:
    b64 = os.environ.get("PORTFOLIO_XLSX_B64", "").strip()
    if b64:
        p = Path(tempfile.mkdtemp()) / "portfolio.xlsx"
        p.write_bytes(base64.b64decode(b64))
        return p
    local = os.environ.get("PORTFOLIO_XLSX")  # 로컬 시험용
    if local and Path(local).exists():
        return Path(local)
    raise SystemExit("PORTFOLIO_XLSX_B64 Secret이 없습니다. PC에서 주식(연금)\\upload_github.bat 을 먼저 실행하세요.")


def _r1(v: float) -> float:
    return round(v * 10) / 10


def _is_kr(ticker: str) -> bool:
    return ticker.endswith((".KS", ".KQ")) or ticker in ("^KS11", "^KQ11")


def _drop_intraday(md, now: datetime | None = None) -> None:
    """국내 장중(15:40 KST 전)에 실행되면 국내 종목·코스피의 오늘 값(장중 시세)을 지워 전날 종가를 쓰게 한다."""
    import pandas as pd

    now = (now or datetime.now(KST)).astimezone(KST)
    if (now.hour, now.minute) >= KR_CLOSE_SETTLED:
        return
    today = pd.Timestamp(now.date())
    kr = [t for t in md.close.columns if _is_kr(t)]
    if not kr:
        return
    close, adj = md.close.copy(), md.adj.copy()
    close.loc[close.index >= today, kr] = float("nan")
    adj.loc[adj.index >= today, [t for t in kr if t in adj.columns]] = float("nan")
    close = close.dropna(how="all")
    md.close, md.adj = close, adj.reindex(close.index)
    print(f"[portfolio] 국내 장중 실행({now:%H:%M} KST): 오늘 국내 시세 제외, 전날 종가 사용")


def build(d: date) -> dict:
    sys.path.insert(0, str(PENSION))
    import market  # noqa: E402  (pension/market.py)
    from analysis import analyze_account, household_check, is_check_month, next_check_label, sp500_1m  # noqa: E402
    from config import load  # noqa: E402

    import pandas as pd

    xlsx = _xlsx_path()
    cfg = load(xlsx)
    if os.environ.get("PORTFOLIO_XLSX_B64"):
        xlsx.unlink(missing_ok=True)

    codes = cfg.all_codes()
    etf = [market.yahoo_ticker(c) for c in codes]
    tickers = list(dict.fromkeys(etf + [t for t, _, _ in market.MARKET_INDICATORS]))
    md = market.fetch(tickers, etf)
    _drop_intraday(md)

    def closes(code: str) -> tuple[float | None, float | None, str]:
        s = md.close.get(market.yahoo_ticker(code))
        if s is None:
            return None, None, ""
        s = s.dropna()
        if not len(s):
            return None, None, ""
        return float(s.iloc[-1]), (float(s.iloc[-2]) if len(s) > 1 else None), s.index[-1].strftime("%Y-%m-%d")

    # 매수일·점검월 (리밸런싱 프로그램과 같은 규칙)
    today = pd.Timestamp(d)
    day = int(cfg.settings["매수일"])

    def wk(x):
        while x.weekday() >= 5:
            x += pd.Timedelta(days=1)
        return x

    def on_day(x):  # 매수일이 29~31일이면 짧은 달(2월·30일 달)은 말일로 (replace(day=31)은 오류)
        return x.replace(day=min(day, x.days_in_month))
    buy = wk(on_day(today))
    if today > buy + pd.Timedelta(days=3):
        buy = wk(on_day(today + pd.offsets.MonthBegin(1)))
    add_monthly = today < buy
    check = is_check_month(cfg, buy.month)
    sp = sp500_1m(md)
    crash = sp is not None and sp <= -cfg.settings["급락기준"] / 100
    allow_sell = cfg.settings["매도시점"] == "매월" or check or crash
    nxt = next_check_label(cfg, buy.month)
    results = [analyze_account(a, cfg, md, buy.year, add_monthly, allow_sell, nxt) for a in cfg.accounts]
    hh = household_check(results, cfg, md, buy.year, buy.month, check, crash)

    # ---- 현재 보유 (예수금은 대기현금, 이번 달 납입 전) ----
    sec_val = {s: 0.0 for s, *_ in SECTORS}
    sec_cost = {s: 0.0 for s, *_ in SECTORS}
    prev_total = cur_total = 0.0
    asof = ""
    accounts, cash_total = [], 0.0
    risky_set = {s for s, r, *_ in SECTORS if r}
    for a in cfg.accounts:
        av = ac = ar = 0.0
        for h in a.holdings:
            last, prev, dt = closes(h.code)
            if last is None:
                continue
            asof = max(asof, dt)
            sec = CODE2SEC.get(h.code)
            v, c = h.qty * last, h.qty * h.avg_price
            if sec is None:  # 목록에 없는 종목은 엑셀의 자산군으로 위험/안전만 나눔
                t = next((t for t in a.targets if t.code == h.code), None)
                sec = "미국 대형주" if (t is None or t.risky) else "국내 채권"
            sec_val[sec] += v
            sec_cost[sec] += c
            av += v
            ac += c
            ar += v if sec in risky_set else 0
            cur_total += v
            prev_total += h.qty * (prev if prev is not None else last)
        cash_total += a.cash
        accounts.append({"name": SHORT_ACCT.get(a.name, a.name), "v": av + a.cash, "risk": ar, "cost": ac, "pv": av})
    total = sum(sec_val.values()) + cash_total
    if total <= 0:
        raise SystemExit("보유 평가액이 0입니다. 엑셀 내용을 확인하세요.")
    prev_all, cur_all = prev_total + cash_total, cur_total + cash_total
    risk_v = sum(sec_val[s] for s in risky_set)
    cost_all = sum(sec_cost.values()) + cash_total

    sectors = []
    for s, r, tgt, _ in SECTORS:
        now = sec_val[s] / total * 100
        sectors.append({"sector": s, "group": "위험" if r else "안전", "now": _r1(now), "target": tgt,
                        "gap": _r1(now - tgt),
                        "ret": _r1((sec_val[s] / sec_cost[s] - 1) * 100) if sec_cost[s] else None})
    sectors.append({"sector": CASH, "group": "안전", "now": _r1(cash_total / total * 100), "target": 0,
                    "gap": _r1(cash_total / total * 100), "ret": None})

    goal = cfg.settings["가계위험목표"]
    lo, hi = cfg.settings["가계안전하한"], cfg.settings["가계안전상한"]
    risk_now = _r1(risk_v / total * 100)
    out_band = not (lo <= 100 - risk_now <= hi)

    proj = json.loads((PENSION / "glide_projection.json").read_text(encoding="utf-8"))
    public = {
        "date": d.isoformat(),
        "asof": asof,
        "risk_now": risk_now, "safe_now": _r1(100 - risk_now),
        "risk_goal": round(hh.goal * 100, 1), "risk_target_plan": goal,
        "band": [lo, hi], "out_band": out_band,
        "status": hh.status, "risk_after": round(hh.risky_after * 100, 1),
        "ret_total": _r1((cur_all / cost_all - 1) * 100),
        "ret_day": _r1((cur_all / prev_all - 1) * 100) if prev_all else 0.0,
        "sp500_1m": _r1(sp * 100) if sp is not None else None,
        "crash": bool(crash), "crash_limit": cfg.settings["급락기준"],
        "check_month": bool(check), "next_check": nxt, "buy_date": buy.strftime("%Y-%m-%d"),
        "glide": {"start": int(cfg.settings["글라이드시작연도"]), "step": cfg.settings["연간주식축소"],
                  "final": cfg.settings["최종주식비중"], "pension": int(cfg.settings["연금개시연도"])},
        "sectors": sectors,
        "accounts": [{"name": x["name"], "share": _r1(x["v"] / total * 100),
                      "risk_in": _r1(x["risk"] / x["v"] * 100) if x["v"] else 0,
                      "ret": _r1((x["pv"] / x["cost"] - 1) * 100) if x["cost"] else None} for x in accounts],
        "projection": proj["projection"], "backtest": proj["backtest"],
    }

    # ---- 비공개: 이번 달 주문 (카톡으로만) ----
    orders = []
    for r in results:
        items = [{"name": p.name, "qty": int(p.order_qty)} for p in r.positions if p.order_qty]
        if items:
            orders.append({"account": SHORT_ACCT.get(r.acc.name, r.acc.name), "items": items})
    private = {"date": d.isoformat(), "buy_date": public["buy_date"], "orders": orders,
               "action": hh.action, "total": round(cur_all), "day_change": round(cur_all - prev_all)}
    return {"public": public, "private": private}


def save_and_render(res: dict) -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / "data").mkdir(exist_ok=True)
    pub = res["public"]
    (OUT_DIR / "data" / "latest.json").write_text(json.dumps(pub, ensure_ascii=False, indent=1), encoding="utf-8")
    html = TEMPLATE.read_text(encoding="utf-8").replace("/*__DATA__*/null", json.dumps(pub, ensure_ascii=False))
    (OUT_DIR / "index.html").write_text(html, encoding="utf-8")
    private_path().write_text(json.dumps(res["private"], ensure_ascii=False), encoding="utf-8")
    print(f"[portfolio] {pub['asof']} 종가 · 위험 {pub['risk_now']} : 안전 {pub['safe_now']} · {pub['status']}")
