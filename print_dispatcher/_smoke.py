import os, json
import service, db

# use a temp db
db.DB_PATH = db.Path('test_smoke.db')
if db.DB_PATH.exists():
    db.DB_PATH.unlink()
service.init()
# import
r = service.import_orders_csv('S1', 'code;model;minutes\nJ1;Корпус;45\nJ2;Крепление;30\n', actor='Начальник смены', filename='input.csv', command_id='cmd1')
print('import', r['ok'], r.get('accepted'))
# repeat
r2 = service.import_orders_csv('S1', 'code;model;minutes\nJ1;Корпус;45\nJ2;Крепление;30\n', actor='Начальник смены', filename='input.csv', command_id='cmd1b')
print('repeat', r2['ok'], r2.get('code'))
# plan
p = service.rebuild_plan('S1', actor='Лаборант', version='v1', command_id='cmd2')
print('plan', p['ok'], p['end_minute'], [(a['order_code'],a['printer'],a['start_min'],a['end_min']) for a in p['assignments']])
# start J1
s = service.start_order('J1', actor='Лаборант', command_id='cmd3')
print('start', s['ok'])
# downtime F-06
d = service.add_downtime(shift_code='S1', printer_code='B', from_min=0, to_min=60, reason='maintenance', actor='Начальник смены', command_id='cmd4', apply_rebuild=True, version='v1')
print('downtime', d['ok'], 'plan', d['plan']['ok'])
print(' after downtime', [(a['order_code'],a['printer'],a['start_min'],a['end_min']) for a in d['plan']['assignments']])
# transfer tail F-07 (set short shift)
conn = db.connect()
conn.execute("UPDATE shifts SET duration_min=40 WHERE code='S1'")
conn.commit(); conn.close()
p2 = service.rebuild_plan('S1', actor='Лаборант', version='v1', command_id='cmd5')
print('replan short', p2['ok'], p2.get('first_overflow'))
tr = service.transfer_tail(shift_code='S1', next_shift_code='S2', actor='Начальник смены', command_id='cmd6', version='v1')
print('transfer', tr['ok'], 'moved', len(tr.get('moved',[])), 'blocked', len(tr.get('blocked',[])))
# report / filter F-09
sf = service.save_filter(code='F1', client='C', payload={'shift_code':'S1'}, actor='Лаборант', command_id='cmd7')
print('save_filter', sf['ok'], sf.get('rows'))
rep = service.export_report_csv(filter_code='F1', use_snapshot=True, actor='Начальник смены')
print('export rows', rep['row_count'])
print(rep['csv_text'].splitlines()[:2])
# command conflict P-09
c1 = service.start_order('J2', actor='Лаборант', command_id='cmdX')
c2 = service.start_order('J2', actor='Лаборант', command_id='cmdX') # replay
c3 = service.start_order('J1', actor='Лаборант', command_id='cmdX') # conflict different body
print('cmd replay', c2.get('ok'), 'conflict', c3.get('code'))
print('SMOKE_OK')
