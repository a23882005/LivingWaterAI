import json
from pathlib import Path
from playwright.sync_api import sync_playwright


def verify_bond_cards(page, feed):
    curve = feed['indicators']['m01']
    evidence = curve.get('sourceEvidence', {})
    nominal = (evidence or {}).get('nominal_yield')
    if nominal is None:
        return
    real = nominal['nominal_10y'] - feed['indicators']['m05']['value']
    expected_score = max(0, min(10, (real + 1) / 1.5 * 5))
    observed = []
    for edition in ('site', 'engineering'):
        page.goto('http://repair.test/' + edition)
        page.wait_for_function('window.v703BondInputsQualified === true')
        assert f"{nominal['nominal_10y']}%" in page.locator('#bond-nominal-yield').text_content()
        assert abs(float(page.locator('#bond-raw').input_value()) - real) < 0.000001
        assert abs(float(page.locator('#bond-score-display').text_content()) - expected_score) < 0.051
        observed.append((edition, page.locator('#bond-raw').input_value(),
                         page.locator('#bond-score-display').text_content()))
    print('V703_BOND_CARDS_PASS', json.dumps(observed))


with sync_playwright() as p:
 b=p.chromium.launch(headless=True,executable_path=__import__('os').environ.get('V703_CHROMIUM'));page=b.new_page(viewport={'width':960,'height':1440},locale='zh-TW',timezone_id='Asia/Taipei'); errors=[];page.on('pageerror',lambda e:errors.append(str(e)))
 html=Path('build/site/index.html').read_text();feed=json.loads(Path('build/site/V70_macro_latest.json').read_text())
 def route(r):
  if r.request.url in ('http://repair.test/','http://repair.test/site'):r.fulfill(content_type='text/html',body=html)
  elif r.request.url=='http://repair.test/engineering':r.fulfill(content_type='text/html',body=Path('build/engineering/index.html').read_text())
  elif r.request.url=='http://repair.test/V70_macro_latest.json':r.fulfill(json=feed)
  else:r.abort()
 page.route('**/*',route);page.goto('http://repair.test/');page.wait_for_timeout(700)
 result=page.evaluate('''() => ({formal:window.v703CanPublishFormalAllocation(),issues:window.v703DateIssues,status:document.querySelector('#family-data-status').textContent,score:window.v703MacroSnapshot?.mSafe_final,result:document.querySelector('#v703-result').textContent,cash:document.querySelector('#total-cash').textContent,bond:document.querySelector('#total-bond').textContent,stock:document.querySelector('#total-stock').textContent})''');result['errors']=errors;print(json.dumps(result,ensure_ascii=False));Path('build/site/cpi-browser.json').write_text(json.dumps(result,ensure_ascii=False))
 assert result['formal'] is True and result['score'] is not None and not errors, result
 assert all(result[k].strip() != 'NA' for k in ('cash','bond','stock')), result
 if 'm05' in feed['publication'].get('carriedIndicators',[]):assert '沿用2026年9月' in result['result'], result
 if 'm06_rstar' in feed['publication'].get('carriedIndicators',[]):
  assert '實質自然利率沿用上一期' in page.locator('#v703-update-banner').text_content(), result
  valid,expired,forged=page.evaluate("""() => {
   const row=window.v703FeedDocument.indicators.m06_rstar;
   return [v703HlwCarryValid(row),v703HlwCarryValid(row,Date.parse(row.carryForward.nextReleaseAtUtc)),
           v703HlwCarryValid({...row,value:0})];
  }""")
  assert valid and not expired and not forged, result
 page.screenshot(path='build/site/cpi-carry-page.png',full_page=True)
 # A forged carried value and an expired exception must both fail.
 for field,value in ([('value',0),('dataDate','2026-10-01')] if feed['indicators']['m05'].get('carryForward') else []):
  original=feed['indicators']['m05'][field];feed['indicators']['m05'][field]=value
  page.evaluate('window.v703ReloadFeed()');page.wait_for_timeout(400)
  assert page.evaluate('window.v703CanPublishFormalAllocation()') is False,field
  feed['indicators']['m05'][field]=original
 verify_bond_cards(page, feed)
 for edition in ('site', 'engineering'):
  page.goto('http://repair.test/' + edition)
  page.wait_for_function("""asOf => window.v703Latest && window.v703Rolling15?.state?.latest?.feedAsOf === asOf""",
                         arg=feed['asOf'])
  state=page.evaluate("""() => ({
   shown:document.querySelector('#macro-safety-val').innerText,
   score:window.v703Latest.macroSafety,
   plotted:window.v703Rolling15.state.latest.score,
   session:window.v703Rolling15.state.latest.date
  })""")
  assert abs(float(state['shown']) - state['plotted']) <= 0.05 + 1e-9, (edition,state)
  assert abs(state['score'] - state['plotted']) <= 0.0005 + 1e-9, (edition,state)
  print('V703_CARD_AND_TREND_PASS',edition,state)
 b.close()
