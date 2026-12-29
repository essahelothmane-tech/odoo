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
    ofas_program_year = fields.Integer('Programme annuel', readonly=True, copy=False, index=True)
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
    ofas_operation_ids = fields.One2many('ofas.request.operation', 'request_id', 'Check-list', copy=True)
    ofas_source_request_id = fields.Many2one(
        'maintenance.request', "OT d'origine", readonly=True, copy=False, index=True)
    ofas_anomaly_ids = fields.One2many(
        'maintenance.request', 'ofas_source_request_id', 'Demandes issues de la check-list', readonly=True)
    ofas_anomaly_count = fields.Integer('Anomalies', compute='_compute_ofas_anomaly_count')

    @api.depends('ofas_anomaly_ids')
    def _compute_ofas_anomaly_count(self):
        for request in self:
            request.ofas_anomaly_count = len(request.ofas_anomaly_ids)

    def action_view_ofas_anomalies(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': "Demandes d'intervention",
            'res_model': 'maintenance.request',
            'view_mode': 'list,form',
            'domain': [('ofas_source_request_id', '=', self.id)],
        }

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
    _description = "Ligne de check-list d'un ordre de travail"
    _order = 'sequence, id'

    request_id = fields.Many2one('maintenance.request', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char('Contrôle', required=True)
    component = fields.Char('Organe / composant')
    check_type = fields.Selection(
        [('check', 'Conforme / Anomalie'), ('measure', 'Mesure')],
        'Type de contrôle', required=True, default='check')
    uom = fields.Char('Unité')
    use_min = fields.Boolean('Limite basse')
    min_value = fields.Float('Mini')
    use_max = fields.Boolean('Limite haute')
    max_value = fields.Float('Maxi')
    create_di = fields.Boolean('DI si anomalie', default=True)
    limits = fields.Char('Limites', compute='_compute_limits')
    # texte et non nombre : une valeur vide (non relevée) reste distincte de zéro
    value = fields.Char('Valeur relevée', copy=False)
    result = fields.Selection(
        [('ok', 'Conforme'), ('anomaly', 'Anomalie'), ('na', 'Non applicable')],
        'Résultat', copy=False)
    done = fields.Boolean('Fait', copy=False)
    note = fields.Char('Observation', copy=False)
    anomaly_request_id = fields.Many2one(
        'maintenance.request', "Demande d'intervention", readonly=True, copy=False, ondelete='set null')

    @api.depends('use_min', 'min_value', 'use_max', 'max_value', 'uom')
    def _compute_limits(self):
        for line in self:
            parts = []
            if line.use_min:
                parts.append(f'≥ {line.min_value:g}')
            if line.use_max:
                parts.append(f'≤ {line.max_value:g}')
            line.limits = f"{' et '.join(parts)} {line.uom or ''}".strip() if parts else (line.uom or False)

    @api.onchange('value')
    def _onchange_value(self):
        for line in self:
            result = line._result_from_value()
            if result:
                line.result = result

    def _result_from_value(self):
        """Résultat déduit d'une mesure, ou False s'il n'y a ni mesure ni limite."""
        self.ensure_one()
        text = (self.value or '').strip()
        if self.check_type != 'measure' or not text:
            return False
        try:
            number = float(text.replace(' ', '').replace(',', '.'))
        except ValueError:
            raise ValidationError(f"« {text} » n'est pas un nombre (contrôle : {self.name}).") from None
        if not (self.use_min or self.use_max):
            return False
        outside = (self.use_min and number < self.min_value) or (self.use_max and number > self.max_value)
        return 'anomaly' if outside else 'ok'

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._apply_results()
        return lines

    def write(self, vals):
        result = super().write(vals)
        if {'value', 'result'} & vals.keys():
            self._apply_results(from_value='value' in vals)
        return result

    def _apply_results(self, from_value=True):
        for line in self:
            # une mesure hors limites prime : elle ne peut pas être déclarée conforme
            computed = line._result_from_value()
            if computed == 'anomaly' or (computed and from_value):
                if line.result != computed:
                    super(OfasRequestOperation, line).write({'result': computed})
            if line.result and not line.done:
                super(OfasRequestOperation, line).write({'done': True})
            if line.result == 'anomaly' and line.create_di and not line.anomaly_request_id:
                super(OfasRequestOperation, line).write(
                    {'anomaly_request_id': line._create_anomaly_request().id})

    def _create_anomaly_request(self):
        self.ensure_one()
        source = self.request_id
        symptom = [f'Contrôle : {self.name}']
        if self.component:
            symptom.append(f'Organe : {self.component}')
        if self.value:
            symptom.append(f'Valeur relevée : {self.value} {self.uom or ""}'.strip())
        if self.limits and (self.use_min or self.use_max):
            symptom.append(f'Limites : {self.limits}')
        if self.note:
            symptom.append(f'Observation : {self.note}')
        values = {
            'name': f'Anomalie - {self.name}' + (f' [{self.component}]' if self.component else ''),
            'equipment_id': source.equipment_id.id,
            'company_id': source.company_id.id,
            'maintenance_type': 'corrective',
            'priority': '3' if source.equipment_id.ofas_criticality == 'a' else '2',
            'owner_user_id': self.env.uid,
            'ofas_discipline': source.ofas_discipline,
            'ofas_symptom': '\n'.join(symptom),
            'ofas_source_request_id': source.id,
        }
        if source.maintenance_team_id:
            values['maintenance_team_id'] = source.maintenance_team_id.id
        # sudo : la demande doit être créée même si le technicien n'a pas accès à tout l'équipement
        return self.env['maintenance.request'].sudo().create(values)
