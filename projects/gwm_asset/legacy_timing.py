"""Reconstruct pre-instrumentation run timings from surviving filesystem evidence.

This is an estimate of stage boundaries, not retroactively measured API latency.
macOS birth times are required; reports preserve the evidence before intermediate cleanup.
"""
import json
from datetime import datetime, timezone
from pathlib import Path

from .data import save


def reconstruct(run):
    run = Path(run).resolve()
    logs = run / 'output/logs'
    stamp = lambda t: datetime.fromtimestamp(t, timezone.utc).isoformat()
    born = lambda p: p.stat().st_birthtime
    events = []
    rounds = []
    for folder in sorted((p for p in (run / 'output/rounds').iterdir() if p.name.isdecimal()), key=lambda p: int(p.name)):
        gen, verify = folder / 'generator.json', folder / 'verifier.json'
        log = logs / ('round_' + folder.name + '.log')
        if not all(p.exists() for p in [gen, verify, log]):
            continue
        points = [born(folder), gen.stat().st_mtime, born(log), log.stat().st_mtime, verify.stat().st_mtime]
        generation = points[1] - points[0]
        rendering = points[3] - points[2]
        verification = points[4] - points[3]
        rounds.append({'round': int(folder.name), 'started_at': stamp(points[0]),
                       'ended_at': stamp(points[4]), 'generation_seconds_estimate': generation,
                       'blender_seconds_estimate': rendering, 'verification_seconds_estimate': verification,
                       'total_seconds_estimate': points[4] - points[0]})
        for stage, start, end in [('api.build_instance', points[0], points[1]),
                                   ('blender.build', points[2], points[3]),
                                   ('api.submit_feedback', points[3], points[4])]:
            events.append({'stage': stage, 'round': int(folder.name), 'started_at': stamp(start),
                           'ended_at': stamp(end), 'duration_seconds': end - start, 'status': 'recorded'})
    # Earliest valid request session -> creation of the first modeling-round directory.
    starts = sorted(p for p in (run / 'output/source_history').iterdir() if p.is_dir())
    first_round = born(run / 'output/rounds/1')
    valid_session = max(datetime.strptime(p.name, '%Y%m%dT%H%M%S%fZ').replace(tzinfo=timezone.utc).timestamp()
                        for p in starts if datetime.strptime(p.name, '%Y%m%dT%H%M%S%fZ').replace(tzinfo=timezone.utc).timestamp() < first_round)
    events.append({'stage': 'input_validation_and_quality_review', 'started_at': stamp(valid_session),
                   'ended_at': stamp(first_round), 'duration_seconds': first_round - valid_session, 'status': 'recorded'})
    processes = []
    for log in sorted(logs.glob('*.log'), key=born):
        if log.name.startswith('round_'):
            continue
        kind = log.name.split('.')[0]
        stage = {'convert': 'blender.convert', 'ply_review': 'blender.ply',
                 'final_turntable': 'blender.turntable', 'videos': 'blender.videos'}.get(kind)
        if not stage:
            continue
        event = {'stage': stage, 'started_at': stamp(born(log)), 'ended_at': stamp(log.stat().st_mtime),
                 'duration_seconds': log.stat().st_mtime - born(log), 'evidence': str(log.relative_to(run)), 'status': 'recorded'}
        events.append(event)
        processes.append(event)
    reviews = list((run / 'output/conversion_failures').glob('*/ply_review/visual_review.json'))
    reviews += [run / 'output/ply_review/visual_review.json']
    for review in reviews:
        if not review.exists():
            continue
        peers = [p for p in processes if p['stage'] == 'blender.ply' and datetime.fromisoformat(p['ended_at']).timestamp() < review.stat().st_mtime]
        start = max(datetime.fromisoformat(p['ended_at']).timestamp() for p in peers)
        events.append({'stage': 'api.submit_ply_review', 'started_at': stamp(start), 'ended_at': stamp(review.stat().st_mtime),
                       'duration_seconds': review.stat().st_mtime - start, 'evidence': str(review.relative_to(run)), 'status': 'recorded'})
    totals = {}
    for event in events:
        totals[event['stage']] = totals.get(event['stage'], 0) + event['duration_seconds']
    end = max(datetime.fromisoformat(e['ended_at']).timestamp() for e in events)
    wall = end - born(run)
    active = sum(totals.values())
    report = {'method': 'retrospective estimate from macOS directory/log birth times, log mtimes and model-result file mtimes',
              'limitations': ['No historical request start/end instrumentation; API estimates include small local preparation/write overhead.',
                             'Elapsed wall time includes service failures, debugging, code edits, authorization waits and resumed sessions.',
                             'Three video encodes include two development rebuilds, not three required production stages.'],
              'stage_totals_seconds': totals, 'estimated_active_seconds': active,
              'elapsed_wall_seconds': wall, 'unattributed_or_waiting_seconds': wall - active,
              'started_at': stamp(born(run)), 'ended_at': stamp(end), 'rounds': rounds,
              'events': sorted(events, key=lambda e: e['started_at'])}
    save(run / 'final/timing.json', report)
    lines = ['# 历史运行阶段耗时（估算）', '',
             '根据 macOS 目录/日志创建时间、日志末次写入时间和 API 结果文件写入时间重建；不是事后精确测得的服务延迟。', '',
             '| 阶段 | 累计秒 |', '|---|---:|']
    lines += [f'| {name} | {seconds:.2f} |' for name, seconds in totals.items()]
    lines += ['', f'估算活动合计：{active:.2f} 秒；总墙钟：{wall:.2f} 秒；未归因/等待：{wall-active:.2f} 秒。', '',
              '| 建模轮次 | 生成约秒 | Blender约秒 | 验证约秒 | 合计约秒 |', '|---|---:|---:|---:|---:|']
    lines += [f"| {v['round']} | {v['generation_seconds_estimate']:.2f} | {v['blender_seconds_estimate']:.2f} | {v['verification_seconds_estimate']:.2f} | {v['total_seconds_estimate']:.2f} |" for v in rounds]
    lines += ['', '未提供目标场景，场景插入未执行。视频合计包括开发期间两次重编码。',
              '完整事件时间和估算依据保存在 timing.json。后续运行采用真实阶段计时。']
    (run / 'final/timing.md').write_text('\n'.join(lines) + '\n')
    return report
