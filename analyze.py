# -*- coding: utf-8 -*-
"""油脂油料 & 生猪 主力合约日线技术分析看板生成器
数据源: 新浪财经期货日线接口 (curl 预抓取到 data/*.json)
形态识别: 摆动点结构算法 (头肩顶底 / 双顶双底 / 三角·楔形) + 基础指标 (MA/MACD/RSI/BOLL/ATR/ADX)
"""
import json, os, math, datetime

def _polyfit1(xs, ys):
    """Least-squares linear fit -> [slope, intercept]; pure stdlib, no third-party deps."""
    n = len(xs)
    if n < 2:
        return [0.0, (ys[0] if ys else 0.0)]
    mx = sum(xs) / n; my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den == 0:
        return [0.0, my]
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
    return [slope, my - slope * mx]

def _fmt(x):
    return '—' if x is None else f'{x:.0f}'

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, 'data')
WINDOW = 250        # 图表展示K线数
PIV_K = 4           # 摆动点左右窗口
PIV_LOOKBACK = 600  # 摆动点检测回看根数

SYMBOLS = [
    ('P0',  '棕榈油',   '大商所'),
    ('Y0',  '豆油',     '大商所'),
    ('OI0', '菜籽油',   '郑商所'),
    ('M0',  '豆粕',     '大商所'),
    ('B0',  '豆二',     '大商所'),
    ('RM0', '菜粕',     '郑商所'),
    ('LH0', '生猪',     '大商所'),
    ('JD0', '鸡蛋',     '大商所'),
]
GLOBALS = [
    ('CL',   'WTI原油',    'NYMEX'),
    ('S',    'CBOT美豆',   'CBOT'),
    ('BO',   'CBOT美豆油', 'CBOT'),
    ('SM',   'CBOT美豆粉', 'CBOT'),
    ('C',    'CBOT美玉米', 'CBOT'),
    ('FCPO', 'BMD棕榈油',  'BMD'),
]
SPREADS = [
    ('M-RM', '豆菜粕价差', 'M0', 'RM0'),
    ('Y-OI', '豆菜油价差', 'Y0', 'OI0'),
    ('Y-P',  '豆棕油价差', 'Y0', 'P0'),
    ('OI-P', '菜棕油价差', 'OI0', 'P0'),
]

# ---------------------------------------------------------------- 数据加载
def load_sina(fp):
    txt = open(fp, 'r', encoding='utf-8', errors='ignore').read()
    l = txt.index('[')
    r = txt.rindex(']')
    arr = json.loads(txt[l:r + 1])
    # 兼容两种字段名: 国内短名 d/o/h/l/c/v, 外盘长名 date/open/high/low/close/volume
    bars, seen = [], set()
    for x in arr:
        d = x.get('d') or x.get('date')
        if not d or d in seen:
            continue
        seen.add(d)
        bars.append({'d': d,
                     'o': float(x.get('o') or x.get('open') or 0),
                     'h': float(x.get('h') or x.get('high') or 0),
                     'l': float(x.get('l') or x.get('low') or 0),
                     'c': float(x.get('c') or x.get('close') or 0),
                     'v': float(x.get('v') or x.get('volume') or 0)})
    bars.sort(key=lambda b: b['d'])
    return bars

def make_spread(b1, b2):
    """构造价差日K的真实 OHLC:
    开 = leg1开 - leg2开; 收 = leg1收 - leg2收;
    高 = max(leg1日内价) - min(leg2日内价) (日内价差可达上界);
    低 = min(leg1日内价) - max(leg2日内价) (可达下界), 并夹在 [min(o,c), max(o,c)] 合法区间内"""
    idx = {b['d']: i for i, b in enumerate(b2)}
    bars = []
    for b in b1:
        j = idx.get(b['d'])
        if j is None:
            continue
        x = b2[j]
        o = b['o'] - x['o']
        c = b['c'] - x['c']
        h = max(max(b['o'], b['c']) - min(x['o'], x['c']), o, c)
        l = min(min(b['o'], b['c']) - max(x['o'], x['c']), o, c)
        bars.append({'d': b['d'], 'o': o, 'h': h, 'l': l, 'c': c, 'v': 0.0})
    return bars

# ---------------------------------------------------------------- 指标
def ema(vals, n):
    a = 2.0 / (n + 1)
    out, e = [], None
    for v in vals:
        e = v if e is None else a * v + (1 - a) * e
        out.append(e)
    return out

def sma(vals, n):
    out = [None] * len(vals)
    s = 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out

def rsi(closes, n=14):
    out = [None] * len(closes)
    gains, losses = [], []
    for i in range(1, len(closes)):
        ch = closes[i] - closes[i - 1]
        gains.append(max(ch, 0.0)); losses.append(max(-ch, 0.0))
    if len(gains) < n:
        return out
    ag = sum(gains[:n]) / n
    al = sum(losses[:n]) / n
    out[n] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    for i in range(n, len(gains)):
        ag = (ag * (n - 1) + gains[i]) / n
        al = (al * (n - 1) + losses[i]) / n
        out[i + 1] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    return out

def atr_series(bars, n=14):
    trs = []
    for i, b in enumerate(bars):
        if i == 0:
            trs.append(b['h'] - b['l'])
            continue
        pc = bars[i - 1]['c']
        trs.append(max(b['h'] - b['l'], abs(b['h'] - pc), abs(b['l'] - pc)))
    out = [None] * len(bars)
    if len(trs) < n:
        return out
    a = sum(trs[:n]) / n
    out[n - 1] = a
    for i in range(n, len(trs)):
        a = (a * (n - 1) + trs[i]) / n
        out[i] = a
    return out

def adx_last(bars, n=14):
    m = len(bars)
    if m < 2 * n + 2:
        return None
    tr, pdm, mdm = [], [], []
    for i in range(1, m):
        h, l, ph, pl, pc = bars[i]['h'], bars[i]['l'], bars[i - 1]['h'], bars[i - 1]['l'], bars[i - 1]['c']
        tr.append(max(h - l, abs(h - pc), abs(l - pc)))
        up, dn = h - ph, pl - l
        pdm.append(up if (up > dn and up > 0) else 0.0)
        mdm.append(dn if (dn > up and dn > 0) else 0.0)
    str_ = sum(tr[:n]); sp = sum(pdm[:n]); sm = sum(mdm[:n])
    def wilder(prev, cur):
        return prev - prev / n + cur
    dxs = []
    for i in range(n, len(tr)):
        str_ = wilder(str_, tr[i]); sp = wilder(sp, pdm[i]); sm = wilder(sm, mdm[i])
        if str_ <= 0:
            dxs.append(0.0); continue
        pdi = 100 * sp / str_; mdi = 100 * sm / str_
        s = pdi + mdi
        dxs.append(0.0 if s == 0 else 100 * abs(pdi - mdi) / s)
    if not dxs:
        return None
    a = sum(dxs[:n]) / n
    for i in range(n, len(dxs)):
        a = (a * (n - 1) + dxs[i]) / n
    return a

def macd(closes):
    e12, e26 = ema(closes, 12), ema(closes, 26)
    dif = [a - b for a, b in zip(e12, e26)]
    dea = ema(dif, 9)
    hist = [2 * (a - b) for a, b in zip(dif, dea)]
    return dif, dea, hist

def boll(closes, n=20, k=2):
    mid = sma(closes, n)
    up, lo = [None] * len(closes), [None] * len(closes)
    for i in range(n - 1, len(closes)):
        seg = closes[i - n + 1:i + 1]
        m = mid[i]
        sd = math.sqrt(sum((x - m) ** 2 for x in seg) / n)
        up[i] = m + k * sd
        lo[i] = m - k * sd
    return mid, up, lo

def kdj(bars, n=9):
    """KDJ(9,3,3): K/D 递推平滑, J=3K-2D。返回 (K,D,J) 序列"""
    K, D = 50.0, 50.0
    ok, od, oj = [None] * len(bars), [None] * len(bars), [None] * len(bars)
    for i, b in enumerate(bars):
        seg = bars[max(0, i - n + 1):i + 1]
        lo = min(x['l'] for x in seg)
        hi = max(x['h'] for x in seg)
        rsv = 50.0 if hi <= lo else (b['c'] - lo) / (hi - lo) * 100.0
        K = (2 * K + rsv) / 3
        D = (2 * D + K) / 3
        ok[i], od[i], oj[i] = K, D, 3 * K - 2 * D
    return ok, od, oj

def wr(bars, n=14):
    """威廉指标 %R: 0 附近=超买(收在高位), 80-100=超卖(收在低位)"""
    out = [None] * len(bars)
    for i in range(n - 1, len(bars)):
        seg = bars[i - n + 1:i + 1]
        hi = max(x['h'] for x in seg)
        lo = min(x['l'] for x in seg)
        out[i] = 50.0 if hi <= lo else (hi - bars[i]['c']) / (hi - lo) * 100.0
    return out

def cci(bars, n=20):
    """顺势指标 CCI(20): +100 上方强势, -100 下方弱势"""
    tp = [(b['h'] + b['l'] + b['c']) / 3 for b in bars]
    matp = sma(tp, n)
    out = [None] * len(bars)
    for i in range(n - 1, len(bars)):
        seg = tp[i - n + 1:i + 1]
        m = matp[i]
        md = sum(abs(x - m) for x in seg) / n
        out[i] = 0.0 if md == 0 else (tp[i] - m) / (0.015 * md)
    return out

def obv_series(bars):
    out, acc = [0.0], 0.0
    for i in range(1, len(bars)):
        ch = bars[i]['c'] - bars[i - 1]['c']
        acc += (bars[i]['v'] if ch > 0 else (-bars[i]['v'] if ch < 0 else 0))
        out.append(acc)
    return out

# ---------------------------------------------------------------- 量价分析
def vp_analysis(bars):
    """量比/放量缩量/量价背离/OBV 方向"""
    n = len(bars)
    vols = [b['v'] for b in bars]
    closes = [b['c'] for b in bars]
    v5, v20 = sma(vols, 5), sma(vols, 20)
    ratio = (vols[-1] / v5[-1]) if (v5[-1] and v5[-1] > 0) else None
    if ratio is None:
        vol_note = '量能平常'
    elif ratio >= 1.8:
        vol_note = '显著放量'
    elif ratio >= 1.3:
        vol_note = '温和放量'
    elif ratio <= 0.55:
        vol_note = '明显缩量'
    else:
        vol_note = '量能平常'
    # 5日 vs 前5日: 价与量的方向组合 -> 背离检测
    div, div_txt = None, ''
    if n >= 12 and v5[-1] and v5[-6]:
        c_now = sum(closes[-5:]) / 5.0
        c_prev = sum(closes[-10:-5]) / 5.0
        v_now = v5[-1]
        v_prev = v5[-6]
        price_up = c_now > c_prev * 1.003
        price_dn = c_now < c_prev * 0.997
        vol_shrink = v_now < v_prev * 0.85
        vol_expand = v_now > v_prev * 1.18
        if price_up and vol_shrink:
            div, div_txt = 'top', '近5日价升量缩（量能较前5日萎缩）——追高买盘不足，警惕冲高乏力'
        elif price_dn and vol_expand:
            div, div_txt = 'top', '近5日价跌量增——抛压仍在放量释放，跌势或未完'
        elif price_dn and vol_shrink:
            div, div_txt = 'bot', '近5日价跌量缩——杀跌动能在衰竭，留意止跌企稳信号'
        elif price_up and vol_expand:
            div, div_txt = 'health', '近5日量价齐升——资金持续参与，趋势相对健康'
    obv = obv_series(bars)
    look = min(20, n - 1)
    obv_chg = obv[-1] - obv[-1 - look]
    prc_chg = closes[-1] - closes[-1 - look]
    obv_dir = 'up' if obv_chg > 0 else ('down' if obv_chg < 0 else 'flat')
    prc_dir = 'up' if prc_chg > 0 else ('down' if prc_chg < 0 else 'flat')
    if obv_dir == prc_dir and obv_dir != 'flat':
        obv_txt = f'OBV 近{look}日与价格同向{"上行" if obv_dir=="up" else "下行"}——量能确认当前方向'
    elif obv_dir == 'up' and prc_dir == 'down':
        obv_txt = f'OBV 近{look}日上行但价格下跌——底部承接资金强于表象（底背离倾向）'
    elif obv_dir == 'down' and prc_dir == 'up':
        obv_txt = f'OBV 近{look}日下行但价格上涨——上涨缺乏增量资金（顶背离倾向）'
    else:
        obv_txt = f'OBV 近{look}日走平——多空资金进出大体平衡'
    return {'ratio': ratio, 'vol_note': vol_note, 'div': div, 'div_txt': div_txt,
            'obv_dir': obv_dir, 'obv_txt': obv_txt,
            'v5': v5[-1], 'v20': v20[-1], 'last_v': vols[-1]}

# ---------------------------------------------------------------- 持仓量分析
def oi_analysis(sym, bars, is_spread):
    """读 data/oi_{sym}.json (每日快照累积)。满5天输出增减仓动能解读"""
    if is_spread:
        return None
    fp = os.path.join(DATA_DIR, 'oi_' + sym + '.json')
    try:
        hist = json.load(open(fp, encoding='utf-8'))
    except Exception:
        hist = []
    if not hist:
        return None
    n = len(hist)
    latest = hist[-1]
    base = {'n': n, 'date': latest['d'], 'oi': latest.get('oi'), 'vol': latest.get('vol')}
    if n < 5:
        base['note'] = f'持仓量历史自 {hist[0]["d"]} 起每日自动积累（当前 {n} 天），满 5 天后自动生成增减仓动能解读。'
        return base
    oi5 = latest['oi'] - hist[-6]['oi'] if n >= 6 else latest['oi'] - hist[0]['oi']
    closes = [b['c'] for b in bars]
    dmap = {b['d']: i for i, b in enumerate(bars)}
    i_prev = dmap.get(hist[-6]['d'] if n >= 6 else hist[0]['d'], max(0, len(closes) - 6))
    c5 = closes[-1] - closes[max(0, i_prev - 1)]
    c_up, c_dn = c5 > 0, c5 < 0
    oi_up, oi_dn = oi5 > 0, oi5 < 0
    pct = abs(oi5) / max(1.0, latest['oi']) * 100
    if oi_up and c_up:
        note, score_adj = f'近5日增仓上行（持仓 {oi5:+.0f} 手）：多头主动进攻，上涨有增量资金背书，趋势相对健康', +0.5
    elif oi_dn and c_up:
        note, score_adj = f'近5日减仓上行（持仓 {oi5:+.0f} 手）：上涨主要由空头回补推动，缺乏新多入场，根基偏虚', -0.3
    elif oi_up and c_dn:
        note, score_adj = f'近5日增仓下行（持仓 {oi5:+.0f} 手）：空头主动加码，跌势仍有惯性，勿轻易抄底', -0.5
    else:
        note, score_adj = f'近5日减仓下行（持仓 {oi5:+.0f} 手）：多头止损离场占主导，杀跌动能在衰减，留意空头回补反弹', +0.3
    if pct < 0.5:
        note += '（变化幅度不足0.5%，参考意义有限）'
        score_adj *= 0.4
    base.update({'note': note, 'oi5': oi5, 'c5': c5, 'score_adj': score_adj})
    return base

# ---------------------------------------------------------------- 摆动点
def find_pivots(highs, lows, k=PIV_K):
    n = len(highs)
    raw = []
    for i in range(k, n - k):
        is_h = all(highs[i] > highs[i - j] for j in range(1, k + 1)) and \
               all(highs[i] >= highs[i + j] for j in range(1, k + 1))
        is_l = all(lows[i] < lows[i - j] for j in range(1, k + 1)) and \
               all(lows[i] <= lows[i + j] for j in range(1, k + 1))
        if is_h and not is_l:
            raw.append({'i': i, 'p': highs[i], 't': 'H'})
        elif is_l and not is_h:
            raw.append({'i': i, 'p': lows[i], 't': 'L'})
    out = []
    for p in raw:
        if out and out[-1]['t'] == p['t']:
            if (p['t'] == 'H' and p['p'] >= out[-1]['p']) or (p['t'] == 'L' and p['p'] <= out[-1]['p']):
                out[-1] = p
        else:
            out.append(p)
    return out

def nl_val(T1, T2, i):
    if T2['i'] == T1['i']:
        return T1['p']
    slope = (T2['p'] - T1['p']) / (T2['i'] - T1['i'])
    return T1['p'] + slope * (i - T1['i'])

def fnum(x):
    x = float(x)
    return x if (math.isfinite(x)) else None

def dstr(bars, i):
    return bars[i]['d'] if 0 <= i < len(bars) else '?'

# ---------------------------------------------------------------- 形态: 头肩顶
def detect_hs_top(piv, bars, atrv, n, ws):
    best = None
    for j in range(len(piv) - 5):
        w = piv[j:j + 6]
        if [x['t'] for x in w] != ['L', 'H', 'L', 'H', 'L', 'H']:
            continue
        S1, T1, H, T2, S2 = w[1], w[2], w[3], w[4], w[5]
        if not (H['p'] > S1['p'] and H['p'] > S2['p']):
            continue
        if any(bars[i]['h'] > H['p'] + 1e-9 for i in range(S1['i'], S2['i'] + 1)):
            continue
        if abs(S1['p'] - S2['p']) / max(S1['p'], S2['p']) > 0.06:
            continue
        hclear = H['p'] - nl_val(T1, T2, H['i'])
        if hclear <= 0:
            continue
        sclear = min(S1['p'] - nl_val(T1, T2, S1['i']), S2['p'] - nl_val(T1, T2, S2['i']))
        if sclear < 0.25 * hclear:
            continue
        dt1, dt2 = H['i'] - S1['i'], S2['i'] - H['i']
        if dt1 <= 2 or dt2 <= 2:
            continue
        r = max(dt1, dt2) / min(dt1, dt2)
        if r > 2.6:
            continue
        if S2['i'] < n - 70 or S1['i'] < ws:
            continue
        slope_n = (T2['p'] - T1['p']) / max(1, (T2['i'] - T1['i'])) / H['p']
        steep = abs(slope_n) > 0.0005
        status, conf_i = 'forming', None
        for i in range(S2['i'] + 1, n):
            lv = T2['p'] if steep else nl_val(T1, T2, i)
            if bars[i]['c'] < lv:
                status, conf_i = 'confirmed', i
                break
        if status == 'confirmed' and n - conf_i > 25:
            continue
        if status == 'forming' and bars[-1]['c'] > S2['p']:
            continue  # 价格重新站上右肩 → 形态失败
        sym = 1 - abs(S1['p'] - S2['p']) / max(S1['p'], S2['p']) / 0.06
        tsym = max(0.0, 1 - (r - 1) / 1.6)
        clr = min(1.0, sclear / (0.35 * hclear))
        flat = max(0.0, 1 - abs(slope_n) / 0.002)
        score = round(min(92, 55 + 15 * sym + 14 * tsym + 8 * clr + 5 * flat))
        cand = {'kind': 'hs_top', 'status': status, 'score': score, 'conf_i': conf_i,
                'S1': S1, 'T1': T1, 'H': H, 'T2': T2, 'S2': S2, 'hclear': hclear,
                'steep': steep, 'trigger': T2['p'] if steep else None}
        if best is None or score > best['score']:
            best = cand
    return best

# ---------------------------------------------------------------- 形态: 头肩底
def detect_hs_bottom(piv, bars, atrv, n, ws):
    best = None
    for j in range(len(piv) - 5):
        w = piv[j:j + 6]
        if [x['t'] for x in w] != ['H', 'L', 'H', 'L', 'H', 'L']:
            continue
        S1, T1, H, T2, S2 = w[1], w[2], w[3], w[4], w[5]
        if not (H['p'] < S1['p'] and H['p'] < S2['p']):
            continue
        if any(bars[i]['l'] < H['p'] - 1e-9 for i in range(S1['i'], S2['i'] + 1)):
            continue
        if abs(S1['p'] - S2['p']) / min(S1['p'], S2['p']) > 0.06:
            continue
        hclear = nl_val(T1, T2, H['i']) - H['p']
        if hclear <= 0:
            continue
        sclear = min(nl_val(T1, T2, S1['i']) - S1['p'], nl_val(T1, T2, S2['i']) - S2['p'])
        if sclear < 0.25 * hclear:
            continue
        dt1, dt2 = H['i'] - S1['i'], S2['i'] - H['i']
        if dt1 <= 2 or dt2 <= 2:
            continue
        r = max(dt1, dt2) / min(dt1, dt2)
        if r > 2.6:
            continue
        if S2['i'] < n - 70 or S1['i'] < ws:
            continue
        slope_n = (T2['p'] - T1['p']) / max(1, (T2['i'] - T1['i'])) / H['p']
        steep = abs(slope_n) > 0.0005
        status, conf_i = 'forming', None
        for i in range(S2['i'] + 1, n):
            lv = T2['p'] if steep else nl_val(T1, T2, i)
            if bars[i]['c'] > lv:
                status, conf_i = 'confirmed', i
                break
        if status == 'confirmed' and n - conf_i > 25:
            continue
        if status == 'forming' and bars[-1]['c'] < H['p']:
            continue  # 价格跌破头部 → 形态失败
        sym = 1 - abs(S1['p'] - S2['p']) / min(S1['p'], S2['p']) / 0.06
        tsym = max(0.0, 1 - (r - 1) / 1.6)
        clr = min(1.0, sclear / (0.35 * hclear))
        score = round(min(92, 55 + 15 * sym + 14 * tsym + 8 * clr + 5))
        cand = {'kind': 'hs_bottom', 'status': status, 'score': score, 'conf_i': conf_i,
                'S1': S1, 'T1': T1, 'H': H, 'T2': T2, 'S2': S2, 'hclear': hclear,
                'steep': steep, 'trigger': T2['p'] if steep else None}
        if best is None or score > best['score']:
            best = cand
    return best

# ---------------------------------------------------------------- 形态: 双顶/双底
def detect_double(piv, bars, atrv, n, ws, kind):
    best = None
    for j in range(len(piv) - 2):
        w = piv[j:j + 3]
        if kind == 'top':
            if [x['t'] for x in w] != ['H', 'L', 'H']:
                continue
            P1, T, P2 = w[0], w[1], w[2]
            if abs(P1['p'] - P2['p']) / max(P1['p'], P2['p']) > 0.035:
                continue
            drop = min(P1['p'], P2['p']) - T['p']
            need = max(2.5 * atrv, 0.025 * P2['p'])
            if drop < need:
                continue
            status, conf_i = 'forming', None
            for i in range(P2['i'] + 1, n):
                if bars[i]['c'] < T['p']:
                    status, conf_i = 'confirmed', i
                    break
        else:
            if [x['t'] for x in w] != ['L', 'H', 'L']:
                continue
            P1, T, P2 = w[0], w[1], w[2]
            if abs(P1['p'] - P2['p']) / min(P1['p'], P2['p']) > 0.035:
                continue
            rise = T['p'] - max(P1['p'], P2['p'])
            need = max(2.5 * atrv, 0.025 * P2['p'])
            if rise < need:
                continue
            status, conf_i = 'forming', None
            for i in range(P2['i'] + 1, n):
                if bars[i]['c'] > T['p']:
                    status, conf_i = 'confirmed', i
                    break
        dur = P2['i'] - P1['i']
        if dur < 8:
            continue
        if status == 'forming':
            if kind == 'top' and bars[-1]['c'] > max(P1['p'], P2['p']):
                continue  # 现价已高于双峰 → 结构无效
            if kind == 'bottom' and bars[-1]['c'] < min(P1['p'], P2['p']):
                continue  # 现价已低于双谷 → 结构无效
        if P2['i'] < n - 60 or P1['i'] < ws:
            continue
        if status == 'confirmed' and n - conf_i > 25:
            continue
        if kind == 'top':
            sim = 1 - abs(P1['p'] - P2['p']) / max(P1['p'], P2['p']) / 0.035
        else:
            sim = 1 - abs(P1['p'] - P2['p']) / min(P1['p'], P2['p']) / 0.035
        score = round(min(90, 55 + 20 * sim + (10 if dur >= 15 else 4) + (5 if (drop if kind == 'top' else rise) >= 3 * atrv else 0)))
        cand = {'kind': 'double_' + kind, 'status': status, 'score': score, 'conf_i': conf_i,
                'P1': P1, 'T': T, 'P2': P2, 'neck': T['p']}
        if best is None or score > best['score']:
            best = cand
    return best

# ---------------------------------------------------------------- 形态: 三角 / 楔形
def detect_triangle(piv, bars, atrv, n, ws):
    recent = [p for p in piv if p['i'] >= max(ws, n - 130)]
    highs = [p for p in recent if p['t'] == 'H'][-4:]
    lows = [p for p in recent if p['t'] == 'L'][-4:]
    if len(highs) < 3 or len(lows) < 3:
        return None
    ph = _polyfit1([p['i'] for p in highs], [p['p'] for p in highs])
    pl = _polyfit1([p['i'] for p in lows], [p['p'] for p in lows])
    mh, ml = float(ph[0]), float(pl[0])
    mean_p = bars[-1]['c']
    if mean_p <= 0:
        return None
    th = 0.00035
    def cls(s):
        return 'up' if s > th else ('down' if s < -th else 'flat')
    ch_, cl_ = cls(mh / mean_p), cls(ml / mean_p)
    i0 = min(highs[0]['i'], lows[0]['i'])
    w0 = (ph[0] * i0 + ph[1]) - (pl[0] * i0 + pl[1])
    w1 = (ph[0] * (n - 1) + ph[1]) - (pl[0] * (n - 1) + pl[1])
    if w0 <= 0:
        return None
    conv = 1 - w1 / w0
    if conv < 0.25:
        return None
    if abs(mh - ml) > 1e-12:
        apex_i = float((pl[1] - ph[1]) / (mh - ml))
    else:
        apex_i = n + 50.0
    if ch_ == 'down' and cl_ == 'up':
        name, dirn = '对称三角形', 'watch'
    elif ch_ == 'flat' and cl_ == 'up':
        name, dirn = '上升三角形', 'bull'
    elif cl_ == 'flat' and ch_ == 'down':
        name, dirn = '下降三角形', 'bear'
    elif ch_ == 'up' and cl_ == 'up':
        name, dirn = '上升楔形', 'bear'
    elif ch_ == 'down' and cl_ == 'down':
        name, dirn = '下降楔形', 'bull'
    else:
        name, dirn = '扩散(喇叭)形态', 'watch'
    status, conf_i, bdir = 'forming', None, None
    for i in range(i0, n):
        if bars[i]['c'] > ph[0] * i + ph[1]:
            status, conf_i, bdir = 'confirmed', i, 'up'
            break
        if bars[i]['c'] < pl[0] * i + pl[1]:
            status, conf_i, bdir = 'confirmed', i, 'down'
            break
    if status == 'confirmed' and n - conf_i > 20:
        return None
    near = (apex_i - n < 18) or (w1 < 1.5 * atrv)
    touches = len(highs) + len(lows)
    score = round(min(90, 50 + 25 * conv + touches * 3 + (5 if near else 0)))
    return {'kind': 'triangle', 'name2': name, 'dir': dirn, 'status': status, 'score': score,
            'conf_i': conf_i, 'bdir': bdir, 'ph': ph, 'pl': pl, 'i0': i0,
            'uh_now': float(ph[0] * (n - 1) + ph[1]), 'll_now': float(pl[0] * (n - 1) + pl[1]),
            'conv': conv, 'near': near, 'highs': highs, 'lows': lows, 'apex_i': apex_i}

# ---------------------------------------------------------------- K线形态 (近端具名信号)
def candle_signals(bars, atrs, look=3):
    """检测最近 look 根K线的具名形态: 星线组合/吞没/乌云刺透/十字星家族/锤子家族"""
    n = len(bars)
    out = []
    for i in range(max(1, n - look), n):
        o, h, l, c = bars[i]['o'], bars[i]['h'], bars[i]['l'], bars[i]['c']
        po, pc = bars[i - 1]['o'], bars[i - 1]['c']
        rng = h - l
        body = abs(c - o)
        upsh = h - max(o, c)
        losh = min(o, c) - l
        atrv = atrs[i] or (c * 0.01)
        patrv = atrs[i - 1] or (c * 0.01)
        if rng <= 1e-9:
            continue
        ref = bars[i - 5]['c'] if i >= 5 else bars[0]['c']
        mom5 = bars[i - 1]['c'] - ref
        downtrend = mom5 < -0.8 * atrv
        uptrend = mom5 > 0.8 * atrv
        name, dirn, note = None, 'neutral', ''
        # 1) 三根星线 (晨星/暮星)
        if i >= 2:
            o2, c2 = bars[i - 2]['o'], bars[i - 2]['c']
            body2 = abs(c2 - o2)
            body1 = abs(bars[i - 1]['c'] - bars[i - 1]['o'])
            if body2 > 1.0 * patrv and body1 < 0.4 * patrv and body > 0.8 * atrv:
                if c2 < o2 and c > o and c > (o2 + c2) / 2:
                    name, dirn, note = '晨星', 'bull', '三根K线见底反转结构'
                elif c2 > o2 and c < o and c < (o2 + c2) / 2:
                    name, dirn, note = '暮星', 'bear', '三根K线见顶反转结构'
        # 2) 吞没
        if name is None and body > 0.9 * atrv and body > abs(pc - po) * 1.05:
            if c > o and pc < po and c >= po and o <= pc:
                name, dirn, note = '看涨吞没', 'bull', '阳线完全包住前一日阴线实体'
            elif c < o and pc > po and c <= po and o >= pc:
                name, dirn, note = '看跌吞没', 'bear', '阴线完全包住前一日阳线实体'
        # 3) 乌云盖顶 / 刺透线
        if name is None and abs(pc - po) > 0.8 * patrv:
            mid_prev = (po + pc) / 2
            if pc > po and c < o and o > pc and c < mid_prev and c > po:
                name, dirn, note = '乌云盖顶', 'bear', '高开阴线切入前阳线半幅之上'
            elif pc < po and c > o and o < pc and c > mid_prev and c < po:
                name, dirn, note = '刺透线', 'bull', '低开阳线收复前阴线半幅之上'
        # 4) 十字星家族
        if name is None and body <= 0.12 * rng and rng > 0.4 * atrv:
            if upsh >= 0.66 * rng:
                name, dirn, note = '墓碑十字', ('bear' if uptrend else 'neutral'), '上方抛压沉重的十字星'
            elif losh >= 0.66 * rng:
                name, dirn, note = '蜻蜓十字', ('bull' if downtrend else 'neutral'), '下方承接有力的十字星'
            elif rng > 1.2 * atrv:
                name, dirn, note = '长腿十字', 'neutral', '多空剧烈拉锯后收平'
            else:
                name, dirn, note = '十字星', 'neutral', '多空僵持, 常为转折前兆'
        # 5) 锤子家族
        if name is None and body <= 0.34 * rng and rng > 0.5 * atrv:
            if losh >= 2 * max(body, rng * 0.05) and upsh <= 0.25 * rng:
                if downtrend:
                    name, dirn, note = '锤子线', 'bull', '长下影探底, 注意止跌信号'
                elif uptrend:
                    name, dirn, note = '上吊线', 'bear', '高位长下影, 警惕回落'
                else:
                    name, dirn, note = '长下影线', 'neutral', '下方承接明显'
            elif upsh >= 2 * max(body, rng * 0.05) and losh <= 0.25 * rng:
                if uptrend:
                    name, dirn, note = '射击之星', 'bear', '长上影遇阻, 警惕回落'
                elif downtrend:
                    name, dirn, note = '倒锤子', 'bull', '长上影试盘, 关注反弹'
                else:
                    name, dirn, note = '长上影线', 'neutral', '上方抛压明显'
        if name:
            out.append({'i_abs': i, 'd': bars[i]['d'], 'name': name, 'dir': dirn, 'note': note})
    return out


def sr_levels(piv, bars, atrv, lookback=130, band=1.6, dedupe=0.3, n_each=3):
    """近端阻力/支撑: 摆动点 + 均线(MA5/10/20/60) + 布林(上/中/下) + 20日高低,
    只取现价 ±band×ATR 内、按距离由近及远、彼此间隔≥dedupe×ATR 的最近 n_each 个。
    旧版只认"被触及≥2次的价位簇", 近处无满足条件的簇时会跳到很远的位置,
    导致阻/撑区间过宽(如 棕榈9581 却给阻力9907/支撑9414), 无法指导次日操作。"""
    n = len(bars)
    c = bars[-1]['c']
    closes = [b['c'] for b in bars]
    ma5, ma10, ma20, ma60 = sma(closes, 5), sma(closes, 10), sma(closes, 20), sma(closes, 60)
    mid, bu, bl = boll(closes, 20, 2)
    hh20 = max(b['h'] for b in bars[-20:]); ll20 = min(b['l'] for b in bars[-20:])
    dyn = [ma5[-1], ma10[-1], ma20[-1], ma60[-1], bu[-1], mid[-1], bl[-1], hh20, ll20]
    pv = [p['p'] for p in piv if p['i'] >= n - lookback]
    cand = [float(x) for x in (dyn + pv) if x is not None and math.isfinite(x) and x > 0]
    lim = band * atrv
    up = sorted(x for x in cand if c < x <= c + lim)                 # 由近及远
    dn = sorted((x for x in cand if c - lim <= x < c), reverse=True)
    def pick(arr):
        out = []
        for x in arr:
            if out and abs(x - out[-1]) < dedupe * atrv:
                continue
            out.append(x)
            if len(out) >= n_each:
                break
        return out
    res, sup = pick(up), pick(dn)
    if not res:
        res = [hh20 if hh20 > c else c * 1.02]        # 上方无可辨识近位时退化
    if not sup:
        sup = [ll20 if ll20 < c else c * 0.98]
    return [float(x) for x in res], [float(x) for x in sup]

# ---------------------------------------------------------------- 综合评分 & 情景推演
def synthesize(c, trend, macd_state, rv, adxv, patterns, csigs, vp, oi, closes):
    """多因子打分 (±6 分制) -> 综合结论 + 理由列表"""
    score, reasons = 0.0, []
    trend_scores = {'多头排列': (2.0, '均线多头排列（5/10/20/60 日自下而上依次抬升），中期趋势向上'),
                    '空头排列': (-2.0, '均线空头排列（5/10/20/60 日自上而下依次压低），中期趋势向下'),
                    '偏强震荡': (0.8, '价格站上 20 日均线、短均线在其上方，偏强但未形成完整多头排列'),
                    '偏弱震荡': (-0.8, '价格运行在 20 日均线下方、短均线受压，偏弱但未形成完整空头排列'),
                    '震荡纠缠': (0.0, '均线相互缠绕，方向不明，处于震荡市')}
    ts, txt = trend_scores.get(trend, (0.0, ''))
    if ts:
        score += ts; reasons.append(('bull' if ts > 0 else 'bear', txt))
    if closes[-1] > (sum(closes[-20:]) / 20):
        score += 0.6; reasons.append(('bull', '收盘价位于 20 日均价上方，短线多头占优'))
    else:
        score -= 0.6; reasons.append(('bear', '收盘价位于 20 日均价下方，短线空头占优'))
    macd_scores = {'金叉': (1.5, 'MACD 金叉——短线动能由空转多的经典信号'),
                   '死叉': (-1.5, 'MACD 死叉——短线动能由多转空'),
                   '红柱放大': (1.0, 'MACD 红柱放大——多头动能仍在增强'),
                   '红柱收敛': (0.3, 'MACD 红柱收敛——上涨动能在衰减，注意追高风险'),
                   '绿柱放大': (-1.0, 'MACD 绿柱放大——空头动能仍在增强'),
                   '绿柱收敛': (-0.3, 'MACD 绿柱收敛——下跌动能在衰减，留意止跌')}
    ms, txt = macd_scores.get(macd_state, (0.0, ''))
    if ms:
        score += ms; reasons.append(('bull' if ms > 0 else 'bear', txt))
    for p in patterns:
        if p['dir'] == 'watch':
            reasons.append(('flat', f"{p['name']}收敛中（吻合度 {p['score']}），等待收盘突破方向选择"))
            continue
        base = 3.0 if p['status'] == 'confirmed' else 1.8
        if '假突破' in p['desc']:
            base *= 0.4
            reasons.append(('flat', f"{p['name']}已触发但价格回到颈线错误一侧，按假突破打折处理"))
        sgn = base if p['dir'] == 'bull' else -base
        score += sgn
        reasons.append(('bull' if sgn > 0 else 'bear',
                        f"{p['name']}{'已确认' if p['status']=='confirmed' else '酝酿中'}（吻合度 {p['score']}）——"
                        f"{'看涨' if sgn>0 else '看跌'}结构信号，触发位 {p['breakout']:.0f}" if p.get('breakout') else f"{p['name']}结构信号"))
    if csigs:
        last = csigs[-1]
        if last['dir'] == 'bull':
            score += 1.0; reasons.append(('bull', f"近端K线 {last['name']}（{last['note']}）"))
        elif last['dir'] == 'bear':
            score -= 1.0; reasons.append(('bear', f"近端K线 {last['name']}（{last['note']}）"))
    if vp.get('div') == 'bot':
        score += 0.8; reasons.append(('bull', vp['div_txt']))
    elif vp.get('div') == 'top':
        score -= 0.8; reasons.append(('bear', vp['div_txt']))
    elif vp.get('div') == 'health':
        score += 0.3; reasons.append(('bull', vp['div_txt']))
    if '顶背离' in vp.get('obv_txt', ''):
        score -= 0.6; reasons.append(('bear', vp['obv_txt']))
    elif '底背离' in vp.get('obv_txt', ''):
        score += 0.6; reasons.append(('bull', vp['obv_txt']))
    elif '同向' in vp.get('obv_txt', ''):
        reasons.append(('flat', vp['obv_txt']))
    if oi and oi.get('score_adj'):
        score += oi['score_adj']
        reasons.append(('bull' if oi['score_adj'] > 0 else 'bear', oi['note']))
    if adxv is not None:
        if adxv >= 25:
            score *= 1.15
            reasons.append(('flat', f'ADX {adxv:.0f}≥25，趋势环境较强，技术信号可信度上调'))
        elif adxv < 20:
            score *= 0.85
            reasons.append(('flat', f'ADX {adxv:.0f}<20，行情偏震荡，技术信号可信度下调'))
    score = max(-6.0, min(6.0, score))
    if score >= 3:
        grade, gcls = '看多', 'bull'
    elif score >= 1:
        grade, gcls = '偏多', 'warnbull'
    elif score > -1:
        grade, gcls = '多空平衡', 'flat'
    elif score > -3:
        grade, gcls = '偏空', 'warnbear'
    else:
        grade, gcls = '看空', 'bear'
    return round(score, 1), grade, gcls, reasons

def build_scenarios(c, atrv, res, sup, hh20, ll20, grade, patterns, vp, is_spread=False):
    """明日收盘情景 -> 操作建议。返回 [{cond, act, tone}]"""
    res0 = res[0] if res else hh20
    sup0 = sup[0] if sup else ll20
    # 触发位夹在合理波动带 [0.5, 1.6]×ATR:
    # 太近(几乎等于现价)会让"站上/跌破"情景退化, 太远则等于要求一根不切实际的大阳/大阴线。
    res0 = min(max(res0, c + 0.5 * atrv), c + 1.6 * atrv)
    sup0 = max(min(sup0, c - 0.5 * atrv), c - 1.6 * atrv)
    sd = 1.2 * atrv
    LONG, SHORT = ('多单', '空单') if not is_spread else ('价差多头单（买强卖弱）', '价差空头单（卖强买弱）')
    DO_LONG, DO_SHORT = ('做多', '做空') if not is_spread else ('做多价差', '做空价差')
    bull_act = {'brk': f'突破确认：{LONG}持有或加仓，回踩 {res0:.0f} 不破可顺势跟进，止损 {res0 - sd:.0f}（约1.2×ATR）',
                'dn': f'多头结构破坏：{LONG}止损离场（止损位 {sup0 - sd:.0f}），不急于抄底，等企稳信号',
                'rng': f'持有多头观望，临近 {res0:.0f} 可减部分仓位锁利；若放量滞涨应收紧止损',
                'pat': None}
    bear_act = {'brk': f'{SHORT}严格止损（{res0 + 0.5 * atrv:.0f}），收复阻力前不追空；多头若连续两日站稳可轻仓试多',
                'dn': f'突破确认：{SHORT}持有或顺势加仓，反弹 {sup0:.0f} 不收复可跟进，止损 {sup0 + sd:.0f}',
                'rng': f'{SHORT}持有，反弹至 {res0:.0f} 附近可部分止盈；下沿附近勿追杀',
                'pat': None}
    flat_act = {'brk': f'放量站上 {res0:.0f} 可轻仓{DO_LONG}，快进快出，止损 {res0 - sd:.0f}',
                'dn': f'跌破 {sup0:.0f} 可轻仓{DO_SHORT}，止损 {sup0 + sd:.0f}；未破位前不动手',
                'rng': f'多空胜率均不高，建议观望；轻仓高抛低吸者严格在 {sup0:.0f}-{res0:.0f} 区间内执行'}
    amap = {'bull': bull_act, 'bear': bear_act, '多空平衡': flat_act}
    key = 'bull' if grade in ('看多', '偏多') else ('bear' if grade in ('看空', '偏空') else '多空平衡')
    A = amap[key]
    scen = []
    scen.append({'cond': f'收阳线且收盘站上 {res0:.0f}（量能≥5日均量1.5倍更佳）', 'act': A['brk'], 'tone': 'bull'})
    scen.append({'cond': f'收阴线且收盘跌破 {sup0:.0f}', 'act': A['dn'], 'tone': 'bear'})
    scen.append({'cond': f'收盘在 {sup0:.0f} – {res0:.0f} 区间内（含十字星/小实体整理）', 'act': A['rng'], 'tone': 'flat'})
    primary = patterns[0] if patterns else None
    if primary and primary.get('breakout') is not None:
        b, t = primary['breakout'], primary.get('target')
        # 形态触发位距现价过远(>1.8×ATR)时, 它不是"次日"能到达的位置, 明确标注为中期结构触发
        far = abs(b - c) > 1.6 * atrv
        lead = '后续' if far else '收盘'
        ftag = '·中期结构，非次日必达' if far else ''
        when = '快速' if far else '次日快速'
        if primary['dir'] == 'bear' and primary['status'] == 'forming':
            scen.insert(0, {'cond': f'{lead}跌破 {b:.0f}（{primary["name"]}确认{ftag}）',
                            'act': f'顺势{DO_SHORT}，目标 {t:.0f}（量度目标），止损 {b + atrv:.0f}；{when}收回 {b:.0f} 上方则为假突破，立即离场',
                            'tone': 'bear'})
        elif primary['dir'] == 'bull' and primary['status'] == 'forming':
            scen.insert(0, {'cond': f'{lead}升破 {b:.0f}（{primary["name"]}确认{ftag}）',
                            'act': f'顺势{DO_LONG}，目标 {t:.0f}（量度目标），止损 {b - atrv:.0f}；{when}跌回 {b:.0f} 下方则为假突破，立即离场',
                            'tone': 'bull'})
        elif primary['status'] == 'confirmed':
            wrong = b + 0.3 * atrv if primary['dir'] == 'bear' else b - 0.3 * atrv
            scen.insert(0, {'cond': f'收盘重新回到颈线 {b:.0f} {"上方" if primary["dir"]=="bear" else "下方"}（{primary["name"]}假突破情形）',
                            'act': f'形态存疑：{SHORT if primary["dir"]=="bear" else LONG}不追单并考虑减仓，按 {wrong:.0f} 收复与否决定去留',
                            'tone': 'flat'})
    return scen[:4]


# ---------------------------------------------------------------- 主分析
def analyze(key, name, exch, bars, is_spread, oi=None, has_vol=True, is_global=False):
    n = len(bars)
    closes = [b['c'] for b in bars]
    highs = [b['h'] for b in bars]
    lows = [b['l'] for b in bars]
    ws = max(0, n - WINDOW)

    ma5, ma10, ma20, ma60 = sma(closes, 5), sma(closes, 10), sma(closes, 20), sma(closes, 60)
    dif, dea, hist = macd(closes)
    rsi14 = rsi(closes, 14)
    mid, bu, bl = boll(closes, 20, 2)
    atrs = atr_series(bars, 14)
    atrv = atrs[-1] if atrs[-1] else (closes[-1] * 0.01)
    adxv = adx_last(bars, 14)          # 价差已有真实高低点, 同样可计算
    kdjk, kdjd, kdjj = kdj(bars, 9)
    wr14 = wr(bars, 14)
    cci20 = cci(bars, 20)
    vp = (None if is_spread else vp_analysis(bars)) if has_vol else None

    pi0 = max(0, n - PIV_LOOKBACK)
    sub = bars[pi0:]
    sub_hi = [b['h'] for b in sub]
    sub_lo = [b['l'] for b in sub]
    piv = [{'i': p['i'] + pi0, 'p': p['p'], 't': p['t']} for p in find_pivots(sub_hi, sub_lo)]

    patterns_raw = []
    hs_t = detect_hs_top(piv, bars, atrv, n, ws)
    hs_b = detect_hs_bottom(piv, bars, atrv, n, ws)
    used_idx = set()
    hs_pick = None
    cands = [x for x in (hs_t, hs_b) if x]
    if cands:
        hs_pick = max(cands, key=lambda x: x['score'])
    if hs_pick:
        used_idx.update([hs_pick['S1']['i'], hs_pick['S2']['i'], hs_pick['H']['i']])
        patterns_raw.append(hs_pick)
    dt = detect_double(piv, bars, atrv, n, ws, 'top')
    db = detect_double(piv, bars, atrv, n, ws, 'bottom')
    for d in (dt, db):
        if d and not (d['P1']['i'] in used_idx or d['P2']['i'] in used_idx):
            patterns_raw.append(d)
    tri = None if hs_pick else detect_triangle(piv, bars, atrv, n, ws)
    if tri:
        patterns_raw.append(tri)

    # --- 组装形态输出 (索引转成图表窗口相对索引)
    patterns = []
    for p in patterns_raw:
        pts, lines, breakout, target = [], [], None, None
        if p['kind'] == 'hs_top':
            pts = [
                {'i': p['S1']['i'] - ws, 'p': round(p['S1']['p'], 1), 'label': '左肩', 'pos': 'top', 'd': dstr(bars, p['S1']['i'])},
                {'i': p['H']['i'] - ws, 'p': round(p['H']['p'], 1), 'label': '头', 'pos': 'top', 'd': dstr(bars, p['H']['i'])},
                {'i': p['S2']['i'] - ws, 'p': round(p['S2']['p'], 1), 'label': '右肩', 'pos': 'top', 'd': dstr(bars, p['S2']['i'])},
            ]
            base_i = p['conf_i'] if p['conf_i'] else n - 1
            if p.get('steep'):
                breakout = p['trigger']
                lines = [
                    {'pts': [[p['T1']['i'] - ws, round(p['T1']['p'], 1)], [p['T2']['i'] - ws, round(p['T2']['p'], 1)]], 'label': '颈线', 'style': 'neck'},
                    {'pts': [[p['T2']['i'] - ws, round(breakout, 1)], [n - 1 - ws, round(breakout, 1)]], 'label': '颈线(陡·按右颈点水平判定)', 'style': 'neck'},
                ]
            else:
                breakout = nl_val(p['T1'], p['T2'], n - 1)
                lines = [
                    {'pts': [[p['T1']['i'] - ws, round(p['T1']['p'], 1)], [n - 1 - ws, round(breakout, 1)]], 'label': '颈线', 'style': 'neck'},
                ]
            target = breakout - p['hclear']
            lines.append({'pts': [[base_i - ws, round(target, 1)], [n - 1 - ws, round(target, 1)]], 'label': '量度目标', 'style': 'target'})
            if p['status'] == 'confirmed':
                desc = (f"头肩顶已确认：{dstr(bars, p['conf_i'])} 收盘跌破颈线。结构为左肩 {p['S1']['p']:.0f}({dstr(bars, p['S1']['i'])[5:]})、"
                        f"头 {p['H']['p']:.0f}({dstr(bars, p['H']['i'])[5:]})、右肩 {p['S2']['p']:.0f}({dstr(bars, p['S2']['i'])[5:]})，"
                        f"颈线当前 {breakout:.0f}，量度跌幅目标约 {target:.0f}；若重新收复右肩高点 {p['S2']['p']:.0f} 则形态失效。")
            else:
                desc = (f"头肩顶酝酿中：左肩 {p['S1']['p']:.0f}({dstr(bars, p['S1']['i'])[5:]})、头 {p['H']['p']:.0f}({dstr(bars, p['H']['i'])[5:]})、"
                        f"右肩 {p['S2']['p']:.0f}({dstr(bars, p['S2']['i'])[5:]}) 已具雏形，颈线当前 {breakout:.0f}。"
                        f"日线收盘跌破 {breakout:.0f} 即确认，量度目标约 {target:.0f}；颈线未破前形态可能失败。")
            name2, dirn = '头肩顶', 'bear'
        elif p['kind'] == 'hs_bottom':
            pts = [
                {'i': p['S1']['i'] - ws, 'p': round(p['S1']['p'], 1), 'label': '左肩', 'pos': 'bottom', 'd': dstr(bars, p['S1']['i'])},
                {'i': p['H']['i'] - ws, 'p': round(p['H']['p'], 1), 'label': '头', 'pos': 'bottom', 'd': dstr(bars, p['H']['i'])},
                {'i': p['S2']['i'] - ws, 'p': round(p['S2']['p'], 1), 'label': '右肩', 'pos': 'bottom', 'd': dstr(bars, p['S2']['i'])},
            ]
            base_i = p['conf_i'] if p['conf_i'] else n - 1
            if p.get('steep'):
                breakout = p['trigger']
                lines = [
                    {'pts': [[p['T1']['i'] - ws, round(p['T1']['p'], 1)], [p['T2']['i'] - ws, round(p['T2']['p'], 1)]], 'label': '颈线', 'style': 'neck'},
                    {'pts': [[p['T2']['i'] - ws, round(breakout, 1)], [n - 1 - ws, round(breakout, 1)]], 'label': '颈线(陡·按右颈点水平判定)', 'style': 'neck'},
                ]
            else:
                breakout = nl_val(p['T1'], p['T2'], n - 1)
                lines = [
                    {'pts': [[p['T1']['i'] - ws, round(p['T1']['p'], 1)], [n - 1 - ws, round(breakout, 1)]], 'label': '颈线', 'style': 'neck'},
                ]
            target = breakout + p['hclear']
            lines.append({'pts': [[base_i - ws, round(target, 1)], [n - 1 - ws, round(target, 1)]], 'label': '量度目标', 'style': 'target'})
            if p['status'] == 'confirmed':
                desc = (f"头肩底已确认：{dstr(bars, p['conf_i'])} 收盘升破颈线。左肩 {p['S1']['p']:.0f}、头 {p['H']['p']:.0f}、"
                        f"右肩 {p['S2']['p']:.0f}，颈线 {breakout:.0f}，量度上涨目标约 {target:.0f}。")
            else:
                desc = (f"头肩底酝酿中：左肩 {p['S1']['p']:.0f}、头 {p['H']['p']:.0f}、右肩 {p['S2']['p']:.0f}，颈线当前 {breakout:.0f}。"
                        f"收盘升破 {breakout:.0f} 即确认，量度目标约 {target:.0f}。")
            name2, dirn = '头肩底', 'bull'
        elif p['kind'] in ('double_top', 'double_bottom'):
            is_top = (p['kind'] == 'double_top')
            pts = [
                {'i': p['P1']['i'] - ws, 'p': round(p['P1']['p'], 1), 'label': '峰1' if is_top else '谷1',
                 'pos': 'top' if is_top else 'bottom', 'd': dstr(bars, p['P1']['i'])},
                {'i': p['P2']['i'] - ws, 'p': round(p['P2']['p'], 1), 'label': '峰2' if is_top else '谷2',
                 'pos': 'top' if is_top else 'bottom', 'd': dstr(bars, p['P2']['i'])},
            ]
            breakout = p['neck']
            target = p['neck'] - (max(p['P1']['p'], p['P2']['p']) - p['neck']) if is_top else \
                     p['neck'] + (p['neck'] - min(p['P1']['p'], p['P2']['p']))
            lines = [
                {'pts': [[p['P1']['i'] - ws, round(p['neck'], 1)], [n - 1 - ws, round(p['neck'], 1)]], 'label': '颈线', 'style': 'neck'},
                {'pts': [[(p['conf_i'] if p['conf_i'] else n - 1) - ws, round(target, 1)], [n - 1 - ws, round(target, 1)]], 'label': '量度目标', 'style': 'target'},
            ]
            nm = '双顶(M头)' if is_top else '双底(W底)'
            dirn = 'bear' if is_top else 'bull'
            if p['status'] == 'confirmed':
                desc = f"{nm}已确认：{dstr(bars, p['conf_i'])} 收盘{'跌破' if is_top else '升破'}颈线 {p['neck']:.0f}，量度目标约 {target:.0f}。"
            else:
                desc = (f"{nm}酝酿中：两{'峰' if is_top else '谷'}分别为 {p['P1']['p']:.0f}({dstr(bars, p['P1']['i'])[5:]}) 与 "
                        f"{p['P2']['p']:.0f}({dstr(bars, p['P2']['i'])[5:]})，颈线 {p['neck']:.0f}。"
                        f"收盘{'跌破' if is_top else '升破'} {p['neck']:.0f} 即确认，量度目标约 {target:.0f}。")
            name2 = nm
        else:  # triangle
            ph, pl = p['ph'], p['pl']
            name2, dirn = p['name2'], p['dir']
            lines = [
                {'pts': [[p['i0'] - ws, round(float(ph[0] * p['i0'] + ph[1]), 1)], [n - 1 - ws, round(p['uh_now'], 1)]], 'label': '上轨', 'style': 'neck'},
                {'pts': [[p['i0'] - ws, round(float(pl[0] * p['i0'] + pl[1]), 1)], [n - 1 - ws, round(p['ll_now'], 1)]], 'label': '下轨', 'style': 'neck'},
            ]
            if p['status'] == 'confirmed':
                desc = (f"{name2}已向上突破" if p['bdir'] == 'up' else f"{name2}已向下突破") + \
                       f"（{dstr(bars, p['conf_i'])}），突破方向{'看涨' if p['bdir']=='up' else '看跌'}。上轨 {p['uh_now']:.0f} / 下轨 {p['ll_now']:.0f}。"
            else:
                pos = '已临近顶点，随时可能选择方向' if p['near'] else '仍在收敛中'
                desc = (f"{name2}收敛中：高点/低点波幅已收窄 {p['conv']*100:.0f}%，上轨 {p['uh_now']:.0f} / 下轨 {p['ll_now']:.0f}，{pos}。"
                        f"收盘突破上轨看涨、跌破下轨看跌。")
        if p.get('steep'):
            desc += f" 注：颈线斜率较陡，确认与触发按右颈点 {breakout:.0f} 水平位判定。"
        if p['status'] == 'confirmed' and breakout is not None:
            if p['kind'] in ('hs_top', 'double_top') and closes[-1] > breakout:
                desc += f" 注意：最新收盘 {closes[-1]:.0f} 已回到颈线上方，警惕假突破或形态失效。"
            elif p['kind'] in ('hs_bottom', 'double_bottom') and closes[-1] < breakout:
                desc += f" 注意：最新收盘 {closes[-1]:.0f} 已回落到颈线下方，警惕假突破或形态失效。"
        if dirn == 'bear':
            sig = '看空' if p['status'] == 'confirmed' else '偏空预警'
        elif dirn == 'bull':
            sig = '看多' if p['status'] == 'confirmed' else '偏多预警'
        else:
            sig = '临近变盘'
        patterns.append({'name': name2, 'kind': p['kind'], 'status': p['status'], 'score': int(p['score']),
                         'dir': dirn, 'sig': sig, 'points': pts, 'lines': lines,
                         'breakout': round(float(breakout), 1) if breakout is not None else None,
                         'target': round(float(target), 1) if target is not None else None,
                         'desc': desc})

    patterns.sort(key=lambda x: (0 if x['status'] == 'confirmed' else 1, -x['score']))
    res, sup = sr_levels(piv, bars, atrv)
    csigs = candle_signals(bars, atrs, 3)
    csig_marks = [{'i': s['i_abs'] - ws,
                   'p': round(bars[s['i_abs']]['l'], 1) if s['dir'] == 'bull' else round(bars[s['i_abs']]['h'], 1),
                   'dir': s['dir'], 'name': s['name']} for s in csigs]

    # --- 汇总指标状态
    c = closes[-1]
    l5, l10, l20, l60 = ma5[-1], ma10[-1], ma20[-1], ma60[-1]
    if l5 > l10 > l20 > l60:
        trend = '多头排列'
    elif l5 < l10 < l20 < l60:
        trend = '空头排列'
    elif c > l20 and l5 > l20:
        trend = '偏强震荡'
    elif c < l20 and l5 < l20:
        trend = '偏弱震荡'
    else:
        trend = '震荡纠缠'
    h1, h2 = hist[-1], hist[-2]
    if h1 > 0 and h2 <= 0:
        macd_state = '金叉'
    elif h1 < 0 and h2 >= 0:
        macd_state = '死叉'
    elif h1 > 0:
        macd_state = '红柱' + ('放大' if h1 > h2 else '收敛')
    else:
        macd_state = '绿柱' + ('放大' if abs(h1) > abs(h2) else '收敛')
    rv = rsi14[-1]
    rsi_txt = '超买' if rv >= 70 else ('超卖' if rv <= 30 else '中性')
    if bu[-1] and bl[-1]:
        boll_pos = '触及上轨' if c >= bu[-1] else ('跌破下轨' if c <= bl[-1] else ('中轨上方' if c > mid[-1] else '中轨下方'))
    else:
        boll_pos = '–'
    hh20 = max(highs[-20:]); ll20 = min(lows[-20:])
    chg_pct = (c / closes[-2] - 1) * 100 if n >= 2 else 0.0

    # --- 信号
    primary = patterns[0] if patterns else None
    if primary:
        signal = primary['sig']
        pat_brief = primary['name'] + ('·已确认' if primary['status'] == 'confirmed' else '·酝酿中')
        pat_status = primary['status']
    else:
        pat_brief, pat_status = '', ''
        if trend == '多头排列' or (trend == '偏强震荡' and h1 > 0):
            signal = '偏多'
        elif trend == '空头排列' or (trend == '偏弱震荡' and h1 < 0):
            signal = '偏空'
        else:
            signal = '观望'
    sigmap = {'看多': 'bull', '偏多预警': 'warnbull', '偏空预警': 'warnbear', '看空': 'bear', '临近变盘': 'watch'}
    if primary:
        sig_cls = sigmap[signal]
    else:
        sig_cls = {'偏多': 'bull', '偏空': 'bear'}.get(signal, 'flat')
        signal = {'偏多': '偏多', '偏空': '偏空'}.get(signal, '观望')

    # --- verdict 文本
    adx_txt = ''
    if adxv is not None:
        adx_txt = f"ADX {adxv:.0f}（{'趋势较强' if adxv > 25 else '趋势强度一般'}），"
    near_h = (hh20 - c) / c
    near_l = (c - ll20) / c
    pos_txt = ''
    if near_h < 0.012 and near_h >= 0:
        pos_txt = f"价格距20日新高 {hh20:.0f} 仅 {near_h*100:.1f}%，突破则打开上行空间；"
    elif near_l < 0.012 and near_l >= 0:
        pos_txt = f"价格距20日新低 {ll20:.0f} 仅 {near_l*100:.1f}%，破位则下探更深支撑；"
    if primary:
        verdict = (f"日线{trend}，{adx_txt}RSI {rv:.0f}（{rsi_txt}），MACD {macd_state}，布林{boll_pos}。{pos_txt}"
                   f"核心结构信号：{primary['name']}{'（已确认）' if primary['status']=='confirmed' else '（酝酿中，非必然成立）'}，"
                   f"触发位 {_fmt(primary['breakout'])}，量度目标 {_fmt(primary['target'])}。上方阻力 {(' / '.join(f'{x:.0f}' for x in res)) or '—'}，"
                   f"下方支撑 {(' / '.join(f'{x:.0f}' for x in sup)) or '—'}。")
    else:
        verdict = (f"日线{trend}，{adx_txt}RSI {rv:.0f}（{rsi_txt}），MACD {macd_state}，布林{boll_pos}。{pos_txt}"
                   f"暂无典型头肩/双顶底/三角结构。上方阻力 {(' / '.join(f'{x:.0f}' for x in res)) or '—'}，"
                   f"下方支撑 {(' / '.join(f'{x:.0f}' for x in sup)) or '—'}，20日区间 {ll20:.0f}-{hh20:.0f}。")
    if csigs:
        verdict += '近端K线：' + '、'.join(f"{s['d'][5:]} {s['name']}" for s in csigs) + '。'

    # --- 综合评分 / 结论 / 明日情景
    score, grade, gcls, reasons = synthesize(c, trend, macd_state, rv, adxv, patterns, csigs, vp or {}, oi, closes)
    scenarios = build_scenarios(c, atrv, res, sup, hh20, ll20, grade, patterns, vp or {}, is_spread)
    # 顶部信号章统一为综合结论 (避免"形态看多 vs 综合偏空"的分裂表述)
    signal, sig_cls = grade, gcls

    # --- 图表数据切片
    sl = slice(ws, n)
    r2 = lambda arr, d=1: [None if v is None else round(float(v), d) for v in arr[sl]]
    chart = {
        'dates': [b['d'] for b in bars[sl]],
        'volume': ([round(b['v']) for b in bars[sl]] if (not is_spread and has_vol) else None),
    }
    chart['ohlc'] = [[round(b['o'], 1), round(b['c'], 1), round(b['l'], 1), round(b['h'], 1)] for b in bars[sl]]
    chart['ma5'] = r2(ma5); chart['ma10'] = r2(ma10); chart['ma20'] = r2(ma20); chart['ma60'] = r2(ma60)
    chart['dif'] = r2(dif, 2); chart['dea'] = r2(dea, 2); chart['hist'] = r2(hist, 2)
    chart['rsi'] = r2(rsi14, 1); chart['bu'] = r2(bu); chart['bl'] = r2(bl)
    chart['kdjk'] = r2(kdjk, 1); chart['kdjd'] = r2(kdjd, 1)

    pivots_out = [{'i': p['i'] - ws, 'p': round(p['p'], 1), 't': p['t']} for p in piv if p['i'] >= ws]

    dec = 1 if is_spread else 0
    last_close_disp = round(c, dec)

    inst = {
        'key': key, 'name': name, 'exch': exch,
        'type': 'spread' if is_spread else ('global' if is_global else 'futures'),
        'last': {'date': bars[-1]['d'], 'close': last_close_disp, 'chg_pct': round(chg_pct, 2)},
        'chart': chart, 'pivots': pivots_out, 'patterns': patterns,
        'csigs': [{'d': s['d'], 'name': s['name'], 'dir': s['dir'], 'note': s['note']} for s in csigs],
        'csig_marks': csig_marks,
        'summary': {
            'signal': signal, 'sig_cls': sig_cls, 'trend': trend,
            'adx': round(adxv, 1) if adxv is not None else None,
            'rsi': round(rv, 1), 'macd_state': macd_state, 'boll_pos': boll_pos,
            'csig_last': csigs[-1]['name'] if csigs else '',
            'res': [round(x) for x in res], 'sup': [round(x) for x in sup],
            'hh20': round(hh20), 'll20': round(ll20),
            'chg_pct': round(chg_pct, 2), 'pat_brief': pat_brief, 'pat_status': pat_status,
            'verdict': verdict,
            'kdj_k': round(kdjk[-1], 1), 'kdj_d': round(kdjd[-1], 1), 'kdj_j': round(kdjj[-1], 1),
            'wr': round(wr14[-1], 1) if wr14[-1] is not None else None,
            'cci': round(cci20[-1], 1) if cci20[-1] is not None else None,
            'score': score, 'grade': grade, 'gcls': gcls,
            'reasons': [{'tone': t, 'txt': x} for t, x in reasons],
            'scenarios': scenarios,
            'vp': vp,
            'oi': oi,
        },
    }
    return inst

# ---------------------------------------------------------------- 卡片 / 表格 HTML (Python 侧拼好, JS 只注入)
CHIP_CLS = {'看多': 'bull', '偏多预警': 'warnbull', '看空': 'bear', '偏空预警': 'warnbear',
            '观望': 'flat', '临近变盘': 'watch', '偏多': 'bull', '偏空': 'bear', '多空平衡': 'flat'}
CHIP_ICO = {'看多': '▲', '偏多预警': '△', '看空': '▼', '偏空预警': '▽',
            '观望': '—', '临近变盘': '○', '偏多': '▲', '偏空': '▼', '多空平衡': '—'}

def chip_html(sig):
    return f'<span class="chip {CHIP_CLS.get(sig,"flat")}">{CHIP_ICO.get(sig,"·")} {sig}</span>'

GRADE_CLS = {'看多': 'bull', '偏多': 'warnbull', '多空平衡': 'flat', '偏空': 'warnbear', '看空': 'bear'}

def _ind_expl(s):
    """指标读数的通俗解释: [(名称, 数值, 解释)]"""
    out = []
    trend_expl = {'多头排列': '5/10/20/60日均线自下而上依次抬升，短周期被长周期托底，中期趋势向上',
                  '空头排列': '5/10/20/60日均线自上而下依次压低，反弹受制于短均线，中期趋势向下',
                  '偏强震荡': '价格站上20日均线，偏强但未形成完整多头排列',
                  '偏弱震荡': '价格运行在20日均线下方，偏弱但未形成完整空头排列',
                  '震荡纠缠': '均线相互缠绕，方向不明，震荡市'}
    out.append(('均线结构', s['trend'], trend_expl.get(s['trend'], '')))
    if s['adx'] is not None:
        a = s['adx']
        ex = ('趋势较强（≥25）：行情有明确方向，趋势类信号更可靠' if a > 25 else
              ('趋势初起或过渡（20-25）：方向正在凝聚' if a >= 20 else '趋势强度弱（<20）：震荡市，技术信号可靠性下降'))
        out.append(('ADX(14)', f'{a:.0f}', ex))
    r = s['rsi']
    ex = ('超买区（≥70）：涨势过热，追多风险大，警惕回调' if r >= 70 else
          ('偏强（60-70）：多头占优但未到极值' if r >= 60 else
           ('中性区（40-60）：多空大体平衡，无极值信号' if r >= 40 else
            ('偏弱（30-40）：空头占优但未到极值' if r > 30 else '超卖区（≤30）：跌势过猛，杀跌风险大于追空，留意反弹'))))
    out.append(('RSI(14)', f'{r:.0f}', ex))
    m = s['macd_state']
    mex = {'金叉': 'DIF 上穿 DEA，短线动能由空转多',
           '死叉': 'DIF 下穿 DEA，短线动能由多转空',
           '红柱放大': '多头动能仍在增强',
           '红柱收敛': '上涨动能衰减，注意追高风险',
           '绿柱放大': '空头动能仍在增强',
           '绿柱收敛': '下跌动能衰减，留意止跌'}
    out.append(('MACD', m, mex.get(m, '')))
    bex = {'触及上轨': '价格贴上轨：强势特征，但短线过热易回落',
           '跌破下轨': '价格破下轨：弱势特征，短线超卖易反弹',
           '中轨上方': '价格在20日均线上方运行，偏多环境',
           '中轨下方': '价格在20日均线下方运行，偏空环境'}
    out.append(('布林带', s['boll_pos'], bex.get(s['boll_pos'], '')))
    k, d = s['kdj_k'], s['kdj_d']
    if k is not None and d is not None:
        st = '金叉（K上穿D）' if k > d else '死叉（K下穿D）'
        jex = ''
        j = s.get('kdj_j')
        if j is not None and j > 100:
            jex = '；J值>100 短线过热'
        elif j is not None and j < 0:
            jex = '；J值<0 短线超卖'
        ex = f'K{st}，{"短线动能偏多" if k > d else "短线动能偏空"}{jex}'
        out.append(('KDJ(9,3,3)', f'K {k:.0f} / D {d:.0f}', ex))
    if s.get('wr') is not None:
        w = s['wr']
        ex = ('0-20 为超买区（收盘贴近期内最高价），涨势过热' if w < 20 else
              ('80-100 为超卖区（收盘贴近期内最低价），跌势过猛' if w > 80 else '20-80 中性区间，无极值信号'))
        out.append(('威廉WR(14)', f'{w:.0f}', ex))
    if s.get('cci') is not None:
        cv = s['cci']
        ex = ('+100 上方：价格脱离常态区间，多头强势（过热需防回落）' if cv > 100 else
              ('-100 下方：空头强势（超卖易反弹）' if cv < -100 else '-100 ~ +100 常态区间，无极端信号'))
        out.append(('CCI(20)', f'{cv:.0f}', ex))
    return out

# ---------------------------------------------------------------- 顶部汇总表
# 态度配色: up=利多(红) / up2=偏多(浅红) / dn=利空(绿) / dn2=偏空(浅绿) / flat=中性(黑)
def _trend_text(trend):
    m = {'多头排列': ('上涨趋势', 'up'), '偏强震荡': ('偏强震荡', 'up2'), '空头排列': ('下跌趋势', 'dn'),
         '偏弱震荡': ('偏弱震荡', 'dn2'), '震荡纠缠': ('横盘震荡', 'flat')}
    return m.get(trend, (trend, 'flat'))

def _momentum_text(macd_state, rsi):
    m = {'金叉': ('下跌动能衰竭·金叉初现', 'up'), '死叉': ('上涨动能衰竭·死叉初现', 'dn'),
         '红柱放大': ('上涨动能增强', 'up'), '红柱收敛': ('上涨动能衰减', 'dn2'),
         '绿柱放大': ('下跌动能增强', 'dn'), '绿柱收敛': ('下跌动能衰减', 'up2')}
    base, cls = m.get(macd_state, (macd_state, 'flat'))
    if rsi is not None and rsi >= 70:
        base += '（RSI超买）'
    elif rsi is not None and rsi <= 30:
        base += '（RSI超卖）'
    return base, cls

def _vp_brief(vp):
    if not vp:
        return '—', 'flat'
    parts, sts = [], []
    div = vp.get('div')
    if div == 'bot':
        parts.append('价跌量缩，杀跌动能衰竭'); sts.append('up')
    elif div == 'top':
        if '价升量缩' in (vp.get('div_txt') or ''):
            parts.append('价升量缩，追高乏力'); sts.append('dn')
        else:
            parts.append('价跌量增，抛压释放'); sts.append('dn')
    elif div == 'health':
        parts.append('量价齐升，趋势健康'); sts.append('up')
    obv = vp.get('obv_txt', '')
    if '底背离' in obv:
        parts.append('底部承接强于表象'); sts.append('up')
    elif '顶背离' in obv:
        parts.append('上涨缺增量资金'); sts.append('dn')
    elif '同向' in obv:
        od = vp.get('obv_dir')
        if od == 'up':
            parts.append('量能确认上行'); sts.append('up')
        elif od == 'down':
            parts.append('量能确认下行'); sts.append('dn')
        else:
            parts.append('量能确认方向'); sts.append('flat')
    if not parts:
        parts.append(vp.get('vol_note', '量能平常')); sts.append('flat')
    if 'up' in sts and 'dn' in sts:
        cls = 'flat'                      # 多空信号并存 -> 中性黑
    elif 'up' in sts:
        cls = 'up'
    elif 'dn' in sts:
        cls = 'dn'
    else:
        cls = 'flat'
    return '；'.join(parts), cls

# K线形态固有态度（按形态语义判定，而非依赖趋势上下文的 dir）
_KLINE_STANCE = {
    '晨星': 'up', '看涨吞没': 'up', '刺透线': 'up', '蜻蜓十字': 'up', '锤子线': 'up', '长下影线': 'up', '倒锤子': 'up',
    '暮星': 'dn', '看跌吞没': 'dn', '乌云盖顶': 'dn', '墓碑十字': 'dn', '上吊线': 'dn', '射击之星': 'dn', '长上影线': 'dn',
    '长腿十字': 'flat', '十字星': 'flat',
}
def _kline_text(csigs):
    if not csigs:
        return '近3日无典型K线形态', 'flat'
    last = csigs[-1]
    return f"{last['d'][5:]} {last['name']}：{last['note']}", _KLINE_STANCE.get(last['name'], 'flat')

def summary_table_html(insts):
    """顶部全品种汇总表（仅国内品种，按综合评分降序）。文字按多空态度着色（红=利多/绿=利空/黑=中性）。"""
    dom = [x for x in insts if x.get('type') == 'futures']
    dom.sort(key=lambda x: x['summary']['score'], reverse=True)
    th = []
    for x in dom:
        s = x['summary']; cls = GRADE_CLS.get(s['grade'], 'flat')
        th.append(f'<th class="st-h"><div class="st-nm">{x["name"]}</div>'
                  f'<div class="st-gd {cls}">{s["grade"]}</div></th>')
    body = []
    tds = ''.join(f'<td class="st-cell"><div class="st-score {GRADE_CLS.get(x["summary"]["grade"], "flat")}">'
                  f'{x["summary"]["score"]:+.1f}</div></td>' for x in dom)
    body.append(f'<tr><th class="st-row">总和平分</th>{tds}</tr>')
    for label, fn in [('趋势情况', lambda x: _trend_text(x['summary']['trend'])),
                      ('动量情况', lambda x: _momentum_text(x['summary']['macd_state'], x['summary']['rsi'])),
                      ('量价情况', lambda x: _vp_brief(x['summary'].get('vp'))),
                      ('K线', lambda x: _kline_text(x['csigs']))]:
        tds = ''
        for x in dom:
            txt, cls = fn(x)
            tds += f'<td class="st-cell"><span class="st-v {cls}">{txt}</span></td>'
        body.append(f'<tr><th class="st-row">{label}</th>{tds}</tr>')
    return ('<div class="summ"><div class="summ-h">国内品种技术面汇总 '
            '<span class="summ-sub">（按综合评分由高到低排序，每日动态调整；文字颜色表示多空态度：<b class="st-v up">红=利多</b> · '
            '<b class="st-v dn">绿=利空</b> · <b class="st-v flat">黑=中性</b>；评分仅衡量技术面强弱）</span></div>'
            '<div class="summ-scroll"><table class="summ-tb"><thead><tr>'
            f'<th class="st-row st-corner">维度＼品种</th>{"".join(th)}</tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table></div></div>')


def card_html(inst):
    s = inst['summary']; dec = 0 if inst['type'] == 'futures' else 1
    fmt = (lambda v: f'{v:.0f}') if dec == 0 else (lambda v: f'{v:.1f}')
    pats = inst['patterns']
    parts = []
    parts.append(f'<div class="sigline">{chip_html(s["signal"])} <b>{inst["name"]}</b>'
                 f'<span class="mut">{inst["last"]["date"]} 收盘 {fmt(inst["last"]["close"])}（{s["chg_pct"]:+.2f}%）</span></div>')

    # ---- 综合结论
    parts.append('<h4>综合结论</h4>')
    gcls = GRADE_CLS.get(s['grade'], 'flat')
    parts.append(f'<div class="concl {gcls}"><b>{s["grade"]}</b>'
                 f'<span>综合评分 <b>{s["score"]:+.1f}</b>（±6 分制：趋势/动量/形态/K线/量价/持仓 加权，ADX 调节可信度）</span></div>')
    if s['reasons']:
        parts.append('<ul class="reasons">')
        for r in s['reasons']:
            parts.append(f'<li class="rt-{r["tone"]}">{r["txt"]}</li>')
        parts.append('</ul>')

    # ---- 明日情景推演
    if s['scenarios']:
        parts.append('<h4>明日情景推演（按次日收盘价判定）</h4><table class="scen">')
        for sc in s['scenarios']:
            parts.append(f'<tr class="tone-{sc["tone"]}"><td class="cond">{sc["cond"]}</td><td>{sc["act"]}</td></tr>')
        parts.append('</table><div class="mut">多数档位为"次日"情景（按收盘价确认，盘中破位不算数）；若某行标注"中期结构·非次日必达"，'
                     '该位置需数日才可能到达，不作为次日目标。止损位按 1.2×ATR（近期日均波动幅度）估算；'
                     '仓位参考：单笔风险不超过账户权益 2%。不构成投资建议。</div>')

    # ---- 盘面概要
    parts.append(f'<p class="verdict"><b>盘面概要：</b>{s["verdict"]}</p>')

    # ---- 形态识别
    parts.append('<h4>形态识别</h4>')
    if not pats:
        parts.append('<div class="none mut">近段未检出典型结构形态（头肩顶底 / 双顶双底 / 三角·楔形）。</div>')
    for p in pats:
        st = '已确认' if p['status'] == 'confirmed' else '酝酿中'
        stcls = 'stc' if p['status'] == 'confirmed' else 'stf'
        rows = ''.join(f'<tr><th>{pt["label"]}</th><td>{pt["d"]}</td><td class="num">{pt["p"]:.0f}</td></tr>' for pt in p['points'])
        lv = []
        if p.get('breakout') is not None:
            lv.append(f'触发位 <b>{p["breakout"]:.0f}</b>')
        if p.get('target') is not None:
            lv.append(f'量度目标 <b>{p["target"]:.0f}</b>')
        lvtxt = ' · '.join(lv)
        parts.append(f'<div class="pat {p["dir"]}"><div class="path"><b>{p["name"]}</b>'
                     f'<span class="st {stcls}">{st}</span><span class="score">结构吻合度 {p["score"]}/100</span></div>'
                     + (f'<table class="pt">{rows}</table>' if rows else '')
                     + (f'<div class="lv">{lvtxt}</div>' if lvtxt else '')
                     + f'<p class="pdesc">{p["desc"]}</p></div>')

    # ---- K线信号
    parts.append('<h4>K线信号（近3日）</h4>')
    cs = inst.get('csigs') or []
    if not cs:
        parts.append('<div class="none mut">近3日无显著单根/组合K线形态（十字星 / 锤子 / 吞没 等）。</div>')
    else:
        clsmap = {'bull': 'chip bull', 'bear': 'chip bear', 'neutral': 'chip watch'}
        items = ' '.join(f'<span class="chip {clsmap[s["dir"]]}" title="{s["note"]}">{s["d"][5:]} {s["name"]}</span>' for s in cs)
        parts.append(f'<div class="lvls">{items}</div><div class="mut">{cs[-1]["d"][5:]} {cs[-1]["name"]}：{cs[-1]["note"]}</div>')

    # ---- 量价与持仓
    if s.get('vp') or s.get('oi'):
        parts.append('<h4>量价与持仓</h4><div class="vp">')
        vp = s.get('vp')
        if vp:
            rt = f'{vp["ratio"]:.1f}' if vp.get('ratio') else '–'
            parts.append(f'<div><i>量比（今量/5日均量）</i>{rt} · {vp["vol_note"]}<em>'
                         f'&gt;1.8 显著放量，&lt;0.55 明显缩量；当前5日均量 {vp["v5"]:.0f} vs 20日均量 {vp["v20"]:.0f}</em></div>')
            if vp.get('div_txt'):
                cls = 'rt-bull' if vp['div'] in ('bot', 'health') else 'rt-bear'
                parts.append(f'<div class="{cls}"><i>量价关系</i>{vp["div_txt"]}</div>')
            parts.append(f'<div><i>OBV 能量潮</i>{vp["obv_txt"]}<em>以成交量累积衡量资金进出方向</em></div>')
        oi = s.get('oi')
        if oi:
            if oi.get('note') and '积累' not in oi['note']:
                parts.append(f'<div><i>持仓量（{oi["date"]}）</i>{oi["oi"]:.0f} 手<div class="rt-{("bull" if (oi.get("score_adj") or 0) >= 0 else "bear")}">{oi["note"]}</div></div>')
            else:
                parts.append(f'<div><i>持仓量（{oi["date"]}）</i>{oi["oi"]:.0f} 手<em>{oi.get("note","")}</em></div>')
        parts.append('</div>')

    # ---- 关键价位
    parts.append('<h4>关键价位</h4><div class="lvls">')
    parts.append('阻力 ' + ' '.join(f'<span class="lv r">{x:.0f}</span>' for x in s['res']))
    parts.append(' 支撑 ' + ' '.join(f'<span class="lv s">{x:.0f}</span>' for x in s['sup']))
    parts.append(f'<div class="mut">20日高 {s["hh20"]:.0f} / 20日低 {s["ll20"]:.0f}</div></div>')

    # ---- 指标读数（带解释）
    parts.append('<h4>指标读数（附释义）</h4><div class="inds">')
    for nm, val, ex in _ind_expl(s):
        parts.append(f'<div><i>{nm}</i>{val}<em>{ex}</em></div>')
    parts.append('</div>')
    return ''.join(parts)

def sum_row(inst):  # 已废弃: 全景速览表按用户要求移除, 保留空实现避免旧引用报错
    return ''

# ---------------------------------------------------------------- HTML 模板
TEMPLATE = '''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>油脂油料 · 生猪 · 鸡蛋 · 外盘 主力合约日线技术分析看板</title>
<script src="https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js"></script>
<style>
body{margin:0;background:#f6f7f9;color:#222;font-family:"Microsoft YaHei","PingFang SC",sans-serif;font-size:14px;}
.wrap{max-width:1300px;margin:0 auto;padding:18px 20px 40px;}
header h1{font-size:22px;margin:0 0 6px;}
.meta{color:#777;font-size:12px;margin-bottom:14px;line-height:1.7;}
.card{background:#fff;border:1px solid #e6e8eb;border-radius:10px;padding:14px 16px;margin-bottom:14px;box-shadow:0 1px 3px rgba(0,0,0,0.04);}
.chip{display:inline-block;padding:1px 8px;border-radius:4px;font-size:12px;font-weight:600;line-height:18px;}
.chip.bull{background:#fdeaea;color:#c0392b;}
.chip.warnbull{background:#fff4f4;color:#d35454;border:1px dashed #d35454;}
.chip.bear{background:#e8f6ec;color:#1e7e3e;}
.chip.warnbear{background:#f0faf3;color:#2e9e5b;border:1px dashed #2e9e5b;}
.chip.flat{background:#f2f3f5;color:#666;}
.chip.watch{background:#fff8e6;color:#b7791f;border:1px dashed #d9a441;}
/* ---- 顶部全品种汇总表 ---- */
.summ{margin:0 0 14px;background:#fff;border:1px solid #e5e7eb;border-radius:10px;padding:12px 14px;box-shadow:0 1px 2px rgba(0,0,0,.03);}
.summ-h{font-size:15px;font-weight:700;margin-bottom:2px;}
.summ-sub{font-size:12px;font-weight:400;color:#888;}
.summ-scroll{overflow-x:auto;margin-top:8px;}
.summ-tb{border-collapse:separate;border-spacing:0;font-size:12.5px;min-width:760px;}
.summ-tb th,.summ-tb td{border-bottom:1px solid #eef0f2;padding:7px 9px;text-align:center;vertical-align:middle;}
.summ-tb thead th{border-bottom:2px solid #e5e7eb;}
.st-row{background:#fafafa;font-weight:700;color:#374151;text-align:left !important;white-space:nowrap;position:sticky;left:0;z-index:2;}
.st-corner{background:#fafafa;}
.st-h{background:#fafafa;}
.st-nm{font-weight:700;font-size:13px;color:#1f2937;}
.st-gd{display:inline-block;margin-top:3px;padding:1px 7px;border-radius:4px;font-size:11px;font-weight:700;}
.st-gd.bull{background:#fdeaea;color:#c0392b;} .st-gd.warnbull{background:#fff4f4;color:#d35454;}
.st-gd.flat{background:#f2f3f5;color:#666;} .st-gd.warnbear{background:#f0faf3;color:#2e9e5b;} .st-gd.bear{background:#e8f6ec;color:#1e7e3e;}
.st-cell{line-height:1.5;color:#374151;min-width:96px;}
.st-score{font-size:17px;font-weight:800;font-variant-numeric:tabular-nums;}
.st-score.bull{color:#c0392b;} .st-score.warnbull{color:#d35454;} .st-score.flat{color:#666;}
.st-score.warnbear{color:#2e9e5b;} .st-score.bear{color:#1e7e3e;}
/* 单元格文字的多空态度配色 */
.st-v.up{color:#c0392b;font-weight:600;} .st-v.up2{color:#d35454;}
.st-v.dn{color:#1e7e3e;font-weight:600;} .st-v.dn2{color:#2e9e5b;}
.st-v.flat{color:#333;}
.summ-sub .st-v{font-weight:600;}
h2{font-size:16px;margin:2px 0 10px;}
h4{font-size:13px;margin:14px 0 6px;color:#555;border-left:3px solid #2f54eb;padding-left:8px;}
.concl{display:flex;align-items:center;gap:10px;border-radius:8px;padding:9px 12px;font-size:13.5px;background:#f2f3f5;color:#666;}
.concl b{font-size:16px;}
.concl span{font-size:12px;color:#777;line-height:1.5;}
.concl.bull{background:#fdeaea;color:#c0392b;} .concl.bear{background:#e8f6ec;color:#1e7e3e;}
.concl.warnbull{background:#fff4f4;color:#d35454;} .concl.warnbear{background:#f0faf3;color:#2e9e5b;}
ul.reasons{margin:6px 0 2px;padding-left:18px;line-height:1.8;font-size:12.5px;color:#555;}
ul.reasons li.rt-bull::marker{color:#c0392b;} ul.reasons li.rt-bear::marker{color:#1e7e3e;} ul.reasons li.rt-flat::marker{color:#999;}
table.scen{width:100%;border-collapse:collapse;font-size:12.5px;margin:4px 0 2px;}
table.scen td{border:1px solid #eef0f2;padding:6px 8px;line-height:1.6;vertical-align:top;}
table.scen td.cond{width:44%;background:#f7f9fc;}
table.scen tr.tone-bull td:first-child{border-left:3px solid #e03e3e;}
table.scen tr.tone-bear td:first-child{border-left:3px solid #229a52;}
table.scen tr.tone-flat td:first-child{border-left:3px solid #d9a441;}
.vp div{background:#f7f8fa;border-radius:6px;padding:6px 8px;margin-bottom:5px;line-height:1.6;}
.vp i{font-style:normal;display:block;color:#999;font-size:11px;}
.vp em{font-style:normal;display:block;color:#aaa;font-size:11px;margin-top:2px;}
.rt-bull{color:#c0392b;} .rt-bear{color:#1e7e3e;}
.tabs{display:flex;flex-direction:column;gap:6px;margin-bottom:10px;}
.trow{display:flex;flex-wrap:wrap;gap:6px;align-items:center;}
.trow>em{font-style:normal;font-size:11px;color:#999;width:58px;flex:none;}
.tab{padding:5px 12px;border:1px solid #dfe3e8;border-radius:6px;font-size:12.5px;cursor:pointer;background:#fff;}
.tab.on{background:#2f54eb;color:#fff;border-color:#2f54eb;}
.tab.sp{border-style:dashed;}
.tab.gl{border-style:dotted;border-color:#8e44ad;}
.tab.gl.on{background:#8e44ad;border-color:#8e44ad;}
.panel{display:flex;gap:14px;align-items:stretch;}
#mainchart{flex:1 1 66%;min-width:0;border:1px solid #eef0f2;border-radius:8px;}
#sidecard{flex:1 1 34%;min-width:280px;max-height:680px;overflow:auto;font-size:12.5px;border:1px solid #eef0f2;border-radius:8px;padding:10px 12px;background:#fcfdfe;}
.sigline{display:flex;align-items:center;gap:8px;flex-wrap:wrap;}
.mut{color:#888;}
.verdict{background:#f7f9fc;border-left:3px solid #2f54eb;margin:8px 0;padding:8px 10px;border-radius:0 6px 6px 0;line-height:1.75;}
.pat{border:1px solid #eef0f2;border-radius:8px;padding:8px 10px;margin:8px 0;background:#fff;}
.pat.bear{border-left:3px solid #229a52;}
.pat.bull{border-left:3px solid #e03e3e;}
.pat.watch{border-left:3px solid #d9a441;}
.path{display:flex;gap:8px;align-items:center;flex-wrap:wrap;}
.st{font-size:11px;padding:0 6px;border-radius:3px;}
.st.stf{background:#fff8e6;color:#b7791f;} .st.stc{background:#fdeaea;color:#c0392b;}
.score{font-size:11px;color:#999;}
table.pt{border-collapse:collapse;margin:6px 0;font-size:12px;}
table.pt td,table.pt th{border:1px solid #f0f2f4;padding:2px 8px;font-weight:400;}
table.pt .num{font-variant-numeric:tabular-nums;}
.lv{color:#333;} .lv b{color:#c0392b;}
.pdesc{color:#555;line-height:1.65;margin:6px 0 2px;}
.lvls{line-height:2;}
.lv.r{background:#fdeaea;color:#c0392b;border-radius:3px;padding:1px 6px;margin-right:2px;}
.lv.s{background:#e8f6ec;color:#1e7e3e;border-radius:3px;padding:1px 6px;margin-right:2px;}
.inds{display:grid;grid-template-columns:1fr 1fr;gap:6px;}
.inds div{background:#f7f8fa;border-radius:6px;padding:6px 8px;line-height:1.55;}
.inds i{font-style:normal;display:block;color:#999;font-size:11px;}
.inds em{font-style:normal;display:block;color:#aaa;font-size:11px;margin-top:3px;}
footer{color:#888;font-size:12px;line-height:1.8;margin-top:10px;}
@media (max-width:980px){.panel{flex-direction:column;}#sidecard{max-height:none;}}
</style>
</head>
<body>
<div class="wrap">
<header>
<h1>油脂油料 · 生猪 · 鸡蛋 · 外盘 主力合约日线技术分析看板</h1>
<div class="meta">数据来源：新浪财经期货日线行情（主力连续合约） · 数据截至 <b>__LAST_DATE__</b> 收盘 · 生成时间 __GENERATED__<br>
<b>更新时点：每交易日 15:00 收盘后更新（约 15:35 推送上线）；白天查看时国内品种显示的是上一交易日收盘数据，属正常。</b><br>
形态识别：摆动点结构算法（头肩顶底 / 双顶双底 / 三角·楔形），「酝酿中」= 结构初成尚未触发，「已确认」= 收盘突破颈线/轨道；红涨绿跌。滚轮缩放图表，图例可开关均线/布林/KDJ。<br>
外盘页签（紫色虚点）：WTI原油(NYMEX)、CBOT美豆/美豆油/美豆粉/美玉米、BMD棕榈油——新浪外盘源不含量仓数据，故不展示量价/持仓模块；外盘最新一根K线可能包含电子盘实时行情（未收盘），以抓取时刻快照为准。</div>
</header>
__SUMMARY_TABLE__
<section class="card">
<div class="tabs" id="tabs"></div>
<div class="panel">
<div id="mainchart" style="width:100%;height:680px;"></div>
<div id="sidecard"></div>
</div>
</section>
<footer>
图例：橙/红菱形=形态关键点（左肩·头·右肩 / 峰谷）；虚线=酝酿中颈线或轨道，实线=已确认，点线=量度目标；小圆点=摆动点。<br>
综合结论 = 趋势(均线排列) + 动量(MACD) + 结构形态 + K线信号 + 量价(量比/OBV/背离) + 持仓变化 六类因子加权打分（±6），ADX≥25 上调信号可信度、&lt;20 下调；评分仅衡量当前技术面状态强弱。<br>
持仓量数据自 2026-09-29 起每日收盘后自动积累，满 5 个交易日后自动生成「增仓/减仓 × 涨/跌」动能解读。<br>
形态识别为几何规则的启发式判断，存在误报可能，未确认形态可能中途失败；情景推演基于关键位与波动率估算，均不构成投资建议。<br>
<b>免责声明</b>：以上内容基于公开数据和量化分析，仅供参考，不构成投资建议。市场有风险，投资需谨慎。任何投资决策应结合个人风险承受能力、资金状况和投资目标独立判断，必要时咨询持牌专业机构。过往表现不预示未来收益。
</footer>
</div>
<script id="main-js">
var DATA = __DATA_JSON__;
var insts = DATA.instruments;
var chart = null;

function buildOption(inst){
  var c = inst.chart, isSp = inst.type === 'spread', N = c.dates.length;
  var hasVol = !!(c.volume && c.volume.length > 0);
  var giVol = (!isSp && hasVol) ? 1 : -1, giMacd = giVol < 0 ? 1 : 2, giRsi = giVol < 0 ? 2 : 3;
  var grids, g;
  if(!isSp && hasVol){
    grids = [{top:30,height:'40%'},{top:'61.5%',height:'10.5%'},{top:'75.5%',height:'10.5%'},{top:'89.5%',height:'8.5%'}];
  } else {
    grids = [{top:30,height:'55%'},{top:'75.5%',height:'10.5%'},{top:'89.5%',height:'8.5%'}];
  }
  for(g=0; g<grids.length; g++){ grids[g].left = 62; grids[g].right = 14; }
  var xAxes = [], yAxes = [], gAxisIdx = [];
  for(g=0; g<grids.length; g++){
    xAxes.push({type:'category', gridIndex:g, data:c.dates, axisLine:{lineStyle:{color:'#c8ccd0'}}, axisTick:{show:false},
      axisLabel:{show:(g === grids.length-1), fontSize:10, color:'#666'}});
    var ya = {type:'value', gridIndex:g, scale:true, splitNumber:(g===0?5:3), axisLabel:{fontSize:9, color:'#888'},
      splitLine:{lineStyle:{color:'#eef0f2'}}};
    if(g === giRsi){ ya.min = 0; ya.max = 100; ya.splitNumber = 2; }
    if(g === giVol){ ya.scale = false; }
    yAxes.push(ya);
    gAxisIdx.push(g);
  }
  var mpData = [], mlData = [], pi, q, r2;
  for(pi=0; pi<(inst.patterns||[]).length; pi++){
    var p = inst.patterns[pi];
    var col = p.status === 'confirmed' ? '#c0392b' : '#e67e22';
    for(q=0; q<(p.points||[]).length; q++){
      var pt = p.points[q];
      mpData.push({coord:[pt.i, pt.p], symbol:'diamond', symbolSize:9, itemStyle:{color:col},
        label:{show:true, formatter:pt.label, position:(pt.pos === 'below' ? 'bottom' : 'top'), fontSize:10, color:'#444', distance:4}});
    }
    var csCols = {bull:'#e03e3e', bear:'#229a52', neutral:'#b7791f'};
  var csArr = inst.csig_marks || [];
  for(var ci=0; ci<csArr.length; ci++){
    var sm = csArr[ci];
    mpData.push({coord:[sm.i, sm.p], symbol:'circle', symbolSize:6,
      itemStyle:{color: csCols[sm.dir] || '#b7791f'},
      label:{show:true, formatter:sm.name, position:(sm.dir === 'bull' ? 'bottom' : 'top'), fontSize:10, color:'#666', distance:4}});
  }
  for(r2=0; r2<(p.lines||[]).length; r2++){
      var L = p.lines[r2];
      mlData.push([
        {coord:[L.pts[0][0], L.pts[0][1]], lineStyle:{color:col, width:2, type:(L.style === 'target' ? 'dotted' : (p.status === 'confirmed' ? 'solid' : 'dashed'))},
         label:{formatter:L.label, fontSize:10, color:col, position:'insideEndTop'}},
        {coord:[L.pts[1][0], L.pts[1][1]]}
      ]);
    }
  }
  var series = [], mainSeries;
  mainSeries = {name:'日K', type:'candlestick', data:c.ohlc, xAxisIndex:0, yAxisIndex:0,
    itemStyle:{color:'#e03e3e', color0:'#229a52', borderColor:'#e03e3e', borderColor0:'#229a52'},
    markPoint:{data:mpData, silent:true, animation:false},
    markLine:{symbol:'none', silent:false, animation:false, data:mlData}, z:4};
  series.push(mainSeries);
  function mkLine(nm, arr, colr, w, dash, gi2){
    return {name:nm, type:'line', data:arr, xAxisIndex:gi2, yAxisIndex:gi2, symbol:'none',
      lineStyle:{color:colr, width:w, type:dash || 'solid'}, itemStyle:{color:colr}, z:3};
  }
  if(!isSp){
    series.push(mkLine('MA5', c.ma5, '#f5a623', 1, 'solid', 0));
    series.push(mkLine('MA10', c.ma10, '#3c7ff2', 1, 'solid', 0));
    series.push(mkLine('MA20', c.ma20, '#9b59b6', 1.2, 'solid', 0));
    series.push(mkLine('MA60', c.ma60, '#7f8c8d', 1.2, 'solid', 0));
    series.push(mkLine('布林上', c.bu, '#b3bcc4', 1, 'dashed', 0));
    series.push(mkLine('布林下', c.bl, '#b3bcc4', 1, 'dashed', 0));
    if(hasVol){
      var volColors = [], vi, k;
      for(vi=0; vi<N; vi++){
        k = c.ohlc[vi];
        volColors.push(k[1] >= k[0] ? 'rgba(224,62,62,0.55)' : 'rgba(34,154,82,0.55)');
      }
      series.push({name:'成交量', type:'bar', xAxisIndex:giVol, yAxisIndex:giVol, data:c.volume,
        itemStyle:{color:function(prm){ return volColors[prm.dataIndex]; }}, z:2});
    }
  } else {
    series.push(mkLine('MA5', c.ma5, '#f5a623', 1, 'solid', 0));
    series.push(mkLine('MA20', c.ma20, '#9b59b6', 1.2, 'solid', 0));
    series.push(mkLine('MA60', c.ma60, '#7f8c8d', 1.2, 'solid', 0));
  }
  series.push({name:'MACD', type:'bar', xAxisIndex:giMacd, yAxisIndex:giMacd, data:c.hist,
    itemStyle:{color:function(prm){ return prm.value >= 0 ? 'rgba(224,62,62,0.75)' : 'rgba(34,154,82,0.75)'; }}, z:2});
  series.push(mkLine('DIF', c.dif, '#f5a623', 1, 'solid', giMacd));
  series.push(mkLine('DEA', c.dea, '#7c4dff', 1, 'solid', giMacd));
  series.push({name:'RSI', type:'line', xAxisIndex:giRsi, yAxisIndex:giRsi, data:c.rsi, symbol:'none',
    lineStyle:{color:'#8e44ad', width:1}, z:2,
    markLine:{symbol:'none', silent:true, label:{show:false}, lineStyle:{type:'dashed', color:'#bbb'}, data:[{yAxis:70},{yAxis:30}]}});
  series.push(mkLine('KDJ-K', c.kdjk, '#e67e22', 1, 'solid', giRsi));
  series.push(mkLine('KDJ-D', c.kdjd, '#2980b9', 1, 'solid', giRsi));
  var legendData;
  if(isSp){ legendData = ['日K','MA5','MA20','MA60','MACD','DIF','DEA','RSI','KDJ-K','KDJ-D']; }
  else if(hasVol){ legendData = ['日K','MA5','MA10','MA20','MA60','布林上','布林下','成交量','MACD','DIF','DEA','RSI','KDJ-K','KDJ-D']; }
  else { legendData = ['日K','MA5','MA10','MA20','MA60','布林上','布林下','MACD','DIF','DEA','RSI','KDJ-K','KDJ-D']; }
  return {
    animation:false,
    backgroundColor:'#ffffff',
    textStyle:{fontFamily:'Microsoft YaHei, PingFang SC, sans-serif'},
    tooltip:{trigger:'axis', textStyle:{fontSize:11}, axisPointer:{type:'cross', label:{backgroundColor:'#5b6b7b'}}},
    axisPointer:{link:[{xAxisIndex:'all'}]},
    legend:{top:2, left:'center', data:legendData, textStyle:{fontSize:10, color:'#555'}, itemWidth:14, itemHeight:8,
      selected:{'布林上':false, '布林下':false}},
    grid:grids, xAxis:xAxes, yAxis:yAxes, series:series,
    dataZoom:[{type:'inside', xAxisIndex:gAxisIdx, startValue:Math.max(0, N-150), endValue:N-1}]
  };
}

function switchTab(key){
  var inst = null, i;
  for(i=0; i<insts.length; i++){ if(insts[i].key === key){ inst = insts[i]; break; } }
  if(!inst) return;
  var ts = document.querySelectorAll('#tabs .tab');
  for(var j=0; j<ts.length; j++){
    var cur = insts[i];
    ts[j].className = 'tab' + (ts[j].getAttribute('data-key') === key ? ' on' : '')
      + (cur && cur.type === 'spread' ? ' sp' : '') + (cur && cur.type === 'global' ? ' gl' : '');
  }
  if(!chart) chart = echarts.init(document.getElementById('mainchart'));
  chart.setOption(buildOption(inst), true);
  chart.resize();
  document.getElementById('sidecard').innerHTML = inst.card_html;
}

function init(){
  var tabs = '', rows = {futures: [], spread: [], global: []}, labels = {futures: '国内品种', spread: '价差组合', global: '外盘品种'}, i;
  for(i=0; i<insts.length; i++){
    var x = insts[i];
    rows[x.type].push('<span class="tab' + (x.type === 'spread' ? ' sp' : '') + (x.type === 'global' ? ' gl' : '')
      + '" data-key="' + x.key + '" title="' + x.exch + '">' + x.name + '</span>');
  }
  tabs = '<div class="trow"><em>' + labels.futures + '</em>' + rows.futures.join('') + '</div>'
       + '<div class="trow"><em>' + labels.spread + '</em>' + rows.spread.join('') + '</div>'
       + '<div class="trow"><em>' + labels.global + '</em>' + rows.global.join('') + '</div>';
  document.getElementById('tabs').innerHTML = tabs;
  document.getElementById('tabs').addEventListener('click', function(ev){
    var t = ev.target;
    if(t.getAttribute && t.getAttribute('data-key')) switchTab(t.getAttribute('data-key'));
  });
  switchTab(insts[0].key);
  window.addEventListener('resize', function(){ if(chart) chart.resize(); });
}
init();
</script>
</body>
</html>
'''

# ---------------------------------------------------------------- main
def main():
    raw = {}
    for k, _, _ in SYMBOLS:
        raw[k] = load_sina(os.path.join(DATA_DIR, k + '.json'))
        print(f'loaded {k}: {len(raw[k])} bars, {raw[k][0]["d"]} ~ {raw[k][-1]["d"]}')
    insts = []
    for k, n, e in SYMBOLS:
        oinfo = oi_analysis(k, raw[k], False)
        insts.append(analyze(k, n, e, raw[k], False, oi=oinfo))
    for key, n, a, b in SPREADS:
        sb = make_spread(raw[a], raw[b])
        insts.append(analyze(key, n, '价差', sb, True))
    for k, n, e in GLOBALS:                       # 外盘: 新浪源无成交量/持仓, has_vol=False 自动跳过量价模块
        fp = os.path.join(DATA_DIR, k + '.json')
        if not os.path.exists(fp):
            print(f'外盘 {k} 数据缺失, 跳过')
            continue
        gb = load_sina(fp)
        hv = any(b['v'] > 0 for b in gb[-60:])
        insts.append(analyze(k, n, e, gb, False, has_vol=hv, is_global=True))

    for x in insts:
        s = x['summary']
        pats = ' | '.join(f"{p['name']}({p['status']},{p['score']})" for p in x['patterns']) or '无形态'
        print(f"{x['name']:6s} {x['last']['date']} 收{s['trend']} RSI{s['rsi']} MACD:{s['macd_state']} 信号:{s['signal']} "
              f"评分:{s['score']:+.1f}({s['grade']})  形态: {pats}")

    payload = {
        'generated': datetime.datetime.now().strftime('%Y-%m-%d %H:%M'),
        'last_date': insts[0]['last']['date'],
        'instruments': insts,
    }
    # card_html 挂到每个 inst (含中文, ensure_ascii=False)
    for x in insts:
        x['card_html'] = card_html(x)

    html = TEMPLATE.replace('__DATA_JSON__', json.dumps(payload, ensure_ascii=False))
    html = html.replace('__LAST_DATE__', payload['last_date']).replace('__GENERATED__', payload['generated'])
    html = html.replace('__SUMMARY_TABLE__', summary_table_html(insts))
    out = os.path.join(BASE, 'index.html')
    open(out, 'w', encoding='utf-8').write(html)
    print('written', out, len(html), 'bytes')

if __name__ == '__main__':
    main()
