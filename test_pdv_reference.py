import json
from pathlib import Path
from test_app import isolated,admin,headers,module,create
from test_dashboard import finish
import pdv_reference as ref

def enable(monkeypatch):
    monkeypatch.setattr(ref,'QUANTITIES',json.loads(Path(ref.__file__).with_name('store_pdv_quantities.json').read_text()))

def branch(client,code):
    r=client.post('/api/branches',headers=headers(client),json={'code':code,'name':'Loja '+code})
    assert r.status_code==201,r.json
    return r.json['id']

def test_quantities_and_fallback(isolated,monkeypatch):
    a=admin(isolated);enable(monkeypatch)
    assert len(ref.QUANTITIES)==1675
    for code,count in [('VD0004',4),('L0013',4),('VD8',5),('VD999999',5),('DELIVERY',5)]:
        id=branch(a,code)
        plan=a.get('/api/branches/'+id+'/pdv-plan').json
        assert len(plan['pdvs'])==count
        row=next(r for r in a.get('/api/branches').json if r['id']==id)
        assert row['pdv_count']==count and row['pdvs']==plan['pdvs']
    assert ref.reference_count('VD0004')==4
    assert ref.reference_count('OTHER4') is None

def test_migration_preserves_saved_data_and_custom_plans(isolated,monkeypatch):
    a=admin(isolated)
    run=create(a);finish(a,run);before=a.get('/api/cutovers/'+run).json;protected=before['branch_id']
    ordinary=branch(a,'VD4');custom=branch(a,'VD13');fallback=branch(a,'VD999999')
    url='/api/branches/'+custom+'/pdv-plan'
    assert a.put(url,headers=headers(a),json={'version':0,'pdvs':['101','102']}).status_code==200
    enable(monkeypatch)
    with module.db() as c:c.execute('DELETE FROM ct_reference_migrations')
    module.init_db()
    assert a.get('/api/branches/'+ordinary+'/pdv-plan').json['pdvs']==['01','02','03','04']
    assert a.get('/api/branches/'+protected+'/pdv-plan').json['pdvs']==ref.DEFAULT
    assert a.get(url).json['pdvs']==['101','102']
    assert a.get('/api/branches/'+fallback+'/pdv-plan').json['pdvs']==ref.DEFAULT
    assert a.get('/api/cutovers/'+run).json==before
    u='/api/branches/'+ordinary+'/pdv-plan';v=a.get(u).json['plan_version']
    assert a.put(u,headers=headers(a),json={'version':v,'pdvs':ref.DEFAULT}).status_code==200
    module.init_db();assert a.get(u).json['pdvs']==ref.DEFAULT

def test_real_numbers_and_complete_store(isolated,monkeypatch):
    a=admin(isolated);enable(monkeypatch);id=branch(a,'VD4')
    u='/api/branches/'+id+'/pdv-plan';v=a.get(u).json['plan_version']
    assert a.put(u,headers=headers(a),json={'version':v,'pdvs':['101','103','105','107']}).status_code==200
    for n in ['101','103','105']:
        r=a.post('/api/cutovers',headers=headers(a),json={'branch_id':id,'pdv':n});assert r.status_code==201,r.json;finish(a,r.json['id'])
    data=a.get('/api/dashboard').json
    assert data['totals']['expected']==4 and data['totals']['stores_ok']==0
    r=a.post('/api/cutovers',headers=headers(a),json={'branch_id':id,'pdv':'107'});finish(a,r.json['id'])
    assert a.get('/api/dashboard').json['totals']['stores_ok']==1
    assert a.get(u).json['pdvs']==['101','103','105','107']


def test_import_new_branches_uses_reference(isolated,monkeypatch):
    from test_branch_import import preview,confirm
    a=admin(isolated);enable(monkeypatch)
    p=preview(a,b'codigo;nome;cidade;uf;ativo\nVD4;Loja Quatro;Sao Paulo;SP;Ativa\nVD999999;Sem referencia;Sao Paulo;SP;Ativa\n')
    assert p.status_code==200,p.json
    r=confirm(a,p.json['import_id']);assert r.status_code==200,r.json
    rows={b['code']:b for b in a.get('/api/branches').json}
    assert rows['VD4']['pdv_count']==4
    assert rows['VD999999']['pdv_count']==5


def test_full_sheet_population_is_consistent_and_restart_safe(isolated,monkeypatch):
    enable(monkeypatch)
    with module.db() as c:
        c.executemany('INSERT INTO ct_branches (id,code,name,created_at) VALUES (%s,%s,%s,%s)',[(key,'VD'+key,'Loja '+key,module.now()) for key in ref.QUANTITIES])
        c.execute('DELETE FROM ct_reference_migrations')
    module.init_db()
    a=admin(isolated);d=a.get('/api/dashboard').json
    assert d['totals']['stores']==1675
    assert d['totals']['expected']==6458
    assert d['totals']['ok']==0 and d['totals']['stores_ok']==0
    module.init_db()
    assert a.get('/api/dashboard').json['totals']==d['totals']
