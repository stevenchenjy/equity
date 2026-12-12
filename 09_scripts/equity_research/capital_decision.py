"""Single final capital-decision adapter over existing reviewed policy owners.

A conditional manual draft is complete decision work, not trade execution.
Research opportunities cannot authorize capital. Missing inputs cannot acquire
quantity through a renderer, historical plan or hypothetical tactical scenario.
"""
from __future__ import annotations
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo
from daily_common import canonical_sha256, sha256_file, read_json, read_csv, atomic_write_json, last_completed_market_session
from production_strategies import REGISTRY, select
from decision_dependencies import classify
from tactical_review import review_open_orders
from investment_plans import PENDING_EXECUTION_NOTICE, regular_close, stamp
from workflow_integrity import reviewed_candidate_ready, company_review_complete
from household_planning import MANIFEST, RESEARCH_MANIFEST, marked_allocation, planning_context, research_context, bounded_elective_terms
from core_entry import eligible_core_tranche
from account_authority import POLICY_REL, load_authority
import portfolio_comparison
import paired_research
import replacement_followup

SCHEMA = 'equity_capital_decision_v1'
OUTCOMES = {'ACTIONABLE_BUY','ACTIONABLE_ADD','HOLD','REDUCE_REVIEW','EXIT_REVIEW','NO_ACTION','BLOCKED'}
BUY = {'ACTIONABLE_BUY','ACTIONABLE_ADD'}
EXITS = {'REDUCE_REVIEW','EXIT_REVIEW'}
INPUTS = {
 '01_policies/earnings_event_policy.json',
 '03_source_data/equity_research/earnings_events.local.json',
 '03_source_data/equity_research/earnings_events_status.local.json',
 POLICY_REL, replacement_followup.RECONCILIATION,
 REGISTRY, '00_project_control/active_production_config.json', '01_policies/tactical_trade_policy.json',
 '05_risk_and_positions/current_account_state.local.json','05_risk_and_positions/current_positions.local.csv',
 '05_risk_and_positions/current_open_orders.local.json','05_risk_and_positions/investment_plans.local.json',
 '05_risk_and_positions/plan_source_resolutions.local.json',
 '04_research/company_research/thesis_dossiers.local.json','04_data/equity_research/valuation_scenarios.local.json',
 '04_data/equity_research/company_valuation_admissions.local.json',
 '04_data/equity_research/company_valuation_admission_status.local.json',
 '03_source_data/equity_research/market_data_snapshot.csv',
 '07_automation/email_delivery/daily_delivery_ledger.csv',
 '05_risk_and_positions/manual_account_snapshot.local.json',
 '04_research/company_research/opportunities.local/store.json',
 '04_research/company_research/opportunities.local/report.json',
 '03_source_data/equity_research/daily_fundamentals.csv',
 '03_source_data/equity_research/daily_evidence_status.json',
 '03_source_data/equity_research/sec_filing_artifact_index.json',
}
# These are observed failures of reviewed numerical conditions, not absent facts.
CONDITION_FAILURES = {'score','confidence','upside','reward_to_risk','entry','portfolio_fit','whole_share_target_gap','reviewed_business_case_not_supported',
 'shared_capital_or_allocation_budget_below_one_share','canonical_buy_not_eligible','observed_target_has_no_upside','reward_to_risk_below_minimum','entry_above_canonical_maximum',
 'cash_or_risk_budget_below_one_share','cash_concentration_or_risk_budget_below_one_share','not_in_canonical_eligible_set'}


def num(value: Any) -> Decimal:
    try:v = Decimal(str(value))
    except (ValueError,TypeError,InvalidOperation) as exc:raise ValueError('invalid_capital_number') from exc
    if not v.is_finite():
        raise ValueError('nonfinite_capital_input')
    return v


def money(v: Decimal) -> float:
    return float(v.quantize(Decimal('0.01')))


def codes(value: Any) -> list[str]:
    return [s.strip() for s in value.split(',') if s.strip()] if isinstance(value,str) else list(value or [])


def binding_input_paths(root: Path) -> set[str]:
    """Return fixed and present optional inputs, before retained plan proofs."""
    return INPUTS | {path for path in (MANIFEST, RESEARCH_MANIFEST) if (root / path).is_file()}


def binding(root: Path) -> dict:
    from plan_source_resolutions import proof_hashes
    proofs = proof_hashes(root)
    inputs = binding_input_paths(root)
    return {**{p:sha256_file(root/p) if (root/p).is_file() else None for p in sorted(inputs)}, **proofs}


def meaning(contract: dict) -> dict:
    # Publication clock and artifact hashes do not cause duplicate daily alerts.
    result=deepcopy(contract)
    for k in ('generated_at','content_sha256','source_bindings'): result.pop(k,None)
    for row in result.get('decisions',[]):
        row.pop('decision_timestamp',None)
    comparison = result.pop('portfolio_comparison', None)
    if comparison:
        result['comparison'] = dict(preference=comparison['portfolio_preference'],
            proposals=[{key: p[key] for key in ('incumbent', 'challenger', 'sale_shares', 'conditional_shares')}
                       for p in comparison['proposals']],
            follow_up={key: comparison['follow_up'][key] for key in ('actual_sale_shares', 'funded_draft_shares', 'blockers')}
                      if comparison.get('follow_up') else None)
    return result


def build(decision: dict, *, root: Path, current: datetime, strategies: dict | None=None,
          config: dict | None=None, orders: dict | None=None, priority_tickers: list[str] | None=None) -> dict:
    current=current.astimezone(ZoneInfo('America/New_York'))
    config=config or read_json(root/'00_project_control/active_production_config.json')
    authority=load_authority(root,current)
    local_authority=authority['local_planning_enabled']
    account=decision.get('account',{})
    held={r['ticker']:r for r in decision.get('held_positions',[])}
    watch={r['ticker']:r for r in decision.get('watch_candidates',[])}
    plans={r['ticker']:r for r in decision.get('plan_continuity',{}).get('plans',[])}
    opportunity_context=decision.get('research_opportunities',{})
    opportunities={r['ticker']:r for r in opportunity_context.get('decision_candidates',opportunity_context.get('priority_queue',[])) if r.get('ticker')}
    gates=decision.get('workflow_integrity',{})
    global_codes=list(gates.get('global_blockers', gates.get('blockers',[])))
    from delivery_followthrough import continuation_requires_reconciliation
    if continuation_requires_reconciliation(decision.get('delivery_followthrough', {})):
        # Receipt uncertainty requires actual execution/account evidence. The
        # hypothetical fill quantities themselves never enter sizing.
        global_codes.append('earlier_instruction_execution_unreconciled')
    for gate in ('market_gate','evidence_gate','fundamental_gate'):
        if decision.get(gate,{}).get('passed') is not True:global_codes.append(gate+'_failed')
    expected=decision.get('market_gate',{}).get('expected_market_session')
    observed_session=decision.get('market_gate',{}).get('observed_market_session', expected)
    if expected != last_completed_market_session(current).isoformat():global_codes.append('latest_completed_session_missing')
    orders=orders if orders is not None else read_json(root/'05_risk_and_positions/current_open_orders.local.json',{})
    order_review=review_open_orders(orders,current,current.date(),list(held.values()),local_authority=local_authority)
    # Known order commitments are checked for every capital action, even when no plan exists.
    global_codes.extend(order_review['global_blockers'])
    try:
        total,cash,reserve=(num(account[k]) for k in ('account_total_value','cash_available','cash_reserved'))
        if not total>0 or not 0<=reserve<=cash<=total:raise ValueError('invalid_account_arithmetic')
        confirmed=(account.get('cash_basis') in {'owner_confirmed','broker_confirmed'} or
                   account.get('cash_basis')=='owner_recorded' and orders.get('cash_confirmed') is True and order_review['complete'])
        if not confirmed and not local_authority:global_codes.append('planning_cash_unverified')
        try:
            updated=datetime.fromisoformat(account['last_updated'])
            completed_close=regular_close(last_completed_market_session(current).isoformat())
            if updated.tzinfo is None or updated > current:
                global_codes.append('current_account_snapshot_time_unverified')
            elif not local_authority and (not 0 <= (current-updated).total_seconds() <= 86400 or updated < completed_close):
                global_codes.append('current_account_snapshot_stale')
        except (KeyError,TypeError,ValueError):global_codes.append('current_account_snapshot_time_unverified')
    except (KeyError,ValueError,TypeError,InvalidOperation):
        total=Decimal(0)
        try:
            cash,reserve=(num(account[k]) for k in ('cash_available','cash_reserved'))
            if not 0<=reserve<=cash:raise ValueError('invalid_cash_arithmetic')
        except (KeyError,ValueError,TypeError,InvalidOperation):cash,reserve=Decimal(0),Decimal(0)
        global_codes.append('shared_account_values_unverified')
    global_codes=sorted(set(global_codes))
    cash_remaining=max(Decimal(0),cash-reserve-num(order_review['cash_reservation_usd']))
    tactical={r['ticker']:r for r in decision.get('tactical_review',{}).get('drafts',[])}
    risk_budget=decision.get('tactical_review',{}).get('risk_budget',{})
    try:risk_remaining=max(Decimal(0),num(risk_budget.get('combined_usd',0))-num(risk_budget.get('open_risk_usd',0)))
    except (ValueError,InvalidOperation):risk_remaining=Decimal(0)
    from active_config import validate_core_allocation_tickers
    approved_core = set(validate_core_allocation_tickers(config['account']))
    try:
        values={ticker:num(r['current_price'])*num(r['current_shares']) for ticker,r in held.items()}
        if any(num(r['current_price'])<=0 or num(r['current_shares'])<=0 for r in held.values()):
            raise ValueError('held_position_amount_invalid')
        core_value=sum((value for ticker,value in values.items() if held[ticker].get('asset_role')=='core_allocation' and ticker in approved_core),Decimal(0))
        active_value=sum(values.values(),Decimal(0))-core_value
    except (KeyError,ValueError,TypeError,InvalidOperation):
        active_value=core_value=Decimal(0)
        global_codes.append('held_position_prices_unverified')
    scope = planning_context(root, current)
    research_report = research_context(root, current, scope)
    allocation = marked_allocation(scope, read_csv(root/'03_source_data/equity_research/market_data_snapshot.csv') if scope else [],
                                   expected, total, core_value, active_value)
    allocation_total = total
    secondary_positions = {}
    if allocation:
        if allocation["status"] == "marked":
            allocation_total, core_value, active_value = (allocation[k] for k in ("total", "core", "stocks"))
            secondary_positions = allocation["moomoo_positions"]
        else:
            global_codes.append(allocation["reason"])
    starting_core, starting_stocks = core_value, active_value
    global_codes=sorted(set(global_codes))
    cfg=config['account']; rows=[]; dependencies=[]
    for code in global_codes: dependencies.append(classify(code,scope='global'))
    eligible=set(decision.get('eligible_new_position_review_candidates',[]))|set(decision.get('eligible_action_review_candidates',[]))
    candidates = dict.fromkeys([*held,*watch,*opportunities])
    ordered = dict.fromkeys([*(t for t in (priority_tickers or []) if t in candidates), *candidates])
    # Reuse the verified presentation projection, including its current model
    # admission and exact observation clock. Account feasibility is evaluated later.
    from company_research_presentation import admission_details, presentation_case
    projections = {}
    for ticker in ordered:
        research = decision.get('long_horizon_research', {})
        view = research.get('candidate_views', {}).get(ticker, research.get('views', {}).get(ticker, {}))
        if view.get('review_record'):
            tiers = config.get('account', {}).get('candidate_sizing_tiers', [])
            quote = next((q for q in read_csv(root/'03_source_data/equity_research/market_data_snapshot.csv') if q['ticker'] == ticker), {})
            try: admission = read_json(root/'04_data/equity_research/company_valuation_admission_status.local.json', {}).get('records', [])
            except (OSError, ValueError): admission = []
            proof = next((r for r in admission if r.get('ticker') == ticker and r.get('status') == 'admitted_current'
                          and r.get('review_record_sha256') == view['review_record']['record_sha256']), None)
            if tiers:
                case = presentation_case(view, root=root, current=current, quote=quote,
                    minimum_reward_to_risk=min(num(t['minimum_reward_to_risk']) for t in tiers),
                    admission=admission_details(proof, root=root))
                if case:
                    projections[ticker] = case
    cases = portfolio_comparison.investment_cases(decision,
        [dict(ticker=t, research_case=projections.get(t)) for t in ordered], current)
    follow_up = replacement_followup.review(read_csv(root / replacement_followup.RECONCILIATION),
        root=root, cases=cases, plans=plans, held=held, order_review=order_review, current=current, account=account)
    sale_budget = Decimal(0)
    if follow_up:
        # An estimated ledger increase from a linked sale is never buying power.
        settled = num(follow_up['verified_settled_cash_usd'])
        cash_remaining = min(cash_remaining, max(Decimal(0), settled - reserve - num(order_review['cash_reservation_usd'])))
        sale_budget = replacement_followup.reserve_proceeds(follow_up, cash_remaining)
        cash_remaining -= sale_budget
    for ticker in ordered:
        h,w,p=held.get(ticker,{}),watch.get(ticker,{}),plans.get(ticker,{})
        entry_codes=codes(w.get('gate_blockers'))
        local=sorted(set(codes(gates.get('ticker_blockers',{}).get(ticker))+codes(p.get('blockers'))+codes(order_review.get('ticker_blockers',{}).get(ticker)))-set(global_codes))
        local=sorted(set(local + [code for gate in ('evidence_gate','fundamental_gate')
                                  for code in codes(decision.get(gate,{}).get('ticker_blockers',{}).get(ticker))]))
        row=dict(ticker=ticker,decision='NO_ACTION',decision_timestamp=current.isoformat(),market_data_timestamp=observed_session,
                 shares=0,estimated_notional=0,order_draft=None,blockers=[],reasons=[],confidence=w.get('confidence','unverified'),
                 thesis_summary='',key_evidence=[],strategy_source=None)
        protective = False
        if h:
            status=p.get('status')
            view=decision.get('long_horizon_research',{}).get('views',{}).get(ticker,{})
            # Entry qualification is not the mandate for an existing holding
            # or a reduction. Only a plan explicitly tied to the current,
            # verified company review can separate those two entry-only codes.
            purpose_reviewed=(bool(p.get('thesis_id')) and p['thesis_id']==view.get('review_id')
                and view.get('status') in {'reviewed','monitor'}
                and view.get('business_case_status') in {'provisionally_supported','mixed','challenged','rejected'}
                and not view.get('validation_errors') and not view.get('reopen_reasons')
                and view.get('news_review',{}).get('status')=='current'
                and view.get('news_review',{}).get('coverage_complete') is True)
            held_local=[code for code in local if not (purpose_reviewed and code in
                {'reviewed_business_case_not_supported','maintained_company_research_incomplete'})]
            if status=='maintained' and p.get('action') in {'hold','hold_watch','maintain','watch'} and not held_local:
                row.update(decision='HOLD',reasons=[p.get('instruction') or 'Maintain the source-bound existing purpose through its recorded review.'],
                           thesis_summary=p.get('reason',''),reassessment_rule=p.get('purpose',{}).get('exit_rule',''),review_at=p.get('review_at'))
            elif p.get('action') in {'exit_review','sell_review','trim_review','reduce_review','protect_review'}:
                row['decision']='EXIT_REVIEW' if p['action'] in {'exit_review','sell_review'} else 'REDUCE_REVIEW'
                row['reasons']=[p.get('instruction','Review the evidenced held-position risk.')]
                exit_strategy, exit_errors = select(root,'maintained_exit',strategies)
                exit_issues = [c for c in held_local if c != 'fresh_quote_and_available_shares_required'] + order_review['global_blockers'] + exit_errors
                exit_issues += [c for c in global_codes if 'account' in c or c == 'earlier_instruction_execution_unreconciled']
                if ticker in order_review['active_tickers']: exit_issues.append('existing_order_requires_reconciliation')
                raw=p.get('order_draft') or p.get('historical_order_draft') or {}
                try:
                    qty=num(raw['quantity']); existing=num(h['current_shares']); reference=num(h['current_price'])
                    kind=raw['type']; price=num(raw['stop_price'] if kind=='STOP' else raw['limit_price'])
                    close=regular_close(raw['session_date']); review=datetime.fromisoformat(p['review_at'])
                    end=min(close,review)
                    if p.get('valid_until'):
                        end=min(end,stamp(p['valid_until']))
                    opening=close.replace(hour=9,minute=30)
                    start=stamp(raw['starts_at']) if raw.get('starts_at') is not None else opening
                    is_adverse = (view.get("business_case_status") in {"challenged", "rejected"} and purpose_reviewed) or any(
                        item.get("ticker") == ticker and item.get("state") == "RISK_ALERT"
                        and item.get("plan_record_hash") and item["plan_record_hash"] == p.get("record_hash")
                        for item in decision.get("held_position_risk", {}).get("holdings", []))
                    protective = kind == "STOP" or p.get("action") == "protect_review" or is_adverse
                    household_call = None
                    if not protective:
                        qty, start, end, household_call = bounded_elective_terms(
                            research_report, ticker, "sell", qty, price, start, end, current)
                    if scope and scope.get("status") == "observed" and not scope["chase_ledger_matches"]:
                        exit_issues.append("household_chase_ledger_requires_reconciliation")
                    if p.get('status')!='maintained' or raw.get('side')!='sell' or kind not in {'LIMIT','MARKETABLE_LIMIT','STOP'} or raw.get('time_in_force')!='DAY' or not 0<qty<=existing or qty!=qty.to_integral_value() or price<=0 or current>=end:
                        raise ValueError('maintained_exit_draft_invalid')
                    if not opening<=start<end:
                        raise ValueError('maintained_exit_draft_window_invalid')
                    if kind=='STOP' and price>=reference:exit_issues.append('exit_stop_already_breached_reassessment_required')
                    if not exit_issues:
                        loss_per=max(Decimal(0),reference-price) if kind=='STOP' else reference
                        amount=price*qty; loss=loss_per*qty
                        row.update(shares=int(qty),estimated_notional=money(amount),strategy_source={'strategy_id':exit_strategy['strategy_id'],'version':exit_strategy['version'],'adapter':'maintained_exit','authority':exit_strategy['authority']},
                            thesis_summary=p.get('reason') or p['instruction'],key_evidence=[str(p.get('record_hash','validated maintained plan'))],
                            order_draft=dict(side='sell',entry_order_type=kind,entry_limit=None,exit_price=money(price),
                             entry_window={'session':raw['session_date'],'starts_at':start.isoformat(),'ends_at':end.isoformat()},time_in_force='DAY',
                             invalidation_price=money(price) if kind=='STOP' else None,
                             risk_model='conditional_exit_stop' if kind=='STOP' else 'conditional_exit_limit_no_downside_protection',
                             planned_loss_per_share=money(loss_per),planned_total_loss=money(loss),planned_account_risk_pct=round(float(loss/total*100),4),
                             initial_reassessment_price=money(price),reassessment_rule=(p.get('purpose',{}).get('exit_rule','')+' Reassess by '+end.isoformat()+'; if no fill, the remaining exposure and original purpose persist.').strip(),
                             invalidation_rule=(p.get('purpose',{}).get('failure_condition','')+' A target limit does not protect a decline. Stop execution can gap below the trigger.').strip(),
                             trigger_rule=('SELL STOP trigger at or below ' if kind=='STOP' else 'SELL LIMIT at or above ')+f'${price:.2f}; verify current quote and available shares before submission. '+p.get('instruction',''),
                             portfolio_weight_before=round(float((existing*reference+secondary_positions.get(ticker,0))/allocation_total*100),4),portfolio_weight_after=round(float(((existing-qty)*reference+secondary_positions.get(ticker,0))/allocation_total*100),4),
                             cash_before=money(cash_remaining),estimated_cash_after=money(cash_remaining+amount),account_value=money(total),
                             cancel_conditions=['Skip if current holdings or order inventory differs, or shares are already reserved.','Never duplicate a pending exit; confirm cancellation before replacement.','This draft expires at '+end.isoformat()+'.','Expected proceeds are conditional and unsettled; no new purchase is funded by an assumed sale.'],
                             price_basis='Source-bound maintained exit level, not a live quote.',cost_assumption='Proceeds at the stated price are an estimate before costs, not a fill or settled buying power.',automatic_action_allowed=False))
                        if household_call:
                            trigger = row["order_draft"]["trigger_rule"]
                            condition = " " + household_call["condition"]
                            if trigger.endswith(PENDING_EXECUTION_NOTICE):
                                condition += PENDING_EXECUTION_NOTICE
                            row["order_draft"]["trigger_rule"] = trigger.removesuffix(PENDING_EXECUTION_NOTICE) + condition
                except (KeyError,ValueError,TypeError,InvalidOperation,ZeroDivisionError) as exc:
                    exit_issues.append(str(exc) if isinstance(exc, ValueError) and str(exc).startswith("household_") else "maintained_exit_draft_requires_current_shares_price_and_validity")
                row['blockers']=sorted(set(exit_issues))
            elif status != 'maintained' or held_local:
                row.update(decision='BLOCKED',blockers=sorted(set(held_local or ['current_held_plan_reassessment_required'])),
                           reasons=([p.get('instruction') or 'The current maintained holding plan remains recorded.', 'Current verification checks remain; the purpose review is complete.'] if status == 'maintained' else ['No fresh bounded holding instruction; the scheduled analyst must reassess the original purpose. Expiry does not prove a sale.']),
                           thesis_summary=p.get('reason',''), review_at=p.get('review_at'))
            else:
                row.update(decision='HOLD',reasons=[p.get('instruction') or 'No supported change in the existing position purpose.'])
        if ticker in eligible and not protective:
            core=ticker in approved_core and (w.get('valuation_applicability')=='not_applicable_broad_market_etf' or h.get('asset_role')=='core_allocation')
            growth=not core and p.get('role')=='long_term_growth'
            adapter='core_tranche' if core else ('reviewed_company' if growth else 'reviewed_tactical')
            strategy,errors=select(root,adapter,strategies)
            issues=global_codes+local+entry_codes+errors
            numeric_reasons=[]
            linked = follow_up and follow_up['proposal']['challenger'] == ticker
            entry_cash = sale_budget if linked else cash_remaining
            if linked:
                issues.extend(follow_up['blockers'])
            if ticker in order_review['active_tickers']:issues.append('existing_order_requires_reconciliation')
            if h and not core and not growth and p.get('role')!='tactical':issues.append('position_purpose_change_requires_recorded_reassessment')
            if not core and not reviewed_candidate_ready(decision.get('long_horizon_research',{}).get('candidate_views',{}).get(ticker,decision.get('long_horizon_research',{}).get('views',{}).get(ticker,{}))):
                view=decision.get('long_horizon_research',{}).get('candidate_views',{}).get(ticker,decision.get('long_horizon_research',{}).get('views',{}).get(ticker,{}))
                issues.append('reviewed_business_case_not_supported' if company_review_complete(view) else 'maintained_company_research_incomplete')
            draft=eligible_core_tranche(decision,w,root=root) if core else tactical.get(ticker)
            if growth:
                draft=None
                try:
                    from reviewed_allocation import validate_allocation
                    validate_allocation(p)
                    company_allocation=p['reviewed_allocation']
                    if p.get('status')!='maintained' or p.get('strategy_horizon')!='long_term_growth':
                        raise ValueError('growth_plan_not_current')
                    proposed_entry=num(company_allocation['maximum_entry_price'])
                    canonical_max=num(w['maximum_review_price'])
                    if canonical_max <= 0 or proposed_entry > canonical_max:
                        issues.append('entry_above_canonical_maximum')
                    reward=num(company_allocation['reassessment_price'])-proposed_entry
                    loss=proposed_entry-num(company_allocation['invalidation_price'])
                    minimum_rr=min(num(band['minimum_reward_to_risk']) for band in cfg['candidate_sizing_tiers'])
                    if loss <= 0 or reward/loss < minimum_rr:
                        issues.append('reward_to_risk_below_minimum')
                    draft=dict(eligible=True,entry_price=company_allocation['maximum_entry_price'],stop_price=company_allocation['invalidation_price'],
                        target_price=company_allocation['reassessment_price'],quantity=int(w['suggested_whole_shares']),
                        session_date=current.date().isoformat(),review_at=p['review_at'],time_in_force='DAY',
                        entry_rule=p['purpose']['entry_validity'],invalidation_rule=p['purpose']['failure_condition'],
                        time_exit_session=None,hypothetical_quantity=0)
                except (KeyError,TypeError,ValueError):
                    issues.append('source_bound_allocation_review_required')
            if not draft or (not core and draft.get('eligible') is not True):
                issues+=codes((draft or {}).get('blockers')) or ['strategy_entry_and_risk_contract_unavailable']
            if not issues:
                try:
                    entry=num(draft['max_price'] if core else draft['entry_price'])
                    before_qty=num(h.get('current_shares',0)); chase_before_value=before_qty*num(h.get('current_price',entry))
                    before_value=chase_before_value+secondary_positions.get(ticker,0)
                    qty=int(draft['quantity']); session=draft['session_date']
                    close=regular_close(session)
                    deadlines=[close]
                    if core or growth:deadlines.append(datetime.fromisoformat(draft['review_at']))
                    if growth and p.get('valid_until'):deadlines.append(datetime.fromisoformat(p['valid_until']))
                    if h:
                        deadlines.extend(datetime.fromisoformat(p[k]) for k in ('review_at','valid_until','time_exit_at') if p.get(k))
                    if any(t.tzinfo is None for t in deadlines):raise ValueError('draft_review_clock_invalid')
                    valid_end=min(deadlines)
                    starts_at=datetime.fromisoformat(session+'T09:30:00').replace(tzinfo=current.tzinfo)
                    qty, starts_at, valid_end, household_call = bounded_elective_terms(
                        research_report, ticker, "buy", qty, entry, starts_at, valid_end, current)
                    if current>=valid_end or valid_end<=starts_at or qty<=0 or entry<=0:raise ValueError('draft_invalid_or_expired')
                    if not core and (draft.get('hypothetical_quantity') or draft.get('time_in_force')!='DAY'):raise ValueError('hypothetical_or_undated_draft')
                    # Core is a minimum; permit the whole share that crosses the floor.
                    if core:
                        gap=max(Decimal(0),allocation_total*num(cfg.get('core_minimum_pct',cfg['core_target_pct']))/100-core_value)
                        from decimal import ROUND_CEILING
                        core_shares=int((gap/entry).to_integral_value(rounding=ROUND_CEILING if cfg.get('core_minimum_pct') is not None else ROUND_FLOOR))
                        limit_value=role_room=entry*core_shares
                    else:
                        cap=cfg.get('single_stock_hard_cap_pct')
                        limit_value=max(Decimal(0),allocation_total*num(cap)/100-before_value) if cap is not None else entry_cash
                        if growth:
                            limit_value=min(limit_value,max(Decimal(0),allocation_total*num(p['reviewed_allocation']['target_position_pct'])/100-before_value))
                        role_room=allocation_total*num(cfg['research_risk_limits']['active_stock_hard_cap_pct'])/100-active_value
                        core_gap=max(Decimal(0),allocation_total*num(cfg.get('core_minimum_pct',0))/100-core_value)
                        if core_gap:
                            from portfolio_construction import remaining_core_floor_cost
                            core_prices = [float(num(q.get('last_price', 0)))
                                           for q in read_csv(root/'03_source_data/equity_research/market_data_snapshot.csv')
                                           if q.get('ticker') in approved_core and q.get('data_quality_label') == 'ok'
                                           and q.get('market_session_date') == expected and q.get('data_source') and q.get('data_timestamp')
                                           and num(q.get('last_price', 0)) > 0]
                            if core_prices:
                                core_gap=num(remaining_core_floor_cost(account_total=float(allocation_total),
                                    current_core_value=float(core_value), core_minimum_pct=float(cfg.get('core_minimum_pct',0)),
                                    core_unit_prices=core_prices))
                            elif growth:
                                raise ValueError('core_floor_price_unverified')
                        role_room=min(role_room,max(Decimal(0),entry_cash-core_gap))
                    per_loss=entry if core else entry-num(draft['stop_price'])
                    if per_loss<=0:raise ValueError('price_invalidation_invalid')
                    ceilings=[qty,int((entry_cash/entry).to_integral_value(rounding=ROUND_FLOOR)),int((max(Decimal(0),min(limit_value,role_room))/entry).to_integral_value(rounding=ROUND_FLOOR))]
                    if not core and not growth:ceilings.extend([int((risk_remaining/per_loss).to_integral_value(rounding=ROUND_FLOOR)),int((num(draft['risk_limit_usd'])/per_loss).to_integral_value(rounding=ROUND_FLOOR))])
                    if linked:
                        valid_end = min(valid_end, stamp(follow_up['proposal']['expires_at']))
                        if valid_end <= max(current, starts_at):
                            raise ValueError('replacement_expired')
                        ceilings.extend([follow_up['maximum_shares'],
                            replacement_followup.affordable_shares(follow_up, max(Decimal(0), entry_cash-core_gap), entry)])
                    qty=max(0,min(ceilings))
                    if linked:
                        qty = replacement_followup.confirm_size(follow_up, cases, p, qty, entry)
                        issues.extend(follow_up['blockers'])
                    if qty==0:
                        if not linked and entry_cash < entry <= entry_cash + sale_budget:
                            issues.append('linked_sale_proceeds_held_for_review')
                        issues.append('cash_concentration_or_risk_budget_below_one_share')
                        numeric_reasons.append(f'0 shares: limit ${entry:.2f}; uncommitted cash ${entry_cash:.2f}; name/role headroom ${max(Decimal(0),min(limit_value,role_room)):.2f}; whole-share ceilings {ceilings} (canonical, cash, concentration'+(', combined risk, per-trade risk' if not core and not growth else '')+').')
                        if not core and not growth:numeric_reasons.append(f'Planned loss per share ${per_loss:.2f}; remaining combined risk ${risk_remaining:.2f}; per-trade budget ${num(draft["risk_limit_usd"]):.2f}.')
                    else:
                        amount=entry*qty; loss=per_loss*qty
                        window={'session':session,'starts_at':starts_at.isoformat(),'ends_at':valid_end.isoformat()}
                        proposed=dict(side='buy',entry_order_type='LIMIT',entry_limit=money(entry),entry_window=window,time_in_force='DAY',
                          invalidation_price=None if core else draft['stop_price'],planned_loss_per_share=money(per_loss),planned_total_loss=money(loss),
                          planned_account_risk_pct=round(float(loss/total*100),4),risk_model='unlevered_principal_exposure_no_price_stop' if core else ('reviewed_thesis_invalidation' if growth else 'observed_price_invalidation'),
                          initial_reassessment_price=None if core else draft['target_price'],
                          reassessment_rule=p.get('purpose',{}).get('exit_rule','') if core or growth else 'Review at the observed target; exit/reassess no later than '+draft['time_exit_session']+' close. No purpose conversion.',
                          invalidation_rule=p.get('purpose',{}).get('invalidation','Core case/material fund evidence or allocation policy failure requires reassessment; no tactical price stop is prescribed.') if core else draft['invalidation_rule'],
                          portfolio_weight_before=round(float(before_value/allocation_total*100),4),portfolio_weight_after=round(float((before_value+amount)/allocation_total*100),4),
                          cash_before=money(entry_cash),estimated_cash_after=money(entry_cash-amount),account_value=money(total),
                          cancel_conditions=['Skip if current holdings, complete order inventory or execution funds differ from the recorded inputs.',
                          'Skip if the current executable quote or estimated all-in cost exceeds the limit/budget; no chasing.',
                          'Skip on material adverse evidence or any failed strategy/data/risk gate.',
                          'Do not use after '+valid_end.isoformat()+'; DAY expiry never renews this draft.',
                          'Entry requires a live quote/spread/market-status check by the owner; no real-time evidence is claimed.'],
                          trigger_rule='Only while quote is at or below the limit and all dated core conditions hold.' if core else draft['entry_rule'],
                          cost_assumption='Commission and regulatory/execution costs not independently observed here; estimated notional excludes fees. Any positive cost must fit confirmed funds and risk budget.',
                          price_basis='Source-bound analyst entry, invalidation and reassessment judgments; not observed live levels.' if growth else 'Completed market publication; not a live quote.',automatic_action_allowed=False)
                        if household_call:
                            proposed["trigger_rule"] += " " + household_call["condition"]
                        row.update(decision='ACTIONABLE_ADD' if before_qty else 'ACTIONABLE_BUY',shares=qty,estimated_notional=money(amount),order_draft=proposed,
                                   strategy_source={'strategy_id':strategy['strategy_id'],'version':strategy['version'],'adapter':adapter,'authority':strategy['authority']},
                                   position_purpose={'role':'broad_core' if core else ('long_term_growth' if growth else 'tactical'),'strategy_horizon':'core_investment' if core else ('long_term_growth' if growth else 'multi_day_trend'),'time_exit_session':None if core or growth else draft['time_exit_session']},
                                   thesis_summary=p.get('reason') if core or growth else w.get('strongest_positive_evidence','Reviewed canonical company case and source-bound observed tactical plan.'),
                                   key_evidence=[str(w.get('strongest_positive_evidence') or 'Validated strategy-specific evidence'),str(w.get('strongest_negative_evidence') or 'Recorded counterevidence remains relevant')],
                                   reasons=['All existing eligibility gates passed; exact size is capped by shared cash, portfolio headroom and strategy risk.'])
                        if not linked:
                            cash_remaining-=amount
                        if core:core_value+=amount
                        else:
                            active_value+=amount
                            if not growth:risk_remaining-=loss
                except (KeyError,ValueError,TypeError,InvalidOperation) as exc:
                    issues.append(str(exc) if isinstance(exc, ValueError) and str(exc).startswith("household_") else "strategy_numeric_entry_or_risk_contract_invalid")
            if issues:
                missing=[c for c in issues if c not in CONDITION_FAILURES]
                row.update(decision='BLOCKED' if missing else 'NO_ACTION',shares=0,estimated_notional=0,order_draft=None,blockers=sorted(set(issues)) if missing else [],reasons=numeric_reasons or (['No complete admissible capital draft under the existing rules.'] if missing else ['Observed conditions do not permit a new position: '+', '.join(sorted(set(issues)))]))
        elif not h:
            observed=sorted(set(local+entry_codes)-set(global_codes)) or codes(opportunities.get(ticker,{}).get('blockers')) or (['maintained_company_research_incomplete'] if ticker in opportunities else ['not_in_canonical_eligible_set'])
            # A supported research opportunity still needs its investment case; never promote it here.
            missing=[c for c in observed if c not in CONDITION_FAILURES]
            view=decision.get('long_horizon_research',{}).get('candidate_views',{}).get(ticker,{})
            reason=('Recorded company review remains visible; current evidence/entry requirements: '+', '.join(observed)
                    if view.get('review_record') else
                    'Fund mandate/overlap review and an adopted allocation route are required; no company earnings exercise applies.'
                    if w.get('asset_role')=='etf_research_candidate' or opportunities.get(ticker,{}).get('instrument_kind')=='etf' else
                    'Research has not supplied a complete current investment case and entry contract.')
            row.update(decision='BLOCKED' if missing else 'NO_ACTION',blockers=sorted(set(global_codes+missing)) if missing else [],
                       reasons=observed if not missing else [reason])
        if ticker in projections:
            case = projections[ticker]
            row['research_case'] = case
            if row['decision'] in {'NO_ACTION', 'BLOCKED'} and case.get('review_status') == 'current':
                row['reasons'] = [case['conclusion'], *[r for r in row['reasons'] if not r.startswith('Recorded company review remains visible;')]]
        row['dependencies']=[classify(c,ticker=ticker) for c in row['blockers']]
        dependencies.extend(row['dependencies']);rows.append(row)
    result=dict(schema_version=SCHEMA,generated_at=current.isoformat(),market_data_timestamp=observed_session,
                action='EXACT_CONDITIONAL_DRAFTS' if any(r['decision'] in BUY for r in rows) else 'NO_NEW_POSITION',
                decisions=rows,global_blockers=global_codes,dependencies=dependencies,account_authority=authority,
                planning_cash=money(cash),mandatory_reserve=money(reserve),estimated_uncommitted_cash_after=money(cash_remaining),
                source_bindings=binding(root),automatic_action_allowed=False,broker_connected=False,order_placed=False,
                execution='Owner reads the complete conditional draft and manually enters any real order in Chase.')
    if 'observed_market_session' in decision.get('market_gate',{}):
        result['required_market_session']=expected
    if allocation:
        result["household_allocation"] = (dict(status="marked", market_session=expected,
            planning_total_usd=money(allocation_total), chase_marked_total_usd=money(total),
            moomoo_marked_net_usd=money(allocation["moomoo_total"]), external_assets_usd=money(allocation["external"]),
            core_before_usd=money(starting_core), stocks_before_usd=money(starting_stocks),
            core_after_buys_usd=money(core_value), stocks_after_buys_usd=money(active_value))
            if allocation["status"] == "marked" else allocation)
    replacement_followup.finalize(follow_up, rows)
    policy = dict(core_tickers=sorted(approved_core), core_minimum_pct=cfg['core_minimum_pct'],
                  stock_maximum_pct=cfg['research_risk_limits']['active_stock_hard_cap_pct'],
                  single_stock_hard_cap_pct=cfg.get('single_stock_hard_cap_pct'))
    result['portfolio_comparison'] = portfolio_comparison.compare(decision, result, current=current,
        cases=cases, policy=policy, secondary=secondary_positions, follow_up=follow_up, order_review=order_review)
    paired_research.attach(result['portfolio_comparison'], decision, root, current)
    result['content_sha256']=canonical_sha256(result)
    validate(result,current=current)
    return result


def validate(value: dict, *, current: datetime, root: Path | None=None) -> None:
    if value.get('schema_version')!=SCHEMA or value.get('content_sha256')!=canonical_sha256({k:v for k,v in value.items() if k!='content_sha256'}):raise ValueError('capital_decision_content_invalid')
    if value.get('automatic_action_allowed') is not False or value.get('broker_connected') is not False or value.get('order_placed') is not False:raise ValueError('capital_decision_execution_authority_invalid')
    if root is not None and value.get('source_bindings')!=binding(root):raise ValueError('capital_decision_inputs_changed_recompose_required')
    if root is not None and value.get('account_authority') != load_authority(root,current):raise ValueError('capital_decision_account_authority_invalid')
    comparison = value.get('portfolio_comparison')
    if comparison is not None:
        proposals = comparison['proposals']
        if (len(proposals) > 1 or comparison['automatic_action_allowed'] is not False
                or any(p['funded_buy_shares'] != 0 or p['automatic_action_allowed'] is not False
                       or p['proposal_id'] != canonical_sha256({k:v for k,v in p.items() if k != 'proposal_id'})
                       for p in proposals)):
            raise ValueError('replacement_proposal_invalid')
        if any(current >= stamp(p['expires_at']) for p in proposals):
            raise ValueError('replacement_proposal_expired')
        reserved = {p[k] for p in proposals for k in ('incumbent', 'challenger')}
        if any(r.get('order_draft') and r['ticker'] in reserved for r in value['decisions']):
            raise ValueError('replacement_overlaps_current_draft')
    for row in value.get('decisions',[]):
        if row.get('decision') not in OUTCOMES:raise ValueError('capital_decision_outcome_invalid')
        if type(row.get('shares')) is not int or row['shares'] < 0:raise ValueError('capital_decision_quantity_invalid')
        if row['decision'] not in BUY and not (row['decision'] in EXITS and row.get('order_draft')):
            if row.get('shares') or row.get('order_draft'):raise ValueError('nonactionable_capital_quantity')
            if not row.get('reasons'):raise ValueError('capital_decision_reason_missing')
            continue
        p=row['order_draft']
        if p.get('automatic_action_allowed') is not False or p.get('side') != ('buy' if row['decision'] in BUY else 'sell'):
            raise ValueError('capital_draft_execution_authority_invalid')
        if p.get('risk_model') not in {'observed_price_invalidation','reviewed_thesis_invalidation','unlevered_principal_exposure_no_price_stop','conditional_exit_stop','conditional_exit_limit_no_downside_protection'}:raise ValueError('capital_draft_risk_model_invalid')
        required={'entry_order_type','entry_limit','entry_window','time_in_force','invalidation_price','planned_loss_per_share','planned_total_loss','planned_account_risk_pct','initial_reassessment_price','reassessment_rule','portfolio_weight_before','portfolio_weight_after','cash_before','estimated_cash_after','cancel_conditions','risk_model','account_value','trigger_rule'}
        if not required.issubset(p) or row.get('blockers') or not row.get('strategy_source') or not row.get('thesis_summary') or not row.get('key_evidence') or not p['cancel_conditions'] or not p['reassessment_rule']:raise ValueError('capital_draft_required_fields_missing')
        if root is not None:
            source=row['strategy_source']; strategy, errors=select(root, source['adapter'])
            if errors or any(source.get(k) != strategy.get(k) for k in ('strategy_id','version','authority')):
                raise ValueError('capital_draft_strategy_admission_invalid')
        selling=p.get('side')=='sell'
        qty,entry,loss,total=(num(x) for x in (row['shares'],p['exit_price'] if selling else p['entry_limit'],p['planned_loss_per_share'],p['account_value']))
        if qty<=0 or qty!=qty.to_integral_value() or min(entry,total)<=0 or loss<0 or (not selling and loss==0) or p['time_in_force']!='DAY' or p['entry_order_type'] not in ({'LIMIT','MARKETABLE_LIMIT','STOP'} if selling else {'LIMIT'}):raise ValueError('capital_draft_numeric_invalid')
        if money(qty*entry)!=row['estimated_notional'] or money(qty*loss)!=p['planned_total_loss'] or money(num(p['cash_before'])+qty*entry*(1 if selling else -1))!=p['estimated_cash_after'] or num(p['estimated_cash_after'])<0:raise ValueError('capital_draft_arithmetic_invalid')
        if abs(num(p['planned_account_risk_pct'])-num(p['planned_total_loss'])/total*100)>Decimal('0.0001'):raise ValueError('capital_draft_risk_invalid')
        if p['risk_model'] in {'observed_price_invalidation','reviewed_thesis_invalidation'} and (not 0<num(p['invalidation_price'])<entry<num(p['initial_reassessment_price']) or money(entry-num(p['invalidation_price']))!=money(loss)):raise ValueError('capital_draft_invalidation_invalid')
        if p['risk_model']=='unlevered_principal_exposure_no_price_stop' and (p['invalidation_price'] is not None or entry!=loss):raise ValueError('core_risk_model_invalid')
        end=datetime.fromisoformat(p['entry_window']['ends_at']);start=datetime.fromisoformat(p['entry_window']['starts_at'])
        if end.tzinfo is None or start.tzinfo is None or end<=start or current>=end:raise ValueError('capital_draft_expired')


def publish(root: Path, value: dict) -> None:
    from decision_publication import CAPITAL, publish_projection
    publish_projection(root, CAPITAL, value)
