"""Метрики JMeter для дашборда Results/Grafana."""
import argparse
from collections import Counter, defaultdict, deque
import csv
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
from pathlib import Path
import re
import threading
import time
import xml.etree.ElementTree as ET


def load_properties(path):
    properties, pending = {}, ''
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        line = line.strip()
        if not pending and (not line or line.startswith(('#', '!'))):
            continue
        pending += line[:-1] if line.endswith('\\') else line
        if line.endswith('\\'):
            continue
        key, value = pending.split('=', 1)
        properties[key.strip()] = value.strip()
        pending = ''
    return properties


def load_schedules(path):
    properties = load_properties(path)
    schedules = {}
    for uc in ('UC01', 'UC02', 'UC03'):
        tokens = re.findall(r'(rate|random_arrivals|even_arrivals|pause)\(([^)]+)\)', properties[uc+'.schedule'])
        segments, elapsed, rate = [], 0.0, 0.0
        for i, (command, value) in enumerate(tokens):
            if command == 'rate':
                number, unit = value.split('/') if '/' in value else (value, 'min')
                rate = float(number) * {'sec': 60, 'min': 1, 'hour': 1/60}[unit]
                continue
            number, unit = value.split()
            seconds = float(number) * {'sec': 1, 'min': 60, 'hour': 3600}[unit]
            end_rate = rate
            if command == 'pause':
                start_rate = end_rate = 0.0
            else:
                start_rate = rate
                if i+1 < len(tokens) and tokens[i+1][0] == 'rate':
                    number, unit = tokens[i+1][1].split('/')
                    end_rate = float(number) * {'sec': 60, 'min': 1, 'hour': 1/60}[unit]
            segments.append((elapsed, elapsed+seconds, start_rate, end_rate))
            elapsed += seconds
        schedules[uc] = segments
    return schedules


def http_operations(plan):
    return {sampler.get('testname') for sampler in ET.parse(plan).iter('HTTPSamplerProxy')}


class CsvTail:
    def __init__(self, path, header=False):
        self.path, self.header, self.stream, self.columns = path, header, None, None

    def read(self):
        if self.stream is None:
            if not self.path.exists():
                return []
            self.stream = self.path.open(encoding='utf-8-sig', newline='')
        rows = []
        while True:
            position, lines = self.stream.tell(), []
            def source():
                while line := self.stream.readline():
                    lines.append(line)
                    yield line
            try:
                row = next(csv.reader(source(), strict=True))
            except (StopIteration, csv.Error, UnicodeDecodeError):
                self.stream.seek(position)
                break
            if not lines[-1].endswith('\n'):
                self.stream.seek(position)
                break
            if self.header and self.columns is None:
                self.columns = row
            else:
                if self.header and len(row) != len(self.columns):
                    raise ValueError(f'Invalid CSV record in {self.path.name}')
                rows.append(dict(zip(self.columns, row)) if self.header else row)
        return rows


class Metrics:
    def __init__(self, schedules, operations, accounts):
        self.schedules, self.operations, self.accounts = schedules, operations, accounts
        self.lock = threading.RLock()
        self.started, self.ended, self.accepting = None, False, True
        self.arrivals = {uc: deque() for uc in schedules}
        self.business = {uc: deque() for uc in schedules}
        self.http = {name: deque() for name in sorted(operations)}
        self.starts, self.finishes = Counter(), Counter()
        self.done, self.failed_events, self.request_time = set(), {}, defaultdict(float)
        self.active_accounts = {}
        self.accounts_tracked = False

    def arrival(self, row):
        timestamp, uc = row[:2]
        if uc in self.arrivals:
            self.arrivals[uc].append(int(timestamp)/1000)
            self.starts[uc] += 1
            if len(row) == 4:
                self.accounts_tracked = True
                account, thread = row[2:]
                if account and thread not in self.done:
                    self.active_accounts[thread] = account

    def finish(self, uc, thread, completed, elapsed, successful, provisional=False):
        if thread in self.done:
            if not provisional and thread in self.failed_events:
                self.failed_events.pop(thread)['elapsed'] = elapsed
            return
        event = {'time': completed, 'elapsed': elapsed, 'success': successful}
        self.business[uc].append(event)
        self.done.add(thread)
        self.finishes[uc] += 1
        self.active_accounts.pop(thread, None)
        self.request_time.pop(thread, None)
        if provisional:
            self.failed_events[thread] = event

    def result(self, row):
        thread, label = row['threadName'], row['label']
        match = re.match(r'_?(UC0[123])_', thread)
        if not match:
            return
        uc = match.group(1)
        elapsed = float(row['elapsed'])
        completed = (float(row['timeStamp'])+elapsed+float(row.get('IdleTime') or 0))/1000
        successful = row['success'].lower() == 'true'
        if label == {'UC01':'_UC01_ПросмотрТоваров', 'UC02':'_UC02_РаботаСКорзиной', 'UC03':'_UC03_Покупка'}[uc]:
            self.finish(uc, thread, completed, elapsed, successful)
            return
        if label in self.operations:
            self.http[label].append({'time': completed, 'elapsed': elapsed})
            self.request_time[thread] += elapsed
        if not successful:
            # Stop Thread can end an iteration before its root transaction is written.
            self.finish(uc, thread, completed, self.request_time.get(thread, elapsed), False, provisional=True)

    def log_line(self, line):
        if 'StandardJMeterEngine: Running the test!' in line:
            self.started = datetime.strptime(line[:23], '%Y-%m-%d %H:%M:%S,%f').timestamp()
        if 'Gracefully stopping the threads' in line or 'Interrupting the threads' in line:
            self.accepting = False
        if 'Notifying test listeners of end of test' in line:
            self.ended = True

    def render(self, now=None):
        now = time.time() if now is None else now
        lines, types = [], set()
        def emit(name, value, labels=None, kind='gauge'):
            if name not in types:
                lines.append('# HELP '+name+' '+name.replace('_', ' '))
                lines.append(f'# TYPE {name} {kind}')
                types.add(name)
            suffix = '{'+','.join(k+'='+json.dumps(str(v), ensure_ascii=False) for k,v in labels.items())+'}' if labels else ''
            lines.append(f'{name}{suffix} {value}')
        def recent(window):
            while window and window[0]['time'] < now-60:
                window.popleft()
            return list(window)
        def p95(name, events, labels):
            values = sorted(x['elapsed'] for x in events)
            if values:
                emit(name, values[max(0, math.ceil(len(values)*0.95)-1)], labels)
        with self.lock:
            total_plan = 0.0
            for uc, segments in self.schedules.items():
                plan = 0.0
                if self.started is not None and self.accepting and not self.ended:
                    elapsed = now-self.started
                    for begin,end,first,last in segments:
                        if begin <= elapsed < end:
                            plan = first+(last-first)*(elapsed-begin)/(end-begin)
                            break
                total_plan += plan
                labels = {'uc':uc}
                while self.arrivals[uc] and self.arrivals[uc][0] < now-60:
                    self.arrivals[uc].popleft()
                events = recent(self.business[uc])
                emit('aos_started_ops_per_minute', len(self.arrivals[uc]), labels)
                emit('aos_completed_ops_total', self.finishes[uc], labels, 'counter')
                emit('aos_business_error_ratio', sum(not x['success'] for x in events)/len(events) if events else 0, labels)
                p95('aos_business_duration_milliseconds', events, dict(labels, quantile='p95'))
            emit('aos_target_ops_per_minute', total_plan)
            emit('aos_test_running', int(self.started is not None and not self.ended))
            unfinished = sum(max(0,self.starts[uc]-self.finishes[uc]) for uc in self.schedules)
            emit('aos_generator_active', 0 if self.ended else unfinished)
            # CSV Data Set has no waiting queue. Free means an account not in a running iteration.
            if self.accounts_tracked or not sum(self.starts.values()):
                used = set() if self.ended else set(self.active_accounts.values())
                emit('aos_generator_freeAccounts', len(self.accounts-used))
            for operation, window in self.http.items():
                labels = {'operation':operation}
                events = recent(window)
                emit('aos_http_rps', len(events)/60, labels)
                p95('aos_http_p95_milliseconds', events, labels)
        return '\n'.join(lines)+'\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--profile', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--plan', type=Path, default=Path(__file__).resolve().parents[1]/'aos.jmx')
    parser.add_argument('--users', type=Path, default=Path(__file__).resolve().parents[1]/'data/users.csv')
    parser.add_argument('--port', type=int, default=9198)
    args = parser.parse_args()
    with args.users.open(encoding='utf-8-sig', newline='') as source:
        accounts = {row['login'] for row in csv.DictReader(source)}
    metrics = Metrics(load_schedules(args.profile), http_operations(args.plan), accounts)
    arrivals = CsvTail(args.out/'arrivals.csv')
    results = CsvTail(args.out/'results.csv', header=True)

    def collect():
        log = None
        while True:
            try:
                if log is None and (args.out/'jmeter.log').exists():
                    log = (args.out/'jmeter.log').open(encoding='utf-8-sig', errors='replace')
                with metrics.lock:
                    if log:
                        while line := log.readline():
                            metrics.log_line(line)
                    for row in arrivals.read():
                        metrics.arrival(row)
                    for row in results.read():
                        metrics.result(row)
            except Exception as error:
                print(f'Metric collection error: {error}', flush=True)
            time.sleep(0.5)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != '/metrics':
                self.send_error(404)
                return
            body = metrics.render().encode()
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain; version=0.0.4; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    threading.Thread(target=collect, daemon=True).start()
    server = ThreadingHTTPServer(('0.0.0.0', args.port), Handler)
    print(f'Intensity metrics: http://localhost:{args.port}/metrics', flush=True)
    server.serve_forever()


if __name__ == '__main__':
    main()
