"""Run on a disposable RustMon instance."""
import json,os,time,urllib.request as u,urllib.error,uuid
url=os.getenv('URL','http://127.0.0.1:8080')
admin=os.environ['ADMIN_TOKEN']
agent=os.environ['AGENT_TOKEN']
def api(path,key=admin,payload=None,expect=200,headers=None):
    req=u.Request(url+'/api/'+path,data=json.dumps(payload).encode() if payload is not None else None,headers={'Authorization':'Bearer '+key,'Content-Type':'application/json',**(headers or {})})
    try:
        with u.urlopen(req,timeout=10) as response:
            code=response.status
            body=response.read()
    except urllib.error.HTTPError as e:
        code=e.code
        body=e.read()
    assert code==expect,(path,code,body)
    return json.loads(body) if body else None
for _ in range(40):
    try:
        if api('dashboard?q=collector')['matches']>=3:break
    except (OSError,AssertionError):pass
    time.sleep(1)
else:raise RuntimeError('no collector report')
api('dashboard',agent,expect=401)
host='test-'+uuid.uuid4().hex
report=dict(site='ci',host=host,cpu=96,memory=81,disk=21)
api('ingest',admin,report,401)
api('ingest',agent,dict(report,cpu=-1),400)
api('ingest',agent,report,204)
page=api('dashboard?site=ci&q='+host)
assert [r['state'] for r in page['rows']]==['CRIT','WARN','OK']
check=page['rows'][0]
api('dashboard?noc=true',agent,expect=401)
noc='dashboard?noc=true&site=ci&q='+host
cards=api(noc)
assert cards['matches']==1 and len(cards['rows'])==1
card=cards['rows'][0]
assert (card['crit'],card['warn'],card['total'],card['id'])==(1,1,3,check['id'])
assert api(noc+'&status=WARN')['rows'][0]['state']=='WARN'
assert api(noc+'&page=1')['rows']==[]
path='checks/'+str(check['id'])
ack=dict(note='investigating',changed=check['changed'])
assert page['role']=='admin'
if os.getenv('VIEWER_TOKEN') and os.getenv('OPERATOR_TOKEN'):
    viewer,operator=os.environ['VIEWER_TOKEN'],os.environ['OPERATOR_TOKEN']
    for key,role in [(viewer,'viewer'),(operator,'operator')]:
        assert api('dashboard',key)['role']==role
        assert api(noc,key)['role']==role
        api(path,key)
        api('reports',key)
        api('notifications',key)
        api('hosts',key,dict(site='ci',host=host,alias='Node',mode='push',status='enabled'),403)
        api('ingest',key,report,401)
    api(path+'/ack',viewer,ack,403)
    api(path+'/ack',operator,ack,204)
    print('PASS viewer, operator, admin and ingestion permissions')
else:
    api(path+'/ack',admin,ack,204)
api('ingest',agent,report,204)
assert api(path)['check']['ack']==ack['note']
assert api(noc+'&status=ACK')['rows'][0]['acked']
api('ingest',agent,dict(report,cpu=10),204)
api(path+'/ack',admin,ack,409)
detail=api(path)
assert detail['check']['ack']=='' and detail['check']['state']=='OK'
assert len(detail['history'])==3 and len(detail['events'])==3
print('PASS collector, authorization, validation, states, filters, acknowledgement, recovery, history')

# Stage 2. Keep fixtures separate from the dashboard ACK test.
api('hosts',agent,expect=401)
name='managed-'+uuid.uuid4().hex
cfg=dict(site='lab',host=name,alias='Node',mode='push',status='enabled')
hostrow=api('hosts',admin,cfg)
api('hosts',admin,cfg,409)
hid=hostrow['id']
hp='hosts/'+str(hid)
book=hp+'/contacts'
assert api(book)==dict(revision=0,contacts={})
people={role:dict(name=role,email=role+'@example.invalid',whatsapp='+628123456789')
        for role in ('pic','it_ops','supervisor')}
payload=dict(revision=0,contacts=people)
api(book,agent,expect=401)
if os.getenv('VIEWER_TOKEN') and os.getenv('OPERATOR_TOKEN'):
    api(book,viewer,expect=403)
    api(book,operator,payload,403)
for invalid in [dict(other={}),dict(pic=dict(email='x\ny@example.invalid')),
                dict(it_ops=dict(whatsapp='123')),dict(pic=dict(extra='x'))]:
    api(book,admin,dict(revision=0,contacts=invalid),422)
api(book,admin,payload,204)
api(book,admin,payload,409)
assert api(book,os.getenv('OPERATOR_TOKEN') or admin)==dict(revision=1,contacts=people)
assert 'example.invalid' not in json.dumps(api(hp))
api(book,admin,dict(revision=1,contacts={}),204)
assert api(book)==dict(revision=2,contacts={})
assert api(hp)['services']==[]
assert api('hosts?site=lab&q='+name)[0]['freshness']=='pending'
report.update(site='lab',host=name,services={'queue':80})
api('ingest',agent,report,204)
def svc():
    return next(x for x in api(hp)['services'] if x['name']=='queue')
def decide(s,action,status=204):
    api(hp+'/services/'+str(s['id']),admin,dict(decision=action,previous=s['decision'],seen=s['seen'],misses=s['misses']),status)
s=svc()
assert s['lifecycle']=='new'
decide(s,'active')
decide(s,'ignored',409)
assert api('dashboard?q='+name)['matches']==4
api('ingest',agent,dict(report,services={}),204)
assert svc()['misses']==1 and svc()['lifecycle']=='active'
api('ingest',agent,dict(report,services=None),204)
assert svc()['misses']==1
api('ingest',agent,dict(report,services={}),204)
assert svc()['lifecycle']=='vanished'
api('ingest',agent,report,204)
assert svc()['id']==s['id'] and svc()['lifecycle']=='active'
decide(svc(),'ignored')
api('ingest',agent,report,204)
assert svc()['lifecycle']=='ignored' and api('dashboard?q='+name)['matches']==3
api('hosts',admin,dict(hostrow,mode='pull'),422)
for status in ['paused','archived','enabled']:
    old=hostrow
    hostrow=api('hosts',admin,dict(old,status=status,alias='Updated'))
    api('hosts',admin,old,409)
    api('ingest',agent,report,204 if status=='enabled' else 409)
    assert api('dashboard?q='+name)['matches']==(3 if status=='enabled' else 0)
print('PASS host CRUD, revisions, pause, archive, restore, accept/ignore and discovery lifecycle')
if os.getenv('TEST_PULL')=='1':
    cfg=dict(site='lab',host='pull-demo',alias='Linux pull',mode='pull',status='enabled')
    pull=api('hosts',admin,cfg)
    hp='hosts/'+str(pull['id'])
    api('ingest',agent,dict(report,host='pull-demo'),409)
    api(hp+'/poll',admin,{},204)
    assert any(s['name']=='CPU.iowait' for s in api(hp)['services'])
    hybrid=api('hosts',admin,dict(pull,mode='hybrid'))
    api('ingest',agent,dict(report,host='pull-demo'),204)
    api(hp+'/poll',admin,{},204)
    api('hosts',admin,dict(hybrid,mode='push'))
    api(hp+'/poll',admin,{},409)
    print('PASS authenticated pull and mode isolation')

# A device may have no CPU reading. Null measurements must not become zeroes.
phone='phone-'+uuid.uuid4().hex
battery=dict(id='Battery',unit='percent',value=98,limits=dict(warn=25,crit=10))
wifi=dict(id='WiFi',unit='dbm',value=-83,limits=dict(warn=-70,crit=-80))
packet=dict(version=2,site='mobile',host=phone,complete=True,
            metrics=[battery,wifi,dict(id='Memory',unit='percent',value=None)])
api('ingest',agent,packet,204)
row=api('dashboard?q='+phone)['rows'][0]
assert row['state']=='UNKNOWN' and row['value'] is None
assert not api('checks/'+str(row['id']))['history']
device=api('hosts?site=mobile&q='+phone)[0]
hp='hosts/'+str(device['id'])
def readings():
    return {x['name']:x for x in api(hp)['services']}
values=readings()
assert values['Battery']['state']=='OK'
assert values['WiFi']['state']=='CRIT' and values['WiFi']['unit']=='dBm'
api('ingest',agent,dict(packet,metrics=[battery,battery]),400)
api('ingest',agent,dict(packet,version=3),400)
battery['value']=10
api('ingest',agent,dict(packet,complete=False,metrics=[battery]),204)
assert readings()['Battery']['state']=='CRIT' and readings()['WiFi']['misses']==0
print('PASS v2 optional sensors, inverse thresholds, unit labels and partial inventory')

# Replaying an old CRIT must not modify live state, acknowledgement or freshness.
live=dict(site='backfill',host=phone,cpu=14,memory=11,disk=15)
stamp=int(time.time()*1000)
api('ingest',agent,live,204,{'X-HW-Sample-Ms':str(stamp)})
current=next(x for x in api('dashboard?site=backfill&q='+phone)['rows'] if x['service']=='CPU')
detail='checks/'+str(current['id'])
headers={'X-HW-Sample-Ms':str(stamp-300000)}
for _ in range(2):
    api('replay',agent,dict(live,cpu=98),204,headers)
api('replay',agent,dict(live,cpu=98),204,dict(headers,**{'X-HW-Sample-Ms':str(stamp)}))
result=api(detail)
assert result['check']['seen']==current['seen'] and result['check']['state']=='OK'
assert [x['value'] for x in result['history']]==[98,14]
api('replay',agent,live,400,{})
print('PASS hybrid transport, replay deduplication, historical timestamps and freshness')

# Rules take effect on the next live update. Acknowledgements do not produce alerts.
rule_path=detail+'/rule'
rule=dict(unit='%',warn=25,crit=10,revision=0)
api(rule_path,agent,rule,401)
api(rule_path,admin,dict(rule,warn=10),400)
api(rule_path,admin,rule,204)
api(rule_path,admin,rule,409)
api('ingest',agent,live,204)
assert api(detail)['check']['state']=='WARN'
api('ingest',agent,live,204)
api('notifications',agent,expect=401)
def alerts():
    return [x for x in api('notifications')['items'] if x['check_id']==current['id']]
assert len(alerts())==1 and alerts()[0]['state']=='WARN'
api(rule_path,admin,dict(unit='%',warn=None,crit=None,revision=1),204)
api('ingest',agent,live,204)
assert api(detail)['check']['state']=='OK'
assert [x['state'] for x in alerts()]==['OK','WARN']
alert_id=alerts()[0]['id']
unread=api('notifications')['unread']
for _ in range(2):
    api('notifications/'+str(alert_id)+'/read',admin,{},204)
assert api('notifications')['unread']==unread-1
print('PASS service thresholds, rule conflicts, recovery, deduplication and notification read status')

cfg=api('hosts?site=mobile&q='+phone)[0]
bake='hosts/'+str(cfg['id'])+'/profile'
recipe=dict(revision=cfg['revision'],interval=60,plugins=['queue'])
api(bake,agent,recipe,401)
api(bake,admin,dict(recipe,revision=0),409)
api(bake,admin,dict(recipe,plugins=['invalid/name']),400)
profile=api(bake,admin,recipe)
assert profile==dict(recipe,site='mobile',host=phone,mode='push',version=1)
print('PASS host-specific deployment profile, revision checks and plugin selection')

api('workers',agent,expect=401)
workers=api('workers')
assert isinstance(workers,list)
if os.getenv('TEST_PULL')=='1':
    assert any(w['online'] and 'lab' in w['sites'] for w in workers)
print('PASS authenticated polling worker health and site assignment')

api('reports',agent,expect=401)
summary=api('reports?site=backfill')
assert summary['total']==1 and summary['sites'][0]['health']=='OK'
r=summary['rows'][0]
# Four live reports with three metrics each. CPU was WARN twice. Replays have no evaluated state.
assert r['active']==3 and r['samples']==12 and r['ok_pct']==83.33 and r['last_problem']
assert not api('reports?site=backfill&page=1')['rows']
assert api('reports?site=mobile')['sites'][0]['unknown']==1
print('PASS site rollup, inventory pagination and evaluated sample report')


# Native percentage rules are evaluated only on fresh reports.
def folder_rule_check():
    site = 'folder-lab'
    host = 'node-' + uuid.uuid4().hex
    report = dict(site=site, host=host, cpu=35, memory=40, disk=50)
    api('ingest', agent, report, 204)
    record = api('hosts?site='+site+'&q='+host)[0]
    targets = [dict(id=record['id'], revision=record['revision'])]
    parent = dict(name='region', tags={}, attributes={'hw.cpu_pct':'10/20', 'hw.disk_pct':'50/75'})
    child = dict(name='office', tags={}, attributes={'hw.cpu_pct':'35/45'})
    local = dict(name='', tags={}, attributes={'hw.memory_pct':'20/40'})
    draft = dict(site=site, targets=targets, folders=[parent, child], overrides=local)
    for invalid in ['90/70', '80/80', 'NaN/80', '10/101', '10/20/30']:
        bad = dict(parent, attributes={'hw.cpu_pct':invalid})
        api('folder-preview', admin, dict(draft, folders=[bad, child]), 400)
    parent['attributes']['hw.metric.Radio'] = 'dBm/-40/-50'
    child['attributes']['hw.metric.Radio'] = 'dBm/-70/-80'
    local['attributes']['hw.metric.Delay'] = 'ms/20/40'
    for key, value in [('CPU', '%/10/20'), ('', 'ms/10/20'), ('Delay', 'ms/-1/1'),
                       ('Radio', 'dBm/-201/-90'), ('Temp', '°C/10/10'), ('X', 'bad/1/2')]:
        bad = dict(local, attributes={'hw.metric.'+key:value})
        api('folder-preview', admin, dict(draft, overrides=bad), 400)
    preview = api('folder-preview', admin, draft)
    assert preview['thresholds']['Radio'] == [-70, -80, 'dBm']
    assert preview['thresholds']['CPU'] == [35, 45]
    write = dict(site=site, targets=targets, revision=0, save=draft)
    saved = api('folder-drafts', admin, write)

    def readings():
        rows = api('dashboard?site='+site+'&q='+host)['rows']
        return {item['service']:item for item in rows}

    assert readings()['CPU']['state'] == 'OK'
    api('folder-drafts', admin, dict(write, revision=saved['revision'], activate=True))
    assert readings()['CPU']['state'] == 'OK'
    api('ingest', agent, report, 204)
    rows = readings()
    assert rows['CPU']['state'] == 'WARN'
    assert rows['Memory']['state'] == 'CRIT'
    assert rows['Filesystem /']['state'] == 'WARN'
    endpoint = 'checks/'+str(rows['CPU']['id'])+'/rule'
    api(endpoint, admin, dict(unit='%', warn=70, crit=90, revision=0), 204)
    api('ingest', agent, report, 204)
    assert readings()['CPU']['state'] == 'OK'
    api(endpoint, admin, dict(unit='%', warn=None, crit=None, revision=1), 204)
    api('ingest', agent, report, 204)
    assert readings()['CPU']['state'] == 'WARN'
    inventory = 'hosts/'+str(record['id'])
    radio = dict(id='Radio', unit='dbm', value=-70, limits=dict(warn=-90, crit=-95))
    delay = dict(id='Delay', unit='ms', value=40, limits=dict(warn=60, crit=80))
    def send_sensors():
        api('ingest', agent, dict(version=2, site=site, host=host, complete=False,
                                  metrics=[radio, delay]), 204)
        return {item['name']:item['state'] for item in api(inventory)['services']}

    sensors = send_sensors()
    assert sensors['Radio'] == 'WARN' and sensors['Delay'] == 'CRIT'
    radio['value'] = -80
    delay['unit'] = 'seconds'
    sensors = send_sensors()
    assert sensors['Radio'] == 'CRIT' and sensors['Delay'] == 'OK'
    radio['value'] = None
    assert send_sensors()['Radio'] == 'UNKNOWN'
    print('PASS custom folder thresholds, inverse limits, unit mismatch and missing readings')
    print('PASS folder percentage inheritance, validation, service priority and reset')


folder_rule_check()
