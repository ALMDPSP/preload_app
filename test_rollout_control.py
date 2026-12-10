import io,json
from test_app import isolated,admin,headers,module,create,add_user
import rollout_control as rc

def branch(c,code='VD003'):
    r=c.post('/api/branches',headers=headers(c),json={'code':code,'name':'Loja teste'});assert r.status_code==201,r.json;return r.json['id']
def detail(c,b):return c.get('/api/rollout/control/'+b).json
def wave(c):
    r=c.post('/api/rollout/waves',headers=headers(c),json={'name':'Onda teste','start_date':'2026-12-01','due_date':'2026-12-31','status':'Planejada','version':0});assert r.status_code==200,r.json;return r.json['id']
def save(c,b,d):return c.put('/api/rollout/control/'+b,headers=headers(c),json=d)
def preview(c,text):return c.post('/api/rollout/control-import/preview',headers=headers(c),data={'file':(io.BytesIO(text.encode()),'ondas.csv')},content_type='multipart/form-data')
def apply(c,p):return c.post('/api/rollout/control-import/apply',headers=headers(c),json={'import_id':p['import_id']})

def test_reference_and_required_contacts_except_gl_phone(isolated):
    c=admin(isolated);b=branch(c);d=detail(c,b)
    assert len(rc.CONTACTS)==2085 and d['data']['ggl_phone'] and d['data']['gr_phone']
    assert d['reference']['code']=='VD003'
    d['data'].update(status='Confirmado',scheduled_date='2026-12-15')
    assert save(c,b,d).status_code==400
    d['data'].update(gl_name='Gerente loja',store_phone='11 3000-1000',confirmed_by='Responsável visita',gl_phone='')
    r=save(c,b,d);assert r.status_code==200,r.json
    after=detail(c,b);assert after['data']['status']=='Confirmado' and after['data']['gl_phone']==''
    assert save(c,b,d).status_code==409
    assert c.get('/api/rollout/control?status=Confirmado').json['summary']['confirmed']==1

def test_wave_binding_preserves_cutover_and_people(isolated):
    c=admin(isolated);run=create(c);before=c.get('/api/cutovers/'+run).json;b=before['branch_id'];wid=wave(c)
    d=detail(c,b);d['wave_id']=wid;d['data'].update(scheduled_date='2026-12-15',status='Agendado')
    assert save(c,b,d).status_code==200
    with module.db() as db:
        rows=[dict(r) for r in db.execute('SELECT * FROM ct_pdv_assignments WHERE branch_id=%s',(b,)).fetchall()]
    assert len(rows)==5 and all(r['wave_id']==wid and r['planned_date']=='2026-12-15' for r in rows)
    assert c.get('/api/cutovers/'+run).json==before
    d=detail(c,b);d['data']['notes']='Contato atualizado';assert save(c,b,d).status_code==200
    with module.db() as db:assert [dict(r) for r in db.execute('SELECT * FROM ct_pdv_assignments WHERE branch_id=%s',(b,)).fetchall()]==rows

def test_import_preview_apply_empty_cells_preserve_and_idempotency(isolated):
    c=admin(isolated);b=branch(c);b2=branch(c,'VD004');d=detail(c,b);d['data'].update(gl_name='Nome preservado',store_phone='11 3000-1000');assert save(c,b,d).status_code==200
    p=preview(c,'Loja;Onda;Início onda;Fim onda;Data rollout;Situação\n003;Onda 1;01/12/2026;31/12/2026;15/12/2026;Agendado\nVD004;Onda 1;01/12/2026;31/12/2026;16/12/2026;Agendado\n').json
    assert p['import_id'] and p['new_waves']==1 and p['total']==2,p
    assert detail(c,b)['data']['scheduled_date']==''
    r=apply(c,p);assert r.status_code==200,r.json
    assert detail(c,b)['data']['gl_name']=='Nome preservado'
    assert detail(c,b)['wave_id']==detail(c,b2)['wave_id']
    assert apply(c,p).json['already_applied']

def test_import_atomic_conflicts_and_unknown_loja(isolated):
    c=admin(isolated);b=branch(c);b2=branch(c,'VD004')
    p=preview(c,'Loja;Onda;Início onda;Fim onda;Data rollout\nVD003;Onda A;01/12/2026;31/12/2026;15/12/2026\nVD004;Onda A;01/12/2026;31/12/2026;16/12/2026\n').json
    d=detail(c,b2);d['data']['notes']='Alteração concorrente';assert save(c,b2,d).status_code==200
    assert apply(c,p).status_code==409
    assert detail(c,b)['data']['scheduled_date']==''
    assert c.get('/api/rollout/waves').json['rows']==[]
    p=preview(c,'Loja;Data rollout\nVD003;15/12/2026\nVD999999;15/12/2026\n').json
    assert p['import_id'] is None and p['errors']

def test_permissions_protected_file_and_model(isolated):
    c=admin(isolated);b=branch(c)
    v,_=add_user(c,'rollout-viewer@example.test','viewer',isolated)
    assert v.get('/api/rollout/control').status_code==200
    assert save(v,b,detail(v,b)).status_code==403
    raw=bytes.fromhex('d0cf11e0')+b'protected'
    r=c.post('/api/rollout/control-import/preview',headers=headers(c),data={'file':(io.BytesIO(raw),'lojas.xlsx')});assert r.status_code==400 and 'corporativa' in r.json['error']
    assert b'Telefone GL' in c.get('/api/rollout/control-model.csv').data
    assert c.put('/api/rollout/control/'+b,json=detail(c,b)).status_code==403


def test_import_explicit_prefix_does_not_match_another_banner_and_reference_unknown():
    assert rc.reference_for('VD999999')=={}
    assert rc.canonical_code('VD0003')=='VD3'

def test_backup_contains_contacts_and_legacy_format_is_accepted(isolated):
    import gzip
    from operational_backup import sign
    from test_rollout_management import preview as preview_backup,restore
    c=admin(isolated);b=branch(c);d=detail(c,b);d['data']['gl_name']='Contato preservado';assert save(c,b,d).status_code==200
    backup=c.get('/api/admin/operational-backup').data;raw=json.loads(gzip.decompress(backup))
    assert len(raw['payload']['tables']['ct_rollout_store_plan']['rows'])==1
    d=detail(c,b);d['data']['gl_name']='Alteração posterior';assert save(c,b,d).status_code==200
    pv=preview_backup(c,backup);assert pv.status_code==200,pv.json
    r=restore(c,backup,pv.json['token']);assert r.status_code==200,r.json
    assert detail(c,b)['data']['gl_name']=='Contato preservado'
    raw['payload']['tables'].pop('ct_rollout_store_plan')
    with module.app.app_context():raw['signature']=sign(vars(module),raw['payload'])
    old=gzip.compress(json.dumps(raw).encode());pv=preview_backup(c,old)
    assert pv.status_code==200,pv.json


def test_rollout_counts_only_active_open_stores_without_deleting_other_contacts(isolated):
    c=admin(isolated);active=branch(c,'VD003');inactive=branch(c,'VD004');future=branch(c,'VD008')
    for bid,status in [(inactive,'Inativa'),(future,'A inaugurar')]:
        assert c.put('/api/branches/'+bid,headers=headers(c),json={'name':'Cadastro preservado','status':status}).status_code==200
        d=detail(c,bid);d['data']['notes']='Preservar contato';assert save(c,bid,d).status_code==200
    r=c.get('/api/rollout/control').json
    assert r['total']==1 and r['summary']['stores']==1
    assert [row['id'] for row in r['rows']]==[active]
    assert c.get('/api/rollout/control?q=VD004').json['total']==0
    assert detail(c,inactive)['data']['notes']=='Preservar contato'
    assert detail(c,future)['data']['notes']=='Preservar contato'


def test_execution_progress_follows_all_saved_cutovers_and_reopens_on_lost_approval(isolated):
    from test_dashboard import finish,new_run
    from test_rollout_base import form,put
    c=admin(isolated);run=create(c);bid=c.get('/api/cutovers/'+run).json['branch_id'];wid=wave(c)
    plan='/api/branches/'+bid+'/pdv-plan'
    assert c.put(plan,headers=headers(c),json={'version':0,'pdvs':['01','02']}).status_code==200
    data=detail(c,bid);data['wave_id']=wid;assert save(c,bid,data).status_code==200
    def listing():return c.get('/api/rollout/control?wave='+wid).json
    d=listing();assert d['summary']['completed']==0 and d['rows'][0]['cutover']['status']=='Em andamento'
    body=form(c,bid)
    for m in body['machines']:m['status']='Implantado'
    assert put(c,bid,body).status_code==200
    assert listing()['rows'][0]['cutover']['validated']==0
    finish(c,run);d=listing();assert d['rows'][0]['cutover']['validated']==1 and d['summary']['completed']==0
    second=new_run(c,bid,'02');finish(c,second)
    d=listing();assert d['summary']['completed']==1 and d['summary']['pdvs_validated']==2
    assert d['rows'][0]['cutover']=={'expected':2,'validated':2,'pending':0,'percent':100.0,'status':'Concluído'}
    assert c.get('/api/rollout/control?execution=Concluído').json['total']==1
    saved=c.get('/api/cutovers/'+second).json;saved['state']['decisions']['orion']={}
    assert c.put('/api/cutovers/'+second,headers=headers(c),json={'version':saved['version'],'state':saved['state']}).status_code==200
    assert listing()['summary']['completed']==0 and listing()['rows'][0]['cutover']['status']=='Em andamento'
    assert detail(c,bid)['data']['status']=='Rascunho'


def test_manual_visit_realized_does_not_complete_rollout_and_new_expected_pdv_reopens(isolated):
    from test_dashboard import finish
    c=admin(isolated);bid=branch(c,'VD003');data=detail(c,bid)
    data['data'].update(gl_name='Gerente',store_phone='11 3000-1000',confirmed_by='Contato',scheduled_date='2026-12-15',status='Realizado')
    assert save(c,bid,data).status_code==200
    d=c.get('/api/rollout/control').json
    assert d['summary']['completed']==0 and d['rows'][0]['cutover']['status']=='Não iniciado'
    plan='/api/branches/'+bid+'/pdv-plan';assert c.put(plan,headers=headers(c),json={'version':0,'pdvs':['01']}).status_code==200
    run=c.post('/api/cutovers',headers=headers(c),json={'branch_id':bid,'pdv':'01'}).json['id'];finish(c,run)
    assert c.get('/api/rollout/control').json['summary']['completed']==1
    assert c.put(plan,headers=headers(c),json={'version':1,'pdvs':['01','03']}).status_code==200
    assert c.get('/api/rollout/control').json['summary']['completed']==0
