"""What a fix round changed, for the checker's re-check (skill: Speed rules, "Small rounds").
  python3 delta.py <old items.json> <new items.json> [<old connections.json> <new connections.json>] [--quiet]
Prints JSON: items added/removed/changed (id, tag, source_tile), pipes/signals/tees changed by id, and the
sorted tile list. The Lead passes this to the checker; the checker opens only these tiles and re-runs the
automated checks. Exit 0 = compared (also when nothing changed), 1 = bad input.
"""
import json, sys


def load(p):
    d = json.load(open(p))
    return d['items'] if isinstance(d, dict) and 'items' in d else d


def diff(old, new, key):
    o = {x[key]: x for x in old}; n = {x[key]: x for x in new}
    return (sorted(n.keys() - o.keys()), sorted(o.keys() - n.keys()),
            sorted(k for k in n.keys() & o.keys() if json.dumps(o[k], sort_keys=True) != json.dumps(n[k], sort_keys=True)))


def delta(oi, ni, oc=None, nc=None):
    add, rem, chg = diff(oi, ni, 'id')
    byid = {x['id']: x for x in oi + ni}
    pick = lambda ids: [dict(id=i, tag=byid[i].get('tag', ''), source_tile=byid[i].get('source_tile', '')) for i in ids]
    R = dict(items_added=pick(add), items_removed=pick(rem), items_changed=pick(chg))
    if oc is not None:
        for name, key in (('pipes', 'line_id'), ('signals', 'id'), ('tees', 'tee_id')):
            a, r, c = diff(oc.get(name, []), nc.get(name, []), key)
            R[f'{name}_changed'] = sorted(a + r + c)
    R['tiles'] = sorted({x['source_tile'] for k in ('items_added', 'items_removed', 'items_changed') for x in R[k] if x['source_tile']})
    return R


def _selfcheck():
    o = [dict(id='a', tag='PI 1', source_tile='t1'), dict(id='b', tag='', source_tile='t2')]
    n = [dict(id='a', tag='PI 2', source_tile='t1'), dict(id='c', tag='', source_tile='t3')]
    R = delta(o, n, dict(pipes=[dict(line_id='L1', nodes=[1])]), dict(pipes=[dict(line_id='L1', nodes=[1, 2])]))
    assert [x['id'] for x in R['items_changed']] == ['a'] and [x['id'] for x in R['items_added']] == ['c']
    assert [x['id'] for x in R['items_removed']] == ['b'] and R['pipes_changed'] == ['L1'] and R['tiles'] == ['t1', 't2', 't3']
    assert delta(o, o)['tiles'] == []


if __name__ == '__main__':
    a = [x for x in sys.argv[1:] if x != '--quiet']
    if a[:1] == ['--selfcheck']:
        _selfcheck(); '--quiet' in sys.argv or print('selfcheck OK'); sys.exit(0)
    if len(a) not in (2, 4): print(__doc__); sys.exit(1)
    oc, nc = (json.load(open(a[2])), json.load(open(a[3]))) if len(a) == 4 else (None, None)
    R = delta(load(a[0]), load(a[1]), oc, nc)
    print(json.dumps(R if '--quiet' not in sys.argv else {k: len(v) for k, v in R.items()}, ensure_ascii=False, indent=1))
