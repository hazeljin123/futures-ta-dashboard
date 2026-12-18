# -*- coding: utf-8 -*-
"""抓取新浪期货日线数据 (curl 子进程, 解析为空自动重试) -> data/*.json
本机与 GitHub Actions 通用; 依赖: 仅标准库 + 系统自带 curl
"""
import json, os, subprocess, sys, time

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, 'data')
SYMBOLS = ['P0', 'Y0', 'OI0', 'M0', 'B0', 'RM0', 'LH0', 'JD0']
GLOBAL_SYMBOLS = ['CL', 'S', 'BO', 'SM', 'C', 'FCPO']   # 外盘: WTI原油/CBOT美豆/美豆油/美豆粉(豆粕)/美玉米/BMD棕榈油
URL = ('https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_s=/'
       'InnerFuturesNewService.getDailyKLine?symbol={s}')
GLOBAL_URL = ('https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_s=/'
              'GlobalFuturesService.getGlobalFuturesDailyKLine?symbol={s}')

def curl(url, timeout=30):
    try:
        r = subprocess.run(['curl', '-s', '--noproxy', '*', '--max-time', str(timeout), url],
                           capture_output=True, text=True, encoding='utf-8', errors='ignore')
        return r.stdout or ''
    except Exception:
        return ''

def valid(txt):
    if not txt or '[' not in txt or ']' not in txt:
        return False
    try:
        arr = json.loads(txt[txt.index('['):txt.rindex(']') + 1])
        # 国内接口短字段名 c / 外盘接口长字段名 close
        return (isinstance(arr, list) and len(arr) > 100
                and all((x.get('d') or x.get('date')) and (x.get('c') or x.get('close')) for x in arr[-3:]))
    except Exception:
        return False

def fetch(symbol, retries=2, url_t=None):
    url = (url_t or URL).format(s=symbol)
    txt = ''
    for attempt in range(retries + 1):
        txt = curl(url)
        if valid(txt):
            return txt
        if attempt < retries:
            time.sleep(0.8 * (attempt + 1))
    return ''

# ------------------------------------------------------- 持仓量/成交量 快照积累
# 新浪 hq.sinajs.cn 只有当日快照(无历史序列), 每天收盘后抓一次, 本地按日期累积;
# push_to_github.py 会把它合并进仓库持久化。字段序(实测 nf_P0):
# [0]名称 [2]开 [3]高 [4]低 [8]最新 [13]持仓量 [14]成交量 [17]日期
OI_URL = ('https://hq.sinajs.cn/list=' + ','.join('nf_' + s for s in SYMBOLS))

def curl_bytes(url, timeout=20):
    try:
        r = subprocess.run(['curl', '-s', '--noproxy', '*', '--max-time', str(timeout),
                            '-H', 'Referer: https://finance.sina.com.cn', url],
                           capture_output=True, timeout=timeout + 5)
        return r.stdout or b''
    except Exception:
        return b''

def update_oi_history():
    """抓当日持仓量/成交量快照, 追加到 data/oi_*.json (同日覆盖=幂等)。失败仅警告。"""
    raw = curl_bytes(OI_URL)
    if not raw:
        print('OI 快照抓取失败(不影响K线数据)', flush=True)
        return
    try:
        txt = raw.decode('gbk', errors='ignore')
    except Exception:
        print('OI 快照解码失败', flush=True)
        return
    saved = 0
    for line in txt.strip().splitlines():
        if '=' not in line or '"' not in line:
            continue
        sym = line.split('=')[0].replace('var hq_str_nf_', '').strip()
        fields = line[line.index('"') + 1:line.rindex('"')].split(',')
        if len(fields) < 18 or not fields[17]:
            continue
        try:
            rec = {'d': fields[17], 'oi': float(fields[13]), 'vol': float(fields[14])}
        except (ValueError, IndexError):
            continue
        if rec['oi'] <= 0 or rec['vol'] < 0:
            continue
        fp = os.path.join(DATA_DIR, 'oi_' + sym + '.json')
        try:
            hist = json.load(open(fp, encoding='utf-8')) if os.path.exists(fp) else []
        except Exception:
            hist = []
        if hist and hist[-1].get('d') == rec['d']:
            hist[-1] = rec            # 同日重复抓取 -> 覆盖(收盘后的值最准)
        elif not (hist and hist[-1].get('d', '') > rec['d']):
            hist.append(rec)
        hist = hist[-400:]            # 最多留 400 个交易日
        with open(fp, 'w', encoding='utf-8') as f:
            json.dump(hist, f, ensure_ascii=False)
        saved += 1
    print(f'OI 快照更新 {saved}/{len(SYMBOLS)} 品种 (历史序列每日累积中)', flush=True)

def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    ok, fail = [], []
    for s in SYMBOLS:
        txt = fetch(s)
        if txt:
            with open(os.path.join(DATA_DIR, s + '.json'), 'w', encoding='utf-8') as f:
                f.write(txt)
            ok.append(s)
            print(s, 'OK', len(txt), 'bytes', flush=True)
        else:
            fail.append(s)
            print(s, 'FAIL', flush=True)
    # 外盘: 失败不阻塞国内日更 (仅警告)
    for s in GLOBAL_SYMBOLS:
        txt = fetch(s, url_t=GLOBAL_URL)
        if txt:
            with open(os.path.join(DATA_DIR, s + '.json'), 'w', encoding='utf-8') as f:
                f.write(txt)
            print(s, 'OK(全球)', len(txt), 'bytes', flush=True)
        else:
            print(s, 'FAIL(全球, 跳过不阻塞)', flush=True)
    update_oi_history()
    if fail:
        print('数据缺口(解析为空, 已重试):', fail, file=sys.stderr)
        sys.exit(3)
    print(f'全部 {len(SYMBOLS)} 个国内品种抓取成功, 外盘 {len(GLOBAL_SYMBOLS)} 个')

if __name__ == '__main__':
    main()
