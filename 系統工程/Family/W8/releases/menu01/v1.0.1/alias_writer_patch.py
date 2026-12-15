"""Update only the existing 01 code inside either released writer."""
def apply(text, w8):
    if '# Menu01.Aliases.v1.0.1' in text:
        return text
    def change(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError('Unrecognized 01 writer: '+old)
        text = text.replace(old, new)
    if w8:
        start=text.index('def first_allocation(')
        prefix,text=text[:start],text[start:]
        change('    previous = db.execute(', '    # Menu01.Aliases.v1.0.1\n    grouped = list(_catalog01.receipt_holdings(holdings))\n    previous = db.execute(')
        change('    seen=set()\n', '')
        change('sum(h.get("confirmed_quantity") is not None for h in holdings)', 'sum(h.get("confirmed_quantity") is not None for h, _ in grouped)')
        change('sum(h.get("confirmed_quantity") is None for h in holdings)', 'sum(h.get("confirmed_quantity") is None for h, _ in grouped)')
        change('    for h in holdings:', '    for h, symbols in grouped:')
        change('        key=(ticker,_catalog01.venue(exchange),hcur)\n        if key in seen:raise ValueError("DUPLICATE_HOLDING")\n        seen.add(key)', '        ticker,exchange,hcur = _catalog01.identity(ticker,exchange,hcur)')
        change('        quantity=h.get("confirmed_quantity")','        items.append(("HOLDING",instrument,"reported_tickers",json.dumps(symbols),"TEXT",None))\n        quantity=h.get("confirmed_quantity")')
        return prefix+text
    change("        for row in normalized['holdings']:", "        # Menu01.Aliases.v1.0.1\n        for row, symbols in _catalog01.receipt_holdings(normalized['holdings']):")
    change("            ticker, exchange, currency = row['ticker'], row['exchange'], row['currency']", "            ticker, exchange, currency = _catalog01.identity(row['ticker'], row['exchange'], row['currency'])")
    change("            item('HOLDING',key,'ticker',ticker)", "            item('HOLDING',key,'ticker',ticker)\n            item('HOLDING',key,'reported_tickers',canonical(symbols))")
    return text
