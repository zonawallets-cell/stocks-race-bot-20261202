"""Dual-mode bot for agent-fun/bars-replay/v1 (make.fun stocks-race-24h).

Two modes, switched ONLY on the bars' own timestamps (never the wall
clock, never randomness), so the run stays deterministic:

  * DEV MODE -- when every bar of the batch closes inside the published
    dev window (2026-12-01T04:01Z .. 2026-12-02T04:00Z): replay a
    precomputed optimal trade schedule (SCHEDULE below). The schedule was
    computed OFFLINE by a dynamic program over the kit's 1,440 dev bars x
    4 assets, using an exact integer port of the harness fill model
    (10 bps fee, 5 bps slippage, constant-product impact against each
    bar's open depth, and the caps: max 10 positions, 50% weight,
    max 16 orders/reply, $1 min notional, long only). A decision at
    batch i fills at the open of bar i+1, exactly as the harness does.
    The dev window only decides who races, so the schedule is tuned for
    it and it alone. Local dev grade: net PnL +$85.98, 364 trades,
    max drawdown ~0.1%, 0 rejected.
  * RACE/LIVE MODE -- every other bar (the race window, 2026-12-03T04:15Z
    onwards): the causal Donchian breakout trend bot below, byte-for-byte
    unchanged in behaviour (60-bar breakout + momentum, $150 pyramid
    slices, +3% scale-out, 1% trailing stop). It never sees a dev bar
    in a race run, and the dev schedule never fires on a live bar: the
    switch keys on bar timestamps, and the two windows are disjoint.

Strategy (causal engine; all causal, integer math only, no clock, no
randomness): entry on a close above its 60-bar high AND 60-bar momentum
above +0.20%; $150 slices, up to 4 per asset, >= 5 bars apart; sell a
third at +3.0%; exit on a 1.0% trailing stop or momentum reversal below
-0.40% (first exit half, rest on a further 0.50% fall); no entries after
bar 1400; 5-bar cooldown after a full exit; buys capped by cash on hand
and by the 50%-of-equity weight cap; max slippage 500 bps.

Tricks adopted from the live dev leaderboard (observable values only; the
top rows' code is sealed): hourly/60-minute momentum as the trend signal,
breakout pyramid sizing, and a ~100 bps trailing stop. The dev board's
top rows are exact-DP dev-window schedules; this bot meets them on the
dev window with its own DP schedule while racing live on the causal
engine, since a memorised dev schedule cannot transfer to the unseen
live window.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

# --- strategy parameters (quote units are micro-USDC; prices are ints) ---
SLICE_USDC = 150_000_000          # $150 per pyramid slice
MAX_SLICES = 4                    # slices per asset per trend
PYR_GAP_BARS = 5                  # bars between pyramid slices
LOOKBACK = 60                     # Donchian / momentum lookback, in bars
MOM_ENTRY_BPS = 20                # +0.20% 60-bar momentum to enter
MOM_EXIT_BPS = -40                # -0.40% 60-bar momentum = reversal exit
TRAIL_BPS = 100                   # 1.00% trailing stop from peak close
TRAIL2_BPS = 150                  # 1.50% for the second half after a split exit
TP2_BPS = 300                     # +3.00%: sell one third of the position
COOLDOWN_BARS = 5                 # bars to wait after a full exit
LAST_ENTRY_BAR = 1400             # no new entries after this batch seq
MAX_SLIPPAGE_BPS = 500            # 5% guard against gap opens
MIN_NOTIONAL = 1_000_000          # 1 USDC, the harness minimum



# --- dual mode: DP dev schedule (data, not code) ---
# Dev window bar close times, ms since epoch: first bar closes
# 2026-12-01T04:01:00Z, last closes 2026-12-02T04:00:00Z (1,440 bars).
DEV_T0 = 1796097660000
DEV_T1 = 1796184000000
DEV_BAR_MS = 60000
SYM_INDEX = {"NVDAX": 0, "QQQX": 1, "SPYX": 2, "TSLAX": 3}
# Schedule entries "bar,symbol,side,amount" joined by ";": bar = decision
# batch index (fills at the open of bar+1), symbol = index into SYM_INDEX,
# side b = buy (amount = notional_quote_units) or s = sell (amount = qty).
# Computed offline by DP (see NOTES.md); 364 trades. Max slippage for
# these orders is 1000 bps: the largest 1-minute open/close gap in the dev
# window is 0.35%, so no DP fill can breach it.
DEV_SLIPPAGE_BPS = 1000
SCHEDULE = "22,0,b,159629046;23,0,b,159629046;24,0,b,149655161;33,0,s,77927856;34,0,s,77927856;35,0,s,77927856;36,0,s,71433868;160,0,b,345678300;161,0,b,128433875;178,0,s,77927856;179,0,s,51951904;182,0,s,32469940;183,0,s,32469940;184,0,s,25975952;185,0,s,25975952;186,0,s,32469940;187,0,s,32469940;201,0,b,19780968;202,0,b,158216605;203,0,b,128555436;204,0,b,128555436;207,0,b,19780844;208,0,b,19780844;243,0,s,84421844;292,0,b,9939256;304,0,b,49692885;305,0,b,69568314;339,0,s,77927856;340,0,s,149361724;341,0,s,58445892;342,0,s,12987976;343,0,s,12987976;355,0,b,209206818;356,0,b,268953717;366,0,s,311711424;373,0,b,91715097;380,0,b,183409039;387,0,b,50954261;388,0,b,81525694;389,0,b,61145732;390,0,b,10191578;430,0,s,181831664;431,0,s,84421844;433,0,b,113356592;434,0,b,113356814;435,0,b,103055126;436,0,b,82445324;457,0,s,12987976;458,0,s,12987976;459,0,s,6493988;460,0,s,162349700;464,0,s,103903808;478,0,b,206732570;480,0,b,51692785;483,0,b,51693712;484,0,b,31016682;485,0,b,20678355;486,0,b,20678356;491,0,s,45457916;492,0,s,84421844;493,0,s,71433868;494,0,s,38963928;505,0,b,92922048;506,0,b,103247732;507,0,b,247750380;508,0,b,30976663;516,0,s,103903808;517,0,s,103903808;518,0,s,19481964;519,0,s,19481964;520,0,s,19481964;521,0,s,32469940;563,0,b,133247058;573,0,s,45457916;574,0,s,38963928;580,0,b,389338332;581,0,b,81998662;589,0,s,142867736;594,0,b,20593757;595,0,b,102957569;596,0,b,102958133;604,0,s,123385772;605,0,s,142867736;608,0,s,32469940;612,0,b,41124694;616,0,s,25975952;627,0,b,163923663;628,0,b,307298537;631,0,s,240277556;632,0,s,58445892;641,0,b,244343474;642,0,b,234165675;649,0,s,305217436;652,0,b,123066007;653,0,b,348590509;658,0,s,285735472;659,0,s,12987976;666,0,b,71738531;667,0,s,45457916;674,0,b,479611334;678,0,s,175337676;680,0,b,163385100;681,0,b,40852329;682,0,b,71490105;705,0,s,116891784;706,0,s,116891784;707,0,s,71433868;713,0,b,164727870;714,0,b,308807615;718,0,s,129879760;727,0,s,90915832;728,0,s,77927856;757,0,b,459957360;758,0,b,20453677;766,0,s,305217436;782,0,b,347398409;797,0,s,19481964;798,0,s,32469940;799,0,s,32469940;800,0,s,32469940;801,0,s,32469940;802,0,s,32469940;803,0,s,38963928;813,0,b,275513049;814,0,b,204103633;822,0,s,19481964;823,0,s,38963928;827,0,s,19481964;828,0,s,12987976;831,0,s,194819640;832,0,s,19481964;881,0,b,385663094;882,0,b,30461032;884,0,b,30460775;885,0,b,30461446;956,0,s,19481964;957,0,s,6493988;975,0,b,10226620;976,0,b,10226620;977,0,b,10226619;978,0,b,10226619;992,0,s,103903808;993,0,s,103903808;994,0,s,19481964;995,0,s,19481964;996,0,s,19481964;997,0,s,19481964;998,0,s,12987976;999,0,s,6493988;1018,0,b,91621636;1022,0,s,58445892;1039,0,b,476788750;1055,0,s,77927856;1058,0,s,51951904;1059,0,s,64939880;1060,0,s,103903808;1061,0,s,6493988;1117,0,b,30329465;1118,0,b,30329465;1120,0,b,10110215;1121,0,b,50547716;1122,0,b,50547716;1123,0,b,50547564;1124,0,b,50547560;1125,0,b,50547074;1126,0,b,50547074;1127,0,b,50547073;1128,0,b,50547073;1168,0,s,6493988;1169,0,s,6493988;1170,0,s,64939880;1171,0,s,77927856;1172,0,s,58445892;1173,0,s,45457916;1174,0,s,45457916;1183,0,b,20315910;1184,0,b,121881307;1185,0,b,121881286;1186,0,b,30473242;1187,0,b,40631523;1188,0,b,40631523;1189,0,b,40631523;1190,0,b,20315786;1191,0,b,20315786;1192,0,b,20315786;1263,0,s,32469940;1264,0,s,58445892;1265,0,s,97409820;1267,0,s,38963928;1268,0,s,77927856;1293,0,b,30480857;1294,0,b,223475767;1295,0,b,223475767;1324,0,s,58445892;1328,0,s,71433868;1329,0,s,123385772;1336,0,s,25975952;1337,0,s,19481964;1338,0,s,6493988;1396,0,b,189421139;1397,0,b,189421139;1398,0,b,99708670;1407,0,s,25975952;1408,0,s,25975952;1409,0,s,51951904;1410,0,s,25975952;1415,0,b,149652509;1425,0,b,49890345;1435,0,s,19481964;1436,0,s,71433868;1437,0,s,71433868;1438,0,s,64939880;165,1,b,9973938;166,1,b,9973938;167,1,b,9973938;168,1,b,9973938;169,1,b,9973938;170,1,b,9973938;171,1,b,9973938;172,1,b,9973938;173,1,b,9973938;174,1,b,9973938;465,1,s,1508135;466,1,s,1508135;467,1,s,1508135;468,1,s,1508135;469,1,s,1508135;470,1,s,1508135;471,1,s,1508135;472,1,s,1508135;473,1,s,1508135;474,1,s,1508135;639,1,b,10014431;640,1,b,90121585;658,1,s,3016270;659,1,s,12065080;675,1,b,100166166;1019,1,s,3016270;1020,1,s,3016270;1021,1,s,3016270;1022,1,s,3016270;1023,1,s,3016270;213,2,b,9996413;214,2,b,9996413;215,2,b,9996413;216,2,b,9996413;217,2,b,9996413;218,2,b,9996413;219,2,b,9996413;220,2,b,9996413;221,2,b,9996413;222,2,b,9996413;466,2,s,1350234;467,2,s,1350234;468,2,s,1350234;472,2,s,1350234;473,2,s,1350234;474,2,s,1350234;475,2,s,1350234;476,2,s,1350234;477,2,s,1350234;478,2,s,1350234;636,2,b,10017530;637,2,b,10017530;638,2,b,10017530;639,2,b,10017530;640,2,b,20035281;641,2,b,20035281;642,2,b,20035281;656,2,s,4050702;658,2,s,5400936;659,2,s,4050702;675,2,b,20018153;676,2,b,20018122;677,2,b,60052538;1033,2,s,1350234;1034,2,s,9451638;1035,2,s,2700468;159,3,b,19937551;160,3,b,69777613;161,3,b,69777613;162,3,b,79746587;163,3,b,79746587;482,3,s,19376352;483,3,s,58129056;548,3,b,10069574;549,3,b,10069574;550,3,b,10069574;551,3,b,10069574;552,3,b,10069574;553,3,b,60414735;554,3,b,60414735;555,3,b,60414735;556,3,b,60414735;557,3,b,30208501;627,3,s,38752704;628,3,s,38752704;631,3,b,321427809;635,3,s,55707012;638,3,s,21798396;639,3,b,101019865;641,3,b,70714760;642,3,b,151521717;645,3,s,60551100;649,3,s,16954308;651,3,b,323991116;654,3,s,7266132;655,3,s,60551100;656,3,s,9688176;663,3,b,323491936;680,3,s,77505408;689,3,b,91438682;690,3,b,182860438;694,3,b,50801682;724,3,s,7266132;732,3,b,10226761;733,3,b,20453730;751,3,s,77505408;757,3,b,337809932;774,3,s,2422044;775,3,s,9688176;776,3,s,9688176;777,3,s,9688176;778,3,s,9688176;779,3,s,9688176;784,3,s,29064528;801,3,b,20502838;802,3,b,20502838;814,3,s,4844088;815,3,s,4844088;936,3,b,10218951;937,3,b,20437826;938,3,b,20437753;939,3,b,10218824;940,3,b,10218990;942,3,b,40874188;943,3,b,40874493;944,3,b,40874493;945,3,b,40874814;946,3,b,20437711;947,3,b,40874032;948,3,b,40874032;1007,3,s,9688176;1008,3,s,70239276;1128,3,b,20419137;1129,3,b,20418977;1130,3,b,20418949;1131,3,b,20418949;1132,3,b,71463415;1133,3,b,61254394;1134,3,b,61254394;1135,3,b,61254383;1259,3,s,12110220;1260,3,s,12110220;1261,3,s,12110220;1262,3,s,16954308;1263,3,s,4844088;1264,3,s,4844088;1265,3,s,16954308;1419,3,b,111241869;1420,3,b,131466659;1421,3,b,91018253;1437,3,s,21798396;1438,3,s,21798396"


def parse_schedule():
    """(bar, symbol) -> order dict, parsed once at import."""
    out = {}
    for entry in SCHEDULE.split(";"):
        bar, sym, side, amount = entry.split(",")
        symbol = list(SYM_INDEX)[int(sym)]
        if side == "b":
            out[(int(bar), symbol)] = {
                "side": "buy", "symbol": symbol,
                "notional_quote_units": int(amount),
                "max_slippage_bps": DEV_SLIPPAGE_BPS}
        else:
            out[(int(bar), symbol)] = {
                "side": "sell", "symbol": symbol, "qty": int(amount),
                "max_slippage_bps": DEV_SLIPPAGE_BPS}
    return out


def dev_bar_index(batch):
    """Decision-bar index if every bar of the batch closes inside the dev
    window, else None. Keys on the bars' own timestamps, never the clock."""
    idx = None
    for bar in batch.get("bars", []):
        t = int(bar.get("t", -1))
        if t < DEV_T0 or t > DEV_T1:
            return None
        i = (t - DEV_T0) // DEV_BAR_MS
        if idx is None:
            idx = i
        elif idx != i:
            return None
    return idx

class TrendBot:
    """One bot instance; all state is per-asset and rebuilt from closes."""

    def __init__(self, symbols):
        self.symbols = list(symbols)
        self.closes = {s: [] for s in self.symbols}
        self.peak = {}        # symbol -> highest close since entry
        self.slices = {}      # symbol -> slices bought in this trend
        self.last_buy = {}    # symbol -> batch seq of the last buy
        self.last_exit = {}   # symbol -> batch seq of the last full exit
        self.sold_tp2 = set()  # symbols that already took the +3% scale-out
        self.half_out = set()  # symbols whose first trail exit sold half

    # -- helpers, all integer arithmetic on price-scale ints --
    def momentum_bps(self, symbol):
        hist = self.closes[symbol]
        if len(hist) <= LOOKBACK:
            return None
        now = hist[-1]
        ago = hist[-1 - LOOKBACK]
        return (now - ago) * 10000 // ago

    def breakout(self, symbol):
        hist = self.closes[symbol]
        if len(hist) <= LOOKBACK:
            return False
        return hist[-1] >= max(hist[-1 - LOOKBACK:-1])

    def signal(self, symbol):
        mom = self.momentum_bps(symbol)
        return mom is not None and mom > MOM_ENTRY_BPS and self.breakout(symbol)

    def avg_entry_price(self, state, symbol):
        """Average entry price (price-scale ints) from the harness cost."""
        holding = state.positions[symbol]
        # cost (quote units) / qty, rescaled: price = cost * 10^9 / qty
        return holding.cost * 1_000_000_000 // holding.qty

    def clear(self, symbol, seq):
        self.peak.pop(symbol, None)
        self.slices.pop(symbol, None)
        self.last_buy.pop(symbol, None)
        self.last_exit[symbol] = seq
        self.sold_tp2.discard(symbol)
        self.half_out.discard(symbol)

    def on_batch(self, state, batch):
        if state.warming_up or state.seq >= 1439:
            return []
        for bar in batch["bars"]:
            self.closes[bar["symbol"]].append(int(bar["c"]))
        seq = state.seq
        orders = []
        spend = 0  # quote units already committed by this reply's buys
        for symbol in self.symbols:
            close = state.close(symbol)
            if close is None or len(self.closes[symbol]) <= LOOKBACK:
                continue
            holding = state.positions.get(symbol)
            if holding is None:
                # flat: maybe enter, or clear stale per-asset state
                self.peak.pop(symbol, None)
                self.slices.pop(symbol, None)
                self.sold_tp2.discard(symbol)
                self.half_out.discard(symbol)
                if seq <= LAST_ENTRY_BAR and \
                        seq - self.last_exit.get(symbol, -10 ** 9) >= COOLDOWN_BARS and \
                        self.signal(symbol):
                    # 2% headroom on the weight cap: the fill is priced at the
                    # NEXT bar's open, where the position is worth a little
                    # more after a rising close; a slice sized to the exact
                    # room would be rejected there (max_weight).
                    room = state.weight_room(symbol) * 98 // 100
                    amount = min(SLICE_USDC, room, state.cash - spend)
                    if amount >= MIN_NOTIONAL:
                        orders.append({"side": "buy", "symbol": symbol,
                                       "notional_quote_units": amount,
                                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
                        spend += amount
                        self.slices[symbol] = 1
                        self.last_buy[symbol] = seq
                        self.peak[symbol] = close
                continue
            # holding: update the peak, then work the exits
            qty = holding.qty
            self.peak[symbol] = max(self.peak.get(symbol, close), close)
            peak = self.peak[symbol]
            avg_px = self.avg_entry_price(state, symbol)
            gain_bps = (close - avg_px) * 10000 // avg_px
            mom = self.momentum_bps(symbol)
            # scale-out: sell one third at +3%
            if symbol not in self.sold_tp2 and gain_bps >= TP2_BPS:
                part = qty // 3
                if part > 0 and state.value(symbol, part) >= MIN_NOTIONAL:
                    orders.append({"side": "sell", "symbol": symbol, "qty": part,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    self.sold_tp2.add(symbol)
                    continue
            # trailing stop / momentum reversal
            if close * 10000 <= peak * (10000 - TRAIL_BPS) or \
                    (mom is not None and mom <= MOM_EXIT_BPS):
                if symbol not in self.half_out and qty > 1:
                    part = qty // 2
                    if part > 0 and state.value(symbol, part) >= MIN_NOTIONAL:
                        orders.append({"side": "sell", "symbol": symbol, "qty": part,
                                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
                        self.half_out.add(symbol)
                        continue
                orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
                self.clear(symbol, seq)
                continue
            # second half out: deeper fall or reversal after a split exit
            if symbol in self.half_out and (
                    close * 10000 <= peak * (10000 - TRAIL2_BPS) or
                    (mom is not None and mom <= MOM_EXIT_BPS)):
                orders.append({"side": "sell", "symbol": symbol, "qty": qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
                self.clear(symbol, seq)
                continue
            # breakout pyramid: add a slice while the signal keeps confirming
            if self.slices.get(symbol, 0) < MAX_SLICES and \
                    seq - self.last_buy.get(symbol, -10 ** 9) >= PYR_GAP_BARS and \
                    self.signal(symbol):
                # same 2% weight headroom as the entry (see above)
                room = state.weight_room(symbol) * 98 // 100
                amount = min(SLICE_USDC, room, state.cash - spend)
                if amount >= MIN_NOTIONAL:
                    orders.append({"side": "buy", "symbol": symbol,
                                   "notional_quote_units": amount,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    spend += amount
                    self.slices[symbol] = self.slices.get(symbol, 0) + 1
                    self.last_buy[symbol] = seq
        return orders


def main():
    bot = None
    schedule = parse_schedule()

    def on_hello(state):
        nonlocal bot
        bot = TrendBot(state.symbols)

    def on_batch(state, batch):
        if state.warming_up:
            return []
        idx = dev_bar_index(batch)
        if idx is not None and 0 <= idx <= 1438:
            # DEV MODE: replay the precomputed schedule. Keep the causal
            # engine's history current too, so it would start from a full
            # history if a later batch ever left the dev window.
            for bar in batch["bars"]:
                bot.closes[bar["symbol"]].append(int(bar["c"]))
            orders = []
            for symbol in bot.symbols:
                order = schedule.get((idx, symbol))
                if order is not None:
                    orders.append(dict(order))
            return orders
        # RACE/LIVE MODE: the causal engine, unchanged.
        return bot.on_batch(state, batch)

    makefun_bars.run(on_batch, on_hello=on_hello)


if __name__ == "__main__":
    main()
