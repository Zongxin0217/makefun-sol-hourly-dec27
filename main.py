import sys, json, math
from collections import defaultdict, deque

hist = defaultdict(lambda: deque(maxlen=96))
peak_equity = 0.0
bar_count = 0
last_rebalance = -99

def num(x, default=0.0):
    try:
        v = float(x)
        return v if math.isfinite(v) else default
    except Exception:
        return default

def bars_of(msg):
    out = {}
    b = msg.get("bars") or msg.get("bar") or []
    if isinstance(b, dict):
        items = b.items()
        for sym, bar in items:
            if isinstance(bar, dict):
                out[str(sym)] = bar
            elif isinstance(bar, (int, float)):
                out[str(sym)] = {"close": bar}
    elif isinstance(b, list):
        for bar in b:
            if isinstance(bar, dict):
                sym = bar.get("symbol") or bar.get("asset") or bar.get("ticker") or bar.get("pair")
                if sym:
                    out[str(sym)] = bar
    return out

def close_of(bar):
    for k in ("close", "c", "price", "last"):
        if k in bar:
            return num(bar[k])
    return 0.0

def account_of(msg):
    a = msg.get("account") or msg.get("portfolio") or {}
    cash = num(a.get("cash", a.get("cash_usdc", a.get("usdc", 0))))
    equity = num(a.get("equity", a.get("value", a.get("total_value", 0))))
    pos = {}
    p = a.get("positions") or a.get("holdings") or {}
    if isinstance(p, dict):
        for sym, v in p.items():
            if isinstance(v, dict):
                q = num(v.get("qty", v.get("quantity", v.get("amount", 0))))
                val = num(v.get("value", v.get("value_usdc", 0)))
            else:
                q, val = num(v), 0.0
            if q:
                pos[str(sym)] = (q, val)
    elif isinstance(p, list):
        for v in p:
            if isinstance(v, dict):
                sym = v.get("symbol") or v.get("asset")
                q = num(v.get("qty", v.get("quantity", v.get("amount", 0))))
                if sym and q:
                    pos[str(sym)] = (q, num(v.get("value", 0)))
    return cash, equity, pos

def ret(series, n):
    if len(series) <= n or series[-1-n] <= 0:
        return 0.0
    return series[-1] / series[-1-n] - 1.0

def vol(series, n=24):
    s = list(series)[-n-1:]
    rs = [math.log(s[i]/s[i-1]) for i in range(1, len(s)) if s[i] > 0 and s[i-1] > 0]
    if len(rs) < 4:
        return 0.01
    m = sum(rs)/len(rs)
    return max(0.002, math.sqrt(sum((r-m)**2 for r in rs)/len(rs)))

def main():
    global peak_equity, bar_count, last_rebalance
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        t = msg.get("type")
        if t == "done":
            break
        if t == "hello":
            continue
        if t != "batch":
            continue
        bar_count += 1
        bars = bars_of(msg)
        prices = {}
        for sym, bar in bars.items():
            c = close_of(bar)
            if c > 0 and "USDC" != sym.upper():
                prices[sym] = c
                hist[sym].append(c)
        cash, equity, pos = account_of(msg)
        if equity <= 0:
            equity = cash + sum((val if val > 0 else q * prices.get(sym, 0)) for sym, (q, val) in pos.items())
        if equity <= 0:
            equity = 10000.0
            cash = cash or equity
        peak_equity = max(peak_equity, equity)
        drawdown = 1.0 - equity / peak_equity if peak_equity > 0 else 0.0
        orders = []
        scored = []
        for sym, series in hist.items():
            if sym not in prices or len(series) < 8:
                continue
            s = list(series)
            ema = s[0]
            for x in s[1:]:
                ema = 0.12 * x + 0.88 * ema
            score = (0.45 * ret(s, 6) + 0.35 * ret(s, 18) + 0.20 * ret(s, 36)) / (vol(s) * 6)
            if prices[sym] > ema:
                score += 0.15
            scored.append((score, sym))
        scored.sort(reverse=True)
        breadth = (sum(1 for sc, _ in scored if sc > 0) / len(scored)) if scored else 0.0
        exposure = 0.92 if breadth >= 0.6 else 0.68 if breadth >= 0.4 else 0.38 if breadth >= 0.2 else 0.12
        if drawdown > 0.08:
            exposure *= 0.45
        elif drawdown > 0.05:
            exposure *= 0.7
        winners = [sym for sc, sym in scored[:4] if sc > -0.2]
        if not winners and scored:
            winners = [scored[0][1]]
            exposure = min(exposure, 0.25)
        weights = {}
        if winners:
            raw = [max(0.15, 1.0 - 0.18 * i) for i in range(len(winners))]
            total = sum(raw)
            cap = 0.46 if len(winners) == 1 else 0.34
            for sym, r in zip(winners, raw):
                weights[sym] = min(cap, exposure * r / total)
        rebalance = bar_count == 1 or bar_count - last_rebalance >= 6 or drawdown > 0.08
        if rebalance and prices:
            last_rebalance = bar_count
            for sym, (q, val) in sorted(pos.items()):
                price = prices.get(sym, 0)
                if price <= 0:
                    continue
                cur = (val if val > 0 else q * price) / equity
                target = weights.get(sym, 0.0)
                if cur - target > 0.04:
                    sell_qty = min(q, (cur - target) * equity / price)
                    if sell_qty * price > 25:
                        orders.append({"symbol": sym, "side": "sell", "qty": round(sell_qty, 8), "max_slippage_bps": 300})
            spendable = max(0.0, cash - 0.02 * equity)
            for sym in winners:
                price = prices[sym]
                q, val = pos.get(sym, (0.0, 0.0))
                cur = (val if val > 0 else q * price) / equity
                need = (weights[sym] - cur) * equity
                if need > 0.04 * equity and spendable > 25:
                    spend = min(need, spendable)
                    orders.append({"symbol": sym, "side": "buy", "qty": round(spend / price, 8), "max_slippage_bps": 200})
                    spendable -= spend
        reply = {"type": "reply", "seq": msg.get("seq"), "orders": orders[:16]}
        sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
        sys.stdout.flush()

if __name__ == "__main__":
    main()
