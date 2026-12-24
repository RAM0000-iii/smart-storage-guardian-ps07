from statistics import median
from datetime import datetime
def watch(rows):
    """Compare three consecutive half-hour medians. Never extrapolate very short demo runs."""
    if len(rows)<18:return 'INSUFFICIENT_HISTORY'
    rows=rows[-18:]
    times=[datetime.fromisoformat(x['timestamp'].replace('Z','+00:00')) for x in rows]
    if any(not 240<=(b-a).total_seconds()<=360 for a,b in zip(times,times[1:])):return 'INSUFFICIENT_HISTORY'
    if any(x.get('sensor_status')!='ok' or x.get('temperature_c') is None or x.get('humidity_pct') is None for x in rows):return 'INSUFFICIENT_HISTORY'
    for key,limit,minimum in [('temperature_c',35,.32),('humidity_pct',75,.8)]:
        a,b,c=[median(x[key] for x in rows[i:i+6]) for i in (0,6,12)]
        if min(c-b,b-a)>=minimum and c+6*(c-a)>=limit:return 'CHECK_TREND'
    return 'NO_TREND_TRIGGER'

