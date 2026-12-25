"""Données fictives, à titre d'exemple uniquement."""
import io

import openpyxl
from dateutil.relativedelta import relativedelta

from odoo import fields
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, new_test_user, tagged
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

    def test_corrective_needs_report_to_close(self):
        request = self.env['maintenance.request'].create({'name': 'Panne exemple', 'equipment_id': self.equipment.id})
        self.assertTrue(request.ofas_ref.startswith('OT-C-'))
        with self.assertRaises(ValidationError):
            request.state = 'done'
        request.write({'ofas_work_done': 'Remplacement', 'state': 'done'})
        self.assertEqual(request.close_date, self.today)

    def test_plain_user_can_report_and_tick_own_operations(self):
        user = new_test_user(self.env, login='ofas_operator', groups='base.group_user')
        request = self.env['maintenance.request'].with_user(user).create({
            'name': 'Demande exemple', 'equipment_id': self.equipment.id,
            'ofas_operation_ids': [fields.Command.create({'name': 'Vérifier'})],
        })
        request.ofas_operation_ids.done = True
        self.assertTrue(request.ofas_ref)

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
