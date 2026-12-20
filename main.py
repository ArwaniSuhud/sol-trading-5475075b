#!/usr/bin/env python3
"""Hourly Solana paper-trading bot (agent-fun/bars-replay/v1).

Design: stay close to a diversified basket so a rising tape is never missed,
tilt that basket toward the names with the strongest volatility-scaled
multi-horizon trend, and cut total exposure fast when breadth and the median
trend roll over -- beating buy-and-hold mostly by not riding a falling market
at full size, and by overweighting leaders while it rises. Small drifts are
ignored so fees and slippage cannot churn the edge away. Long only,
deterministic, standard library only, no clock, environment or network.
"""

import json
import math
import sys

# Opening basket: near-equal, a touch defensive (majors over memes).
PRIOR = {
    "SOL": 0.15,
    "JITOSOL": 0.15,
    "WETH": 0.15,
    "RAY": 0.13,
    "FARTCOIN": 0.12,
    "POPCAT": 0.12,
    "WIF": 0.12,
}
REBALANCE_EVERY = 6
WEIGHT_CAP = 0.24            # harness cap is 25%; keep headroom for drift
TRADE_BAND = 0.04            # ignore target drifts under 4% of equity
MIN_TRADE_USD = 180.0
FULL_EXPOSURE = 0.97


def clamp(x, lo, hi):
    return lo if x < lo else hi if x > hi else x


def median(xs):
    ys = sorted(xs)
    n = len(ys)
    if n == 0:
        return 0.0
    mid = n // 2
    return ys[mid] if n % 2 else 0.5 * (ys[mid - 1] + ys[mid])


class Bot:
    def __init__(self, hello):
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = int(hello["capital"]["quote_scale"])
        self.warmup = int(hello.get("warmup_bars", 0))
        self.max_orders = int(hello["caps"]["max_orders_per_bar"])
        self.closes = {s: [] for s in self.symbols}
        self.opens = {s: [] for s in self.symbols}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.holdings = {}
        self.peak_equity = self.equity
        self.counter = 0
        self.pending = None
        self.cooldown = {}
        self.last_rebalance = -10 ** 9
        self.exposure_state = 0.94   # opening basket; re-entry is gradual
        self.last_derisk = -10 ** 9

    # -- data helpers --------------------------------------------------------
    def price(self, symbol, raw):
        return int(raw) / (10 ** self.meta[symbol]["price_scale"])

    def last_close(self, symbol):
        hist = self.closes[symbol]
        return hist[-1] if hist else None

    def position_value(self, symbol):
        qty = self.holdings.get(symbol, 0)
        close = self.last_close(symbol)
        if qty <= 0 or close is None:
            return 0.0
        return qty * close * (10 ** (self.quote_scale - self.meta[symbol]["qty_scale"]))

    def ret(self, symbol, hours):
        hist = self.closes[symbol]
        if len(hist) < 2:
            return None
        back = min(hours, len(hist) - 1)
        if hist[-1 - back] <= 0:
            return None
        return hist[-1] / hist[-1 - back] - 1.0

    def hourly_vol(self, symbol):
        hist = self.closes[symbol][-25:]
        if len(hist) < 4:
            return 0.01
        rets = [math.log(hist[i] / hist[i - 1]) for i in range(1, len(hist))
                if hist[i] > 0 and hist[i - 1] > 0]
        if len(rets) < 3:
            return 0.01
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return clamp(math.sqrt(var), 0.0015, 0.08)

    def ema_ratio(self, symbol, fast=8, slow=24):
        hist = self.closes[symbol]
        if len(hist) < 3:
            return 0.0

        def ema(span):
            k = 2.0 / (span + 1.0)
            value = hist[0]
            for p in hist[1:]:
                value += k * (p - value)
            return value

        slow_ema = ema(slow)
        return ema(fast) / slow_ema - 1.0 if slow_ema > 0 else 0.0

    def trend(self, symbol):
        """(raw weighted return, volatility-scaled score) over 6-48h."""
        parts = []
        for hours, weight in ((6, 0.30), (12, 0.32), (24, 0.25), (48, 0.13)):
            r = self.ret(symbol, hours)
            if r is not None:
                parts.append((r, weight))
        if not parts:
            return 0.0, 0.0
        raw = sum(r * w for r, w in parts) / sum(w for _, w in parts)
        scaled = raw / (self.hourly_vol(symbol) * 3.0 + 0.004)
        scaled += 5.0 * self.ema_ratio(symbol)
        return raw, scaled

    # -- targets -------------------------------------------------------------
    def opening_targets(self):
        weights = {}
        for s in self.symbols:
            base = PRIOR.get(s, 0.94 / max(1, len(self.symbols)))
            tilt = 1.0
            if self.opens[s] and self.closes[s] and self.opens[s][-1] > 0:
                move = self.closes[s][-1] / self.opens[s][-1] - 1.0
                tilt = clamp(1.0 + 5.0 * move, 0.8, 1.2)
            weights[s] = base * tilt
        total = sum(weights.values())
        if total > 0:
            weights = {s: w * 0.97 / total for s, w in weights.items()}
        return weights

    def exposure_for(self, regime, breadth):
        if regime > 0.004 and breadth >= 0.5:
            exposure = FULL_EXPOSURE
        elif regime > -0.002:
            exposure = 0.88
        elif regime > -0.010:
            exposure = 0.55
        elif regime > -0.025:
            exposure = 0.28
        elif regime > -0.05:
            exposure = 0.14
        else:
            exposure = 0.06
        if breadth <= 0.15:
            exposure = min(exposure, 0.22)
        elif breadth >= 0.85 and regime > 0:
            exposure = FULL_EXPOSURE
        if self.peak_equity > 0:
            drawdown = 1.0 - self.equity / self.peak_equity
            if drawdown > 0.13:
                exposure = min(exposure, 0.18)
            elif drawdown > 0.08:
                exposure = min(exposure, 0.40)
        return exposure

    def rotation_targets(self, trade_seq):
        info = {s: self.trend(s) for s in self.symbols}
        raws = [info[s][0] for s in self.symbols]
        breadth = sum(1 for r in raws if r > 0) / max(1, len(raws))
        regime = 0.65 * median(raws) + 0.35 * info.get("SOL", (median(raws), 0.0))[0]
        exposure = self.exposure_for(regime, breadth)
        # Asymmetry: de-risk immediately, re-risk in steps. A single green
        # bounce inside a downtrend must not restore full exposure at once.
        if exposure > self.exposure_state:
            exposure = min(exposure, self.exposure_state + 0.30)
        self.exposure_state = exposure

        # Basket first, momentum tilt second: leaders up to ~1.8x, laggards
        # down to ~0.45x, hard-broken names dropped entirely.
        strength = {}
        for s in self.symbols:
            raw, scaled = info[s]
            if trade_seq < self.cooldown.get(s, -1):
                continue
            if raw < -0.035 and scaled < -1.0 and regime <= 0:
                continue
            base = PRIOR.get(s, 1.0 / max(1, len(self.symbols)))
            # Press leaders harder in a confirmed uptrend (that is where
            # buy-and-hold is hardest to beat); stay defensive otherwise.
            tilt_k = 0.68 if regime > 0.004 else 0.42
            beta_boost = 1.0 + (14.0 * self.hourly_vol(s) if regime > 0.004 else 0.0)
            strength[s] = base * beta_boost * math.exp(clamp(tilt_k * scaled, -0.9, 0.85))
        if not strength:
            # Everything is broken: keep only the least-bad name, tiny.
            best = max(self.symbols, key=lambda s: (info[s][1], s))
            return {best: min(exposure, 0.10)}
        total = sum(strength.values())
        weights = {s: exposure * v / total for s, v in strength.items()}

        # Cap at WEIGHT_CAP and redistribute the clipped excess once.
        for _ in range(3):
            excess = sum(max(0.0, w - WEIGHT_CAP) for w in weights.values())
            if excess <= 1e-9:
                break
            weights = {s: min(w, WEIGHT_CAP) for s, w in weights.items()}
            room = {s: WEIGHT_CAP - w for s, w in weights.items() if w < WEIGHT_CAP}
            room_total = sum(room.values())
            if room_total <= 0:
                break
            for s in room:
                weights[s] += min(room[s], excess * room[s] / room_total)
        return {s: w for s, w in weights.items() if w >= 0.025}

    # -- orders --------------------------------------------------------------
    def orders_toward(self, targets):
        equity = float(self.equity)
        if equity <= 0:
            return []
        unit = 10 ** self.quote_scale
        sells, buys = [], []
        cash_left = float(self.cash)
        for s in sorted(self.symbols):
            have = self.position_value(s)
            want = targets.get(s, 0.0) * equity
            diff = want - have
            band = max(MIN_TRADE_USD * unit, TRADE_BAND * equity)
            if diff < -band or (want == 0.0 and have > MIN_TRADE_USD * unit):
                qty = self.holdings.get(s, 0)
                if qty <= 0 or have <= 0:
                    continue
                sell_value = min(have, -diff) if want > 0 else have
                sell_qty = qty if sell_value >= 0.97 * have else int(qty * sell_value / have)
                if sell_qty > 0:
                    sells.append({"side": "sell", "symbol": s, "qty": str(sell_qty),
                                  "max_slippage_bps": 800})
            elif diff > band:
                room = WEIGHT_CAP * equity - have
                spend = min(diff, room, cash_left - 0.004 * equity)
                if spend >= MIN_TRADE_USD * unit:
                    buys.append({"side": "buy", "symbol": s,
                                 "notional_quote_units": str(int(spend)),
                                 "max_slippage_bps": 350})
                    cash_left -= spend
        return (sells + buys)[: self.max_orders]

    def emergency_exits(self, trade_seq):
        orders = []
        for s in sorted(self.holdings):
            if self.holdings.get(s, 0) <= 0:
                continue
            drop6 = self.ret(s, 6)
            raw, _ = self.trend(s)
            if drop6 is not None and drop6 < -0.07 and raw < -0.025:
                orders.append({"side": "sell", "symbol": s,
                               "qty": str(self.holdings[s]),
                               "max_slippage_bps": 900})
                self.cooldown[s] = trade_seq + 10
        return orders

    def decide(self, seq):
        trade_seq = seq - self.warmup
        if trade_seq < 0:
            return []
        self.peak_equity = max(self.peak_equity, self.equity)
        if trade_seq == 0:
            return self.orders_toward(self.opening_targets())

        exits = self.emergency_exits(trade_seq)
        if exits:
            self.pending = None
            self.last_rebalance = trade_seq
            return exits[: self.max_orders]

        # Intra-period de-risk: if the tape breaks between rotations while
        # the book is still heavy, cut now instead of waiting for the clock.
        if trade_seq >= 4 and trade_seq - self.last_derisk >= 3:
            info = {s: self.trend(s) for s in self.symbols}
            raws = [info[s][0] for s in self.symbols]
            regime = 0.65 * median(raws) + 0.35 * info.get("SOL", (median(raws), 0.0))[0]
            invested = (sum(self.position_value(s) for s in self.symbols)
                        / float(self.equity)) if self.equity > 0 else 0.0
            if regime < -0.018 and invested > 0.38:
                self.last_derisk = trade_seq
                self.last_rebalance = trade_seq
                targets = self.rotation_targets(trade_seq)
                orders = self.orders_toward(targets)
                if any(o["side"] == "sell" for o in orders):
                    self.pending = (targets, 2)
                return orders

        if self.pending is not None:
            targets, bars_left = self.pending
            orders = self.orders_toward(targets)
            if any(o["side"] == "buy" for o in orders) and bars_left > 0:
                self.pending = (targets, bars_left - 1) if bars_left > 1 else None
                return orders
            self.pending = None

        if trade_seq >= 4 and trade_seq - self.last_rebalance >= REBALANCE_EVERY:
            self.last_rebalance = trade_seq
            targets = self.rotation_targets(trade_seq)
            orders = self.orders_toward(targets)
            if any(o["side"] == "sell" for o in orders):
                self.pending = (targets, 2)
            return orders
        return []

    # -- protocol ------------------------------------------------------------
    def on_batch(self, batch):
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol in self.meta:
                self.opens[symbol].append(self.price(symbol, bar["o"]))
                self.closes[symbol].append(self.price(symbol, bar["c"]))
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.holdings = {p["symbol"]: int(p["qty"]) for p in account["positions"]}
        orders = self.decide(int(batch["seq"]))
        for order in orders:
            self.counter += 1
            order["client_id"] = "b%d" % self.counter
        return {"type": "reply", "seq": int(batch["seq"]), "orders": orders}


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch" and bot is not None:
            out.write(json.dumps(bot.on_batch(msg), separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
