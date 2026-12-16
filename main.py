#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Array Sentinel: read-only Linux MD RAID diagnostics."""
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

VERSION = '1.0.0'


def read(path):
    try:
        return Path(path).read_text().strip()
    except OSError:
        return None


def number(value):
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def command(args, timeout=5):
    if not shutil.which(args[0]):
        return {'error': f'{args[0]} not installed'}
    try:
        result = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
        return {'output': result.stdout, 'error': result.stderr.strip() or None,
                'returncode': result.returncode}
    except (OSError, subprocess.TimeoutExpired) as exc:
        return {'error': str(exc)}


def parse_mdstat(text):
    arrays = {}
    current = None
    for line in (text or '').splitlines():
        match = re.match(r'^(md\S+)\s*:\s*(.*)', line)
        if match:
            current = match[1]
            arrays[current] = {'header': match[2], 'lines': []}
        elif current and line.startswith((' ', '\t')):
            arrays[current]['lines'].append(line.strip())
        else:
            current = None
    return arrays


def inspect_array(name, record, root=Path('/sys/block')):
    base = root / name
    md = base / 'md'
    fields = ('level', 'array_state', 'raid_disks', 'degraded', 'metadata_version',
              'chunk_size', 'layout', 'sync_action', 'sync_completed', 'sync_speed',
              'mismatch_cnt', 'consistency_policy', 'reshape_position')
    data = {field: read(md / field) for field in fields}
    data['name'] = name
    data['size_bytes'] = None
    sectors = number(read(base / 'size'))
    if sectors is not None:
        data['size_bytes'] = sectors * 512
    data['mdstat'] = record
    data['members'] = []
    for member in sorted(md.glob('dev-*')):
        data['members'].append({'name': member.name[4:],
                                'state': read(member / 'state'),
                                'slot': read(member / 'slot'),
                                'errors': number(read(member / 'errors'))})
    raw = ' '.join(record.get('lines', []))
    counts = re.search(r'\[(\d+)/(\d+)\]', raw)
    if data['degraded'] is None and counts:
        data['degraded'] = str(int(counts[1]) - int(counts[2]))
    pattern = re.search(r'\[([U_]+)\]', raw)
    data['member_pattern'] = pattern[1] if pattern else None
    completed = re.match(r'(\d+)\s*/\s*(\d+)', data['sync_completed'] or '')
    data['progress'] = None
    if completed and int(completed[2]):
        data['progress'] = round(100 * int(completed[1]) / int(completed[2]), 2)
    else:
        progress = re.search(r'(?:recovery|resync|reshape|check|repair)\s*=\s*([\d.]+)%', raw)
        if progress:
            data['progress'] = float(progress[1])
    data['health'], data['findings'] = assess(data)
    return data


def assess(array):
    findings = []
    state = array.get('array_state')
    degraded = number(array.get('degraded'))
    action = array.get('sync_action')
    if state in ('inactive', 'clear', 'suspended') or array.get('mdstat', {}).get('header', '').startswith('inactive'):
        return 'INACTIVE', ['Array is not active']
    if degraded is not None and degraded > 0:
        findings.append(f'{degraded} missing or failed RAID slot(s)')
    for member in array.get('members', []):
        if 'faulty' in (member.get('state') or '').split(','):
            findings.append(f"Faulty member: {member['name']}")
    if findings:
        return 'DEGRADED', findings
    if action and action not in ('idle', 'frozen'):
        return 'SYNCING', [f'Synchronization action: {action}']
    if action == 'frozen':
        return 'WARNING', ['Synchronization is frozen']
    if number(array.get('mismatch_cnt')) not in (None, 0):
        return 'WARNING', ['Nonzero mismatch counter; investigate in context of last check']
    if state in ('clean', 'active', 'active-idle', 'readonly', 'read-auto', 'write-pending') and (degraded == 0 or array.get('level') in ('raid0', 'linear')):
        return 'OPTIMAL', []
    return 'UNKNOWN', ['Insufficient evidence to establish array health']


def collect():
    mdstat = read('/proc/mdstat')
    records = parse_mdstat(mdstat)
    names = set(records)
    names.update(p.parent.name for p in Path('/sys/block').glob('md*/md'))
    return {'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat(),
            'demo': False, 'mdstat_available': mdstat is not None,
            'arrays': [inspect_array(n, records.get(n, {})) for n in sorted(names)]}


def demo():
    arrays = []
    for name, level, disks, missing, size in [('md0','raid1',2,0,512), ('md1','raid5',3,1,2048), ('md2','raid10',4,0,4096)]:
        a = {'name': name, 'level': level, 'raid_disks': str(disks), 'degraded': str(missing),
             'size_bytes': size * 1024**3, 'array_state': 'active', 'sync_action': 'recover' if missing else 'idle',
             'progress': 68.4 if missing else None, 'member_pattern': 'U'*(disks-missing)+'_'*missing,
             'members': [{'name': f'demo-{name}-{i}', 'state': 'in_sync', 'slot': str(i), 'errors': 0} for i in range(disks-missing)]}
        a['health'], a['findings'] = assess(a)
        arrays.append(a)
    return {'demo': True, 'arrays': arrays, 'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()}


def human_size(value):
    if value is None:
        return 'unknown'
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB', 'PiB'):
        if value < 1024 or unit == 'PiB':
            return f'{value:.1f} {unit}'
        value /= 1024


def render(data, args):
    color = sys.stdout.isatty() and not args.no_color and not args.report and 'NO_COLOR' not in os.environ
    def paint(text, code):
        return f'\033[{code}m{text}\033[0m' if color else text
    arrays = data['arrays']
    print(paint(f'ARRAY SENTINEL  {VERSION}', '1;36'))
    print(f"Read-only Linux RAID diagnostics | {data['timestamp']}")
    if data['demo']:
        print('DEMO — synthetic data, not host measurements')
    print('─' * min(76, shutil.get_terminal_size().columns))
    print(f"Arrays: {len(arrays)}  Optimal: {sum(a['health']=='OPTIMAL' for a in arrays)}  Other: {sum(a['health']!='OPTIMAL' for a in arrays)}")
    if not arrays:
        print('No Linux MD arrays detected. Hardware RAID may not be visible here.')
        if not data.get('mdstat_available'):
            print('/proc/mdstat unavailable; discovery may be incomplete.')
    for a in arrays:
        status = paint(a['health'], '32' if a['health']=='OPTIMAL' else '33')
        print(f"\n/dev/{a['name']}  {a.get('level') or '?'}  {human_size(a.get('size_bytes'))}  {status}")
        print(f"  State: {a.get('array_state') or '?'}  Members: [{a.get('member_pattern') or '?'}]  Action: {a.get('sync_action') or '?'}")
        if a.get('progress') is not None:
            p = max(0, min(100, a['progress']))
            print(f"  [{'#'*int(p/5)}{'-'*(20-int(p/5))}] {p:.1f}%")
        for finding in a['findings']:
            print('  !', finding)
        if args.members or args.detail or args.report:
            for m in a['members']:
                print(f"  {m['name']:20} slot={m['slot']} state={m['state']} errors={m['errors']}")
        if args.detail or args.report:
            for key in ('metadata_version','chunk_size','layout','mismatch_cnt','consistency_policy','sync_speed'):
                print(f'  {key}: {a.get(key)}')
            if 'mdadm' in a:
                print(a['mdadm'].get('output') or a['mdadm'].get('error'))
    for key in ('topology', 'events'):
        if key in data:
            print(f'\n{key.upper()}\n{data[key].get("output") or data[key].get("error") or "No matching entries"}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', action='version', version=VERSION)
    for flag in ('watch','members','topology','events','json','report','demo','no-color'):
        parser.add_argument('--'+flag, action='store_true')
    parser.add_argument('--detail', metavar='MD_DEVICE')
    parser.add_argument('--interval', type=float, default=3)
    args = parser.parse_args()
    if not 0.5 <= args.interval <= 3600:
        parser.error('interval must be between 0.5 and 3600 seconds')
    if args.watch and (args.json or args.report):
        parser.error('watch cannot be combined with json or report')
    try:
        while True:
            data = demo() if args.demo else collect()
            if args.detail:
                name = Path(args.detail).name
                data['arrays'] = [a for a in data['arrays'] if a['name']==name]
                if not data['arrays']:
                    print(f'Array not found: {name}', file=sys.stderr)
                    return 2
                if not args.demo:
                    data['arrays'][0]['mdadm'] = command(['mdadm','--detail','/dev/'+name])
            if args.topology:
                data['topology'] = {'output':'Unavailable in demo mode'} if args.demo else command(['lsblk','-o','NAME,TYPE,SIZE,FSTYPE,PKNAME,MOUNTPOINT'])
            if args.events:
                result = {'output':'Unavailable in demo mode'} if args.demo else command(['journalctl','-k','-b','--no-pager','-n','2000'], 8)
                if not args.demo and 'output' in result:
                    result['output'] = '\n'.join(l for l in result['output'].splitlines() if re.search(r'\b(?:md\d+|mdraid|raid[0156]|raid10|md:)\b', l, re.I))
                data['events'] = result
            if args.watch and sys.stdout.isatty():
                print('\033[2J\033[H', end='')
            if args.json:
                print(json.dumps(data, indent=2))
            else:
                render(data,args)
            if not args.watch:
                return 0
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0


if __name__ == '__main__':
    sys.exit(main())
