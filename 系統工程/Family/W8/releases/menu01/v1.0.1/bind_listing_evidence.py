"""Bind official listing evidence to the private 01 work directory before intake."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit


def bind(family, observed, source, digest):
    # The Work operator verifies the issuer/exchange publication and its listing.
    # Neither path nor expected digest is ever taken from the household's 01 payload.
    if sha256(source.read_bytes()).hexdigest() != digest:
        raise ValueError("Official document does not match the verified bytes")
    row = json.loads(observed.read_text())
    fields = ('ticker','exchange','currency','form','asset_class','source_url','locator')
    if any(not isinstance(row.get(k),str) or not row[k].strip() for k in fields):
        raise ValueError("Listing evidence incomplete")
    if row['form'] not in ('ETF','STOCK','BOND','FUND','OTHER') or row['asset_class'] not in ('EQUITY','BOND','PENDING'):
        raise ValueError('Unrecognized product classification')
    if urlsplit(row['source_url']).scheme != 'https' or not urlsplit(row['source_url']).hostname:
        raise ValueError('Official source URL required')
    if row['form'] in ('STOCK','BOND') and row['asset_class']!={'STOCK':'EQUITY','BOND':'BOND'}[row['form']]:
        raise ValueError('Conflicting stock or bond classification')
    row['evidence_reference']=row['source_url']+'#sha256='+digest+';locator='+row['locator']
    for directory in ('W7','W8'):
        path=family/directory/'menu01_verified_listings.json'
        rows=json.loads(path.read_text()) if path.exists() else []
        key=lambda r:tuple(r[k].upper() for k in ('ticker','exchange','currency'))
        rows=[r for r in rows if key(r)!=key(row)]
        rows.append(row)
        tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(rows,ensure_ascii=False));tmp.replace(path)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('family',type=Path);p.add_argument('verified_listing',type=Path)
    p.add_argument('official_source_copy',type=Path);p.add_argument('verified_source_sha256')
    a=p.parse_args();bind(a.family,a.verified_listing,a.official_source_copy,a.verified_source_sha256)
