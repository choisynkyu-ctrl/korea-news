"""시세·분배금·시장 지표 수집.

1순위 야후 차트 직접 요청(파이썬 기본 통신, Windows 인증서 사용),
2순위 yfinance (설치 경로에 한글이 있으면 인증서 오류로 실패하는 경우가 많음),
3순위 대체 출처:
  - 국내 종목코드(6자리), 코스피  → 네이버 금융
  - S&P500, 나스닥100, 환율, 미국 10년 금리, VIX → 미국 연준 FRED
  - 위가 실패하면 Stooq (금 포함)
--demo 이면 인터넷 없이 가짜 데이터를 만듭니다.
"""
from __future__ import annotations

import io
import json
import os
import re
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import pandas as pd

# 시장 상황판에 쓰는 지표: (야후 티커, 표시 이름, 종류)
MARKET_INDICATORS = [
    ("^KS11", "코스피", "index"),
    ("^GSPC", "S&P500", "index"),
    ("^NDX", "나스닥100", "index"),
    ("KRW=X", "원/달러 환율", "fx"),
    ("^TNX", "미국 10년 금리", "rate"),
    ("GC=F", "금 (달러)", "index"),
    ("^VIX", "VIX 공포지수", "vol"),
]

# 야후 실패 시 대체 출처
NAVER_INDEX = {"^KS11": "KOSPI", "^KQ11": "KOSDAQ"}
FRED = {"^GSPC": "SP500", "^NDX": "NASDAQ100", "KRW=X": "DEXKOUS", "^TNX": "DGS10", "^VIX": "VIXCLS"}
STOOQ = {"^GSPC": "^spx", "^NDX": "^ndx", "KRW=X": "usdkrw", "^TNX": "10usy.b", "GC=F": "xauusd", "^KS11": "^kospi"}

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}


def yahoo_ticker(code: str) -> str:
    """국내 종목코드(6자리, 영문 섞인 신규 코드 0091P0 포함) → 야후 티커. 이미 야후 형식이면 그대로."""
    return f"{code}.KS" if re.fullmatch(r"[0-9][0-9A-Z]{5}", code) else code


@dataclass
class MarketData:
    close: pd.DataFrame                  # 열: 야후 티커, 값: 종가 (평가용)
    adj: pd.DataFrame                    # 분배금 재투자 반영 가격 (수익률용)
    dividends: dict[str, pd.Series] = field(default_factory=dict)
    missing: list[str] = field(default_factory=list)
    demo: bool = False
    sources: dict[str, str] = field(default_factory=dict)   # 티커 → 출처
    log: list[str] = field(default_factory=list)            # 수집 중 생긴 문제

    def last(self, ticker: str) -> float | None:
        s = self.close.get(ticker)
        if s is None:
            return None
        s = s.dropna()
        return float(s.iloc[-1]) if len(s) else None

    @property
    def asof(self) -> pd.Timestamp:
        return self.close.dropna(how="all").index[-1]


# ------------------------------------------------------------------ 공통
def _http(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _naive(idx) -> pd.DatetimeIndex:
    idx = pd.to_datetime(idx)
    return idx.tz_localize(None) if getattr(idx, "tz", None) is not None else idx


def _ascii_cache_dir() -> Path:
    """yfinance 캐시는 경로에 한글이 있으면 실패할 수 있어 영문 경로를 씁니다."""
    for base in (os.environ.get("PUBLIC"), os.environ.get("ProgramData"), tempfile.gettempdir()):
        if base and base.isascii():
            p = Path(base) / "pension_rebalancer_cache"
            try:
                p.mkdir(parents=True, exist_ok=True)
                return p
            except OSError:
                continue
    return Path(tempfile.gettempdir())


# ------------------------------------------------------------------ 야후
class _Capture:
    """yfinance 로그를 화면에 쏟지 않고 원인 메시지만 모읍니다."""

    def __init__(self, log: list[str]):
        import logging
        self.log, self.seen = log, set()
        self.h = logging.Handler(logging.WARNING)
        self.h.emit = self._emit
        self.lg = logging.getLogger("yfinance")

    def _emit(self, rec):
        msg = rec.getMessage().strip().replace("\n", " ")
        key = msg[:60]
        if key not in self.seen and len(self.seen) < 3:
            self.seen.add(key)
            self.log.append(f"야후(yfinance): {msg[:200]}")

    def __enter__(self):
        self.old = (self.lg.level, self.lg.propagate, list(self.lg.handlers))
        self.lg.handlers, self.lg.propagate = [self.h], False
        self.lg.setLevel("WARNING")
        return self

    def __exit__(self, *a):
        self.lg.setLevel(self.old[0])
        self.lg.propagate, self.lg.handlers = self.old[1], self.old[2]


def _yahoo(tickers: list[str], log: list[str]) -> tuple[dict, dict]:
    """1순위: yfinance 라이브러리."""
    try:
        import yfinance as yf
    except ImportError:
        log.append("yfinance 가 설치되어 있지 않습니다. setup.bat 을 다시 실행하세요.")
        return {}, {}
    try:
        yf.set_tz_cache_location(str(_ascii_cache_dir()))
    except Exception:
        pass
    close, adj = {}, {}
    with _Capture(log):
        try:
            data = yf.download(tickers, period="3y", auto_adjust=False, progress=False,
                               group_by="column", threads=False)
        except Exception as ex:
            log.append(f"야후(yfinance) 요청 실패: {type(ex).__name__}: {ex}")
            data = None
    if data is not None and not data.empty:
        multi = isinstance(data.columns, pd.MultiIndex)
        for t in tickers:
            try:
                c = data["Close"][t] if multi else data["Close"]
                a = data["Adj Close"][t] if multi else data["Adj Close"]
            except KeyError:
                continue
            if c.dropna().empty:
                continue
            c.index = _naive(c.index)
            a.index = c.index
            close[t], adj[t] = c, a
    return close, adj


def _yahoo_dividends(tickers: list[str], log: list[str]) -> dict[str, pd.Series]:
    try:
        import yfinance as yf
    except ImportError:
        return {}
    out = {}
    with _Capture(log):
        for t in tickers:
            try:
                d = yf.Ticker(t).dividends
                if d is not None and len(d):
                    d.index = _naive(d.index)
                    out[t] = d
            except Exception as ex:
                log.append(f"분배금 {t}: {type(ex).__name__}")
    return out


def yahoo_chart(ticker: str) -> tuple[pd.Series, pd.Series, pd.Series]:
    """2순위: 야후 차트 데이터를 파이썬 기본 통신으로 직접 요청.

    회사 보안 프로그램이 HTTPS 를 검사하는 PC 에서는 yfinance 내부 통신만 막히고
    이 방식(Windows 인증서 사용)은 통과하는 경우가 많습니다.
    """
    q = urllib.parse.quote(ticker)
    last_err = None
    for attempt, host in enumerate(("query1", "query2", "query1")):
        url = f"https://{host}.finance.yahoo.com/v8/finance/chart/{q}?range=3y&interval=1d&events=div"
        try:
            return parse_yahoo_chart(_http(url))
        except urllib.error.HTTPError as ex:
            last_err = ex
            if ex.code == 404:  # 없는 티커: 다시 해도 같음
                raise
            if ex.code == 429 or ex.code >= 500:  # 요청이 많거나 서버 문제: 잠깐 쉬고 다시
                time.sleep(1.5 * (attempt + 1))
        except Exception as ex:
            last_err = ex
    raise last_err


def parse_yahoo_chart(raw: bytes) -> tuple[pd.Series, pd.Series, pd.Series]:
    j = json.loads(raw)
    res = (j.get("chart") or {}).get("result") or []
    if not res:
        err = (j.get("chart") or {}).get("error") or {}
        raise ValueError(err.get("description") or "빈 응답")
    r = res[0]
    meta = r.get("meta", {}) or {}
    tz = meta.get("exchangeTimezoneName")
    off = meta.get("gmtoffset", 0) or 0

    def to_day(ts_list):
        # 거래소 현지 날짜로 변환. gmtoffset 은 '지금' 기준이라 서머타임이 바뀐 과거 날짜가 하루 밀릴 수 있어 시간대 이름을 우선 사용
        if tz:
            try:
                return pd.DatetimeIndex(pd.to_datetime(list(ts_list), unit="s", utc=True)
                                        .tz_convert(tz).tz_localize(None)).normalize()
            except Exception:
                pass
        return pd.DatetimeIndex(pd.to_datetime([t + off for t in ts_list], unit="s")).normalize()

    ts = r.get("timestamp") or []
    idx = to_day(ts)
    close = pd.Series(r["indicators"]["quote"][0]["close"], index=idx, dtype=float)
    adjl = (r["indicators"].get("adjclose") or [{}])[0].get("adjclose")
    adj = pd.Series(adjl, index=idx, dtype=float) if adjl else close.copy()
    ev = (r.get("events") or {}).get("dividends") or {}
    evs = sorted(ev.values(), key=lambda v: v["date"])
    div = pd.Series([float(v["amount"]) for v in evs], index=to_day([v["date"] for v in evs]), dtype=float)
    div = div.groupby(level=0).sum().sort_index() if len(div) else div
    close = close[~close.index.duplicated(keep="last")].dropna()
    adj = adj[~adj.index.duplicated(keep="last")].reindex(close.index)
    return close, adj, div


# ------------------------------------------------------------------ 대체 출처
def naver_daily(symbol: str, count: int = 800) -> pd.Series:
    """네이버 금융 일봉 종가. symbol: 6자리 종목코드 또는 KOSPI/KOSDAQ."""
    url = f"https://fchart.stock.naver.com/sise.nhn?symbol={symbol}&timeframe=day&count={count}&requestType=0"
    txt = _http(url).decode("euc-kr", errors="ignore")
    return parse_naver(txt)


def parse_naver(txt: str) -> pd.Series:
    rows = re.findall(r'data="(\d{8})\|([^|]*)\|([^|]*)\|([^|]*)\|([^|]*)\|', txt)
    if not rows:
        return pd.Series(dtype=float)
    idx = pd.to_datetime([r[0] for r in rows], format="%Y%m%d")
    return pd.Series([float(r[4]) for r in rows], index=idx).sort_index()


def fred_series(series_id: str) -> pd.Series:
    start = (pd.Timestamp.today() - pd.Timedelta(days=365 * 3 + 30)).strftime("%Y-%m-%d")
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}&cosd={start}"
    err = None
    for _ in range(2):  # FRED 는 응답이 느린 때가 많아 넉넉히 기다리고 한 번 더
        try:
            return parse_fred(_http(url, timeout=45))
        except Exception as ex:
            err = ex
    raise err


def parse_fred(raw: bytes) -> pd.Series:
    df = pd.read_csv(io.BytesIO(raw))
    df.columns = ["date", "value"]
    df["value"] = pd.to_numeric(df["value"], errors="coerce")
    s = df.dropna().set_index("date")["value"]
    s.index = pd.to_datetime(s.index)
    return s


def stooq_series(symbol: str) -> pd.Series:
    raw = _http(f"https://stooq.com/q/d/l/?s={urllib.parse.quote(symbol)}&i=d", timeout=30)
    df = pd.read_csv(io.BytesIO(raw))
    if "Close" not in df.columns:
        raise ValueError("Stooq 응답 형식이 다릅니다")
    s = df.set_index(pd.to_datetime(df["Date"]))["Close"].astype(float)
    return s[s.index >= pd.Timestamp.today() - pd.Timedelta(days=365 * 3 + 30)]


def _fallback(t: str, log: list[str], dead: set[str]) -> tuple[pd.Series | None, str]:
    """3순위: 네이버 → FRED → Stooq 순서로 시도. 한 번 접속이 안 된 출처는 dead 에 넣어 건너뜀."""
    tries = []
    if t.endswith(".KS") or t.endswith(".KQ"):
        tries.append(("네이버", lambda: naver_daily(t.split(".")[0])))
    if t in NAVER_INDEX:
        tries.append(("네이버", lambda: naver_daily(NAVER_INDEX[t])))
    if t in FRED:
        tries.append(("FRED", lambda: fred_series(FRED[t])))
    if t in STOOQ:
        tries.append(("Stooq", lambda: stooq_series(STOOQ[t])))
    for src, fn in tries:
        if src in dead:
            continue
        try:
            s = fn()
            if s is not None and not s.dropna().empty:
                return s, src
        except Exception as ex:
            log.append(f"{src} {t}: {type(ex).__name__}: {str(ex)[:120]}")
            not_found = isinstance(ex, urllib.error.HTTPError) and ex.code == 404
            if (isinstance(ex, (TimeoutError, OSError)) and not not_found) or (src == "Stooq" and isinstance(ex, ValueError)):
                dead.add(src)
                log.append(f"{src} 접속이 안 되어 이번 실행에서는 {src}를 건너뜁니다.")
    return None, ""


# ------------------------------------------------------------------ 진입점
HAS_DIV_SOURCES = {"야후", "야후(직접)", "데모"}


def fetch(tickers: list[str], div_tickers: list[str]) -> MarketData:
    log: list[str] = []
    close, adj, sources = {}, {}, {}
    divs: dict[str, pd.Series] = {}

    # 1순위: 야후 차트 직접 요청 (시세 + 분배금 한 번에)
    direct_fail = 0   # 연속 '접속' 실패 수 (없는 티커 404 는 세지 않음)
    for t in tickers:
        if direct_fail >= 3:  # 접속 자체가 연속으로 막히면 나머지는 시간 낭비라 건너뜀
            log.append("야후(직접) 접속이 3번 연속 안 되어 나머지 티커는 다른 출처로 받습니다.")
            break
        try:
            c, a, d = yahoo_chart(t)
        except Exception as ex:
            if not (isinstance(ex, urllib.error.HTTPError) and ex.code == 404) and not isinstance(ex, ValueError):
                direct_fail += 1
            log.append(f"야후(직접) {t}: {type(ex).__name__}: {str(ex)[:120]}")
            continue
        if not c.empty:
            close[t], adj[t], sources[t] = c, a, "야후(직접)"
            if len(d):
                divs[t] = d
            direct_fail = 0

    # 2순위: yfinance (직접 요청이 안 된 티커만)
    todo = [t for t in tickers if t not in close]
    if todo:
        c2, a2 = _yahoo(todo, log)
        for t in c2:
            close[t], adj[t], sources[t] = c2[t], a2[t], "야후"

    dead: set[str] = set()
    for t in tickers:
        if t in close:
            continue
        s, src = _fallback(t, log, dead)
        if s is not None:
            close[t], adj[t] = s, s  # 대체 출처는 분배금 반영 가격이 없어 종가로 대신
            sources[t] = src

    if not close:
        detail = "\n  ".join(log[-8:]) or "원인 메시지 없음"
        raise RuntimeError("어느 출처에서도 시세를 받지 못했습니다.\n"
                           f"  {detail}\n"
                           "  check.bat 을 실행해 어느 단계에서 막히는지 확인하세요.")

    close_df = pd.DataFrame(close).sort_index()
    # 국내·미국 휴장일이 달라 합치면 빈칸이 생기는데, 채우지 않고 둡니다(각 계산에서 dropna).
    # 앞 값으로 채우면 200일선·기간 수익률이 휴장일만큼 왜곡됩니다.
    close_df = close_df[~close_df.index.duplicated(keep="last")]
    adj_df = pd.DataFrame(adj).sort_index()
    adj_df = adj_df[~adj_df.index.duplicated(keep="last")].reindex(close_df.index)
    yf_div = [t for t in div_tickers if sources.get(t) == "야후"]  # yfinance 로 받은 종목만 따로 조회
    if yf_div:
        divs.update(_yahoo_dividends(yf_div, log))
    missing = [t for t in tickers if t not in close]
    no_div = [t for t in div_tickers if t in sources and sources[t] not in HAS_DIV_SOURCES]
    if no_div:
        log.append(f"{len(no_div)}개 종목은 야후가 아닌 출처라 수익률에 분배금이 빠지고, 분배금은 엑셀 값을 씁니다.")
    return MarketData(close_df, adj_df, divs, missing, sources=sources, log=log)


def diagnose() -> int:
    """check.bat 에서 호출. 출처별로 접속을 시험합니다."""
    print("== 연결 진단 ==")
    try:
        import yfinance as yf
        print(f"yfinance 버전: {yf.__version__}")
    except ImportError:
        print("yfinance 미설치 → setup.bat 실행 필요")
        yf = None
    print(f"캐시 경로: {_ascii_cache_dir()}")
    ok = 0
    if yf:
        log: list[str] = []
        c, _ = _yahoo(["161510.KS", "^GSPC"], log)
        print(f"[야후 yfinance]  {'성공' if c else '실패'}  받은 티커: {list(c)}")
        for m in log:
            print(f"        {m}")
        ok += bool(c)

    def ychart(t):
        c, _, d = yahoo_chart(t)
        return c, f"(분배금 기록 {len(d)}건)"

    checks = [("야후 직접 161510", lambda: ychart("161510.KS")),
              ("야후 직접 S&P500", lambda: ychart("^GSPC")),
              ("네이버 161510", lambda: (naver_daily("161510", 30), "")),
              ("네이버 KOSPI", lambda: (naver_daily("KOSPI", 30), "")),
              ("FRED SP500", lambda: (fred_series("SP500"), "")),
              ("Stooq S&P500", lambda: (stooq_series("^spx"), ""))]
    for name, fn in checks:
        try:
            s, extra = fn()
            print(f"[{name}]  {'성공' if len(s) else '빈 응답'}  마지막 값: {s.iloc[-1] if len(s) else '-'} {extra}")
            ok += bool(len(s))
        except Exception as ex:
            print(f"[{name}]  실패: {type(ex).__name__}: {str(ex)[:150]}")
    print()
    if ok == 0:
        print("모든 출처가 실패했습니다. 회사망·VPN·백신의 웹 차단이나 프록시를 확인하세요.")
        print("집 인터넷이나 휴대폰 테더링으로 다시 시도해 보세요.")
    else:
        print("하나라도 성공했다면 run_monthly.bat 은 성공한 출처로 동작합니다.")
        print("'야후 직접'이 성공하면 시세와 분배금을 모두 받으므로 다른 출처 실패는 무시해도 됩니다.")
        print("'야후 직접'이 실패하면 분배금은 [목표] 시트의 '최근12개월분배금' 열 값을 씁니다.")
    return 0 if ok else 1


# ---------------------------------------------------------------- 데모 데이터
_DEMO_LEVELS = {"^KS11": 2900, "^GSPC": 6800, "^NDX": 24500, "KRW=X": 1440, "^TNX": 4.2,
                "GC=F": 4100, "^VIX": 17, "161510.KS": 20610, "360750.KS": 23220,
                "133690.KS": 150000, "458730.KS": 14210, "148070.KS": 113000, "411060.KS": 22325,
                "365780.KS": 88105, "329200.KS": 3650}
_DEMO_DIV = {"161510.KS": 88, "458730.KS": 40, "360750.KS": 30, "148070.KS": 250, "365780.KS": 230, "329200.KS": 20}


def demo(tickers: list[str], div_tickers: list[str], seed: int = 7) -> MarketData:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=750)
    close, adj = {}, {}
    for t in tickers:
        lvl = _DEMO_LEVELS.get(t, 10000)
        vol = 0.012 if t not in ("^TNX", "^VIX") else 0.02
        drift = 0.0003 if t not in ("^VIX", "KRW=X") else 0.0
        path = np.exp(np.cumsum(rng.normal(drift, vol, len(idx))))
        path = path / path[-1] * lvl
        close[t] = path
        adj[t] = path * np.linspace(0.92 if t in _DEMO_DIV else 1, 1, len(idx))
    divs = {}
    for t in div_tickers:
        if t in _DEMO_DIV:
            months = pd.date_range(end=idx[-1], periods=24, freq="ME")
            divs[t] = pd.Series(_DEMO_DIV[t] * np.linspace(0.85, 1.05, len(months)), index=months)
    return MarketData(pd.DataFrame(close, index=idx), pd.DataFrame(adj, index=idx), divs, [], demo=True,
                      sources={t: "데모" for t in tickers})
