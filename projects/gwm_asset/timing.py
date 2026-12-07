"""Measured stage timings; JSONL stays temporary, the final summary survives cleanup."""
import json
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .data import save


@contextmanager
def measure(path, stage, **details):
    started = datetime.now(timezone.utc).isoformat()
    tick = time.perf_counter()
    status = 'ok'
    try:
        yield
    except BaseException:
        status = 'failed'
        raise
    finally:
        if path:
            path = Path(path)
            path.parent.mkdir(parents=True, exist_ok=True)
            event = dict(stage=stage, started_at=started,
                         ended_at=datetime.now(timezone.utc).isoformat(),
                         duration_seconds=round(time.perf_counter() - tick, 6),
                         status=status, **details)
            with path.open('a') as f:
                f.write(json.dumps(event, ensure_ascii=False) + '\n')


def export_timings(run):
    path = run / 'output/timings.jsonl'
    if not path.exists():
        return None
    events = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    totals = {}
    for event in events:
        totals[event['stage']] = totals.get(event['stage'], 0) + event['duration_seconds']
    report = {'method': 'measured perf_counter stage durations; UTC timestamps; resumed attempts accumulate',
              'stage_totals_seconds': totals, 'measured_active_seconds': sum(totals.values()), 'events': events}
    if events:
        report['elapsed_wall_seconds'] = (datetime.fromisoformat(events[-1]['ended_at']) - datetime.fromisoformat(events[0]['started_at'])).total_seconds()
    save(run / 'final/timing.json', report)
    lines = ['# 阶段耗时', '', '使用真实计时；活动耗时不包含阶段之间的人工等待和未计时的文件准备。', '',
             '| 阶段 | 累计秒数 |', '|---|---:|']
    lines += [f'| {stage} | {seconds:.2f} |' for stage, seconds in totals.items()]
    (run / 'final/timing.md').write_text('\n'.join(lines) + '\n')
    return report
