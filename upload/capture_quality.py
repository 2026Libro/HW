"""Bounded capture selection. Never substitutes repeated snapshots for a burst."""
from datetime import datetime
import time

from .quality import evaluate, select


def capture(preview, mode='single', policy='observe', config=None, count=3, timeout=2):
    if mode not in ('single', 'best') or policy not in ('off', 'observe', 'enforce'):
        raise ValueError('Invalid capture mode/policy')
    if mode == 'best' and policy == 'off':
        raise ValueError('Best-frame selection requires quality evaluation')
    if count not in (3, 4, 5):
        raise ValueError('Burst requires 3–5 frames')
    started = time.monotonic()
    frames = []
    metrics = []
    identities = []
    after = None
    for _ in range(count if mode == 'best' else 1):
        if hasattr(preview, 'fresh_snapshot'):
            frame, meta = preview.fresh_snapshot(after, max(0, timeout-(time.monotonic()-started)), newer_than=started if mode == 'best' else None)
            after = meta['sequence']
        elif mode == 'best':
            raise RuntimeError('Best-frame mode requires a live managed camera')
        else:
            with preview.condition:
                if preview.closed:
                    raise RuntimeError('Preview closed')
                frame = preview.snapshot() if hasattr(preview, 'snapshot') else preview.frame.copy()
            meta = dict(sequence=None, captured_at=datetime.now().astimezone().isoformat(), source='test-image')
        frames.append(frame)
        identities.append(meta)
        metrics.append(None if policy == 'off' else evaluate(frame, config))
    selected = select(metrics) if policy != 'off' else 0
    chosen = frames[selected]
    return chosen, dict(mode=mode, policy=policy, frames=[dict(**identity, quality=metric) for identity, metric in zip(identities, metrics)],
                       selected_frame=selected, quality=metrics[selected], captured_at=identities[selected]['captured_at'],
                       capture_seconds=time.monotonic()-started)
