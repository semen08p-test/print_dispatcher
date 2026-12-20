import unittest, os
from pathlib import Path
import db, service

class ServiceTests(unittest.TestCase):
    def setUp(self):
        self.db_path = Path('test_unit.db')
        if self.db_path.exists():
            self.db_path.unlink()
        db.DB_PATH = self.db_path
        service.init()

    def tearDown(self):
        try:
            db.connect().close()
        except Exception:
            pass
        if self.db_path.exists():
            try: self.db_path.unlink()
            except Exception: pass

    def test_import_and_repeat_conflict(self):
        csv_text = "code;model;minutes\nJ1;Корпус;45\nJ2;Крепление;30\n"
        r = service.import_orders_csv('S1', csv_text, actor='Начальник смены', filename='input.csv', command_id='c1')
        self.assertTrue(r['ok'])
        self.assertEqual(r['accepted'], 2)
        r2 = service.import_orders_csv('S1', csv_text, actor='Начальник смены', filename='input.csv', command_id='c2')
        self.assertFalse(r2['ok'])
        self.assertEqual(r2['code'], 'conflict')

    def test_import_invalid_no_partial(self):
        bad = "code;model;minutes\nJ1;Корпус;45\nJ2;Крепление;30\nJ3;Крышка;0\n"
        r = service.import_orders_csv('S1', bad, actor='Начальник смены', filename='invalid.csv', command_id='c1')
        self.assertFalse(r['ok'])
        orders = service.list_orders('S1')
        self.assertEqual(len(orders), 0)

    def test_plan_start_cancel_recalc(self):
        service.import_orders_csv('S1', "code;model;minutes\nP1;A;30\nP2;B;20\nP3;C;15\n", actor='Начальник смены', filename='d.csv', command_id='c1')
        p = service.rebuild_plan('S1', actor='Лаборант', version='v1', command_id='c2')
        self.assertTrue(p['ok'])
        s = service.start_order('P1', actor='Лаборант', command_id='c3')
        self.assertTrue(s['ok'])
        c = service.cancel_order('P2', actor='Лаборант', command_id='c4', rebuild=True, version='v1')
        self.assertTrue(c['ok'])
        orders = {o['code']: o for o in service.list_orders('S1')}
        self.assertEqual(orders['P1']['status'], 'printing')
        self.assertEqual(orders['P2']['status'], 'cancelled')
        # P3 should move to printer B start 0
        self.assertEqual(orders['P3']['start_min'], 0)

    def test_command_replay_and_conflict(self):
        service.import_orders_csv('S1', "code;model;minutes\nJ1;Корпус;45\nJ2;Крепление;30\n", actor='Начальник смены', filename='input.csv', command_id='c1')
        service.rebuild_plan('S1', actor='Лаборант', version='v1', command_id='c2')
        a = service.start_order('J1', actor='Лаборант', command_id='same')
        b = service.start_order('J1', actor='Лаборант', command_id='same') # replay
        self.assertEqual(a, b)
        # different body same command id
        c = service.start_order('J2', actor='Лаборант', command_id='same')
        self.assertFalse(c['ok'])
        self.assertEqual(c['code'], 'command_conflict')

    def test_version_conflict_case(self):
        case = service.create_case(command_id='c1', case_id='CASE-1', kind='print_request', author='Автор модели', payload={'model':'Корпус','copies':1,'minutes_per_copy':10})
        self.assertTrue(case['ok'])
        # update with wrong expected version
        r = service.update_case(command_id='c2', case_id='CASE-1', expected_version=99, author='Автор модели', payload={'model':'X','copies':1,'minutes_per_copy':10}, action='fix')
        self.assertFalse(r['ok'])
        self.assertEqual(r['code'], 'version_conflict')

    def test_downtime_f06(self):
        service.import_orders_csv('S1', "code;model;minutes\nJ1;A;45\nJ2;B;30\n", actor='Начальник смены', filename='i.csv', command_id='c1')
        service.rebuild_plan('S1', actor='Лаборант', version='v1', command_id='c2')
        service.start_order('J1', actor='Лаборант', command_id='c3') # J1 started on A
        res = service.add_downtime(shift_code='S1', printer_code='B', from_min=0, to_min=60, reason='mnt', actor='Начальник смены', command_id='c4', apply_rebuild=True, version='v1')
        self.assertTrue(res['ok'])
        assigns = {a['order_code']: a for a in res['plan']['assignments']}
        # J2 should not start before 60 on B? actually B is down until 60 but A becomes free at 45, so J2 goes to A at 45.
        self.assertEqual(assigns['J2']['printer'], 'A')
        self.assertEqual(assigns['J2']['start_min'], 45)

    def test_transfer_tail_f07(self):
        # set short shift
        conn = db.connect(); conn.execute("UPDATE shifts SET duration_min=40 WHERE code='S1'"); conn.commit(); conn.close()
        service.import_orders_csv('S1', "code;model;minutes\nJ1;A;30\nJ2;B;30\n", actor='Начальник смены', filename='i.csv', command_id='c1')
        p = service.rebuild_plan('S1', actor='Лаборант', version='v1', command_id='c2')
        self.assertTrue(p['ok'])
        # J2 will end at 30 on B (ok) J1 ends 30 on A; both fit? 30<=40. Need overflow case
        conn = db.connect(); conn.execute("UPDATE shifts SET duration_min=20 WHERE code='S1'"); conn.commit(); conn.close()
        p = service.rebuild_plan('S1', actor='Лаборант', version='v1', command_id='c2b')
        tr = service.transfer_tail(shift_code='S1', next_shift_code='S2', actor='Начальник смены', command_id='c3', version='v1')
        self.assertTrue(tr['ok'])
        self.assertGreaterEqual(len(tr['moved']), 1)
        moved_codes = [m['order_code'] for m in tr['moved']]
        # moved orders should now be in S2
        s2 = [o['code'] for o in service.list_orders('S2')]
        for c in moved_codes:
            self.assertIn(c, s2)

    def test_saved_filter_and_report(self):
        service.import_orders_csv('S1', "code;model;minutes\nJ1;Корпус;45\n", actor='Начальник смены', filename='i.csv', command_id='c1')
        service.rebuild_plan('S1', actor='Лаборант', version='v1', command_id='c2')
        sf = service.save_filter(code='F1', client='C', payload={'shift_code':'S1'}, actor='Лаборант', command_id='c3')
        self.assertTrue(sf['ok'])
        rep = service.export_report_csv(filter_code='F1', use_snapshot=True, actor='Начальник смены')
        self.assertTrue(rep['ok'])
        self.assertIn('Код заказа', rep['csv_text'])
        self.assertIn('J1', rep['csv_text'])

    def test_p05_import_rollback_after_failure(self):
        # arm failure after first row write
        service.arm_fail_once('import_after_first_write')
        csv_text = "code;model;minutes\nJ1;Корпус;45\nJ2;Крепление;30\n"
        r = service.import_orders_csv('S1', csv_text, actor='Начальник смены', filename='input.csv', command_id='p05')
        self.assertFalse(r['ok'])
        # no partial data
        orders = service.list_orders('S1')
        self.assertEqual(len(orders), 0)
        # no success command stored (rolled back)
        conn = db.connect()
        cmd = conn.execute("SELECT * FROM commands WHERE command_id='p05'").fetchone()
        ev = conn.execute("SELECT * FROM events WHERE result='ok' AND action='import_create'").fetchall()
        conn.close()
        self.assertIsNone(cmd)
        self.assertEqual(len(ev), 0)
        # retry after failure disabled -> success once
        r2 = service.import_orders_csv('S1', csv_text, actor='Начальник смены', filename='input.csv', command_id='p05')
        self.assertTrue(r2['ok'])
        self.assertEqual(len(service.list_orders('S1')), 2)

    def test_create_orders_from_case(self):
        service.create_case(command_id='c1', case_id='CASE-1', kind='print_request', author='Автор модели',
                            payload={'model':'Корпус','copies':2,'minutes_per_copy':18,'promised_minute':75,'shift_code':'S1'})
        res = service.create_orders_from_case('CASE-1', actor='Лаборант', shift_code='S1', command_id='c2')
        self.assertTrue(res['ok'])
        self.assertEqual(res['count'], 2)
        orders = service.list_orders('S1')
        codes = [o['code'] for o in orders]
        self.assertIn('CASE-1-1', codes)
        self.assertIn('CASE-1-2', codes)

    def test_quality_record_and_rework_new_attempt(self):
        service.import_orders_csv('S1', "code;model;minutes\nJ1;Корпус;45\n", actor='Начальник смены', filename='i.csv', command_id='c1')
        service.rebuild_plan('S1', actor='Лаборант', version='v1', command_id='c2')
        service.start_order('J1', actor='Лаборант', command_id='c3')
        q = service.record_quality(command_id='q1', order_code='J1', actor='Контролёр изделий', measured_value=10.5,
                                   unit='mm', lower_bound=10.0, upper_bound=10.2, note='oversize', base_version=1)
        self.assertTrue(q['ok'])
        self.assertFalse(q['is_pass'])
        self.assertAlmostEqual(q['deviation'], 0.3, places=3)
        rw = service.send_to_rework(command_id='rw1', order_code='J1', actor='Контролёр изделий', base_version=1, reason='defect')
        self.assertTrue(rw['ok'])
        self.assertEqual(rw['new_attempt'], 2)
        o = service.get_order('J1')
        self.assertEqual(o['attempt_no'], 2)
        self.assertEqual(o['status'], 'queued')

    def test_export_snapshot_stable_after_change(self):
        service.import_orders_csv('S1', "code;model;minutes\nJ1;Корпус;45\n", actor='Начальник смены', filename='i.csv', command_id='c1')
        service.rebuild_plan('S1', actor='Лаборант', version='v1', command_id='c2')
        service.save_filter(code='SNAP1', client='C', payload={'shift_code':'S1'}, actor='Лаборант', command_id='c3')
        # change data
        service.start_order('J1', actor='Лаборант', command_id='c4')
        snap = service.export_report_csv(filter_code='SNAP1', use_snapshot=True, actor='Начальник смены')
        fresh = service.export_report_csv(filter_code='SNAP1', use_snapshot=False, actor='Начальник смены')
        # snapshot captured before start (status was assigned at snapshot time)
        self.assertIn('assigned', snap['csv_text'])
        self.assertNotIn('printing', snap['csv_text'])
        # fresh export sees current state
        self.assertIn('printing', fresh['csv_text'])

    def test_diagnostics(self):
        d = service.diagnostics()
        self.assertTrue(d['ok'])
        self.assertIn('schema_version', d)

    def test_downtime_requires_real_printer(self):
        service.import_orders_csv('S1', "code;model;minutes\nJ1;Корпус;45\n", actor='Начальник смены', filename='i.csv', command_id='c1')
        res = service.add_downtime(shift_code='S1', printer_code='X', from_min=0, to_min=10, reason='x', actor='Начальник смены', command_id='c2', apply_rebuild=False, version='v1')
        self.assertFalse(res['ok'])

    def test_transfer_blocks_too_long_model(self):
        conn = db.connect(); conn.execute("UPDATE shifts SET duration_min=20 WHERE code='S1'"); conn.execute("UPDATE shifts SET duration_min=30 WHERE code='S2'"); conn.commit(); conn.close()
        service.import_orders_csv('S1', "code;model;minutes\nJ1;Корпус;45\n", actor='Начальник смены', filename='i.csv', command_id='c1')
        service.rebuild_plan('S1', actor='Лаборант', version='v1', command_id='c2')
        tr = service.transfer_tail(shift_code='S1', next_shift_code='S2', actor='Начальник смены', command_id='c3', version='v1')
        self.assertTrue(tr['ok'])
        self.assertEqual(len(tr['blocked']), 1)
        self.assertEqual(tr['blocked'][0]['reason'], 'longer_than_shift')


if __name__ == '__main__':
    unittest.main()
