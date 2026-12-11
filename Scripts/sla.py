"""T01: оценка последних двух минут ступени и подготовка профиля T02."""
import argparse
import json
import math
from pathlib import Path
import re
import socket
import time

from monitoring.intensity import CsvTail, Metrics, load_properties, load_schedules

LIMITS = {'UC01': 2000, 'UC02': 3000, 'UC03': 5000}


def stages(schedules):
    result = []
    for index, (begin, end, first, last) in enumerate(schedules['UC01']):
        if first <= 0 or not math.isclose(first, last):
            continue
        rates = {}
        for uc, segments in schedules.items():
            b, e, f, l = segments[index]
            if (b, e) != (begin, end) or not math.isclose(f, l) or f <= 0:
                raise ValueError('T01 schedules must have matching constant stages')
            rates[uc] = f
        if end-begin < 120:
            raise ValueError('T01 stage must last at least 120 seconds')
        result.append((begin, end, rates))
    if not result:
        raise ValueError('No constant T01 stages found')
    return result


def assess(metrics, end):
    checks = {}
    for uc, limit in LIMITS.items():
        events = [e for e in metrics.business[uc] if end-120 <= e['time'] < end]
        values = sorted(e['elapsed'] for e in events)
        errors = sum(not e['success'] for e in events)
        p95 = values[math.ceil(len(values)*0.95)-1] if values else None
        ratio = errors/len(events) if events else None
        checks[uc] = dict(count=len(events), errors=errors, errorRatio=ratio,
                          p95Ms=p95, passed=bool(events) and p95 <= limit and ratio <= 0.01)
    return checks


def next_profile(template, target, rate, host=None):
    properties = load_properties(template)
    if host:
        properties['host'] = host
    for uc, weight in [('UC01', 0.7), ('UC02', 0.2), ('UC03', 0.1)]:
        value = format(rate*weight, '.10g')
        properties[uc+'.schedule'] = re.sub(r'rate\([^)]+\)', f'rate({value}/min)', properties[uc+'.schedule'])
    target.write_text('\n'.join(f'{key}={value}' for key, value in properties.items())+'\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--next-profile', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--stop-port', type=int, required=True)
    args = parser.parse_args()
    schedules = load_schedules(args.profile)
    levels = stages(schedules)
    metrics = Metrics(schedules, set(), set())
    results = CsvTail(args.out/'results.csv', header=True)
    state = dict(status='searching', passedRate=0, stabilityRate=0, stages=[])
    log, next_stage, stop_sent = None, 0, False

    def save():
        state['stabilityRate'] = round(state['passedRate']*0.7, 8)
        temporary = args.out/'sla.tmp'
        temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(args.out/'sla.json')

    save()
    try:
        while True:
            if log is None and (args.out/'jmeter.log').exists():
                log = (args.out/'jmeter.log').open(encoding='utf-8-sig', errors='replace')
            if log:
                while line := log.readline():
                    metrics.log_line(line)
            for row in results.read():
                metrics.result(row)
            # Ручная остановка не должна запускать следующий тест.
            if not metrics.accepting and not stop_sent:
                state['status'] = 'cancelled'
            if metrics.started is not None and state['status'] == 'searching':
                while next_stage < len(levels):
                    begin, end, rates = levels[next_stage]
                    # Один цикл на дописывание CSV после границы ступени.
                    if time.time() < metrics.started+end+1:
                        break
                    checks = assess(metrics, metrics.started+end)
                    rate = round(sum(rates.values()), 8)
                    verdict = 'invalid' if any(c['count'] == 0 for c in checks.values()) else (
                        'passed' if all(c['passed'] for c in checks.values()) else 'failed')
                    state['stages'].append(dict(rate=rate, windowStart=metrics.started+end-120,
                                                windowEnd=metrics.started+end, status=verdict, checks=checks))
                    print(f'{rate:g} operations/min: {verdict}; {json.dumps(checks)}', flush=True)
                    next_stage += 1
                    if verdict != 'passed':
                        state['status'] = verdict
                        break
                    state['passedRate'] = rate
                    if next_stage == len(levels):
                        state['status'] = 'complete'
                    save()
            if state['status'] in ('failed', 'invalid') and not stop_sent:
                save()
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
                    client.sendto(b'Shutdown', ('127.0.0.1', args.stop_port))
                stop_sent = True
                print('T01: requested graceful JMeter shutdown', flush=True)
            if metrics.ended:
                break
            time.sleep(0.5)
        if state['status'] == 'searching':
            state['status'] = 'cancelled'
        if state['status'] in ('failed', 'complete') and state['passedRate'] > 0:
            next_profile(args.next_profile, args.out/'T02.properties', state['passedRate']*0.7,
                         load_properties(args.profile).get('host'))
        save()
    except Exception as error:
        state.update(status='error', message=str(error))
        save()
        raise
    finally:
        if log:
            log.close()


if __name__ == '__main__':
    main()
