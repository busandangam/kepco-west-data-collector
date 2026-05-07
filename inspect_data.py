import pandas as pd
from pathlib import Path

base = Path(r'c:/Users/user/Desktop/서부 발전')
files = [p for p in (base/'output_data').glob('*')] + [p for p in (base/'data'/'raw').glob('*') if p.is_file()]
for path in files:
    print('FILE:', path.relative_to(base))
    try:
        if path.suffix == '.csv':
            df = pd.read_csv(path, encoding='utf-8-sig')
        elif path.suffix == '.parquet':
            df = pd.read_parquet(path)
        else:
            print('  SKIP', path.suffix)
            continue
    except Exception as e:
        print('  ERROR reading:', e)
        continue
    cols = list(df.columns)
    print('  rows=', len(df))
    print('  cols=', cols)
    date_cols = [c for c in cols if any(k in c.lower() for k in ['date','시간','일자','측정','tm','time'])]
    if date_cols:
        for c in date_cols:
            try:
                s = pd.to_datetime(df[c], errors='coerce')
                if s.dropna().empty:
                    continue
                print(f'  {c} range:', s.min(), 'to', s.max())
            except Exception as e:
                print('  date parse fail', c, e)
    else:
        print('  no date candidates')
    print()
