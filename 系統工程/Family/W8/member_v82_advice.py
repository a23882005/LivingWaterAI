"""Menu04 allocation estimates using the existing V82 position-gap calculation."""

from collections import defaultdict
from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_DOWN, localcontext

from current_analysis_delivery import source_target_in_currency
from family_input import digest
from formal_mode_analysis import native, native_orders, reference_orders_covered
from fx_conversion import convert


def cash_reference(cash, currency, fx):
    if currency in cash:
        return Decimal(cash[currency]), None
    if len(cash) == 1 and currency and fx:
        source_currency, source_amount = next(iter(cash.items()))
        converted = convert(source_amount, source_currency, currency, fx)
        if converted is not None:
            return converted, {'currency': source_currency, 'amount': source_amount, 'fx_as_of': fx['as_of'],
                               'quote_per_base': fx['quote_per_base']}
    return None, None


def zero_estimate(conclusion, *, pause=None, scoped=None):
    if pause:
        return {'stage': conclusion.get('formal_stage'), 'gap_amount': None,
                'estimate_amount': pause['amount']['amount'], 'estimate_shares': pause['quantity'],
                'basis': pause['rule'], 'scope': 'NORMAL_NEW_BUYS_ONLY'}
    if scoped:
        return {'stage': scoped['selected_stage'], 'gap_amount': '0',
                'estimate_amount': scoped['final_amount']['amount'], 'estimate_shares': scoped['final_quantity']}
    return None


def _position_reference(rows, client_id):
    """Resolve one holding or sum disjoint parts using one valuation basis."""
    if any(row.get('issue') for row in rows):
        return {}, 'POSITION_SOURCE_UNAVAILABLE'
    if len(rows) < 2:
        return (rows[0] if rows else {}), None

    accounts = [row.get('account_key') for row in rows]
    logical_keys = [row.get('logical_holding_source_key') for row in rows]
    if any(key is not None for key in logical_keys):
        # The position producer only marks the broker categories from one
        # accepted holdings book as distinct. They are not brokerage accounts.
        distinct = (all(isinstance(key, list) and len(key) == 3 and all(
                        isinstance(part, str) and part.strip() for part in key)
                        and key[2] == row['symbol']
                        and row.get('logical_category_is_real_account') is False
                        and row.get('original_account_binding_unchanged') is True
                        for row, key in zip(rows, logical_keys))
                    and len({key[0] for key in logical_keys}) == 1
                    and len({tuple(key) for key in logical_keys}) == len(rows))
    else:
        distinct = (all(isinstance(account, str) and account.strip() for account in accounts)
                    and len({account.strip() for account in accounts}) == len(rows))
    sources = [row.get('quantity_source') or {} for row in rows]
    instrument_keys = {source.get('instrument_key') for source in sources if source.get('instrument_key')}
    if (not distinct or len(instrument_keys) > 1 or any(
            declared is not None and client_id is not None and declared != client_id
            for row, source in zip(rows, sources)
            for declared in (row.get('client_id'), source.get('client_id')))):
        return {}, 'POSITION_SCOPE_UNCONFIRMED'

    try:
        quantities = [Decimal(str(row.get('quantity'))) for row in rows]
        prices = [Decimal(str(row.get('observed_close'))) for row in rows]
    except (InvalidOperation, ValueError):
        return {}, 'POSITION_VALUATION_UNAVAILABLE'
    if (any(not quantity.is_finite() or quantity < 0 for quantity in quantities)
            or any(not price.is_finite() or price <= 0 for price in prices)):
        return {}, 'POSITION_VALUATION_UNAVAILABLE'
    if (any(not row.get('currency') or not row.get('observed_market_date') for row in rows)
            or len({(row['currency'], row['observed_market_date'], row.get('price_basis'), price)
                    for row, price in zip(rows, prices)}) != 1):
        return {}, 'POSITION_VALUATION_INCOMPATIBLE'
    with localcontext() as ctx:
        ctx.prec = 50
        total = sum(sorted(quantities), Decimal(0))
    return {'quantity': str(total), 'currency': rows[0]['currency'],
            'observed_close': str(min(prices, key=str)),
            'observed_market_date': rows[0]['observed_market_date']}, None


def deliver(report, root, *, request=None, config=None):
    result = deepcopy(report)
    result.setdefault('component_report_digest', report['report_digest'])
    portfolio = result.get('current_portfolio_reference') or {}
    fx = portfolio.get('reporting_FX')
    positions = defaultdict(list)
    for row in portfolio.get('positions', []):
        positions[row['symbol']].append(row)
    source_conflicts = {asset['symbol'] for asset in (result.get('universe') or {}).get('assets', [])
                        if asset.get('source_layer_conflict')}
    valuation_conflicts = {issue['symbol'] for issue in portfolio.get('issues', [])
                           if issue.get('symbol') and issue.get('reason') in {
                               'CURRENT_POSITION_QUOTE_NOT_FROM_PINNED_BATCH',
                               'CURRENT_POSITION_REGISTERED_CLOSE_NOT_LATEST_COMPLETED_SESSION',
                               'CURRENT_POSITION_PRICE_OR_SESSION_REPLAY_MISMATCH',
                           }}
    cash = (result.get('accepted_owner_financial_facts') or {}).get('accepted_net_available_by_currency') or {}
    deployment, _, _ = native(root)

    for row in result['positions']:
        conclusion = row.get('formal_conclusion') or {}
        symbol = row['symbol']
        if symbol in source_conflicts:
            position, position_issue = {}, 'POSITION_SCOPE_UNCONFIRMED'
        elif symbol in valuation_conflicts:
            position, position_issue = {}, 'POSITION_VALUATION_INCOMPATIBLE'
        else:
            position, position_issue = _position_reference(positions[symbol], result.get('client_id'))
        currency = position.get('currency')
        reference = source_target_in_currency(conclusion.get('approved_project_target') or {}, currency, fx)
        price = position.get('observed_close')
        price_date = position.get('observed_market_date')
        if price is None:
            quote = (row.get('market') or {}).get('current_reference_quote') or {}
            if currency is not None and quote.get('currency') == currency:
                price = quote.get('observed_close')
                price_date = quote.get('observed_date')
        quantity = position.get('quantity')
        available_cash, conversion = cash_reference(cash, currency, fx)
        orders = conclusion.get('order_source') or {}
        order_exposure_known = reference_orders_covered(orders, symbol)
        order_exposure_pending = (
            not order_exposure_known and
            (orders.get('status') == 'BROKER_WORKING_EXPOSURE_PARTIAL'
             or (orders.get('status') == 'OWNER_CONFIRMED_BUY_SIDE_ONLY'
                 and orders.get('prior_order_source') is not None)))
        scoped = row.get('owner_scoped_financial_result') or {}
        scoped_complete = scoped.get('status') == 'SCOPED_FINANCIAL_COMPLETE_NO_NEW_BUY'
        advice = {
            'currency': currency,
            'position_quantity': quantity,
            'price': price,
            'price_date': price_date,
            'reference_amount': reference['amount'] if reference else None,
            'shared_cash': cash.get(currency),
            'estimate_cash': str(available_cash) if available_cash is not None else None,
            'cash_conversion_scenario': conversion,
            'selected_stage': scoped['selected_stage'] if scoped_complete else conclusion.get('formal_stage'),
            'includes_open_order_exposure': order_exposure_known,
            'scenarios': [],
            'selected_estimate': None,
            'trade_authorization': 'NONE',
        }
        retired = (row.get('new_buy_scope') or {}).get('reason') == 'RETIRED_VALU_SHARE_CLASS_LISTING'
        if not retired and reference is not None and price is not None and quantity is not None and not order_exposure_pending:
            active_orders = native_orders(root, orders, symbol, reference_only=True)
            with localcontext() as ctx:
                ctx.prec = 40
                for stage, percent in deployment.STAGE_RATE_PCT.items():
                    gap = deployment.calculate_position_gap(
                        project_target_position_amount=reference['amount'], target_rate=percent / 100,
                        confirmed_position_qty=quantity, canonical_valuation_price=price,
                        active_orders=active_orders)
                    # A positive estimate is bounded by one shared cash pool per
                    # comparison. Scenarios do not reserve it or allocate it.
                    amount = gap.positive_deployment_gap if gap.positive_deployment_gap == 0 else (
                        min(gap.positive_deployment_gap, available_cash) if available_cash is not None else None)
                    shares = ((amount / Decimal(str(price))).quantize(Decimal('0.00000001'), rounding=ROUND_DOWN)
                              if amount is not None else None)
                    scenario = {
                        'stage': stage, 'target_percent': str(percent),
                        'gap_amount': str(gap.positive_deployment_gap),
                        'estimate_amount': str(amount) if amount is not None else None,
                        'estimate_shares': str(shares) if shares is not None else None,
                    }
                    advice['scenarios'].append(scenario)
                    if stage == advice['selected_stage']:
                        advice['selected_estimate'] = scenario
        missing = []
        if reference is None:
            missing.append('allocation_reference_amount')
        if price is None:
            missing.append('observed_price')
        if quantity is None:
            missing.append('position_quantity')
        if order_exposure_pending:
            missing.append('active_orders_and_fill_reconciliation')
        advice['missing_estimate_inputs'] = missing
        if retired:
            advice['status'] = 'HISTORICAL_LISTING'
        if position_issue:
            advice['position_reference_issue'] = position_issue
        elif not retired:
            special_estimate = zero_estimate(conclusion, pause=row.get('normal_buy_pause'),
                                             scoped=scoped if scoped_complete else None)
            if special_estimate:
                advice['selected_estimate'] = special_estimate
        row['allocation_advice'] = advice
        row['result_digest'] = digest({k: v for k, v in row.items() if k != 'result_digest'})

    result['allocation_advice'] = {
        'assets_calculated': sum(bool(row['allocation_advice']['scenarios']) for row in result['positions']),
        'shared_cash_by_currency': cash,
        'scenarios_use_same_cash_independently': True,
        'fees_and_broker_lot_sizes_included': False,
        'trade_authorization': 'NONE',
    }
    if request is not None and config is not None:
        from member_incremental_amount import calculate
        calculate(result, request, config, root)
    result['report_digest'] = digest({k: v for k, v in result.items() if k != 'report_digest'})
    return result
