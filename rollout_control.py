"""Store contacts, visit confirmation and safe wave imports; no cutover changes."""
import csv,io,json,re,secrets,time,hashlib,unicodedata
from datetime import date,datetime
from pathlib import Path
from flask import request,g,jsonify,Response
from permissions import ROLLOUT_EDITOR_ROLES
from branch_import import file_rows
from dashboard import DEFAULT_PDVS,dashboard_data

SCHEMA=[
 'CREATE TABLE IF NOT EXISTS ct_rollout_store_plan (branch_id TEXT PRIMARY KEY REFERENCES ct_branches(id) ON DELETE CASCADE,wave_id TEXT REFERENCES ct_rollout_waves(id) ON DELETE SET NULL,payload TEXT NOT NULL,version INTEGER NOT NULL,updated_at TEXT NOT NULL,updated_by TEXT NOT NULL)',
 'CREATE TABLE IF NOT EXISTS ct_rollout_control_imports (id TEXT PRIMARY KEY,user_id TEXT NOT NULL,payload TEXT NOT NULL,expires_at DOUBLE PRECISION NOT NULL,applied INTEGER NOT NULL DEFAULT 0)'
]
FIELDS=['gr_name','gr_phone','ggl_name','ggl_phone','gl_name','gl_phone','store_phone','scheduled_date','confirmed_by','status','notes']
LABELS={'gr_name':'Nome GR','gr_phone':'Telefone GR','ggl_name':'Nome GGL','ggl_phone':'Telefone GGL','gl_name':'Nome GL','gl_phone':'Telefone GL','store_phone':'Telefone loja','scheduled_date':'Data rollout','confirmed_by':'Confirmado com','status':'Situação','notes':'Observações'}
STATUSES=['Rascunho','Agendado','Confirmado','Realizado','Cancelado']

def migrate_control(c):
    for sql in SCHEMA:c.execute(sql)

def norm(v):return ''.join(c for c in unicodedata.normalize('NFD',str(v or '')) if not unicodedata.combining(c)).lower().strip()
def key(v):return re.sub(r'[^a-z0-9]','',norm(v))
def store_key(v):
    m=re.fullmatch(r'(?:vd|l)?0*([1-9][0-9]*)',norm(v))
    return str(int(m.group(1))) if m else None

def canonical_code(value):
    m=re.fullmatch(r'(VD|L)?0*([1-9][0-9]*)',str(value or '').strip().upper())
    return ((m.group(1) or '')+str(int(m.group(2)))) if m else str(value or '').strip().upper()

CONTACTS=json.loads(Path(__file__).with_name('store_rollout_contacts.json').read_text())
def reference_for(code):
    m=re.fullmatch(r'(VD|L)?0*([1-9][0-9]*)',str(code or '').strip().upper())
    if not m:return {}
    canonical=(m.group(1) or '')+str(int(m.group(2)))
    if canonical in CONTACTS:return CONTACTS[canonical]
    if m.group(1):return {}
    matches=[v for k,v in CONTACTS.items() if store_key(k)==store_key(code)]
    return matches[0] if len(matches)==1 else {}

def clean_date(v):
    if not v:return ''
    if isinstance(v,(date,datetime)):return v.strftime('%Y-%m-%d')
    for fmt in ('%Y-%m-%d','%d/%m/%Y','%d/%m/%y'):
        try:return datetime.strptime(str(v).strip(),fmt).date().isoformat()
        except ValueError:pass
    raise ValueError('Data inválida; use DD/MM/AAAA ou AAAA-MM-DD.')

def validate(data):
    result={f:(str(int(data[f])) if isinstance(data.get(f),float) and data[f].is_integer() else str(data.get(f) or '').strip()) for f in FIELDS}
    result['scheduled_date']=clean_date(data.get('scheduled_date'))
    result['status']=result['status'] or 'Rascunho'
    if result['status'] not in STATUSES:raise ValueError('Situação inválida.')
    for field,value in result.items():
        if len(value)>(2000 if field=='notes' else 160):raise ValueError('Texto muito extenso: '+LABELS[field])
    for field in ('gr_phone','ggl_phone','gl_phone','store_phone'):
        if result[field] and not 10<=len(re.sub(r'\D','',result[field]))<=15:raise ValueError('Confira '+LABELS[field]+' com DDD.')
    if result['status'] in ('Agendado','Confirmado','Realizado') and not result['scheduled_date']:raise ValueError('Informe a data agendada do rollout.')
    if result['status'] in ('Confirmado','Realizado'):
        missing=pendings(result)
        if missing:raise ValueError('Para confirmar, preencha: '+', '.join(missing)+'. Telefone do GL é opcional.')
    return result

def pendings(data):
    return [LABELS[f] for f in ('gr_name','gr_phone','ggl_name','ggl_phone','gl_name','store_phone','scheduled_date','confirmed_by') if not data.get(f)]

def decode(row,code=None):return {**{f:'' for f in FIELDS},'status':'Rascunho',**{k:v for k,v in reference_for(code).items() if k in FIELDS},**(json.loads(row['payload']) if row else {})}
def fingerprint(value):return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()

def version_state(c,bid):
    plan=c.execute('SELECT * FROM ct_rollout_store_plan WHERE branch_id=%s',(bid,)).fetchone()
    assignments=[dict(r) for r in c.execute('SELECT * FROM ct_pdv_assignments WHERE branch_id=%s ORDER BY pdv',(bid,)).fetchall()]
    pdvs=c.execute('SELECT * FROM ct_branch_pdv_plan WHERE branch_id=%s',(bid,)).fetchone()
    return {'plan':dict(plan) if plan else None,'assignments':assignments,'pdvs':dict(pdvs) if pdvs else None}

class Conflict(ValueError):pass

def write(c,core,bid,data,wave_id,expected):
    lock=' FOR UPDATE' if core['DATABASE'] else ''
    if not c.execute('SELECT id FROM ct_branches WHERE id=%s'+lock,(bid,)).fetchone():raise ValueError('Filial não encontrada.')
    state=version_state(c,bid)
    if fingerprint(state)!=expected:raise Conflict('O cadastro ou as atribuições mudaram. Reabra a loja ou analise o arquivo novamente.')
    data=validate(data);old=state['plan'];stamp=core['now']();actor=g.user['email']
    if wave_id:
        wave=c.execute('SELECT * FROM ct_rollout_waves WHERE id=%s',(wave_id,)).fetchone()
        if not wave or wave['status']=='Cancelada':raise ValueError('Escolha uma onda disponível.')
        if data['scheduled_date'] and not wave['start_date']<=data['scheduled_date']<=wave['due_date']:raise ValueError('Data da visita fora do período da onda.')
    if old:c.execute('UPDATE ct_rollout_store_plan SET wave_id=%s,payload=%s,version=version+1,updated_at=%s,updated_by=%s WHERE branch_id=%s',(wave_id,json.dumps(data,ensure_ascii=False),stamp,actor,bid))
    else:c.execute('INSERT INTO ct_rollout_store_plan VALUES (%s,%s,%s,1,%s,%s)',(bid,wave_id,json.dumps(data,ensure_ascii=False),stamp,actor))
    if (wave_id or (old and old['wave_id'])) and (not old or old['wave_id']!=wave_id or decode(old)['scheduled_date']!=data['scheduled_date']):
        numbers=json.loads(state['pdvs']['pdvs']) if state['pdvs'] else DEFAULT_PDVS
        for pdv in numbers:
            c.execute('INSERT INTO ct_pdv_assignments (branch_id,pdv,wave_id,planned_date,version,updated_at,updated_by) VALUES (%s,%s,%s,%s,1,%s,%s) ON CONFLICT(branch_id,pdv) DO UPDATE SET wave_id=excluded.wave_id,planned_date=CASE WHEN excluded.planned_date<>\'\' THEN excluded.planned_date ELSE ct_pdv_assignments.planned_date END,version=ct_pdv_assignments.version+1,updated_at=excluded.updated_at,updated_by=excluded.updated_by',(bid,pdv,wave_id,data['scheduled_date'],stamp,actor))
    core['audit'](c,actor,'planejamento e contatos do rollout',detail={'branch_id':bid,'before':decode(old),'after':data,'wave_id':wave_id})

HEADERS=['Loja','Onda','Início onda','Fim onda']+[LABELS[f] for f in FIELDS]
ALIASES={key(LABELS[f]):f for f in FIELDS}
ALIASES.update({key(f):f for f in FIELDS})
ALIASES.update({'filial':'code','loja':'code','codigoloja':'code','codigo':'code','onda':'wave','inici onda':'wave_start','inicioonda':'wave_start','fimonda':'wave_end','nomegr':'gr_name','nomeggl':'ggl_name','nomegl':'gl_name','gr':'gr_name','ggl':'ggl_name','gl':'gl_name','dataagendada':'scheduled_date','datarollout':'scheduled_date','confirmadocom':'confirmed_by','confirmadopor':'confirmed_by','people':'code','celulardoggl':'ggl_phone','celulardogr':'gr_phone','telefonegr':'gr_phone','telefoneggl':'ggl_phone','telefonegl':'gl_phone','telefone':'store_phone','telefoneloja':'store_phone'})

def register_control(app,core):
    db,error=core['db'],core['error']
    def editor():return g.user['role'] in ROLLOUT_EDITOR_ROLES
    @app.get('/api/rollout/control')
    def listing():
        q=norm(request.args.get('q',''));wave=request.args.get('wave','');status=request.args.get('status','');execution=request.args.get('execution','')
        try:page=max(1,int(request.args.get('page',1)))
        except ValueError:page=1
        with db() as c:
            branches=[dict(r) for r in c.execute('SELECT * FROM ct_branches WHERE needs_review=0 AND active=1 AND opening_soon=0 ORDER BY code').fetchall()]
            plans={r['branch_id']:dict(r) for r in c.execute('SELECT * FROM ct_rollout_store_plan').fetchall()}
            waves=[dict(r) for r in c.execute('SELECT * FROM ct_rollout_waves ORDER BY start_date,name').fetchall()]
            linked={}
            for r in c.execute('SELECT branch_id,wave_id FROM ct_pdv_assignments WHERE wave_id IS NOT NULL').fetchall():linked.setdefault(r['branch_id'],set()).add(r['wave_id'])
        progress={s['id']:s for s in dashboard_data(core,include_evolution=False)['stores']}
        rows=[]
        for b in branches:
            p=plans.get(b['id']);data=decode(p,b['code']);fallback=list(linked.get(b['id'],[]));wid=p['wave_id'] if p else (fallback[0] if len(fallback)==1 else None)
            row={'id':b['id'],'code':b['code'],'name':b['name'],'active':bool(b['active']),**data,'wave_id':wid,'version':p['version'] if p else 0,'missing':pendings(data),'mixed_waves':len(fallback)>1}
            current=progress.get(b['id'],{});expected=int(current.get('expected',0));validated=int(current.get('ok',0))
            started=any(m.get('cutover_id') for m in current.get('machines',[]))
            row['cutover']={'expected':expected,'validated':validated,'pending':max(0,expected-validated),'percent':round(validated/expected*100,1) if expected else 0,'status':'Concluído' if expected>0 and validated==expected else 'Em andamento' if started else 'Não iniciado'}
            if (not q or q in norm(' '.join(str(row.get(k,'')) for k in ('code','name','gr_name','ggl_name','gl_name','confirmed_by')))) and (not wave or wid==wave) and (not status or data['status']==status) and (not execution or row['cutover']['status']==execution):rows.append(row)
        page=min(page,max(1,(len(rows)+24)//25))
        return jsonify(rows=rows[(page-1)*25:page*25],page=page,total=len(rows),waves=waves,summary={'stores':len(rows),'confirmed':sum(r['status'] in ('Confirmado','Realizado') for r in rows),'missing':sum(bool(r['missing']) for r in rows),'scheduled':sum(bool(r['scheduled_date']) for r in rows),'completed':sum(r['cutover']['status']=='Concluído' for r in rows),'in_progress':sum(r['cutover']['status']=='Em andamento' for r in rows),'not_started':sum(r['cutover']['status']=='Não iniciado' for r in rows),'pdvs_validated':sum(r['cutover']['validated'] for r in rows),'pdvs_expected':sum(r['cutover']['expected'] for r in rows)})
    @app.get('/api/rollout/control/<bid>')
    def detail(bid):
        with db() as c:
            branch=c.execute('SELECT id,code,name FROM ct_branches WHERE id=%s',(bid,)).fetchone()
            if not branch:return error('Filial não encontrada.',404)
            state=version_state(c,bid);p=state['plan'];waves=[dict(r) for r in c.execute('SELECT * FROM ct_rollout_waves ORDER BY start_date,name').fetchall()]
        linked={r['wave_id'] for r in state['assignments'] if r['wave_id']}
        return jsonify(branch=dict(branch),data=decode(p,branch['code']),reference=reference_for(branch['code']),wave_id=p['wave_id'] if p else next(iter(linked)) if len(linked)==1 else None,token=fingerprint(state),waves=waves)
    @app.put('/api/rollout/control/<bid>')
    def save(bid):
        if not editor():return error('Perfil sem permissão para planejar.',403)
        body=request.get_json(silent=True) or {};g.atomic_write=True
        try:
            with db() as c:write(c,core,bid,body.get('data') or {},body.get('wave_id') or None,body.get('token'))
        except Conflict as exc:return error(str(exc),409)
        except (ValueError,TypeError) as exc:return error(str(exc))
        return jsonify(ok=True)
    @app.get('/api/rollout/control-model.csv')
    def template():
        out=io.StringIO();writer=csv.writer(out,delimiter=';');writer.writerow(HEADERS)
        return Response('\ufeff'+out.getvalue(),content_type='text/csv; charset=utf-8',headers={'Content-Disposition':'attachment; filename=Modelo_Ondas_Contatos_Rollout.csv'})
    @app.post('/api/rollout/control-import/preview')
    def preview():
        if not editor():return error('Perfil sem permissão para importar.',403)
        upload=request.files.get('file')
        if not upload:return error('Selecione Excel ou CSV.')
        raw=upload.read(10*1024*1024+1)
        if len(raw)>10*1024*1024:return error('Limite de 10 MB.',413)
        if raw.startswith(bytes.fromhex('d0cf11e0')):return error('Planilha protegida por criptografia corporativa ou Excel antigo. Envie uma cópia sem proteção em .xlsx ou CSV.')
        try:rows,sheet=file_rows(raw,upload.filename)
        except ValueError as exc:return error(str(exc))
        if not rows:return error('Planilha vazia.')
        columns={i:ALIASES[key(v)] for i,v in enumerate(rows[0]) if key(v) in ALIASES}
        if 'code' not in columns.values():return error('A planilha precisa da coluna Loja ou Filial.')
        errors=[];staged=[];seen=set();new_waves={}
        with db() as c:
            branches=[dict(r) for r in c.execute('SELECT id,code,name FROM ct_branches WHERE needs_review=0').fetchall()]
            exact={canonical_code(b['code']):b for b in branches};numeric={}
            for b in branches:
                if store_key(b['code']):numeric.setdefault(store_key(b['code']),[]).append(b)
            waves=[dict(r) for r in c.execute('SELECT * FROM ct_rollout_waves ORDER BY id').fetchall()]
            for line,rawrow in enumerate(rows[1:],2):
                if not any(v not in (None,'') for v in rawrow):continue
                incoming={field:rawrow[i] for i,field in columns.items() if i<len(rawrow) and rawrow[i] not in (None,'','-','—')}
                try:
                    code=str(incoming.pop('code','')).strip();code=code[:-2] if code.endswith('.0') else code
                    branch=exact.get(canonical_code(code));matches=numeric.get(store_key(code),[])
                    if not branch and re.fullmatch(r'0*[1-9][0-9]*',code) and len(matches)==1:branch=matches[0]
                    if not branch:raise ValueError('Loja não encontrada ou código numérico ambíguo; use o código completo cadastrado.')
                    if branch['id'] in seen:raise ValueError('Loja repetida no arquivo.')
                    seen.add(branch['id']);state=version_state(c,branch['id']);old=state['plan'];data=decode(old,branch['code'])
                    data.update({f:incoming[f] for f in FIELDS if f in incoming});
                    if 'DELIVERY' in str(data.get('gr_name','')).upper():data['gr_name']='MARCELO POLO'
                    data=validate(data)
                    linked={r['wave_id'] for r in state['assignments'] if r['wave_id']};wid=old['wave_id'] if old else next(iter(linked)) if len(linked)==1 else None;name=str(incoming.get('wave','')).strip();new=None
                    if name:
                        if len(name)>120:raise ValueError('Nome de onda deve ter até 120 caracteres.')
                        found=[w for w in waves if norm(w['name'])==norm(name)]
                        if len(found)>1:raise ValueError('Há ondas com nomes iguais. Renomeie antes de importar.')
                        if found:
                            w=found[0]
                            if w['status']=='Cancelada':raise ValueError('Onda cancelada.')
                            for f,k in [('wave_start','start_date'),('wave_end','due_date')]:
                                if incoming.get(f) and clean_date(incoming[f])!=w[k]:raise ValueError('O período informado difere da onda existente.')
                            wid=w['id'];start=w['start_date'];end=w['due_date']
                        else:
                            start=clean_date(incoming.get('wave_start'));end=clean_date(incoming.get('wave_end'))
                            if not start or not end or end<start:raise ValueError('Nova onda exige Início onda e Fim onda válidos.')
                            new=new_waves.setdefault(norm(name),{'id':secrets.token_hex(16),'name':name,'start_date':start,'due_date':end})
                            if (new['start_date'],new['due_date'])!=(start,end):raise ValueError('A mesma onda tem períodos diferentes no arquivo.')
                            wid=new['id']
                        if data['scheduled_date'] and not start<=data['scheduled_date']<=end:raise ValueError('Data da loja fora do período da onda.')
                    staged.append({'branch_id':branch['id'],'code':branch['code'],'name':branch['name'],'data':data,'wave_id':wid,'wave_name':name,'token':fingerprint(state),'missing':pendings(data)})
                except (ValueError,TypeError) as exc:errors.append({'line':line,'error':str(exc)})
            if errors or not staged:return jsonify(errors=errors or [{'line':1,'error':'Nenhuma loja para importar.'}],total=len(staged),import_id=None)
            token=secrets.token_hex(24);payload={'rows':staged,'new_waves':list(new_waves.values()),'waves_hash':fingerprint(waves)}
            c.execute('DELETE FROM ct_rollout_control_imports WHERE expires_at<%s',(time.time(),))
            c.execute('INSERT INTO ct_rollout_control_imports (id,user_id,payload,expires_at) VALUES (%s,%s,%s,%s)',(token,g.user['id'],json.dumps(payload,ensure_ascii=False),time.time()+1200))
        return jsonify(import_id=token,total=len(staged),new_waves=len(new_waves),rows=staged[:100],errors=[],note='Campos vazios preservam o cadastro atual. A confirmação vincula a onda aos PDVs previstos sem alterar cutovers ou aceites.')
    @app.post('/api/rollout/control-import/apply')
    def apply():
        if not editor():return error('Perfil sem permissão para importar.',403)
        token=(request.get_json(silent=True) or {}).get('import_id');g.atomic_write=True
        try:
            with db() as c:
                lock=' FOR UPDATE' if core['DATABASE'] else ''
                stage=c.execute('SELECT * FROM ct_rollout_control_imports WHERE id=%s AND user_id=%s'+lock,(token,g.user['id'])).fetchone()
                if not stage or stage['expires_at']<time.time():raise Conflict('Prévia expirada. Analise novamente.')
                if stage['applied']:return jsonify(ok=True,already_applied=True)
                payload=json.loads(stage['payload']);waves=[dict(r) for r in c.execute('SELECT * FROM ct_rollout_waves ORDER BY id').fetchall()]
                if fingerprint(waves)!=payload['waves_hash']:raise Conflict('As ondas mudaram. Analise novamente para evitar sobrescrita.')
                for w in payload['new_waves']:
                    c.execute('INSERT INTO ct_rollout_waves VALUES (%s,%s,%s,%s,%s,%s,%s,1,%s,%s)',(w['id'],w['name'],w['start_date'],w['due_date'],'Planejada','','',core['now'](),g.user['email']))
                for row in sorted(payload['rows'],key=lambda r:r['branch_id']):write(c,core,row['branch_id'],row['data'],row['wave_id'],row['token'])
                c.execute('UPDATE ct_rollout_control_imports SET applied=1,payload=%s WHERE id=%s',(json.dumps({'rows':[],'new_waves':[]}),token))
        except Conflict as exc:return error(str(exc),409)
        except ValueError as exc:return error(str(exc))
        return jsonify(ok=True,stores=len(payload['rows']),waves=len(payload['new_waves']))
