# -*- coding: utf-8 -*-
"""
뛸까 말까 - 부산 BIMS 수집기 (갤럭시 S21 + Termux용, 추가 설치 패키지 없음)

사용법
  python bims_collector.py find 성곡시장입구   # 정류소 번호(bstopid) 찾기
  python bims_collector.py test               # 설정한 정류소마다 한 번씩 호출해 보기
  python bims_collector.py plan               # 한도에 맞는 조회 간격 계산만 해 보기
  python bims_collector.py run                # 수집 시작 (06~23시에만 호출, 그 외에는 대기)
  python bims_collector.py status             # 오늘 호출 수, 마지막 성공 시각, 파일 크기
  python bims_collector.py backup             # 지난 날짜 폴더를 지금 바로 Google Drive에 백업
  python bims_collector.py notify             # 알림 시험 (ntfy 시험 메시지 + healthchecks 신호 1회)
  python bims_collector.py summary            # 어제 요약을 지금 만들어 보내기 (시험용)
"""
import sys, os, time, concurrent.futures, json, gzip, re, math, shutil, subprocess, threading, urllib.request, urllib.parse, datetime, fcntl

# ==================== 설정 (여기만 고치면 됨) ====================
# 인증키: keys.local.json 파일에 {"A": "내 키", "B": "팀원 키"} 형식으로 적기 (저장소에 올리지 않음)
KEYS = {
    "A": os.environ.get("BIMS_KEY_A", ""),
    "B": os.environ.get("BIMS_KEY_B", ""),
}

# 키마다 상세기능별 하루 호출 한도 (마이페이지에서 확인한 값으로 고치기)
DAILY_LIMIT = {
    "A": {"stopArrByBstopid": 100000, "busInfoByRouteId": 100000},
    "B": {"stopArrByBstopid": 10000, "busInfoByRouteId": 10000},
}

# 정류소 이름: (bstopid, 사용할 키)  ← find 명령으로 찾은 번호를 적고, 줄 앞 # 지우기
STOPS = {
    # "성곡시장입구_1": ("000000000", "A"),
    # "성곡시장입구_2": ("000000000", "A"),
    # "운촌_1":        ("000000000", "A"),
    # "운촌_2":        ("000000000", "A"),
    # "B정류장_진구":   ("000000000", "B"),
    # "C정류장_진구":   ("000000000", "B"),
    # "B정류장_해운대": ("000000000", "B"),
    # "C정류장_해운대": ("000000000", "B"),
}

START_HOUR, END_HOUR = 6, 23     # 06:00 ~ 22:59 수집
TARGET_INTERVAL = 15             # 원하는 조회 간격(초). 한도가 부족하면 자동으로 늘어남
COLLECT_POSITION = True          # 노선별 버스 위치 수집 (간격은 남은 한도에 맞춰 자동 조절)
POSITION_MIN_INTERVAL = 15       # 버스 위치 최소 간격(초)
POSITION_KEY = "A"               # 버스 위치에 쓸 키
SAFETY_MARGIN = 100              # 한도에서 이만큼 남기고 멈춤
RATE_LIMIT_PAUSE = 600           # 호출 한도 초과(HTTP 429)를 받으면 이만큼(초) 그 호출을 쉼
MAINT_RETRY_SEC = 600            # 자정 압축·백업이 실패하면 이만큼(초) 뒤에 다시 시도
LOCK_PATH = os.path.expanduser("~/.bims_lock")   # 수집기가 하나만 돌도록 하는 잠금 파일
BASE = "http://apis.data.go.kr/6260000/BusanBIMS"
OUT_DIR = os.path.expanduser("~/storage/shared/BIMS")   # 내장 저장공간/BIMS
# 자동 백업: rclone에 Google Drive를 "gdrive"라는 이름으로 등록해 두면 매일 지난 날짜 폴더를 올림 (없으면 건너뜀)
BACKUP_REMOTE = "gdrive:뛸까말까_BIMS"
# 알림: keys.local.json에 NTFY_TOPIC, HC_PING_URL을 적으면 켜짐 (없으면 알림 없이 수집만 함)
NTFY_SERVER = os.environ.get("NTFY_SERVER", "https://ntfy.sh")
SUMMARY_HOUR = 7                 # 매일 이 시각 이후 처음 한 번 어제 요약을 보냄
HEARTBEAT_SEC = 300              # healthchecks.io에 "살아 있음" 신호를 보내는 간격(초)
STALL_SEC = 600                  # 수집 시간대에 이만큼 성공한 호출이 없으면 실패 신호
# ================================================================

# 인증키는 저장소에 올리지 않는다: 같은 폴더의 keys.local.json 또는 환경변수에서 읽음
_kf = os.path.join(os.path.dirname(os.path.abspath(__file__)), "keys.local.json")
ALERT_SETTINGS = {"NTFY_TOPIC", "HC_PING_URL"}   # 알림용 비밀 값: KEYS(BIMS 인증키)와 섞이지 않게 따로 읽음
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "")    # ntfy 앱에서 구독한 주제 이름
HC_PING_URL = os.environ.get("HC_PING_URL", "")  # healthchecks.io 항목의 Ping URL
if os.path.exists(_kf):
    with open(_kf, encoding="utf-8") as _f:
        _loaded = json.load(_f)
    NTFY_TOPIC = _loaded.get("NTFY_TOPIC") or NTFY_TOPIC
    HC_PING_URL = _loaded.get("HC_PING_URL") or HC_PING_URL
    KEYS.update({k: v for k, v in _loaded.items() if v and k not in ALERT_SETTINGS})

# 정류소 목록: 같은 폴더의 stops.json이 있으면 그것을 씀 {"이름": ["bstopid", "키"]}
_sf = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stops.json")
if os.path.exists(_sf):
    with open(_sf, encoding="utf-8") as _f:
        STOPS = {k: tuple(v) for k, v in json.load(_f).items() if not k.startswith("_")}

HOURS_SEC = (END_HOUR - START_HOUR) * 3600


def now():
    return datetime.datetime.now()


def call(key_name, op, **params):
    q = urllib.parse.urlencode(dict(serviceKey=KEYS[key_name], **params))
    req = urllib.request.Request(f"{BASE}/{op}?{q}", headers={"User-Agent": "bims-collector"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.status, r.read().decode("utf-8", "replace")


def plan_interval():
    """키마다 정류소 수와 한도를 보고, 하루 안에 한도를 넘지 않는 최소 간격(15초 단위)을 구함"""
    worst = TARGET_INTERVAL
    lines = []
    for k in KEYS:
        n = sum(1 for _, (_, kk) in STOPS.items() if kk == k)
        if n == 0:
            continue
        lim = DAILY_LIMIT[k]["stopArrByBstopid"] - SAFETY_MARGIN
        need = math.ceil(n * HOURS_SEC / lim)
        need = max(TARGET_INTERVAL, math.ceil(need / 15) * 15)
        worst = max(worst, need)
        lines.append(f"키 {k}: 정류소 {n}곳, 한도 {lim + SAFETY_MARGIN} → 최소 간격 {need}초")
    for k in KEYS:
        n = sum(1 for _, (_, kk) in STOPS.items() if kk == k)
        if n:
            lines.append(f"  간격 {worst}초로 하면 키 {k} 하루 호출 약 {n * HOURS_SEC // worst}번")
    return worst, lines


_LOCK_FH = None


def acquire_lock():
    """수집기가 한 개만 돌도록 잠금. 이미 다른 수집기가 돌고 있으면 False.
    잠금은 프로그램이 끝나면(꺼지거나 죽으면) 저절로 풀림."""
    global _LOCK_FH
    fh = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return False
    fh.seek(0)
    fh.truncate()
    fh.write(str(os.getpid()))
    fh.flush()
    _LOCK_FH = fh
    return True


def collector_running():
    """수집기가 돌고 있는지 (잠금이 잡혀 있는지) 확인. 잠금 기능이 없는 옛 버전이 돌고 있으면 False로 보임"""
    fh = open(LOCK_PATH, "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return True
    fcntl.flock(fh, fcntl.LOCK_UN)
    fh.close()
    return False


def day_dir(d=None):
    p = os.path.join(OUT_DIR, d or now().strftime("%Y-%m-%d"))
    os.makedirs(p, exist_ok=True)
    return p


def load_counts():
    try:
        with open(os.path.join(day_dir(), "_counts.json")) as f:
            return json.load(f)
    except Exception:
        return {}


def save_counts(c):
    with open(os.path.join(day_dir(), "_counts.json"), "w") as f:
        json.dump(c, f, ensure_ascii=False, indent=1)


def append(name, rec):
    with open(os.path.join(day_dir(), name + ".jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def log(msg):
    line = f"{now():%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    with open(os.path.join(day_dir(), "_log.txt"), "a", encoding="utf-8") as f:
        f.write(line + "\n")


# ==================== 알림 (ntfy 알림 + healthchecks.io 생존 신호) ====================
# 알림이 실패해도 수집은 절대 멈추지 않도록 모든 전송은 예외를 삼키고, 신호는 별도 스레드로 보냄
_STAMP_DIR = os.path.expanduser("~")


def _http(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=dict({"User-Agent": "bims-collector"}, **(headers or {})))
    with urllib.request.urlopen(req, timeout=10) as r:
        r.read()


def notify(text, tags=""):
    """ntfy로 알림 보내기. 주제 이름이 없으면 건너뜀. 성공 여부를 돌려줌"""
    if not NTFY_TOPIC:
        return False
    try:
        _http(f"{NTFY_SERVER}/{NTFY_TOPIC}", text.encode("utf-8"), {"Tags": tags} if tags else None)
        return True
    except Exception as e:
        log(f"알림 전송 실패: {type(e).__name__}")
        return False


def ping(fail=False):
    """healthchecks.io에 신호 보내기 (fail=True면 실패 신호). 주소가 없으면 건너뜀"""
    if not HC_PING_URL:
        return False
    try:
        _http(HC_PING_URL.rstrip("/") + ("/fail" if fail else ""))
        return True
    except Exception:
        return False


def rate_ok(name, min_sec):
    """같은 종류의 알림을 min_sec초 안에 두 번 보내지 않도록 확인하고 시각을 기록"""
    p = os.path.join(_STAMP_DIR, f".bims_alert_{name}")
    try:
        if time.time() - os.path.getmtime(p) < min_sec:
            return False
    except OSError:
        pass
    try:
        with open(p, "w") as f:
            f.write(now().isoformat(timespec="seconds"))
    except OSError:
        pass
    return True


def build_summary(day):
    """지정한 날짜(YYYY-MM-DD)의 수집 결과를 한글 요약으로 만듦"""
    p = os.path.join(OUT_DIR, day)
    if not os.path.isdir(p):
        return f"⚠️ {day} 자료 폴더가 없습니다. 이날은 수집되지 않았습니다."
    try:
        with open(os.path.join(p, "_counts.json")) as f:
            counts = json.load(f)
    except Exception:
        counts = {}
    stop_n = sum(v for k, v in counts.items() if k.endswith(":stopArrByBstopid"))
    pos_n = sum(v for k, v in counts.items() if k.endswith(":busInfoByRouteId"))
    size = sum(os.path.getsize(os.path.join(p, fn)) for fn in os.listdir(p))
    errs = 0
    for fn in ("_errors.jsonl", "_errors.jsonl.gz"):
        fp = os.path.join(p, fn)
        if os.path.exists(fp):
            opener = gzip.open if fn.endswith(".gz") else open
            try:
                with opener(fp, "rt", encoding="utf-8") as f:
                    errs += sum(1 for _ in f)
            except Exception:
                pass
    expected = len(STOPS) * HOURS_SEC / TARGET_INTERVAL
    warn = "  ⚠️ 평소보다 적음" if stop_n < expected * 0.8 else ""
    backup = "완료" if os.path.exists(os.path.join(p, "_backup_ok")) else "⚠️ 아직 안 됨"
    return (f"{day} 수집 요약\n"
            f"도착정보 호출 {stop_n:,}회 (예상 약 {int(expected):,}회){warn}\n"
            f"버스위치 호출 {pos_n:,}회\n"
            f"파일 {size / 1e6:.0f} MB, 호출 오류 {errs:,}건\n"
            f"마지막 수집 {counts.get('last_cycle', '기록 없음')}\n"
            f"Drive 백업 {backup}")


def maybe_send_summary():
    """매일 SUMMARY_HOUR시 이후 처음 한 번, 어제 요약을 보냄 (재시작해도 하루 한 번)"""
    n = now()
    if not NTFY_TOPIC or n.hour < SUMMARY_HOUR:
        return
    p = os.path.join(_STAMP_DIR, ".bims_summary_date")
    today = n.strftime("%Y-%m-%d")
    try:
        with open(p) as f:
            if f.read().strip() == today:
                return
    except OSError:
        pass
    yday = (n - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    if notify(build_summary(yday), "bar_chart"):
        try:
            with open(p, "w") as f:
                f.write(today)
        except OSError:
            pass


def alerts_tick(st):
    """수집 반복문에서 계속 불러 주는 함수: 5분마다 생존 신호, 하루 한 번 요약"""
    t = time.time()
    if t - st["ping"] >= HEARTBEAT_SEC:
        st["ping"] = t
        n = now()
        stalled = START_HOUR <= n.hour < END_HOUR and t - st["ok"] > STALL_SEC
        threading.Thread(target=ping, args=(stalled,), daemon=True).start()
    if t - st["summary"] >= 60:
        st["summary"] = t
        threading.Thread(target=maybe_send_summary, daemon=True).start()
# ================================================================


def compress_old_days():
    """지난 날짜의 .jsonl을 .gz로 압축. 파일마다 실패해도 나머지를 계속하고, 실패한 개수를 돌려줌"""
    today = now().strftime("%Y-%m-%d")
    failed = 0
    if not os.path.isdir(OUT_DIR):
        return failed
    for d in sorted(os.listdir(OUT_DIR)):
        p = os.path.join(OUT_DIR, d)
        if d >= today or not os.path.isdir(p):
            continue
        for fn in os.listdir(p):
            if not fn.endswith(".jsonl"):
                continue
            src = os.path.join(p, fn)
            tmp = src + ".gz.tmp"
            try:
                with open(src, "rb") as a, gzip.open(tmp, "wb") as b:
                    shutil.copyfileobj(a, b, 1024 * 1024)
                os.replace(tmp, src + ".gz")
                os.remove(src)
                log(f"압축 완료 {d}/{fn}.gz")
            except OSError as e:
                failed += 1
                log(f"압축 실패 {d}/{fn}: {e} (잠시 뒤 다시 시도)")
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    return failed


def backup_old_days(force=False):
    """지난 날짜 폴더 중 아직 백업하지 않은 것을 rclone으로 Google Drive에 복사"""
    if not BACKUP_REMOTE or not shutil.which("rclone") or not os.path.isdir(OUT_DIR):
        return
    today = now().strftime("%Y-%m-%d")
    for d in sorted(os.listdir(OUT_DIR)):
        p = os.path.join(OUT_DIR, d)
        if d >= today or not os.path.isdir(p):
            continue
        if os.path.exists(os.path.join(p, "_backup_ok")) and not force:
            continue
        try:
            r = subprocess.run(["rclone", "copy", p, f"{BACKUP_REMOTE}/{d}", "--exclude", "_backup_ok"],
                               capture_output=True, text=True, timeout=1800)
        except Exception as e:
            log(f"백업 실패 {d}: {e!r}"); continue
        if r.returncode == 0:
            open(os.path.join(p, "_backup_ok"), "w").write(now().isoformat(timespec="seconds"))
            log(f"백업 완료 {d} → {BACKUP_REMOTE}/{d}")
        else:
            log(f"백업 실패 {d}: {r.stderr.strip()[-300:]}")


def guarded_call(key_name, op, counts, **params):
    ck = f"{key_name}:{op}"
    if counts.get(ck, 0) >= DAILY_LIMIT[key_name][op] - SAFETY_MARGIN:
        return None
    t0 = now()
    counts[ck] = counts.get(ck, 0) + 1
    try:
        status, body = call(key_name, op, **params)
    except Exception as e:
        append("_errors", {"t": t0.isoformat(timespec="seconds"), "key": key_name, "op": op,
                           "params": params, "err": repr(e)})
        return None
    return {"t": t0.isoformat(timespec="seconds"), "op": op, "params": params,
            "status": status, "body": body}


POOL = concurrent.futures.ThreadPoolExecutor(max_workers=8)
PAUSE_UNTIL = {}                  # 호출 한도 초과(429)를 받은 호출 종류별로 쉬는 시각
_PAUSE_LOCK = threading.Lock()


def _pause_on_429(ck):
    with _PAUSE_LOCK:
        if time.time() < PAUSE_UNTIL.get(ck, 0):
            return
        PAUSE_UNTIL[ck] = time.time() + RATE_LIMIT_PAUSE
    log(f"호출 한도 초과(HTTP 429): {ck} 호출을 {RATE_LIMIT_PAUSE // 60}분 쉽니다")
    if rate_ok("limit429", 3600):
        notify(f"⚠️ 호출 한도 초과(429): {ck} 호출을 잠시 쉽니다", "warning")


def parallel_calls(key_name, op, counts, param_list):
    """여러 호출을 동시에 보냄 (차례로 보내면 한 바퀴가 길어져 간격이 늘어나기 때문).
    호출 수 집계는 보내기 전에 여기서 한 번에 처리."""
    ck = f"{key_name}:{op}"
    if time.time() < PAUSE_UNTIL.get(ck, 0):
        return []
    room = DAILY_LIMIT[key_name][op] - SAFETY_MARGIN - counts.get(ck, 0)
    param_list = param_list[:max(0, room)]
    counts[ck] = counts.get(ck, 0) + len(param_list)

    def one(params):
        t0 = now()
        try:
            status, body = call(key_name, op, **params)
        except Exception as e:
            if getattr(e, "code", None) == 429:
                _pause_on_429(ck)
            return params, {"t": t0.isoformat(timespec="seconds"), "key": key_name, "op": op,
                            "params": params, "err": repr(e)}, False
        return params, {"t": t0.isoformat(timespec="seconds"), "op": op, "params": params,
                        "status": status, "body": body}, True

    results = []
    for params, rec, ok in POOL.map(one, param_list):
        if ok:
            results.append((params, rec))
        else:
            append("_errors", rec)
    return results


def check_config():
    ok = True
    if not STOPS:
        print("STOPS가 비어 있습니다. find 명령으로 정류소 번호를 찾아 적어 주세요."); ok = False
    for name, (sid, k) in STOPS.items():
        if k not in KEYS or not KEYS[k] or KEYS[k].startswith("여기에"):
            print(f"{name}: 키 {k}가 비어 있습니다."); ok = False
    return ok


def seconds_left_today():
    n = now()
    end = n.replace(hour=END_HOUR, minute=0, second=0, microsecond=0)
    return max(1.0, (end - n).total_seconds())


def adaptive_interval(calls_per_round, key_name, op, counts, min_iv):
    """남은 한도와 남은 시간을 보고, 오늘 끝까지 한도를 넘지 않는 간격을 다시 계산"""
    left = DAILY_LIMIT[key_name][op] - SAFETY_MARGIN - counts.get(f"{key_name}:{op}", 0)
    if left <= 0 or calls_per_round == 0:
        return None
    return max(min_iv, calls_per_round * seconds_left_today() / left)


def run():
    if not check_config():
        return
    interval, lines = plan_interval()
    log(f"수집기 시작: 정류소 {len(STOPS)}곳, 조회 간격 {interval}초")
    for l in lines:
        log(l)
    routes = set()
    last_pos = 0.0
    next_stop = {}
    last_hour_log = [-1]
    warned = set()
    compressed_for = None
    maint_after = 0.0
    st = {"ping": 0.0, "summary": 0.0, "ok": time.time()}   # 알림 상태: 마지막 신호, 마지막 요약 확인, 마지막 성공 호출
    if rate_ok("start", 1800):
        notify(f"수집기 시작 {now():%m/%d %H:%M} (정류소 {len(STOPS)}곳)", "arrow_forward")
    while True:
        alerts_tick(st)
        n = now()
        if compressed_for != n.date() and time.time() >= maint_after:
            # 압축·백업이 실패해도 수집기는 끄지 않고, 잠시 뒤 다시 시도
            try:
                if compress_old_days() == 0:
                    backup_old_days()
                    compressed_for = n.date()
                else:
                    maint_after = time.time() + MAINT_RETRY_SEC
            except Exception as e:
                log(f"압축·백업 오류 (수집은 계속): {type(e).__name__}: {e}")
                maint_after = time.time() + MAINT_RETRY_SEC
        if not (START_HOUR <= n.hour < END_HOUR):
            time.sleep(30)
            continue
        cycle = time.time()
        counts = load_counts()
        # 키별로 이번 차례에 부를지 결정 (남은 한도에 맞춰 간격 자동 조절)
        for k in KEYS:
            mine = [(nm, sid) for nm, (sid, kk) in STOPS.items() if kk == k]
            if not mine:
                continue
            iv = adaptive_interval(len(mine), k, "stopArrByBstopid", counts, interval)
            if iv is None:
                if (k, n.date()) not in warned:
                    log(f"키 {k} 정류소 도착정보 하루 한도 도달 - 오늘은 이 키의 정류소 수집 중단")
                    warned.add((k, n.date()))
                continue
            if time.time() - next_stop.get(k, 0) < iv - 0.5:
                continue
            next_stop[k] = time.time()
            names = {sid: nm for nm, sid in mine}
            for params, rec in parallel_calls(k, "stopArrByBstopid", counts,
                                              [{"bstopid": sid} for _, sid in mine]):
                rec["stop"] = names[params["bstopid"]]
                append("stopArr", rec)
                st["ok"] = time.time()
                routes.update(re.findall(r"<lineid>(\d+)</lineid>", rec["body"]))
        if COLLECT_POSITION and routes:
            piv = adaptive_interval(len(routes), POSITION_KEY, "busInfoByRouteId", counts, POSITION_MIN_INTERVAL)
            if piv is not None and time.time() - last_pos >= piv - 0.5:
                last_pos = time.time()
                for _, rec in parallel_calls(POSITION_KEY, "busInfoByRouteId", counts,
                                             [{"lineid": lid} for lid in sorted(routes)]):
                    append("busPos", slim_position(rec))
                if int(time.time()) // 3600 != last_hour_log[0]:
                    last_hour_log[0] = int(time.time()) // 3600
                    log(f"노선 {len(routes)}개, 버스 위치 간격 약 {piv:.0f}초")
        counts["last_cycle"] = now().isoformat(timespec="seconds")
        save_counts(counts)
        time.sleep(max(1.0, 15 - (time.time() - cycle)))


def slim_position(rec):
    """노선 위치 응답에는 버스가 없는 정류장 줄까지 모두 들어 있어 용량이 큼.
    차량번호(carno)가 있는 줄, 즉 버스가 있는 위치만 남김. 형식을 못 알아보면 원본 유지."""
    body = rec["body"]
    items = re.findall(r"<item>.*?</item>", body, re.S)
    if not items:
        return rec
    keep = [it for it in items if re.search(r"<carno>\s*[^<\s]+\s*</carno>", it)]
    if not keep and "<carno>" not in body:
        return rec
    rec = dict(rec)
    rec["body"] = "".join(keep)
    rec["n_items"] = len(items)
    return rec


def find(name):
    k = next(k for k, v in KEYS.items() if v and not v.startswith("여기에"))
    s, body = call(k, "busStopList", bstopnm=name)
    items = re.findall(r"<item>(.*?)</item>", body, re.S)
    if not items:
        print(body[:800]); return
    for it in items:
        g = lambda t: (re.search(fr"<{t}>(.*?)</{t}>", it) or [None, ""])[1]
        print(f"{g('bstopnm')}  bstopid={g('bstopid')}  arsno={g('arsno')}  위치={g('gpsy')},{g('gpsx')}")


def test():
    if not check_config():
        return
    for name, (sid, k) in STOPS.items():
        s, body = call(k, "stopArrByBstopid", bstopid=sid)
        cnt = len(re.findall(r"<item>", body))
        lids = sorted(set(re.findall(r"<lineid>(\d+)</lineid>", body)))
        print(f"{name} (키 {k}): HTTP {s}, 도착 정보 {cnt}건, 노선 {len(lids)}개")
        if cnt == 0:
            print("  응답 앞부분:", body[:400])
    if COLLECT_POSITION and lids:
        s2, b2 = call(POSITION_KEY, "busInfoByRouteId", lineid=lids[0])
        print(f"버스 위치 테스트 (노선 {lids[0]}): HTTP {s2}, {len(re.findall(r'<item>', b2))}건")
    interval, lines = plan_interval()
    print(f"\n실행하면 조회 간격은 {interval}초가 됩니다.")
    for l in lines:
        print(l)


def status():
    counts = load_counts()
    print(json.dumps(counts, ensure_ascii=False, indent=1))
    try:
        mins = (now() - datetime.datetime.fromisoformat(counts["last_cycle"])).total_seconds() / 60
        late = START_HOUR <= now().hour < END_HOUR and mins > 10
        print(f"마지막 수집: {mins:.0f}분 전" + ("  ⚠️ 10분 넘게 수집이 없습니다" if late else ""))
    except Exception:
        print("마지막 수집: 오늘 기록 없음")
    print(f"알림: ntfy {'설정됨' if NTFY_TOPIC else '없음'}, healthchecks {'설정됨' if HC_PING_URL else '없음'}")
    print("수집기 실행: " + ("예" if collector_running() else "아니오 (잠금 없음: 꺼져 있거나 잠금 기능 이전 버전)"))
    p = day_dir()
    for fn in sorted(os.listdir(p)):
        print(f"{fn}: {os.path.getsize(os.path.join(p, fn)) / 1e6:.2f} MB")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "find":
        find(" ".join(sys.argv[2:]))
    elif cmd == "test":
        test()
    elif cmd == "plan":
        for l in plan_interval()[1]:
            print(l)
    elif cmd == "backup":
        compress_old_days()
        backup_old_days(force="--force" in sys.argv)
    elif cmd == "status":
        status()
    elif cmd == "notify":
        print("ntfy 시험 알림:", "보냄" if notify("시험 알림: 수집기 알림이 연결되었습니다", "white_check_mark") else "실패 또는 주제 이름 없음")
        print("healthchecks 신호:", "보냄" if ping() else "실패 또는 주소 없음")
    elif cmd == "summary":
        text = build_summary((now() - datetime.timedelta(days=1)).strftime("%Y-%m-%d"))
        print(text)
        print("ntfy:", "보냄" if notify(text, "bar_chart") else "실패 또는 주제 이름 없음")
    else:
        if not acquire_lock():
            print(f"{now():%Y-%m-%d %H:%M:%S} 이미 다른 수집기가 실행 중이라 종료합니다 (잠금 {LOCK_PATH})", flush=True)
            sys.exit(3)
        try:
            run()
        except KeyboardInterrupt:
            raise
        except Exception as e:
            if rate_ok("crash", 3600):
                notify(f"⚠️ 수집기가 오류로 종료됨: {type(e).__name__} (60초 뒤 자동 재시작 시도)", "warning")
            raise
