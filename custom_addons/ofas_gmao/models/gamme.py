from datetime import datetime, time

import pytz
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

DISCIPLINES = [
    ('mechanical', 'Mécanique'),
    ('electrical', 'Électrique'),
    ('instrumentation', 'Instrumentation'),
    ('other', 'Autre'),
]
# Réglages de contrôle recopiés de la gamme vers l'OT
CHECK_FIELDS = ('check_type', 'uom', 'use_min', 'min_value', 'use_max', 'max_value', 'create_di')


class OfasGamme(models.Model):
    _name = 'ofas.gamme'
    _inherit = ['mail.thread']
    _description = 'Gamme de maintenance préventive'
    _order = 'next_date, code, id'

    code = fields.Char('Code', copy=False, index=True)
    name = fields.Char('Intitulé', required=True)
    equipment_id = fields.Many2one('maintenance.equipment', 'Équipement', required=True, index=True, ondelete='restrict')
    location_id = fields.Many2one(related='equipment_id.ofas_location_id', store=True)
    company_id = fields.Many2one('res.company', 'Société', default=lambda self: self.env.company)
    discipline = fields.Selection(DISCIPLINES, 'Discipline', required=True, default='mechanical')
    team_id = fields.Many2one('maintenance.team', 'Équipe')
    interval = fields.Integer('Tous les', required=True, default=1)
    unit = fields.Selection(
        [('day', 'Jours'), ('week', 'Semaines'), ('month', 'Mois'), ('year', 'Ans')],
        'Unité', required=True, default='month')
    next_date = fields.Date('Prochaine échéance', tracking=True)
    lead_days = fields.Integer("Créer l'OT (jours avant)", default=7)
    duration = fields.Float('Durée prévue (h)')
    workers = fields.Integer('Effectif', default=1)
    condition = fields.Selection([('running', 'En marche'), ('stopped', "À l'arrêt")], "État de l'équipement")
    lockout = fields.Boolean('Consignation requise')
    state = fields.Selection(
        [('draft', 'À valider'), ('validated', 'Validée')], 'Statut',
        required=True, default='draft', copy=False, tracking=True)
    operation_ids = fields.One2many('ofas.gamme.operation', 'gamme_id', 'Opérations', copy=True)
    request_ids = fields.One2many('maintenance.request', 'ofas_gamme_id', 'Ordres de travail')
    request_count = fields.Integer("Nombre d'OT", compute='_compute_request_count')
    active = fields.Boolean(default=True)

    _code_unique = models.Constraint('unique(code)', 'Ce code de gamme existe déjà.')
    _interval_positive = models.Constraint('CHECK(interval > 0)', 'La périodicité doit être supérieure à zéro.')

    def _compute_request_count(self):
        for gamme in self:
            gamme.request_count = len(gamme.request_ids)

    def action_validate(self):
        if self.filtered(lambda g: not g.next_date):
            raise UserError("Renseignez la prochaine échéance avant de valider la gamme.")
        self.state = 'validated'

    def action_reset_draft(self):
        self.state = 'draft'

    def _has_open_request(self):
        self.ensure_one()
        return bool(self.env['maintenance.request'].search_count([
            ('ofas_gamme_id', '=', self.id),
            ('state', 'not in', ['done', 'cancelled']),
            # les OT d'un programme annuel ne bloquent pas la génération au fil de l'eau
            ('ofas_program_year', '=', False),
        ], limit=1))

    def _programmed(self):
        """Indique si une échéance est déjà couverte par un programme annuel.

        Une gamme quotidienne peut n'être programmée que sur un mois : seuls ces jours
        sont couverts. Les autres gammes sont programmées pour l'année entière.
        """
        self.ensure_one()
        groups = self.env['maintenance.request']._read_group(
            [('ofas_gamme_id', '=', self.id), ('ofas_program_year', '!=', False)],
            ['ofas_program_year', 'ofas_due_date:day'])
        if self.unit == 'day' and self.interval == 1:
            dates = {due for _year, due in groups}
            return lambda day: day in dates
        years = {year for year, _due in groups}
        return lambda day: day.year in years

    def _skip_programmed(self):
        """Avance la prochaine échéance au-delà de ce que le programme annuel couvre."""
        for gamme in self:
            base = gamme.next_date
            if not base:
                continue
            covered = gamme._programmed()
            step = relativedelta(**{f'{gamme.unit}s': gamme.interval})
            day, count = base, 0
            while covered(day):
                count += 1
                day = base + step * count
            if count:
                gamme.next_date = day

    def _prepare_request_values(self):
        self.ensure_one()
        # 08:00 heure locale de l'usine, stockée en UTC
        tz = pytz.timezone(self.env.user.tz or 'Africa/Casablanca')
        start = tz.localize(datetime.combine(self.next_date, time(8))).astimezone(pytz.utc).replace(tzinfo=None)
        values = {
            'name': self.name,
            'equipment_id': self.equipment_id.id,
            'company_id': (self.company_id or self.env.company).id,
            'maintenance_type': 'preventive',
            'recurring_maintenance': False,
            'ofas_gamme_id': self.id,
            'ofas_discipline': self.discipline,
            'ofas_due_date': self.next_date,
            'schedule_date': start,
            'schedule_end': start + relativedelta(seconds=round((self.duration or 1) * 3600)),
            'ofas_operation_ids': [fields.Command.create({
                'sequence': op.sequence, 'name': op.name, 'component': op.component,
                **{field: op[field] for field in CHECK_FIELDS},
            }) for op in self.operation_ids],
        }
        if self.team_id:
            values['maintenance_team_id'] = self.team_id.id
        return values

    def _generate_request(self):
        """Crée l'OT de l'échéance courante, puis avance l'échéance.

        Un seul OT ouvert par gamme : tant qu'il n'est pas clôturé, rien n'est créé.
        Les échéances dépassées entre-temps sont regroupées dans un seul OT en retard.
        """
        requests = self.env['maintenance.request']
        today = fields.Date.context_today(self)
        for gamme in self:
            gamme._skip_programmed()
            if not gamme.next_date or not gamme.equipment_id.active or gamme._has_open_request():
                continue
            requests |= requests.create(gamme._prepare_request_values())
            step = relativedelta(**{f'{gamme.unit}s': gamme.interval})
            count = 1
            # calcul depuis l'échéance initiale : évite la dérive des fins de mois
            while (following := gamme.next_date + step * count) <= today:
                count += 1
            gamme.next_date = following
            gamme._skip_programmed()
        return requests

    def action_generate_request(self):
        if self.filtered(lambda g: g.state != 'validated'):
            raise UserError("Seules les gammes validées peuvent générer des OT.")
        requests = self._generate_request()
        if not requests:
            raise UserError("Aucun OT créé : un OT est déjà ouvert, l'échéance est vide ou l'équipement est archivé.")
        return {
            'type': 'ir.actions.act_window',
            'name': 'OT créés',
            'res_model': 'maintenance.request',
            'view_mode': 'list,form',
            'domain': [('id', 'in', requests.ids)],
        }

    @api.model
    def _cron_generate_requests(self):
        today = fields.Date.context_today(self)
        gammes = self.search([('state', '=', 'validated'), ('next_date', '!=', False)])
        gammes._skip_programmed()
        due = gammes.filtered(
            lambda g: g.next_date <= today + relativedelta(days=g.lead_days))
        due._generate_request()


class OfasGammeOperation(models.Model):
    _name = 'ofas.gamme.operation'
    _description = 'Opération de gamme'
    _order = 'sequence, id'

    gamme_id = fields.Many2one('ofas.gamme', required=True, ondelete='cascade', index=True)
    sequence = fields.Integer(default=10)
    name = fields.Char('Opération', required=True)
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

    @api.constrains('use_min', 'min_value', 'use_max', 'max_value')
    def _check_limits(self):
        for operation in self:
            if operation.use_min and operation.use_max and operation.min_value > operation.max_value:
                raise ValidationError("La limite basse dépasse la limite haute : " + operation.name)
