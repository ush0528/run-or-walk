# -*- coding: utf-8 -*-
"""
수집 자료 점검 (읽기만 함, 원본을 바꾸지 않음)
날짜별 기록 수, 결측 구간, 429 시작 시각, 중복 기록, 시간대별 버스위치 간격을 글 파일 하나로 만듭니다.

  python check_days.py            # 11/23~27, 12/14~22
  python check_days.py 2026-12-21 # 원하는 날짜만

인증키나 알림 주소는 읽지도 출력하지도 않습니다.
"""
import os, sys, re, gzip, json, datetime, statistics, collections

OUT_DIR = os.path.expanduser(os.environ.get("BIMS_DIR", "~/storage/shared/BIMS"))
REPORT = os.path.expanduser(os.environ.get("BIMS_REPORT", "~/storage/shared/Download/bims_check.txt"))
DAYS = [f"2026-11-{d}" for d in range(23, 28)] + [f"2026-12-{d}" for d in range(14, 23)]
START, END = 6 * 3600, 23 * 3600   # 수집 시간 06:00~23:00
GAP = 60                           # 이보다 오래 성공 기록이 없으면 결측 구간으로 표시(초)
T = re.compile(r'"t": "\d{4}-\d\d-\d\dT(\d\d):(\d\d):(\d\d)')
LINE = re.compile(r'"lineid": "?(\d+)')
BST = re.compile(r'"bstopid": "?(\d+)')

lines_out = []


def say(s=""):
    print(s, flush=True)
    lines_out.append(s)


def read(day, name):
    """압축 파일과 압축 전 파일을 한 줄씩 읽음"""
    for fn, op in ((name + ".jsonl.gz", gzip.open), (name + ".jsonl", open)):
        p = os.path.join(OUT_DIR, day, fn)
        if not os.path.exists(p):
            continue
        try:
            with op(p, "rt", encoding="utf-8", errors="replace") as f:
                yield from f
        except (OSError, EOFError) as e:
            say(f"  읽기 오류 {fn}: {type(e).__name__}")


def sec(line):
    m = T.search(line, 0, 60)
    return int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) if m else None


def hm(s):
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}"


def gaps(times):
    """수집 시간 안에서 성공 기록이 GAP초 넘게 없는 구간"""
    pts = [START] + sorted(t for t in times if START <= t < END) + [END]
    return [(a, b) for a, b in zip(pts, pts[1:]) if b - a > GAP]


def show_gaps(label, times):
    g = gaps(times)
    if not g:
        say(f"  {label} 결측 구간: 없음")
        return
    say(f"  {label} 결측 구간 {len(g)}개, 합계 {sum(b - a for a, b in g) / 60:.0f}분 (긴 것부터 최대 12개)")
    for a, b in sorted(sorted(g, key=lambda x: x[0] - x[1])[:12]):
        say(f"    {hm(a)} ~ {hm(b)} ({(b - a) / 60:.1f}분)")


def hourly(d):
    return " ".join(f"{h:02d}:{d[h]}" for h in sorted(d)) or "없음"


def check(day):
    say()
    say(f"===== {day} =====")
    if not os.path.isdir(os.path.join(OUT_DIR, day)):
        say("  폴더 없음")
        return

    # 도착정보: 정류소별 기록 시각
    stop = collections.defaultdict(list)
    for ln in read(day, "stopArr"):
        t, m = sec(ln), BST.search(ln, 0, 250)
        if t is not None and m:
            stop[m[1]].append(t)
    all_stop = [t for v in stop.values() for t in v]

    # 버스위치: 노선별 기록 시각
    pos = collections.defaultdict(list)
    for ln in read(day, "busPos"):
        t, m = sec(ln), LINE.search(ln, 0, 250)
        if t is not None and m:
            pos[m[1]].append(t)
    all_pos = [t for v in pos.values() for t in v]

    # 오류
    n_err, first429, last429 = 0, {}, {}
    cnt429, err_h = collections.Counter(), collections.Counter()
    for ln in read(day, "_errors"):
        try:
            e = json.loads(ln)
            t, op, msg = sec(ln), e["op"], e["err"]
        except (ValueError, KeyError):
            continue
        n_err += 1
        if t is not None:
            err_h[t // 3600] += 1
        if "429" in msg and t is not None:
            cnt429[op] += 1
            first429[op] = min(t, first429.get(op, t))
            last429[op] = max(t, last429.get(op, t))

    say(f"  기록 수: 도착정보 {len(all_stop)}, 버스위치 {len(all_pos)}, 오류 {n_err}")
    if all_stop:
        say(f"  도착정보 처음~끝 {hm(min(all_stop))} ~ {hm(max(all_stop))}")
    if all_pos:
        say(f"  버스위치 처음~끝 {hm(min(all_pos))} ~ {hm(max(all_pos))}")
    say(f"  시간별 오류: {hourly(err_h)}")
    if not cnt429:
        say("  429(한도 초과): 없음")
    for op in sorted(cnt429):
        say(f"  429 {op}: {cnt429[op]}건, {hm(first429[op])} ~ {hm(last429[op])}")
    show_gaps("도착정보", all_stop)
    show_gaps("버스위치", all_pos)

    # 중복: 같은 정류소의 이웃 기록 간격, 같은 15초 칸의 2줄 이상
    bins = collections.Counter()
    double = collections.Counter()
    slots = 0
    for v in stop.values():
        v.sort()
        for a, b in zip(v, v[1:]):
            d = b - a
            bins["0~5초" if d <= 5 else "6~12초" if d <= 12 else "13~17초" if d <= 17 else "18~60초" if d <= 60 else "60초 초과"] += 1
        c = collections.Counter(t // 15 for t in v)
        slots += len(c)
        for s, n in c.items():
            if n >= 2:
                double[s * 15 // 3600] += 1
    say("  도착정보 간격 분포(같은 정류소): " + ", ".join(f"{k} {bins[k]}" for k in ("0~5초", "6~12초", "13~17초", "18~60초", "60초 초과")))
    say(f"  같은 15초 칸에 2줄 이상: {sum(double.values())}칸 / 전체 {slots}칸")
    say(f"    시간별: {hourly(double)}")

    # 시간대별 버스위치: 노선별 간격의 가운데값
    iv = collections.defaultdict(list)
    for v in pos.values():
        v.sort()
        for a, b in zip(v, v[1:]):
            if b - a <= 300:
                iv[b // 3600].append(b - a)
    n_h = collections.Counter(t // 3600 for t in all_pos)
    say("  시간 | 버스위치 기록 수 | 간격 가운데값(초)")
    for h in sorted(n_h):
        med = f"{statistics.median(iv[h]):.0f}" if iv[h] else "-"
        say(f"    {h:02d} | {n_h[h]} | {med}")


def main():
    say(f"수집 자료 점검 {datetime.datetime.now():%Y-%m-%d %H:%M}")
    for day in sys.argv[1:] or DAYS:
        check(day)
    say()
    say("점검 끝")
    os.makedirs(os.path.dirname(REPORT), exist_ok=True)
    with open(REPORT, "w", encoding="utf-8") as f:
        f.write("\n".join(lines_out) + "\n")
    print(f"저장: {REPORT}")


if __name__ == "__main__":
    main()
