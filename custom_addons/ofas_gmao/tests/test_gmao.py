"""Données fictives, à titre d'exemple uniquement."""
import ast
import io
from unittest.mock import patch

import openpyxl
from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.fields import Domain
from odoo.tests import HttpCase, TransactionCase, new_test_user, tagged
from odoo.tools import BinaryBytes


@tagged('post_install', '-at_install')
class TestOfasGmao(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.site = cls.env['ofas.location'].create({'code': 'EX', 'name': 'Site exemple', 'level': 'site'})
        cls.zone = cls.env['ofas.location'].create({'code': 'EX-Z1', 'name': 'Zone exemple', 'parent_id': cls.site.id})
        cls.equipment = cls.env['maintenance.equipment'].create({'name': 'EX-BC-1 - Convoyeur exemple'})
        cls.team = cls.env['maintenance.team'].create({'name': 'Équipe exemple'})
        cls.today = fields.Date.context_today(cls.equipment)

    def _gamme(self, **values):
        return self.env['ofas.gamme'].create({
            'name': 'Contrôle exemple', 'equipment_id': self.equipment.id, 'team_id': self.team.id,
            'interval': 1, 'unit': 'week', 'next_date': self.today, 'duration': 1.5,
            'operation_ids': [fields.Command.create({'name': 'Contrôle visuel'})],
            **values,
        })

    def test_tag_location_and_completeness(self):
        self.assertEqual(self.equipment.ofas_tag, 'EX-BC-1')
        self.assertIn('localisation', self.equipment.ofas_missing)
        self.equipment.write({'ofas_location_id': self.zone.id, 'ofas_criticality': 'a'})
        self.assertEqual(self.zone.complete_name, 'EX Site exemple / EX-Z1 Zone exemple')
        self.assertEqual(self.site.equipment_count, 1)
        self.assertNotIn('localisation', self.equipment.ofas_missing)
        with self.assertRaises(UserError):
            self.site.parent_id = self.zone

    def test_empty_effective_date_in_import(self):
        equipment = self.env['maintenance.equipment'].create({'name': 'EX-2 - Exemple', 'effective_date': False})
        self.assertEqual(equipment.effective_date, self.today)

    def test_draft_gamme_generates_nothing(self):
        gamme = self._gamme()
        self.env['ofas.gamme']._cron_generate_requests()
        self.assertFalse(gamme.request_ids)
        with self.assertRaises(UserError):
            gamme.action_generate_request()

    def test_generation_one_open_request_and_no_pile_up(self):
        gamme = self._gamme(next_date=self.today - relativedelta(weeks=3, days=1))
        due = gamme.next_date
        gamme.action_validate()
        self.env['ofas.gamme']._cron_generate_requests()
        request = gamme.request_ids
        self.assertEqual(len(request), 1)
        self.assertTrue(request.ofas_ref.startswith('OT-P-'))
        self.assertEqual(request.ofas_due_date, due)
        self.assertEqual(request.maintenance_team_id, self.team)
        self.assertEqual(request.duration, 1.5)
        self.assertEqual(request.ofas_operation_ids.name, 'Contrôle visuel')
        self.assertEqual(gamme.next_date, due + relativedelta(weeks=4))
        gamme.next_date = self.today
        self.env['ofas.gamme']._cron_generate_requests()
        self.assertEqual(len(gamme.request_ids), 1)
        request.state = 'done'
        self.env['ofas.gamme']._cron_generate_requests()
        self.assertEqual(len(gamme.request_ids), 2)

    def test_checklist_anomaly_creates_one_intervention_request(self):
        gamme = self._gamme(operation_ids=[
            fields.Command.create({'name': 'Contrôle visuel', 'component': 'Bande'}),
            fields.Command.create({'name': 'Température palier', 'check_type': 'measure', 'uom': '°C',
                                   'use_max': True, 'max_value': 70}),
            fields.Command.create({'name': 'Sans demande', 'create_di': False}),
        ])
        gamme.action_validate()
        request = gamme._generate_request()
        visual, temperature, silent = request.ofas_operation_ids
        self.assertEqual((temperature.check_type, temperature.max_value), ('measure', 70))
        temperature.value = '65,5'
        self.assertEqual(temperature.result, 'ok')
        self.assertFalse(request.ofas_anomaly_ids)
        temperature.value = '82'
        self.assertEqual(temperature.result, 'anomaly')
        temperature.result = 'ok'
        self.assertEqual(temperature.result, 'anomaly')
        visual.write({'result': 'anomaly', 'note': 'Déchirure'})
        visual.write({'result': 'anomaly'})
        silent.result = 'anomaly'
        self.assertEqual(len(request.ofas_anomaly_ids), 2)
        di = visual.anomaly_request_id
        self.assertEqual((di.maintenance_type, di.equipment_id, di.ofas_source_request_id),
                         ('corrective', self.equipment, request))
        self.assertIn('Déchirure', di.ofas_symptom)
        self.assertTrue(di.ofas_ref.startswith('OT-C-'))
        with self.assertRaises(ValidationError):
            temperature.value = 'chaud'

    def test_technician_anomaly_creates_request(self):
        user = new_test_user(self.env, login='ofas_tech', groups='ofas_gmao.group_technician')
        request = self.env['maintenance.request'].create({
            'name': 'Ronde exemple', 'maintenance_type': 'preventive', 'equipment_id': self.equipment.id, 'user_ids': [fields.Command.set(user.ids)],
            'ofas_operation_ids': [fields.Command.create({'name': 'Fuite'})],
        })
        line = request.with_user(user).ofas_operation_ids
        line.result = 'anomaly'
        self.assertEqual(line.anomaly_request_id.sudo().owner_user_id, user)

    def test_corrective_needs_report_to_close(self):
        request = self.env['maintenance.request'].create({'name': 'Panne exemple', 'equipment_id': self.equipment.id})
        self.assertTrue(request.ofas_ref.startswith('OT-C-'))
        with self.assertRaises(ValidationError):
            request.state = 'done'
        request.write({'ofas_work_done': 'Remplacement', 'state': 'done'})
        self.assertEqual(request.close_date, self.today)

    def test_plain_user_reports_but_does_not_fill_checklists(self):
        user = new_test_user(self.env, login='ofas_operator', groups='base.group_user')
        request = self.env['maintenance.request'].with_user(user).create(
            {'name': 'Demande exemple', 'equipment_id': self.equipment.id})
        self.assertTrue(request.ofas_ref)
        with self.assertRaises(AccessError):
            request.ofas_operation_ids = [fields.Command.create({'name': 'Vérifier'})]

    def test_planning_shows_orders_and_forecast(self):
        monday = self.today + relativedelta(days=7 - self.today.weekday())
        gamme = self._gamme(next_date=monday, unit='day', interval=2, workers=2)
        gamme.action_validate()
        planning = self.env['ofas.planning']
        data = planning.get_data(monday + relativedelta(days=3), team_id=self.team.id)
        self.assertEqual((data['start'], data['count'], data['hours']), (monday, 4, 12.0))
        gamme._generate_request()
        data = planning.get_data(monday, team_id=self.team.id)
        cells = data['zones'][0]['rows'][0]['cells']
        self.assertEqual((data['row_count'], cells[0]['status'], cells[2]['status']), (1, 'planned', 'forecast'))
        data = planning.get_data(monday, team_id=self.team.id, forecast=False)
        self.assertEqual(data['count'], 1)
        data = planning.get_data(monday + relativedelta(weeks=8), team_id=self.team.id)
        self.assertEqual(data['late_count'], 0)

    def test_annual_program_levels_load_and_does_not_duplicate(self):
        year = self.today.year + 1
        gammes = self._gamme(unit='week', duration=2) | self._gamme(unit='week', duration=2)
        daily = self._gamme(unit='day')
        monthly = self._gamme(unit='month', next_date=self.today)
        (gammes | daily | monthly).action_validate()
        this_year = monthly._generate_request()
        january = self._gamme(unit='month', next_date=fields.Date.to_date(f'{year}-01-05'))
        january.action_validate()
        early = january._generate_request()
        wizard = self.env['ofas.program'].create({'year': year})
        wizard.action_generate()
        first, second = gammes
        dates = [set(g.request_ids.mapped('ofas_due_date')) for g in (first, second)]
        self.assertIn(len(dates[0]), (52, 53))
        self.assertFalse(dates[0] & dates[1], 'les deux gammes hebdomadaires doivent tomber des jours différents')
        self.assertTrue(all(day.weekday() < 5 for day in dates[0] | dates[1]))
        self.assertFalse(daily.request_ids)
        # l'OT en cours de cette année reste à sa date ; celui de janvier est replacé
        self.assertFalse(this_year.ofas_program_year)
        self.assertEqual(this_year.ofas_due_date, self.today)
        self.assertEqual(len(monthly.request_ids), 13)
        self.assertEqual(early.ofas_program_year, year)
        self.assertEqual(len(january.request_ids), 12)
        domain = self.env.ref('ofas_gmao.backlog_preventive_action').domain
        backlog = self.env['maintenance.request'].search(Domain(ast.literal_eval(domain)))
        self.assertFalse(backlog & gammes.request_ids.filtered(lambda r: r.ofas_due_date.month == 12))
        # l'échéance de cette année reste à générer, celles de l'année programmée sont sautées
        self.assertEqual(first.next_date, self.today)
        first._generate_request()
        self.assertGreater(first.next_date.year, year)
        count = len((gammes | monthly).request_ids)
        self.env['ofas.program'].create({'year': year}).action_generate()
        self.assertEqual(len((gammes | monthly).request_ids), count)

    def test_preventive_orders_are_not_intervention_requests(self):
        Request = self.env['maintenance.request'].with_context(default_maintenance_type='preventive')
        order = Request.create({
            'name': 'Ronde exemple', 'equipment_id': self.equipment.id, 'ofas_status': 'di_new'})
        self.assertEqual(order.ofas_status, 'cree')
        self.assertEqual(order._creation_message(), "Ordre de travail préventif créé")
        with self.assertRaises(ValidationError):
            order.with_context(default_maintenance_type=False).sudo().write({'ofas_status': 'di_new'})
        demand = self.env['maintenance.request'].create(
            {'name': 'Panne exemple', 'equipment_id': self.equipment.id, 'maintenance_type': 'corrective'})
        self.assertEqual(demand.ofas_status, 'di_new')
        for kind, expected in (('preventive', order), ('corrective', demand)):
            domain = Domain(ast.literal_eval(self.env.ref(f'ofas_gmao.backlog_{kind}_action').domain))
            self.assertEqual(self.env['maintenance.request'].search(
                domain & Domain('id', 'in', (order | demand).ids)), expected)

    def test_named_technicians_without_account(self):
        technician = self.env['ofas.technician'].create({'name': 'Intervenant Exemple', 'team_id': self.team.id})
        monday = self.today - relativedelta(days=self.today.weekday())
        order = self.env['maintenance.request'].create({
            'name': 'Ronde exemple', 'maintenance_type': 'preventive', 'equipment_id': self.equipment.id,
            'maintenance_team_id': self.team.id, 'schedule_date': fields.Datetime.to_datetime(monday) + relativedelta(hours=9),
            'ofas_human_ids': [fields.Command.create({'category': 'human', 'technician_id': technician.id})],
        })
        self.assertEqual(order.ofas_human_ids.name, 'Intervenant Exemple')
        self.assertFalse(order.ofas_human_ids.user_id)
        data = self.env['ofas.planning'].get_data(monday, forecast=False, team_id=self.team.id)
        self.assertEqual([row['resources'] for zone in data['zones'] for row in zone['rows']], ['Intervenant Exemple'])

    def test_annual_program_daily_on_one_month(self):
        year = self.today.year + 1
        daily = self._gamme(unit='day', next_date=self.today)
        daily.action_validate()
        for _run in range(2):
            self.env['ofas.program'].create({'year': year, 'daily_month': '1'}).action_generate()
        dates = daily.request_ids.mapped('ofas_due_date')
        self.assertEqual((len(dates), len(set(dates))), (31, 31))
        # les jours qui précèdent le mois programmé restent à générer
        self.assertEqual(daily.next_date, self.today)
        daily.next_date = fields.Date.to_date(f'{year}-01-01')
        daily._skip_programmed()
        self.assertEqual(daily.next_date, fields.Date.to_date(f'{year}-02-01'))

    def test_annual_program_timetable_capacity_and_replan(self):
        year = self.today.year + 1
        self.team.write({'ofas_headcount': 1})
        gammes = self.env['ofas.gamme']
        for _index in range(3):
            gammes |= self._gamme(unit='month', duration=2)
        daily = self._gamme(unit='day', duration=1) | self._gamme(unit='day', duration=1)
        (gammes | daily).action_validate()
        self.env['ofas.program'].create({'year': year, 'daily_month': '1'}).action_generate()
        january = fields.Date.to_date(f'{year}-01-10')
        starts = daily.request_ids.filtered(lambda r: r.ofas_due_date == january).mapped('schedule_date')
        self.assertEqual(len(set(starts)), 2, 'une seule personne : les deux tournées se suivent')
        before = (gammes | daily).request_ids
        self.env['ofas.program'].create({'year': year, 'daily_month': '1', 'replan': True}).action_generate()
        self.assertEqual((gammes | daily).request_ids, before)
        data = self.env['ofas.planning'].get_data(january, team_id=self.team.id)
        self.assertEqual(data['capacity'][0]['available'], 8)
        self.assertEqual(data['capacity'][0]['days'][6], {'hours': 2, 'rate': 25})

    def _user(self, login, group):
        return self.env['res.users'].create(
            {'name': login, 'login': login, 'group_ids': [fields.Command.set([self.env.ref(group).id])]})

    def test_workflow_statuses_roles_and_required_data(self):
        requester = self._user('demandeur', 'base.group_user')
        technician = self._user('technicien', 'ofas_gmao.group_technician')
        planner = self._user('planificateur', 'ofas_gmao.group_planner')
        self.team.member_ids = technician
        request = self.env['maintenance.request'].with_user(requester).create({
            'name': 'Fuite exemple', 'equipment_id': self.equipment.id, 'maintenance_team_id': self.team.id})
        self.assertEqual(request.ofas_status, 'di_new')

        def move(user, status, **values):
            request.with_user(user).write({'ofas_status': status, **values})

        with self.assertRaises(UserError):
            move(requester, 'cree')
        with self.assertRaises(UserError):
            request.with_user(requester).write({'state': 'done'})
        with self.assertRaises(UserError):
            move(planner, 'planned')
        move(planner, 'cree')
        move(planner, 'crpr', ofas_wait='atpd')
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            move(planner, 'sopl')
        move(planner, 'sopl', ofas_tasks='Remplacer le joint',
             ofas_resource_ids=[fields.Command.create({'name': 'Joint', 'category': 'parts'})])
        move(planner, 'planned', schedule_date=fields.Datetime.now(),
             schedule_end=fields.Datetime.now() + relativedelta(hours=2))
        with self.assertRaises(UserError):
            move(requester, 'running')
        move(technician, 'running')
        self.assertFalse(request.ofas_wait)
        move(technician, 'done_exec', ofas_work_done='Joint remplacé', ofas_hours=1)
        with self.assertRaises(UserError):
            move(technician, 'closed', ofas_closure_notes='Vu')
        move(planner, 'closed', ofas_closure_notes='Essai sans fuite')
        self.assertEqual(request.state, 'done')

    def test_method_pdf_human_resources_and_new_request_notice(self):
        planner = self._user('planificateur4', 'ofas_gmao.group_planner')
        technician = self._user('technicien4', 'ofas_gmao.group_technician')
        with patch.object(type(planner), '_bus_send', autospec=True) as send:
            request = self.env['maintenance.request'].create(
                {'name': 'Panne exemple', 'equipment_id': self.equipment.id, 'maintenance_type': 'corrective'})
        notified = [call.args[0] for call in send.call_args_list if call.args[1] == 'ofas_gmao/new_request']
        self.assertIn(planner, notified)
        self.assertNotIn(technician, notified)

        request.with_user(planner).write({'ofas_human_ids': [fields.Command.create(
            {'category': 'human', 'user_id': technician.id, 'quantity': 2})]})
        self.assertEqual(request.ofas_human_ids.name, technician.name)
        self.assertFalse(request.ofas_resource_ids)
        self.assertIn(technician, request.user_ids)

        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            request.ofas_method_file = BinaryBytes(b'pas un pdf')
        request.ofas_method_file = BinaryBytes(b'%PDF-1.4 exemple')

    def test_checklist_is_preventive_and_filled_by_inspector(self):
        inspector = self._user('inspecteur', 'ofas_gmao.group_inspector')
        requester = self._user('demandeur5', 'base.group_user')
        self.team.member_ids = inspector
        gamme = self._gamme()
        gamme.action_validate()
        request = gamme._generate_request()
        line = request.ofas_operation_ids
        request.with_user(inspector).write(
            {'ofas_operation_ids': [fields.Command.update(line.id, {'result': 'anomaly'})]})
        self.assertEqual(line.result, 'anomaly')
        self.assertTrue(line.anomaly_request_id)
        with self.assertRaises(UserError):
            request.with_user(inspector).write({'ofas_work_done': 'x'})
        with self.assertRaises(UserError):
            request.with_user(inspector).write({'ofas_status': 'running'})
        with self.assertRaises(UserError):
            line.with_user(inspector).name = 'Autre'
        corrective = line.anomaly_request_id
        corrective.ofas_operation_ids = [fields.Command.create({'name': 'Exemple'})]
        with self.assertRaises(UserError):
            corrective.ofas_operation_ids.with_user(self._user('planif5', 'ofas_gmao.group_planner')).result = 'ok'
        with self.assertRaises((UserError, AccessError)):
            line.with_user(requester).result = 'ok'

    def test_requester_reaches_the_maintenance_app(self):
        requester = self._user('demandeur3', 'base.group_user')
        menus = self.env['ir.ui.menu'].with_user(requester)
        app = self.env.ref('maintenance.menu_maintenance_title')
        self.assertIn(app.id, [menu['id'] for menu in menus.load_menus_root()['children']])
        visible = menus._visible_menu_ids()
        self.assertIn(self.env.ref('ofas_gmao.menu_my_requests').id, visible)
        self.assertNotIn(self.env.ref('ofas_gmao.menu_backlog').id, visible)

    def test_parts_issued_from_stock(self):
        technician = self._user('technicien2', 'ofas_gmao.group_technician')
        self.team.member_ids = technician
        product = self.env['product.product'].create({'name': 'Roulement exemple', 'is_storable': True})
        stock = self.env.ref('stock.warehouse0').lot_stock_id
        self.env['stock.quant']._update_available_quantity(product, stock, 5)
        gamme = self._gamme()
        gamme.action_validate()
        request = gamme._generate_request()
        request.ofas_resource_ids = [fields.Command.create({'product_id': product.id, 'quantity': 8})]
        line = request.ofas_resource_ids
        self.assertEqual((line.location_id, line.qty_available, line.availability), (stock, 5, 'order'))
        with self.assertRaises(UserError):
            request.with_user(technician).action_ofas_issue_parts()
        line.quantity = 2
        request.with_user(technician).action_ofas_issue_parts()
        self.assertEqual((line.move_id.state, line.move_id.origin, line.qty_available),
                         ('done', request.ofas_ref, 3))
        with self.assertRaises(UserError):
            line.with_user(technician).unlink()
        with self.assertRaises(UserError):
            request.write({'ofas_status': 'cancelled'})

    def test_import(self):
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append(['Sujets', 'Équipement', 'Équipe', 'Date planifiée', 'Répéter tou(te)s les', "Répéter jusqu'au"])
        subject = ('EX-001 — Gamme EX-BC-1 - Mécanique - Mensuel\nDiscipline : Mécanique\n'
                   'Durée prévue : 30 min — Effectif : 2\nOPÉRATIONS À RÉALISER :\n'
                   '01. Contrôle usure [Bande]\n02. Contrôle fixation')
        sheet.append([subject, self.equipment.name, self.team.name, '2030-01-07 08:00:00', 1, 'Mois'])
        sheet.append(['EX-002 — Inconnu', 'Absent', '', None, 1, 'Mois'])
        output = io.BytesIO()
        book.save(output)
        wizard = self.env['ofas.gamme.import'].create({'file': BinaryBytes(output.getvalue())})
        wizard.action_import()
        gamme = self.env['ofas.gamme'].search([('code', '=', 'EX-001')])
        self.assertEqual((gamme.state, gamme.discipline, gamme.duration, gamme.workers), ('draft', 'mechanical', 0.5, 2))
        self.assertEqual(gamme.operation_ids.mapped('component'), ['Bande', False])
        self.assertIn('introuvable', wizard.report)
        wizard.action_import()
        self.assertEqual(len(gamme.operation_ids), 2)


@tagged('post_install', '-at_install')
class TestOfasPlanningPage(HttpCase):

    def test_page_renders_and_requires_login(self):
        response = self.url_open('/ofas/planning', allow_redirects=False)
        self.assertNotEqual(response.status_code, 200)
        self.authenticate('admin', 'admin')
        response = self.url_open('/ofas/planning?week=2027-W01&weeks=2&team=x')
        self.assertEqual(response.status_code, 200)
        self.assertIn('du 04/01/2027 au 17/01/2027', response.text)
