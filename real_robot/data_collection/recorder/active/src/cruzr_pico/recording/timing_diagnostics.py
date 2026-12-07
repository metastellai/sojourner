"""Offline continuity evidence; no clock rewriting or gap filling."""
from collections import Counter


def distribution(values):
    values = sorted(values)
    if not values:
        return {'count': 0}
    return {'count': len(values), 'min_ns': values[0], 'p50_ns': values[(len(values)-1)//2],
            'p95_ns': values[(len(values)-1)*95//100], 'max_ns': values[-1]}


def summarize(streams, limits, excluded):
    topics = {}
    for topic, rows in streams.items():
        intervals = [b['timestamp_ns']-a['timestamp_ns'] for a,b in zip(rows,rows[1:])]
        callback_age, header_age, arrival_residual = [], [], []
        for row in rows:
            origin = row.get('origin', {})
            publication = origin.get('dds_source_timestamp_ns', 0)
            callback = origin.get('source_receive_wall_ns', 0)
            if publication > 0 and callback > 0:
                callback_age.append(callback-publication)
            if publication > 0 and row.get('source_header_ns', 0) > 0:
                header_age.append(publication-row['source_header_ns'])
            if 'receive_monotonic_ns' in row:
                arrival_residual.append(row['receive_monotonic_ns']-row['timestamp_ns'])
        topics[topic] = {'samples': len(rows), 'timeline_interval': distribution(intervals),
            'intervals_exceeding_age_budget': sum(v > limits[topic] for v in intervals),
            'age_budget_ns': limits[topic], 'publication_to_callback': distribution(callback_age),
            'publication_minus_header': distribution(header_age),
            'estimated_arrival_residual': distribution(arrival_residual)}
    return {'topics': topics, 'excluded_by_reason': dict(Counter(r['reason'] for r in excluded)),
        'stale_ticks_by_topic': dict(Counter(t for r in excluded for t in r.get('topics', []))),
        'notes': ['Publication-to-callback uses producing-host wall clocks.',
                  'Header differences may include sensor clock offsets; they are not exposure latency.',
                  'Arrival residual uses the estimated host mapping; it is not measured network latency.',
                  'Missing RMW receive timestamps are not interpreted as zero delay.']}


def unready_sources(health, limits, now):
    """Require evidence that DDS startup history has caught up before capture."""
    bad = []
    for topic, budget in limits.items():
        row = health.get(topic, {})
        lag = row.get('publication_to_callback_ns')
        age = now-row.get('last_receive_monotonic', float('-inf'))
        if lag is None or not 0 <= lag <= budget or not 0 <= age < 1:
            bad.append(topic)
    return bad
