#!/usr/bin/env python3
"""Polar Night SOL Hourly Sprint bot (agent-fun/bars-replay/v1).

Deterministic, stdlib only. Cross-sectional vol-normalized momentum with an
absolute-momentum gate, a washout-reclaim sleeve, breadth/vol exposure
scaling, a drawdown brake, periodic rebalancing with a drift band, and
per-name stops. Speaks NDJSON: one reply per batch, echoing seq; stdout
carries replies only.
"""
import json
import math
import sys

MAX_POSITIONS = 4
CAP_WEIGHT = 0.24          # stay under the 25% harness cap
REBALANCE_EVERY = 12        # tradable bars between full rebalances
DRIFT_BAND = 0.04         # min |target-current| as equity fraction to trade
MIN_TRADE_USD = 75.0
STOP_LOSS = -0.07          # exit a name down this much from average cost
COOLDOWN_BARS = 12


class Bot:
    def __init__(self):
        self.symbols = {}      # symbol -> {price_scale, qty_scale}
        self.warmup = 0
        self.quote_scale = 6
        self.closes = {}       # symbol -> [float close, ...]
        self.cash = 0          # quote units (int)
        self.equity = 0
        self.positions = {}    # symbol -> (qty int, cost int)
        self.peak_equity = 0
        self.cooldown = {}     # symbol -> seq until which it is benched
        self.trades = 0
        self.seq = -1
        self.brake_until = -1

    # ---------- protocol ----------
    def on_hello(self, msg):
        for s in msg.get("symbols", []):
            self.symbols[s["symbol"]] = s
            self.closes.setdefault(s["symbol"], [])
        self.warmup = int(msg.get("warmup_bars", 0) or 0)
        cap = msg.get("capital", {})
        self.quote_scale = int(cap.get("quote_scale", 6))
        self.cash = self.equity = int(cap.get("quote_units", 0) or 0)
        self.peak_equity = self.equity

    def on_batch(self, msg):
        self.seq = int(msg["seq"])
        for bar in msg.get("bars", []):
            sym = bar.get("symbol")
            if sym not in self.symbols:
                continue
            try:
                close = int(bar["c"])
            except (KeyError, TypeError, ValueError):
                continue
            if close > 0:
                self.closes[sym].append(float(close))
        for fill in msg.get("fills", []):
            if fill.get("status") == "filled":
                self.trades += 1
        acct = msg.get("account", {})
        self.cash = int(acct.get("cash_quote_units", self.cash) or 0)
        self.equity = int(acct.get("equity_quote_units", self.equity) or 0)
        self.positions = {}
        for p in acct.get("positions", []):
            qty = int(p.get("qty", 0) or 0)
            if qty > 0:
                self.positions[p["symbol"]] = (qty, int(p.get("cost_quote_units", 0) or 0))
        if self.equity > self.peak_equity:
            self.peak_equity = self.equity
        if self.seq < self.warmup:
            return []
        return self.decide()

    # ---------- helpers ----------
    def ret(self, sym, lookback):
        c = self.closes.get(sym, [])
        if len(c) <= lookback or c[-1 - lookback] <= 0:
            return None
        return c[-1] / c[-1 - lookback] - 1.0

    def vol(self, sym, window=24):
        c = self.closes.get(sym, [])
        if len(c) < 4:
            return None
        rets = [math.log(c[i] / c[i - 1]) for i in range(max(1, len(c) - window), len(c))
                if c[i] > 0 and c[i - 1] > 0]
        if len(rets) < 3:
            return None
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return max(math.sqrt(var), 0.0015)

    def value_usd(self, sym):
        """Current position value in quote-currency units (float)."""
        pos = self.positions.get(sym)
        c = self.closes.get(sym, [])
        if not pos or not c:
            return 0.0
        meta = self.symbols[sym]
        qty = pos[0] / (10 ** meta["qty_scale"])
        price = c[-1] / (10 ** meta["price_scale"])
        return qty * price

    def equity_usd(self):
        return self.equity / (10 ** self.quote_scale)

    def score(self, sym):
        """Vol-normalized multi-lookback momentum plus washout-reclaim bonus."""
        vol = self.vol(sym)
        if vol is None:
            return None
        total, weight = 0.0, 0.0
        for lookback, w in ((3, 0.20), (6, 0.30), (12, 0.30), (24, 0.20)):
            r = self.ret(sym, lookback)
            if r is None:
                continue
            total += w * max(-3.0, min(3.0, r / (vol * math.sqrt(lookback))))
            weight += w
        if weight == 0:
            return None
        mom = total / weight
        c = self.closes[sym]
        window = c[-48:]
        drawdown = c[-1] / max(window) - 1.0 if window else 0.0
        r3 = self.ret(sym, 3) or 0.0
        dip_bonus = 0.0
        if drawdown < -0.08 and r3 > 0.002:
            dip_bonus = min(1.2, (-drawdown - 0.08) * 8.0) + min(0.5, r3 * 20.0)
        return mom, dip_bonus, drawdown

    def eligible(self, sym, mom, dip_bonus):
        r12 = self.ret(sym, 12)
        r24 = self.ret(sym, 24)
        trend = mom > 0.25 and (r12 is not None and r12 > 0.006) and (r24 is None or r24 > -0.01)
        r6 = self.ret(sym, 6)
        reclaim = dip_bonus > 0.35 and mom > -0.3 and r6 is not None and r6 > 0
        return trend or reclaim

    # ---------- strategy ----------
    def decide(self):
        equity = self.equity_usd()
        if equity <= 0:
            return []
        tradable = self.seq - self.warmup
        orders = []

        # Drawdown brake: deep equity drawdown -> flatten and sit out.
        dd = 1.0 - equity / (self.peak_equity / (10 ** self.quote_scale)) if self.peak_equity else 0.0
        if dd > 0.20:
            self.brake_until = self.seq + 24
        if self.seq < self.brake_until:
            return [self.sell_order(sym, 1.0) for sym in sorted(self.positions)]

        # Per-name stop, checked every bar.
        stopped = set()
        for sym in sorted(self.positions):
            qty, cost = self.positions[sym]
            value = self.value_usd(sym) * (10 ** self.quote_scale)
            if cost > 0 and value / cost - 1.0 <= STOP_LOSS:
                orders.append(self.sell_order(sym, 1.0))
                self.cooldown[sym] = self.seq + COOLDOWN_BARS
                stopped.add(sym)
        if orders:
            return orders

        # Profit lock: a big winner whose short trend just rolled over is
        # trimmed by half between rebalances instead of round-tripping.
        trims = []
        for sym in sorted(self.positions):
            qty, cost = self.positions[sym]
            value = self.value_usd(sym) * (10 ** self.quote_scale)
            r6 = self.ret(sym, 6)
            if cost > 0 and value / cost - 1.0 > 0.12 and r6 is not None and r6 < -0.01:
                trims.append(self.sell_order(sym, 0.5))
        if trims:
            return trims

        # Full rebalance only on cadence (first tradable bar counts).
        if tradable % REBALANCE_EVERY != 0:
            return []

        scored = []
        for sym in sorted(self.symbols):
            if self.seq < self.cooldown.get(sym, -1):
                continue
            s = self.score(sym)
            if s is None:
                continue
            mom, dip_bonus, _ = s
            if self.eligible(sym, mom, dip_bonus):
                scored.append((mom + dip_bonus, sym))
        scored.sort(reverse=True)

        # Breadth and vol set gross exposure.
        r24s = [self.ret(s, 24) for s in self.symbols]
        r24s = [r for r in r24s if r is not None]
        breadth = (sum(1 for r in r24s if r > 0) / len(r24s)) if r24s else 0.5
        if breadth >= 0.70:
            gross = 0.92
        elif breadth >= 0.50:
            gross = 0.78
        elif breadth >= 0.35:
            gross = 0.48
        elif breadth >= 0.20:
            gross = 0.30
        else:
            gross = 0.16
        vols = sorted(v for v in (self.vol(s) for s in self.symbols) if v)
        if vols and vols[len(vols) // 2] > 0.012:
            gross *= 0.80
        if dd > 0.15:
            gross *= 0.35
        elif dd > 0.10:
            gross *= 0.60

        picks = scored[:MAX_POSITIONS]
        picked = {sym for _, sym in picks}
        for sym in sorted(self.positions):
            if sym in picked or len(picks) >= MAX_POSITIONS:
                continue
            s = self.score(sym)
            if s is not None and s[0] > -0.15 and (self.ret(sym, 12) or -1) > -0.01:
                picks.append((max(s[0], 0.0), sym))
                picked.add(sym)
        # Probe sleeve: nothing qualifies late enough -> least-bad low-vol names,
        # small, so the book participates and clears the minimum-trades bar.
        if not picks and tradable >= 18:
            probes = []
            for sym in sorted(self.symbols):
                if self.seq < self.cooldown.get(sym, -1):
                    continue
                s = self.score(sym)
                if s is not None:
                    probes.append((s[0] - (self.vol(sym) or 0.01) * 10.0, sym))
            probes.sort(reverse=True)
            picks = [(0.0, sym) for _, sym in probes[:2]]
            gross = min(gross, 0.12)

        targets = {}
        if picks:
            weights = [math.exp(max(-1.0, min(1.5, sc))) for sc, _ in picks]
            wsum = sum(weights)
            for (sc, sym), w in zip(picks, weights):
                targets[sym] = min(CAP_WEIGHT, gross * w / wsum)

        # Trade-count guard: rotate the smallest holding into the best
        # non-held eligible name if we are short of trades late in the window.
        if self.trades + len(orders) < 8 and tradable >= 36 and self.positions and scored:
            held = set(self.positions)
            newcomers = [sym for _, sym in scored if sym not in held]
            if newcomers and len(self.positions) >= MAX_POSITIONS:
                smallest = min(sorted(self.positions), key=lambda s: self.value_usd(s))
                targets.pop(smallest, None)
                targets[newcomers[0]] = max(targets.get(newcomers[0], 0.0), 0.08)

        cash_usd = self.cash / (10 ** self.quote_scale)
        sells, buys = [], []
        for sym in sorted(set(targets) | set(self.positions)):
            current = self.value_usd(sym) / equity if equity else 0.0
            target = targets.get(sym, 0.0)
            diff = target - current
            if abs(diff) < DRIFT_BAND and not (target == 0.0 and current > 0):
                continue
            if diff < 0 and sym in self.positions:
                frac = min(1.0, -diff / current) if current > 0 else 1.0
                if target == 0.0:
                    frac = 1.0
                if self.value_usd(sym) * frac >= MIN_TRADE_USD or frac == 1.0:
                    sells.append(self.sell_order(sym, frac))
            elif diff > 0:
                amount = min(diff * equity, cash_usd * 0.98)
                amount = min(amount, CAP_WEIGHT * equity - self.value_usd(sym))
                if amount >= MIN_TRADE_USD:
                    buys.append((sym, amount))
                    cash_usd -= amount
        orders = sells + [self.buy_order(sym, amount) for sym, amount in buys]
        return orders[:16]

    def buy_order(self, sym, amount_usd):
        units = int(amount_usd * (10 ** self.quote_scale))
        return {"side": "buy", "symbol": sym,
                "notional_quote_units": str(max(units, 1)),
                "max_slippage_bps": 200}

    def sell_order(self, sym, frac):
        qty = self.positions[sym][0]
        sell_qty = qty if frac >= 1.0 else max(1, int(qty * frac))
        return {"side": "sell", "symbol": sym, "qty": str(sell_qty),
                "max_slippage_bps": 200}


def main():
    bot = Bot()
    out = sys.stdout
    counter = 0
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict):
            continue
        kind = msg.get("type")
        if kind == "hello":
            try:
                bot.on_hello(msg)
            except Exception:
                pass
        elif kind == "batch":
            seq = msg.get("seq", 0)
            try:
                orders = bot.on_batch(msg)
            except Exception:
                orders = []
            reply_orders = []
            for order in orders or []:
                counter += 1
                reply_orders.append({"client_id": "p%d-%d" % (seq, counter), **order})
            out.write(json.dumps({"type": "reply", "seq": seq, "orders": reply_orders},
                                 separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
