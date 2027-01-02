"""수익률 계산, 시장 상황 판단, 리밸런싱 주문 계산."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import pandas as pd

from config import Account, Config, Target
from market import MARKET_INDICATORS, MarketData, yahoo_ticker

PERIODS = {"1개월": 1, "3개월": 3, "12개월": 12}  # 개월 수


def period_return(s: pd.Series | None, months: int) -> float | None:
    """마지막 날과 n개월 전(그날 또는 그 이전 마지막 거래일) 가격으로 계산. 거래일 수가 아니라 날짜 기준."""
    if s is None:
        return None
    s = s.dropna()
    if len(s) < 2:
        return None
    start = s.index[-1] - pd.DateOffset(months=months)
    base = s[s.index <= start]
    if base.empty or (start - base.index[-1]).days > 7:
        return None
    return float(s.iloc[-1] / base.iloc[-1] - 1)


# ------------------------------------------------------------------ 시장 상황
@dataclass
class Indicator:
    ticker: str
    name: str
    kind: str
    last: float | None
    rets: dict[str, float | None]
    vs_ma200: float | None
    drawdown: float | None       # 52주 고점 대비
    pct_3y: float | None         # 3년 범위 내 위치 0~1


@dataclass
class MarketView:
    indicators: list[Indicator]
    score: int
    regime: str                  # 안정 / 주의 / 위험
    notes: list[str]


def market_view(md: MarketData) -> MarketView:
    inds: list[Indicator] = []
    for t, name, kind in MARKET_INDICATORS:
        s = md.close.get(t)
        if s is None or s.dropna().empty:
            continue
        s = s.dropna()
        last_day = s.index[-1]
        ma = s.rolling(200).mean().iloc[-1] if len(s) >= 200 else None
        hi = s[s.index > last_day - pd.DateOffset(years=1)].max()
        rng = s[s.index > last_day - pd.DateOffset(years=3)]
        pct = float((s.iloc[-1] - rng.min()) / (rng.max() - rng.min())) if rng.max() > rng.min() else None
        inds.append(Indicator(t, name, kind, float(s.iloc[-1]),
                              {k: period_return(s, d) for k, d in PERIODS.items()},
                              float(s.iloc[-1] / ma - 1) if ma else None,
                              float(s.iloc[-1] / hi - 1), pct))
    by = {i.ticker: i for i in inds}
    score, notes = 0, []

    for t, label in (("^GSPC", "미국 증시(S&P500)"), ("^KS11", "코스피")):
        i = by.get(t)
        if i and i.vs_ma200 is not None:
            if i.vs_ma200 < 0:
                score += 1
                notes.append(f"{label}가 200일 평균선 아래({i.vs_ma200*100:+.1f}%)에 있습니다. 하락 추세 구간입니다.")
            else:
                notes.append(f"{label}는 200일 평균선 위({i.vs_ma200*100:+.1f}%)에서 상승 추세를 유지하고 있습니다.")
        if i and i.drawdown is not None and i.drawdown < -0.15:
            score += 1
            notes.append(f"{label}가 1년 고점보다 {abs(i.drawdown)*100:.0f}% 낮습니다.")
    v = by.get("^VIX")
    if v and v.last is not None:
        if v.last >= 35:
            score += 2
            notes.append(f"VIX가 {v.last:.0f}로 공포 구간입니다. 과거에는 이런 때 분할 매수가 장기 성과에 유리했습니다.")
        elif v.last >= 25:
            score += 1
            notes.append(f"VIX가 {v.last:.0f}로 변동성이 커졌습니다.")
    fx = by.get("KRW=X")
    if fx and fx.pct_3y is not None:
        if fx.pct_3y > 0.8:
            notes.append(f"원/달러 환율 {fx.last:,.0f}원은 최근 3년 범위의 상단입니다. 환노출 미국 ETF는 한 번에 사지 말고 나눠 사는 편이 안전합니다.")
        elif fx.pct_3y < 0.2:
            notes.append(f"원/달러 환율 {fx.last:,.0f}원은 최근 3년 범위의 하단입니다. 환노출 미국 ETF를 사기에 유리한 환율입니다.")
    r = by.get("^TNX")
    if r and r.last is not None and r.rets.get("3개월") is not None:
        ch = r.rets["3개월"]
        if ch > 0.1:
            notes.append(f"미국 10년 금리가 3개월 새 크게 올랐습니다({r.last:.2f}%). 장기 채권 가격에는 부담입니다.")
        elif ch < -0.1:
            notes.append(f"미국 10년 금리가 3개월 새 내려왔습니다({r.last:.2f}%). 채권 가격에는 우호적입니다.")

    regime = "안정" if score <= 1 else "주의" if score <= 3 else "위험"
    advice = {
        "안정": "목표 비중을 그대로 지키며 매달 정해진 금액을 넣으세요.",
        "주의": "목표 비중은 바꾸지 말고, 주식이 목표보다 낮아졌다면 이번 달 납입금으로 주식을 먼저 채우세요.",
        "위험": "하락장에서 팔면 손실이 확정됩니다. 목표 비중을 유지하고, 채권·금이 목표보다 많아졌다면 그 일부로 주식을 사는 리밸런싱을 하세요.",
    }[regime]
    notes.insert(0, advice)
    return MarketView(inds, score, regime, notes)


# ------------------------------------------------------------------ 계좌 분석
@dataclass
class Position:
    code: str
    name: str
    asset_class: str
    risky: bool
    qty: float
    price: float | None
    avg: float
    target_w: float
    value: float = 0.0
    cost: float = 0.0
    weight: float = 0.0          # 현재 비중 (이번 달 납입 반영 전 기준)
    order_qty: int = 0
    order_amt: float = 0.0
    after_w: float = 0.0

    @property
    def pnl(self) -> float:
        return self.value - self.cost

    @property
    def pnl_pct(self) -> float | None:
        return self.pnl / self.cost if self.cost else None


@dataclass
class AccountResult:
    acc: Account
    positions: list[Position]
    value: float                 # 보유 평가액
    cash_before: float           # 현금 + 이번 달 납입
    cash_after: float
    mode: str                    # 매수만 / 매도 포함 / 분석만
    max_drift: float
    risky_target: float
    risky_after: float
    warnings: list[str] = field(default_factory=list)
    glide_note: str = ""
    added_monthly: bool = True
    mode_note: str = ""
    reserve: float = 0.0         # 체결가 상승 대비로 남겨 둔 현금
    held: float = 0.0            # 분할매수로 다음 달 이후에 쓸 현금

    @property
    def cost(self) -> float:
        return sum(p.cost for p in self.positions)


def household_goal(cfg: Config, year: int) -> float:
    """연도별 가계 위험자산 목표(0~1). 글라이드시작연도부터 매년 연간주식축소만큼 낮추고 최종주식비중에서 멈춤."""
    st = cfg.settings
    base = st["가계위험목표"] / 100
    start = int(st["글라이드시작연도"])
    if year < start:
        return base
    return max(st["최종주식비중"] / 100, base - st["연간주식축소"] / 100 * (year - start + 1))


def glide_targets(acc: Account, cfg: Config, year: int) -> tuple[list[Target], str]:
    """가계 글라이드패스. 가계 목표가 70%에서 낮아진 비율만큼 연금저축/IRP 계좌의 위험자산 비중을 함께 줄임.

    ISA·일반 계좌는 그대로 두고(ISA는 의무보유·비과세 혜택), 연금계좌에서 맞춥니다.
    """
    base_hh = cfg.settings["가계위험목표"] / 100
    goal = household_goal(cfg, year)
    if acc.kind not in ("연금저축", "IRP") or goal >= base_hh - 1e-9:
        return acc.targets, ""
    f = goal / base_hh
    base = sum(t.weight for t in acc.targets if t.risky)
    safe = 1 - base
    if base <= 0:
        return acc.targets, ""
    if safe <= 0:
        return acc.targets, ("글라이드 적용 시기지만 이 계좌 목표에 안전자산 종목이 없어 비중을 줄이지 못했습니다. "
                             "[목표] 시트에 국고채 종목을 추가하세요.")
    new_risky = base * f
    out = []
    for t in acc.targets:
        k = new_risky / base if t.risky else (1 - new_risky) / safe
        amt = None
        if t.fixed_amt:
            tot = sum(x.fixed_amt or 0 for x in acc.targets)
            amt = t.weight * k * tot
        out.append(Target(t.code, t.name, t.asset_class, t.risky, t.weight * k, t.bench, t.bench_krw,
                          t.fee, t.manual_div, amt))
    return out, (f"{year}년 글라이드 적용: 가계 위험자산 목표 {goal*100:.1f}%에 맞춰 이 계좌의 위험자산 비중을 "
                 f"{base*100:.0f}% → {new_risky*100:.0f}%로 낮췄습니다.")


def _buy(cash: float, pos: list[Position], target_val: dict[str, float],
         risky_cap: float | None = None) -> float:
    """목표 대비 부족액이 가장 큰 종목부터 1주씩 사는 방식. 남은 현금 반환.

    비례 배분 후 내림하면 비싼 종목(예: 1주 11만원 채권 ETF)을 영영 못 사는 문제가 있어
    한 주씩 채웁니다. risky_cap 이 있으면(IRP) 매수 후 위험자산 비중이 한도를 넘지 않게 합니다.
    """
    total = sum(p.value + p.order_amt for p in pos) + cash  # 매수해도 계좌 총액은 그대로

    def short(p):  # 주문 반영 후 목표 대비 부족액
        return target_val[p.code] - (p.value + p.order_amt)

    def risky_ok(p) -> bool:
        if not p.risky or risky_cap is None:
            return True
        used = sum(x.value + x.order_amt for x in pos if x.risky)
        return used + p.price <= risky_cap * total + 1e-6

    while True:
        cands = [p for p in pos if p.price and p.price <= cash and short(p) > 0 and risky_ok(p)]
        if not cands:
            break
        p = max(cands, key=short)
        # 같은 종목을 여러 주 한 번에 (부족액이 다음 후보보다 큰 동안) 사서 반복 횟수를 줄임
        others = [short(x) for x in cands if x is not p]
        n = 1
        if others:
            gap = short(p) - max(others)
            n = max(1, int(gap // p.price))
        n = min(n, int(cash // p.price))
        if p.risky and risky_cap is not None:
            used = sum(x.value + x.order_amt for x in pos if x.risky)
            n = min(n, max(1, int((risky_cap * total - used) // p.price)))
        p.order_qty += n
        p.order_amt += n * p.price
        cash -= n * p.price
    return cash


def _buy_fixed(cash: float, pos: list[Position], targets: list[Target], reserve: float = 0.0) -> float:
    """정액분할: 위험자산은 월정액까지만 사고, 남는 현금은 모두 안전자산(국고채)을 삽니다. 남은 현금 반환.

    위험자산을 먼저 계산하고, 안전자산이 여러 개면 남는 현금을 월정액 비율로 나눕니다.
    reserve(현금버퍼)만큼은 쓰지 않습니다. 1주가 안 되는 남은 돈은 다음 달 안전자산 매수에 더해집니다.
    """
    amt = {t.code: t.fixed_amt or 0 for t in targets}
    left = cash - reserve

    def buy(p: Position, budget: float) -> float:
        n = int(min(budget, left) // p.price)
        if n <= 0:
            return 0.0
        p.order_qty += n
        p.order_amt += n * p.price
        return n * p.price

    buyable = [p for p in pos if p.price and amt.get(p.code, 0) > 0]
    for p in buyable:
        if p.risky:
            left -= buy(p, amt[p.code])
    safe = [p for p in buyable if not p.risky]
    tot, pool = sum(amt[p.code] for p in safe), left
    for p in safe:
        left -= buy(p, amt[p.code] / tot * pool)
    return left + reserve


def analyze_account(acc: Account, cfg: Config, md: MarketData, year: int,
                    add_monthly: bool = True, allow_sell: bool = True,
                    next_check: str = "") -> AccountResult:
    """add_monthly: 이번 달 납입금이 아직 예수금에 없으면 True (예수금 + 납입금으로 계산).
    allow_sell: False 면 매도 조건이어도 이번 달은 매수만 합니다(A안: 매도는 점검월·급락 때만)."""
    targets, glide_note = glide_targets(acc, cfg, year)
    tmap = {t.code: t for t in targets}
    hmap = {h.code: h for h in acc.holdings}
    pos: list[Position] = []
    warnings: list[str] = []
    for code in list(dict.fromkeys([*tmap, *hmap])):
        t, h = tmap.get(code), hmap.get(code)
        price = md.last(yahoo_ticker(code))
        p = Position(code, (t.name if t else "") or (h.name if h else "") or code,
                     t.asset_class if t else "기타", t.risky if t else True,
                     h.qty if h else 0, price, h.avg_price if h else 0, t.weight if t else 0.0)
        p.value = p.qty * (price or p.avg)
        p.cost = p.qty * p.avg
        pos.append(p)
        if price is None:
            warnings.append(f"{p.name}({code}) 시세를 받지 못해 평가액은 평단가로 계산했고, 이 종목은 매수·매도 계산에서 뺐습니다. 종목코드를 확인하세요.")
        elif h and not t and acc.targets:
            warnings.append(f"{p.name}({code})은 목표에 없는 종목이라 매도 대상으로 계산했습니다.")

    value = sum(p.value for p in pos)
    extra = acc.monthly if add_monthly else 0.0
    cash = acc.cash + extra
    total = value + cash
    for p in pos:
        p.weight = p.value / value if value else 0.0

    if not acc.managed or not targets:
        for p in pos:
            p.after_w = p.weight
        return AccountResult(acc, pos, value, cash, cash, "분석만", 0.0, 0.0,
                             sum(p.weight for p in pos if p.risky), warnings, glide_note, add_monthly,
                             "관리여부가 N이거나 목표가 없어 주문은 계산하지 않았습니다.")

    # 분할매수: 남은 횟수로 나눈 만큼만 이번 달에 씀. 나머지는 예수금으로 대기
    held = 0.0
    split_note = ""
    split = acc.split_left if acc.split_left > 0 and cash > 0 else 0
    if split:
        use = cash / split
        held = cash - use
        cash = use
        split_note = (f" 분할매수 {split}회 남음: 현금의 1/{split}인 {use:,.0f}원만 쓰고 {held:,.0f}원은 남겨 둡니다"
                      " (다음 달 [계좌] 분할남은횟수를 1 줄이세요).")

    if acc.method == "정액분할":
        reserve = max(0.0, cash) * cfg.settings.get("현금버퍼", 1) / 100
        cash = _buy_fixed(cash, pos, targets, reserve)
        min_amt = cfg.settings["최소주문금액"]
        for p in pos:
            if 0 < p.order_amt < min_amt:
                cash += p.order_amt
                p.order_qty, p.order_amt = 0, 0.0
        cash += held
        after_total = sum(p.value + p.order_amt for p in pos) + cash
        for p in pos:
            p.after_w = (p.value + p.order_amt) / after_total if after_total else 0.0
        amts = " + ".join(f"{t.name} {t.fixed_amt:,.0f}" for t in targets if t.fixed_amt)
        note = (f"정액분할 계좌: 위험자산은 월정액({amts})까지만 사고, 남는 현금은 모두 안전자산을 삽니다. "
                "1주가 안 되는 남은 돈은 다음 달로 이월됩니다. 매도는 하지 않습니다." + split_note)
        return AccountResult(acc, pos, value, acc.cash + extra, cash, "정액분할", 0.0,
                             sum(t.weight for t in targets if t.risky), sum(p.after_w for p in pos if p.risky),
                             warnings, glide_note, add_monthly, note, reserve, held)

    target_val = {p.code: p.target_w * total for p in pos}
    if split:  # 목표는 전체 금액 기준, 이번 달은 종목마다 부족분의 1/남은횟수만 채움
        target_val = {p.code: p.value + (target_val[p.code] - p.value) / split if target_val[p.code] > p.value
                      else target_val[p.code] for p in pos}
    tradable = [p for p in pos if p.price]
    drifts = {p.code: (p.value / total - p.target_w) if total else 0.0 for p in tradable}
    max_drift = max((abs(d) for d in drifts.values()), default=0.0)
    band = acc.band / 100
    over = [p for p in tradable if drifts[p.code] > band]
    under = [p for p in tradable if drifts[p.code] < -band]
    need = sum(max(0.0, target_val[p.code] - p.value) for p in under)
    band_txt = f"±{acc.band:g}%p"

    has_excess = any(p.value > target_val[p.code] + p.price for p in tradable)
    wants_sell = bool(over or (under and need > cash + 1 and has_excess))
    sell_blocked = wants_sell and not allow_sell
    if wants_sell and allow_sell:
        mode = "매도 포함"
        if over:
            worst = max(over, key=lambda x: drifts[x.code])
            note = f"{worst.name}이(가) 목표보다 {drifts[worst.code]*100:.1f}%p 많아(기준 {band_txt}) 넘친 만큼 팔아 부족한 종목을 삽니다."
        else:
            note = f"목표보다 {band_txt} 넘게 부족한 종목이 있는데 현금으로 다 채울 수 없어, 목표보다 많은 종목을 일부 팔아 채웁니다."
        for p in tradable:
            excess = p.value - target_val[p.code]
            if excess > 0:
                n = int(p.qty) if p.target_w == 0 else math.floor(excess / p.price)
                n = min(n, int(p.qty))
                if n > 0 and (n * p.price >= cfg.settings["최소주문금액"] or p.target_w == 0):
                    p.order_qty -= n
                    p.order_amt -= n * p.price
                    cash += n * p.price
    else:
        mode = "매수만"
        if sell_blocked:
            note = (f"목표에서 {band_txt} 넘게 벗어난 종목이 있지만, A안 규칙상 매도는 점검월({next_check})이나 "
                    "급락 때만 합니다. 이번 달은 현금으로 부족한 종목만 삽니다.")
        elif total <= 0:
            note = "보유 종목과 현금이 없어 이번 달 주문이 없습니다. [계좌] 시트 현금 칸을 확인하세요."
        elif under and need > cash + 1:
            note = f"목표보다 {band_txt} 넘게 부족한 종목이 있습니다. 팔 종목이 없어 현금으로 살 수 있는 만큼만 삽니다."
        elif under:
            note = f"목표보다 {band_txt} 넘게 부족한 종목이 있지만 이번 달 현금으로 채울 수 있어 팔지 않고 삽니다."
        else:
            note = f"모든 종목이 목표 {band_txt} 안에 있어 현금으로 부족한 종목만 삽니다."

    # 체결 시점 가격 상승 대비 여유 현금 (설정 현금버퍼%)
    reserve = max(0.0, cash) * cfg.settings.get("현금버퍼", 1) / 100
    cap = cfg.settings["IRP위험자산한도"] / 100 if acc.kind == "IRP" else None
    cash = _buy(cash - reserve, pos, target_val, cap) + reserve + held

    # 최소 주문금액 미만 매수 취소
    min_amt = cfg.settings["최소주문금액"]
    for p in pos:
        if 0 < p.order_amt < min_amt:
            cash += p.order_amt
            p.order_qty, p.order_amt = 0, 0.0

    after_total = sum(p.value + p.order_amt for p in pos) + cash
    for p in pos:
        p.after_w = (p.value + p.order_amt) / after_total if after_total else 0.0
    risky_target = sum(t.weight for t in targets if t.risky)
    risky_after = sum(p.after_w for p in pos if p.risky)
    if acc.kind == "IRP":
        lim = cfg.settings["IRP위험자산한도"] / 100
        if risky_target > lim + 1e-9:
            warnings.append(f"IRP 목표의 위험자산 비중이 {risky_target*100:.0f}%로 법정 한도 {lim*100:.0f}%를 넘습니다. [목표] 시트를 고치세요.")
        elif risky_after > lim + 1e-6:
            warnings.append(f"가격이 올라 IRP 위험자산 비중이 {risky_after*100:.1f}%로 한도 {lim*100:.0f}%를 넘었습니다. "
                            "이미 가진 것은 그대로 둬도 되지만 위험자산은 새로 살 수 없어, 이번 달은 안전자산만 샀습니다.")
    spare = cash - held  # 분할매수로 남겨 둔 돈은 '남는 현금'으로 보지 않음
    if spare > max(min_amt, reserve) * 3 and mode != "분석만":
        cheapest = min((p.price for p in tradable if p.target_w > 0), default=None)
        if cheapest and spare >= cheapest:
            if any(p.price is None and p.target_w > 0 for p in pos):
                warnings.append(f"주문 후 현금 {spare:,.0f}원이 남습니다. 시세를 받지 못한 종목 몫은 사지 않고 현금으로 남겼습니다.")
            elif acc.kind == "IRP" and risky_after >= cfg.settings["IRP위험자산한도"] / 100 - 0.01:
                warnings.append(f"주문 후 현금 {spare:,.0f}원이 남습니다. 위험자산은 한도까지 찼고 안전자산은 목표에 도달했습니다.")
            else:
                warnings.append(f"주문 후 현금 {spare:,.0f}원이 남습니다. 모든 종목이 목표에 도달해 더 사지 않았습니다.")
    return AccountResult(acc, pos, value, acc.cash + extra, cash, mode, max_drift,
                         risky_target, risky_after, warnings, glide_note, add_monthly, note + split_note, reserve, held)


# ------------------------------------------------------------------ 가계 70:30 점검 (A안)
@dataclass
class HouseholdCheck:
    goal: float                  # 올해 가계 위험자산 목표 (0~1)
    safe_lo: float
    safe_hi: float
    risky_now: float
    risky_after: float
    total_after: float
    check_month: bool
    crash: bool
    sp_1m: float | None
    status: str                  # 범위 안 / 안전 과다 / 안전 부족
    action: str
    move: float = 0.0            # 즉시 맞출 때 옮길 금액
    months: int = 0              # 적립금만으로 맞출 때 걸리는 개월 수
    per_account: list[tuple[str, str, float]] = field(default_factory=list)
    drop_trigger: float | None = None   # 주식이 이만큼 변하면 안전 비중이 상한을 넘음
    rise_trigger: float | None = None
    next_check: str = ""
    by_class: list[tuple[str, bool, float, float]] = field(default_factory=list)


def sp500_1m(md: MarketData) -> float | None:
    return period_return(md.close.get("^GSPC"), 1)


def is_check_month(cfg: Config, month: int) -> bool:
    return month in cfg.settings["점검월목록"]


def next_check_label(cfg: Config, month: int) -> str:
    ms = cfg.settings["점검월목록"]
    nxt = next((m for m in ms if m >= month), ms[0])
    return f"{nxt}월"


def household_check(results: list[AccountResult], cfg: Config, md: MarketData, year: int, month: int,
                    check_month: bool, crash: bool) -> HouseholdCheck:
    """모든 계좌를 합쳐 위험:안전 비중을 봅니다. 대기 현금은 안전자산으로 셉니다.

    '주문 후' 비중에서 분할매수로 남겨 둔 현금은 그 계좌 목표 비중대로 나눠 산다고 보고 계산합니다.
    (그러지 않으면 분할매수 중에는 늘 안전자산 과다로 보여 국고채를 팔라고 안내하게 됨)"""
    st = cfg.settings
    goal = household_goal(cfg, year)
    lo, hi = st["가계안전하한"] / 100, st["가계안전상한"] / 100
    shift = (1 - goal) - 0.30  # 글라이드로 안전 목표가 오르면 범위도 같이 올림
    lo, hi = lo + shift, hi + shift
    R_now = sum(p.value for r in results for p in r.positions if p.risky)
    T_now = sum(r.value + r.cash_before for r in results)
    R = sum(p.value + p.order_amt for r in results for p in r.positions if p.risky)
    R += sum(r.held * r.risky_target for r in results)
    T = sum(sum(p.value + p.order_amt for p in r.positions) + r.cash_after for r in results)
    S = T - R
    risky_now = R_now / T_now if T_now else 0.0
    risky_after = R / T if T else 0.0
    safe_after = 1 - risky_after
    monthly = sum(r.acc.monthly for r in results)
    cls: dict[tuple[str, bool], list[float]] = {}
    for r in results:
        for p in r.positions:
            v = cls.setdefault((p.asset_class, p.risky), [0.0, 0.0])
            v[0] += p.value
            v[1] += p.value + p.order_amt
        v = cls.setdefault(("현금(대기)", False), [0.0, 0.0])
        v[0] += r.cash_before
        v[1] += r.cash_after
    by_class = sorted(((k[0], k[1], v[0] / T_now if T_now else 0, v[1] / T if T else 0) for k, v in cls.items()),
                      key=lambda x: (not x[1], -x[3]))

    hc = HouseholdCheck(goal, lo, hi, risky_now, risky_after, T, check_month, crash, sp500_1m(md),
                        "범위 안", "", by_class=by_class)
    if R > 0:
        hc.drop_trigger = (S / hi - S) / R - 1
        hc.rise_trigger = (S / lo - S) / R - 1
    # 매도·매수를 맡을 계좌: 위험·안전 종목을 모두 가진 연금계좌(정액분할 제외)
    movers = [r for r in results if r.acc.kind in ("연금저축", "IRP") and r.mode not in ("분석만", "정액분할")
              and any(p.risky for p in r.positions) and any(not p.risky for p in r.positions)]

    if safe_after > hi:
        hc.status = "안전 과다"
        hc.move = goal * T - R
        hc.months = math.ceil((goal * S - (1 - goal) * R) / (1 - goal) / monthly) if monthly else 0
        src = {r.acc.name: sum(p.value + p.order_amt for p in r.positions if not p.risky) for r in movers}
        tot = sum(src.values())
        hc.per_account = [(n, "국고채·금·현금 → 주식", hc.move * v / tot) for n, v in src.items() if tot and v > 0]
    elif safe_after < lo:
        hc.status = "안전 부족"
        hc.move = R - goal * T
        hc.months = math.ceil(((1 - goal) * R - goal * S) / goal / monthly) if monthly else 0
        src = {r.acc.name: sum(p.value + p.order_amt for p in r.positions if p.risky) for r in movers}
        tot = sum(src.values())
        hc.per_account = [(n, "주식 → 국고채·금", hc.move * v / tot) for n, v in src.items() if tot and v > 0]

    band = f"안전 {lo*100:.0f}~{hi*100:.0f}%"
    hc.next_check = next_check_label(cfg, month % 12 + 1 if check_month else month)
    if crash:
        lead = (f"급락 점검: S&P500이 한 달 새 {abs(hc.sp_1m)*100:.1f}% 빠져(기준 -{st['급락기준']:g}%) "
                "분기 말을 기다리지 않고 지금 점검합니다. ")
    elif check_month:
        lead = "이번 달은 분기 점검월입니다. "
    else:
        lead = f"점검월이 아니라 확인만 합니다(다음 점검 {hc.next_check}). "
    act_now = check_month or crash
    if hc.status == "범위 안":
        hc.action = lead + f"주문 후 가계 비중이 {band} 안이라 매도 없이 정기 매수만 합니다."
        if crash:
            hc.action += " 이번 달 적립금은 주식 쪽(S&P500·배당다우)에 먼저 넣으세요. CMA 비상금은 쓰지 않습니다."
    elif act_now and hc.months <= 3:
        hc.action = lead + (f"가계 비중이 {band}를 벗어났지만 적립금만으로 약 {hc.months}개월이면 맞출 수 있어, "
                            "팔지 않고 다음 달부터 적립금을 부족한 쪽에 먼저 넣습니다.")
    elif act_now:
        how = "절반은 이번 매수일에, 나머지는 다음 달 매수일에 나눠" if crash else "이번 매수일에"
        hc.action = lead + (f"가계 비중이 {band}를 벗어났고 적립금만으로는 {hc.months}개월이 걸립니다. "
                            f"아래 계좌에서 {how} 매도·매수해 목표 비율({goal*100:.0f}:{(1-goal)*100:.0f})에 맞추세요 "
                            "(연금계좌 안 매매는 과세 없음). ISA는 의무보유라 건드리지 않습니다.")
    else:
        hc.action = lead + f"가계 비중이 {band}를 벗어났습니다. {hc.next_check} 점검 때 다시 확인하고, 그때까지는 적립금을 부족한 쪽에 먼저 넣으세요."
    return hc


# ------------------------------------------------------------------ 종목 점검 · 분배금
@dataclass
class EtfReview:
    code: str
    name: str
    price: float | None
    rets: dict[str, float | None]
    bench: str
    bench_12m: float | None
    diff_12m: float | None
    div_ttm: float
    div_prev: float
    yld: float | None
    fee: float | None
    flags: list[str]


def ttm_dividends(md: MarketData, ticker: str) -> tuple[float, float]:
    d = md.dividends.get(ticker)
    if d is None or d.empty:
        return 0.0, 0.0
    end = md.asof
    d = d[d.index <= end].sort_index()
    recent = d[d.index > end - pd.Timedelta(days=400)]
    if len(recent) >= 10:  # 월배당: 지급일이 하루씩 밀려도 정확하게 최근 12회 합
        cur = d.iloc[-12:].sum()
        older = d.iloc[-24:-12]
        prev = older.sum() if len(older) == 12 else 0.0
    else:
        cur = d[d.index > end - pd.Timedelta(days=365)].sum()
        prev = d[(d.index > end - pd.Timedelta(days=730)) & (d.index <= end - pd.Timedelta(days=365))].sum()
    return float(cur), float(prev)


def review_etfs(cfg: Config, md: MarketData) -> list[EtfReview]:
    s = cfg.settings
    seen: dict[str, Target | None] = {}
    for a in cfg.accounts:
        for t in a.targets:
            seen.setdefault(t.code, t)
        for h in a.holdings:
            seen.setdefault(h.code, None)
    fx = md.adj.get("KRW=X")
    out = []
    for code, t in seen.items():
        yt = yahoo_ticker(code)
        adj = md.adj.get(yt)
        rets = {k: period_return(adj, d) for k, d in PERIODS.items()}
        b12 = diff = None
        bench = t.bench if t else ""
        if bench and bench in md.adj:
            bs = md.adj[bench].dropna()
            if t.bench_krw and fx is not None and not fx.dropna().empty:
                bs = (bs * fx.dropna().reindex(bs.index, method="ffill")).dropna()
            b12 = period_return(bs, 12)
            if b12 is not None and rets["12개월"] is not None:
                diff = rets["12개월"] - b12
        cur, prev = ttm_dividends(md, yt)
        price = md.last(yt)
        flags = []
        if diff is not None and diff < -s["종목부진기준"] / 100:
            flags.append(f"12개월 수익률이 비교지수보다 {abs(diff)*100:.1f}%p 낮음")
        if prev > 0 and cur < prev * 0.9:
            flags.append(f"분배금이 1년 전보다 {(1-cur/prev)*100:.0f}% 줄었음")
        fee = t.fee if t else None
        if fee is not None and fee > s["보수경고기준"]:
            flags.append(f"총보수 {fee:.2f}%: 같은 지수의 더 싼 ETF가 있는지 확인")
        if t is None:
            flags.append("목표에 없는 보유 종목")
        out.append(EtfReview(code, cfg.name_of(code), price, rets, bench, b12, diff, cur, prev,
                             cur / price if price and cur else None, fee, flags))
    return out


def dividend_summary(results: list[AccountResult], md: MarketData) -> dict:
    """현재 보유 기준과 이번 달 주문 반영 후 기준 예상 월 분배금."""
    now = after = 0.0
    by_acc = []
    for r in results:
        a_now = a_after = 0.0
        for p in r.positions:
            ttm, _ = ttm_dividends(md, yahoo_ticker(p.code))
            a_now += p.qty * ttm
            a_after += (p.qty + p.order_qty) * ttm
        by_acc.append((r.acc.name, a_now / 12, a_after / 12))
        now += a_now
        after += a_after
    return {"monthly_now": now / 12, "monthly_after": after / 12, "by_account": by_acc}
