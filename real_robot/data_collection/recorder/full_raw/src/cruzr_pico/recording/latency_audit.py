"""Audit every received CDR's same-host publication-to-callback latency offline."""
import argparse
from collections import defaultdict
import json
import math
from pathlib import Path


def summarize_file(path):
    values=defaultdict(list);missing=defaultdict(int);negative=defaultdict(int);tail=[]
    for line in Path(path).open():
        row=json.loads(line);origin=row[5] if len(row)>5 else {}
        pub=origin.get('dds_source_timestamp_ns',0);received=origin.get('source_receive_wall_ns',0)
        if pub<=0 or received<=0:
            missing[row[0]]+=1;continue
        lag=received-pub
        if lag<0:negative[row[0]]+=1
        values[row[0]].append(lag)
        if lag>=20_000_000:
            tail.append({'topic':row[0],'publication_to_callback_ns':lag,
                'dds_source_timestamp_ns':pub,'source_receive_wall_ns':received,
                'source_sequence':origin.get('source_sequence')})
    topics={}
    for topic,rows in values.items():
        rows.sort()
        topics[topic]={'count':len(rows),'min_ns':rows[0],'max_ns':rows[-1],
            **{key:rows[max(0,math.ceil(q*len(rows))-1)] for key,q in
                [('p50_ns',.5),('p95_ns',.95),('p99_ns',.99),('p999_ns',.999)]},
            'over_threshold_count':{str(ms)+'ms':sum(v>ms*1_000_000 for v in rows) for ms in [10,20,50,100,200]}}
    return {'source':str(path),'basis':'DDS source timestamp to callback wall timestamp on the producing host',
        'all_measured_messages_included':True,'missing_timestamps':dict(missing),'negative_latency_counts':dict(negative),
        'topics':topics,'largest_50_tail_events':sorted(tail,key=lambda r:r['publication_to_callback_ns'],reverse=True)[:50]}


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('timing',type=Path);p.add_argument('--output',type=Path)
    a=p.parse_args();result=summarize_file(a.timing);text=json.dumps(result,indent=2)+'\n'
    if a.output:a.output.write_text(text)
    else:print(text,end='')

if __name__=='__main__':main()
