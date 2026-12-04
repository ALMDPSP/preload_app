"""One-time, additive store quantities from PDV_Lojas.xlsx; never alter cutovers."""
import json
import re
from pathlib import Path

QUANTITIES=json.loads(Path(__file__).with_name('store_pdv_quantities.json').read_text())
DEFAULT=['01','02','03','04','05']

def reference_count(code):
    match=re.fullmatch(r'(?:VD|L)?0*([1-9][0-9]*)',str(code).strip(),re.I)
    return QUANTITIES.get(str(int(match.group(1)))) if match else None

def seed_branch(c,branch):
    count=reference_count(branch['code'])
    if count is None or count==5:return False
    old=c.execute('SELECT * FROM ct_branch_pdv_plan WHERE branch_id=%s',(branch['id'],)).fetchone()
    if old and json.loads(old['pdvs'])!=DEFAULT:return False
    # Even unfinished executions and inventory entries are protected.
    if c.execute('SELECT cutover_id FROM ct_cutover_branch WHERE branch_id=%s LIMIT 1',(branch['id'],)).fetchone():return False
    if c.execute('SELECT pdv FROM ct_rollout_inventory WHERE branch_id=%s LIMIT 1',(branch['id'],)).fetchone():return False
    # Preserve planned assignments, schedules and issues too.
    for table in ('ct_pdv_assignments','ct_rollout_schedule','ct_rollout_issues'):
        if c.execute('SELECT branch_id FROM '+table+' WHERE branch_id=%s LIMIT 1',(branch['id'],)).fetchone():return False
    numbers=json.dumps([str(n).zfill(2) for n in range(1,count+1)])
    if old:c.execute('UPDATE ct_branch_pdv_plan SET pdvs=%s,version=version+1 WHERE branch_id=%s',(numbers,branch['id']))
    else:c.execute('INSERT INTO ct_branch_pdv_plan (branch_id,pdvs,version) VALUES (%s,%s,1)',(branch['id'],numbers))
    return True

def seed_created_branches(c,branches):
    rows=[]
    for branch in branches:
        count=reference_count(branch['code'])
        if count is not None and count!=5:
            rows.append((branch['id'],json.dumps([str(n).zfill(2) for n in range(1,count+1)])))
    if rows:c.executemany('INSERT INTO ct_branch_pdv_plan (branch_id,pdvs,version) VALUES (%s,%s,1) ON CONFLICT(branch_id) DO NOTHING',rows)

def migrate_quantities(c,postgres=False):
    if postgres:c.execute('SELECT pg_advisory_xact_lock(724935108)')
    c.execute('CREATE TABLE IF NOT EXISTS ct_reference_migrations (id TEXT PRIMARY KEY)')
    key='pdv-lojas-2026-12-v1'
    if c.execute('SELECT id FROM ct_reference_migrations WHERE id=%s',(key,)).fetchone():return 0
    plans={r['branch_id']:dict(r) for r in c.execute('SELECT * FROM ct_branch_pdv_plan').fetchall()}
    protected=set()
    for table in ('ct_cutover_branch','ct_rollout_inventory','ct_pdv_assignments','ct_rollout_schedule','ct_rollout_issues'):
        protected.update(r['branch_id'] for r in c.execute('SELECT DISTINCT branch_id FROM '+table).fetchall())
    inserts=[];updates=[]
    for branch in c.execute('SELECT id,code FROM ct_branches').fetchall():
        count=reference_count(branch['code']);old=plans.get(branch['id'])
        if count is None or count==5 or branch['id'] in protected:continue
        if old and json.loads(old['pdvs'])!=DEFAULT:continue
        numbers=json.dumps([str(n).zfill(2) for n in range(1,count+1)])
        if old:updates.append((numbers,branch['id']))
        else:inserts.append((branch['id'],numbers))
    if inserts:c.executemany('INSERT INTO ct_branch_pdv_plan (branch_id,pdvs,version) VALUES (%s,%s,1)',inserts)
    if updates:c.executemany('UPDATE ct_branch_pdv_plan SET pdvs=%s,version=version+1 WHERE branch_id=%s',updates)
    c.execute('INSERT INTO ct_reference_migrations (id) VALUES (%s) ON CONFLICT(id) DO NOTHING',(key,))
    return len(inserts)+len(updates)
