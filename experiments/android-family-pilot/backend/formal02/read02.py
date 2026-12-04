"""Read-only adapter for an operator-verified immutable local Drive snapshot."""
import json, sys
from pathlib import Path
from family_menu02 import HOUSEHOLD_NAMES, read_menu02
from family_conversation_lease import VerifiedWork

def run(config, request):
    # Server invokes this from the authenticated account-specific command.
    # No mobile client chooses the input file or supplies the Work assertion.
    member=config['member']
    if set(request)!={'member','menu','thread_id'} or request['member']!=member or request['menu']!='02':
        raise PermissionError('adapter account mismatch')
    if HOUSEHOLD_NAMES[config['account']]!=member:
        raise PermissionError('adapter household binding mismatch')
    root=Path(config['trusted_snapshot_dir']).resolve(strict=True)
    binding=json.loads((root/'source.json').read_text())
    snap=(root/binding['snapshot_filename']).resolve(strict=True)
    if not snap.is_relative_to(root): raise PermissionError('snapshot path outside its trusted directory')
    verified=read_menu02(account=config['account'],client_id=config['client_id'],
        official_file_id=config['official_drive_file_id'], downloaded_file_id=binding['downloaded_file_id'],
        db_path=snap, drive_sha256=binding['sha256'], verified_work=VerifiedWork(member,2))
    tables=verified['snapshot']['tables']
    # Only turn the original checked positions into display text; never expose the full database.
    from family_menu02 import effective_positions, DOMAIN
    rows=tables['portfolio_position'] if any(r.get('domain_code')==DOMAIN for r in tables['portfolio_snapshot_item']) else effective_positions(tables)
    lookup={r.get('instrument_key'):(r.get('ticker') or r.get('symbol') or r.get('instrument_key'))
            for r in tables['portfolio_instrument']}
    out=[f'02 查看持倉｜{member}',*[
        f"{lookup.get(r['instrument_key'],r['instrument_key'])}：{r['quantity_decimal']} 單位（紀錄時間 {r['as_of_utc']}）"
        for r in rows[:100]]]
    if len(rows)>100: out.append(f'尚有 {len(rows)-100} 筆未顯示。')
    if not rows: out.append('此份已核對的帳本沒有有效持倉紀錄。')
    return {'member':member,'menu':'02','text':'\n'.join(out)}

if __name__=='__main__':
    print(json.dumps(run(json.loads(Path(sys.argv[1]).read_text()),json.load(sys.stdin)),ensure_ascii=False))
