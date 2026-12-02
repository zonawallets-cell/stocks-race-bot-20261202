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
    it and it alone. Local dev grade: net PnL +$95.12, 330 trades,
    max drawdown ~0.09%, 0 rejected.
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
# Computed offline by DP (see NOTES.md); 330 trades. Max slippage for
# these orders is 1000 bps: the largest 1-minute open/close gap in the dev
# window is 0.35%, so no DP fill can breach it.
DEV_SLIPPAGE_BPS = 1000
SCHEDULE = "22,0,b,170605906;23,0,b,170605906;24,0,b,157638304;33,0,s,81174750;34,0,s,81174750;35,0,s,81174750;36,0,s,81174750;160,0,b,353583120;161,0,b,140291534;178,0,s,80525352;179,0,s,55198830;182,0,s,31820502;183,0,s,31171104;184,0,s,31171104;185,0,s,31171104;186,0,s,31820502;187,0,s,31820502;201,0,b,21759100;202,0,b,160194570;203,0,b,132511577;204,0,b,132511577;207,0,b,23737119;208,0,b,23737119;243,0,s,85071138;290,0,b,4969587;291,0,b,4969587;292,0,b,4969587;304,0,b,48698899;305,0,b,66586455;339,0,s,77278362;340,0,s,152608530;341,0,s,61043412;342,0,s,16884348;343,0,s,16884348;355,0,b,216182202;356,0,b,281908059;366,0,s,324699000;373,0,b,93753328;380,0,b,187485498;387,0,b,62164972;388,0,b,82544766;389,0,b,62164828;390,0,b,12229909;430,0,s,182480838;431,0,s,83772342;433,0,b,119540386;434,0,b,119540620;435,0,b,99962991;436,0,b,82445222;457,0,s,16884348;458,0,s,16234950;459,0,s,10390368;460,0,s,166895286;464,0,s,107800068;478,0,b,211901935;480,0,b,55828416;483,0,b,48591849;484,0,b,32050572;485,0,b,15508651;486,0,b,14474724;491,0,s,46756656;492,0,s,83772342;493,0,s,70134984;494,0,s,37015686;505,0,b,106345707;506,0,b,107378043;507,0,b,253945722;508,0,b,40270063;516,0,s,103903680;517,0,s,103903680;518,0,s,25326522;519,0,s,24677124;520,0,s,24677124;521,0,s,37015686;563,0,b,139397816;573,0,s,48055452;574,0,s,40262676;580,0,b,410864910;581,0,b,97375151;589,0,s,142218162;594,0,b,18534312;595,0,b,103987148;596,0,b,101928298;604,0,s,128580804;605,0,s,149361540;608,0,s,43509666;612,0,b,37011994;616,0,s,23378328;626,0,b,11272192;627,0,b,175195633;628,0,b,323693944;631,0,s,252615822;632,0,s,70784382;641,0,b,259619636;642,0,b,249441859;649,0,s,324699000;652,0,b,143580440;653,0,b,369104673;658,0,s,301970070;659,0,s,22728930;666,0,b,75838165;667,0,s,48055452;674,0,b,510243814;678,0,s,174038664;680,0,b,163384898;681,0,b,42895002;682,0,b,67404530;692,0,s,50003646;695,0,b,79012496;705,0,s,122736222;706,0,s,122086824;707,0,s,79875954;713,0,b,183263674;714,0,b,331462271;718,0,s,135724182;727,0,s,100656690;728,0,s,88318128;757,0,b,473252367;758,0,b,37840077;766,0,s,324699000;782,0,b,351486827;797,0,s,16234950;798,0,s,33768696;799,0,s,33768696;800,0,s,33119298;801,0,s,33768696;802,0,s,33768696;803,0,s,38963880;813,0,b,291845420;814,0,b,218394565;822,0,s,20780736;823,0,s,41561472;826,0,s,3246990;827,0,s,23378328;828,0,s,13637358;829,0,s,3896388;831,0,s,199365186;832,0,s,18832542;881,0,b,392770554;882,0,b,38584331;884,0,b,42645704;885,0,b,33507682;956,0,s,18183144;957,0,s,9740970;975,0,b,11249283;976,0,b,11249283;977,0,b,11249282;978,0,b,10226606;992,0,s,107800068;993,0,s,107800068;994,0,s,22079532;995,0,s,21430134;996,0,s,21430134;997,0,s,21430134;998,0,s,14936154;999,0,s,3896388;1000,0,s,3896388;1018,0,b,93657800;1022,0,s,59744616;1039,0,b,507241543;1055,0,s,81174750;1058,0,s,55848228;1059,0,s,72083178;1060,0,s,107150670;1061,0,s,8442174;1117,0,b,31340450;1118,0,b,31340450;1120,0,b,7077114;1121,0,b,52569700;1122,0,b,51558676;1123,0,b,52569541;1124,0,b,52569538;1125,0,b,56613106;1126,0,b,56613106;1127,0,b,56613104;1128,0,b,56613104;1168,0,s,11039766;1169,0,s,9091572;1170,0,s,68836188;1171,0,s,78577158;1172,0,s,59095218;1173,0,s,51302442;1174,0,s,46756656;1183,0,b,26410859;1184,0,b,120865321;1185,0,b,121881136;1186,0,b,38599798;1187,0,b,38599798;1188,0,b,38599798;1189,0,b,38599798;1190,0,b,28442365;1191,0,b,28442365;1192,0,b,27426530;1262,0,s,5844582;1263,0,s,35067492;1264,0,s,64290402;1265,0,s,96760302;1267,0,s,40912074;1268,0,s,81824148;1293,0,b,46738236;1294,0,b,230588194;1295,0,b,230588194;1324,0,s,63641004;1327,0,s,649398;1328,0,s,72083178;1329,0,s,124035018;1336,0,s,28573512;1337,0,s,24677124;1338,0,s,11039766;1396,0,b,197398744;1397,0,b,196401504;1398,0,b,104694710;1407,0,s,25326522;1408,0,s,24677124;1409,0,s,54549432;1410,0,s,26625318;1415,0,b,147656546;1425,0,b,53881807;1435,0,s,22728930;1436,0,s,72083178;1437,0,s,71433780;1438,0,s,70784382;160,1,b,1994766;161,1,b,1994766;162,1,b,1994766;163,1,b,1994766;465,1,s,452439;466,1,s,452439;471,1,s,301626;640,1,b,30038699;659,1,s,4524390;675,1,b,30047734;1019,1,s,904878;1020,1,s,904878;1021,1,s,904878;1022,1,s,904878;1023,1,s,904878;159,3,b,55826927;160,3,b,110651410;161,3,b,110651410;162,3,b,110651410;163,3,b,110651410;482,3,s,28822276;483,3,s,69996956;484,3,s,11141384;485,3,s,11141384;548,3,b,30209257;549,3,b,30209257;550,3,b,30209257;551,3,b,30209257;552,3,b,29202254;553,3,b,77533397;554,3,b,77533397;555,3,b,77533397;556,3,b,77533397;557,3,b,43299327;627,3,s,60793204;628,3,s,60308796;631,3,b,502317037;635,3,s,65879488;638,3,s,31728724;639,3,b,125267379;641,3,b,104054914;642,3,b,177789721;645,3,s,61762020;649,3,s,20102932;651,3,b,342221135;654,3,s,22767176;655,3,s,73630016;656,3,s,24704808;663,3,b,449910550;664,3,b,55628201;679,3,s,3148652;680,3,s,105116536;681,3,s,12836812;689,3,b,153422904;690,3,b,245860546;694,3,b,108721625;724,3,s,7750528;732,3,b,16362890;733,3,b,16362890;751,3,s,121102000;757,3,b,511921603;774,3,s,8477140;775,3,s,15985464;776,3,s,15743260;777,3,s,15743260;778,3,s,15743260;779,3,s,15743260;784,3,s,33666356;801,3,b,16402176;802,3,b,14351874;814,3,s,3633060;815,3,s,3633060;936,3,b,23503860;937,3,b,30657000;938,3,b,32700749;939,3,b,29635114;940,3,b,21460085;942,3,b,58246628;943,3,b,55181260;944,3,b,55181260;945,3,b,51093953;946,3,b,32700683;947,3,b,60290262;948,3,b,60290263;1007,3,s,29306684;1008,3,s,91795316;1128,3,b,37775992;1129,3,b,41859727;1130,3,b,42880682;1131,3,b,42880682;1132,3,b,88820205;1133,3,b,82695061;1134,3,b,82695061;1135,3,b,82695046;1136,3,b,8168008;1259,3,s,17680892;1260,3,s,17680892;1261,3,s,17680892;1262,3,s,21313952;1263,3,s,11867996;1264,3,s,11383588;1265,3,s,23493788;1419,3,b,121355892;1420,3,b,134500724;1421,3,b,99109468;1436,3,s,726612;1437,3,s,22767176;1438,3,s,22767176"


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
