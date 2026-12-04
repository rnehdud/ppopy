"""Exercise the separate PR46 weather projector against synthetic regional fixtures."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

from beauty_agent.v3_contracts import SLMRequest
from beauty_agent.weather import project_weather

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',type=Path,required=True)
    args=parser.parse_args()
    now=datetime(2026,12,2,1,tzinfo=timezone.utc).timestamp()
    sample=dict(region='seoul',temperature=4,humidity=35,observedAt=(now-3600)*1000,
                uv=[dict(time=(now-3600)*1000,index=1)])
    rows=[]
    for name,raw in [('omitted',None),('available',sample),('high_uv',{**sample,'humidity':70,'uv':[dict(time=(now-3600)*1000,index=6)]}),
                     ('partial',{**sample,'humidity':None}),('stale',{**sample,'observedAt':(now-10800)*1000}),('unavailable',None),
                     ('hold_skipped',None)]:
        mode='hold' if name=='hold_skipped' else 'solution'
        w=project_weather(raw,'seoul',fetched_at=now,now=now) if name not in ('omitted','hold_skipped') else None
        validated=SLMRequest(mode=mode,weather_context=w)
        rows.append(dict(case_id='sun_exposure-01-3' if mode=='hold' else 'sun_exposure-01-1',
                         control=name,fixture_kind='synthetic_region_snapshot',included_in_qwen_request=False,
                         weather_context=validated.weather_context.model_dump() if validated.weather_context else None))
    args.out.write_text(''.join(json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n' for row in rows))

if __name__=='__main__':
    main()
