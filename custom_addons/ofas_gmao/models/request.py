from odoo import api, fields, models
from odoo.exceptions import ValidationError

from .gamme import DISCIPLINES

CLOSED = ('done', 'cancelled')


class MaintenanceRequest(models.Model):
    _inherit = 'maintenance.request'

    ofas_ref = fields.Char('N° OT', readonly=True, copy=False, index=True)
    ofas_discipline = fields.Selection(DISCIPLINES, 'Discipline')
    ofas_gamme_id = fields.Many2one('ofas.gamme', 'Gamme', readonly=True, index=True)
    ofas_due_date = fields.Date('Échéance gamme', readonly=True, copy=False)
    ofas_location_id = fields.Many2one(related='equipment_id.ofas_location_id', store=True)
    ofas_criticality = fields.Selection(related='equipment_id.ofas_criticality', store=True)
    ofas_backlog_state = fields.Selection([
        ('analyse', 'À analyser'),
        ('parts', 'Attente pièces'),
        ('shutdown', "Attente arrêt"),
        ('resources', 'Attente ressources'),
        ('ready', 'Prêt à planifier'),
        ('planned', 'Planifié'),
    ], 'Situation backlog', default='analyse', tracking=True, copy=False)
    ofas_age_days = fields.Integer('Ancienneté (jours)', compute='_compute_ofas_age_days')
    ofas_symptom = fields.Text('Symptôme constaté')
    ofas_cause = fields.Text('Cause', copy=False)
    ofas_work_done = fields.Text('Travaux réalisés', copy=False)
    ofas_hours = fields.Float('Temps passé (h)', copy=False)
    ofas_downtime = fields.Float("Arrêt de production (h)", copy=False)
    ofas_operation_ids = fields.One2many('ofas.request.operation', 'request_id', 'Opérations', copy=True)

    @api.depends('create_date', 'close_date', 'state')
    def _compute_ofas_age_days(self):
        today = fields.Date.context_today(self)
        for request in self:
            end = (request.state in CLOSED and request.close_date) or today
            start = request.create_date.date() if request.create_date else today
            request.ofas_age_days = max((end - start).days, 0)

    @api.model_create_multi
    def create(self, vals_list):
        requests = super().create(vals_list)
        for request in requests.filtered(lambda r: not r.ofas_ref):
            code = 'ofas.ot.preventive' if request.maintenance_type == 'preventive' else 'ofas.ot.corrective'
            request.ofas_ref = self.env['ir.sequence'].sudo().next_by_code(code)
        requests._check_ofas_report()
        return requests

    def write(self, vals):
        result = super().write(vals)
        if vals.get('state') == 'done':
            self._check_ofas_report()
        return result

    def _check_ofas_report(self):
        for request in self:
            if (request.state == 'done' and request.maintenance_type == 'corrective'
                    and not (request.ofas_work_done or '').strip()):
                raise ValidationError(
                    "Renseignez les « Travaux réalisés » avant de clôturer l'OT correctif : "
                    "c'est la base de l'historique de fiabilité.")


class OfasRequestOperation(models.Model):
    _name = 'ofas.request.operation'
    _description = "Opération d'un ordre de travail"
    _order = 'sequence, id'

    request_id = fields.Many2one('maintenance.request', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char('Opération', required=True)
    component = fields.Char('Organe / composant')
    done = fields.Boolean('Fait', copy=False)
    note = fields.Char('Observation', copy=False)
