from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

from .gamme import DISCIPLINES
from .resource import ISSUE_STATUSES
from .workflow import NATIVE_STATE, STATUSES, TRANSITIONS, WAITING_STATUSES, WAITS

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
    ofas_status = fields.Selection(
        STATUSES, 'Statut', default=lambda self: self._default_ofas_status(), required=True, index=True, tracking=True, copy=False)
    ofas_wait = fields.Selection(WAITS, 'En attente de', tracking=True, copy=False)
    # préparation
    ofas_technical_description = fields.Text('Description technique')
    ofas_tasks = fields.Text('Opérations à réaliser', copy=True)
    ofas_method = fields.Text('Mode opératoire')
    ofas_skills = fields.Char('Compétences requises')
    ofas_safety = fields.Text('Consignation / sécurité / HSE')
    ofas_constraints = fields.Text("Contraintes d'exploitation")
    ofas_resource_ids = fields.One2many(
        'ofas.request.resource', 'request_id', 'Pièces et matériel',
        domain=[('category', '!=', 'human')], copy=True)
    ofas_human_ids = fields.One2many(
        'ofas.request.resource', 'request_id', 'Ressources humaines',
        domain=[('category', '=', 'human')], copy=True)
    ofas_method_file = fields.Binary('Mode opératoire (PDF)', attachment=True, copy=True)
    ofas_method_filename = fields.Char('Nom du fichier', copy=True)
    ofas_closure_notes = fields.Text('Notes de clôture', copy=False)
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

    def _default_ofas_status(self):
        # un préventif est un ordre de travail : il ne passe pas par une demande d'intervention
        return 'cree' if self.env.context.get('default_maintenance_type') == 'preventive' else 'di_new'

    @api.constrains('maintenance_type', 'ofas_status')
    def _check_ofas_preventive_status(self):
        for request in self:
            if request.maintenance_type == 'preventive' and request.ofas_status in ('di_new', 'di_refused'):
                raise ValidationError("Une demande d'intervention est toujours corrective.")

    def _creation_message(self):
        self.ensure_one()
        if self.maintenance_type == 'preventive':
            return "Ordre de travail préventif créé"
        return "Demande d'intervention créée"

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

    @api.constrains('ofas_method_file')
    def _check_ofas_method_file(self):
        for request in self:
            if request.ofas_method_file and not request.ofas_method_file.content.startswith(b'%PDF'):
                raise ValidationError("Le mode opératoire doit être un fichier PDF.")

    def _ofas_notify_new_corrective(self):
        """Avertit préparateurs et responsables des nouvelles demandes correctives."""
        demands = self.filtered(lambda r: r.ofas_status == 'di_new' and r.maintenance_type == 'corrective')
        if not demands:
            return
        planners = self.env.ref('ofas_gmao.group_planner').sudo().all_user_ids
        for request in demands:
            message = {'id': request.id, 'title': f'{request.ofas_ref} - {request.name}',
                       'equipment': request.sudo().equipment_id.display_name or ''}
            for user in planners.filtered(lambda u: request.company_id in u.company_ids):
                user._bus_send('ofas_gmao/new_request', message)

    def _ofas_has_role(self, role):
        self.ensure_one()
        user = self.env.user
        if user.has_group('ofas_gmao.group_planner'):
            return True
        if role == 'technician':
            return user.has_group('ofas_gmao.group_technician')
        return role == 'requester' and self.owner_user_id == user

    def _ofas_initial_status(self, vals):
        if vals.get('state') in ('done', 'cancelled'):
            return 'closed' if vals['state'] == 'done' else 'cancelled'
        if vals.get('ofas_gamme_id'):
            return 'planned'
        kind = vals.get('maintenance_type') or self.env.context.get('default_maintenance_type')
        return 'cree' if kind == 'preventive' else 'di_new'

    @api.model_create_multi
    def create(self, vals_list):
        planner = self.env.su or self.env.user.has_group('ofas_gmao.group_planner')
        for vals in vals_list:
            if not planner:
                # un demandeur ou un technicien n'ouvre qu'une demande d'intervention
                kind = vals.get('maintenance_type') or self.env.context.get('default_maintenance_type')
                if (kind == 'preventive' or vals.get('ofas_status', 'di_new') != 'di_new'
                        or vals.get('state', 'normal') != 'normal'):
                    raise UserError("Vous pouvez seulement créer une demande d'intervention.")
                vals['ofas_status'] = 'di_new'
            vals.setdefault('ofas_status', self._ofas_initial_status(vals))
            kind = vals.get('maintenance_type') or self.env.context.get('default_maintenance_type')
            if kind == 'preventive' and vals['ofas_status'] == 'di_new':
                vals['ofas_status'] = 'cree'
        requests = super().create(vals_list)
        for request in requests.filtered(lambda r: not r.ofas_ref):
            code = 'ofas.ot.preventive' if request.maintenance_type == 'preventive' else 'ofas.ot.corrective'
            request.ofas_ref = self.env['ir.sequence'].sudo().next_by_code(code)
        requests._check_ofas_report()
        requests._ofas_notify_new_corrective()
        return requests

    def _check_inspector_write(self, vals):
        """Un inspecteur remplit la check-list, sans toucher au reste de l'OT."""
        user = self.env.user
        if (self.env.su or user.has_group('ofas_gmao.group_technician')
                or not user.has_group('ofas_gmao.group_inspector')):
            return
        only_lines = set(vals) == {'ofas_operation_ids'} and all(
            command[0] in (1, 4) for command in vals['ofas_operation_ids'])
        if not only_lines and any(request.owner_user_id != user for request in self):
            raise UserError("Un inspecteur renseigne seulement la check-list des OT préventifs.")

    def write(self, vals):
        self._check_inspector_write(vals)
        status = vals.get('ofas_status')
        if status in ('cancelled', 'di_refused') and self.sudo().ofas_resource_ids.move_id:
            raise UserError("Des pièces sont sorties pour cet OT : retournez-les avant de l'annuler.")
        if status:
            for request in self.filtered(lambda r: r.ofas_status != status):
                allowed = TRANSITIONS.get(request.ofas_status, {})
                if not self.env.su:
                    if status not in allowed:
                        labels = dict(STATUSES)
                        raise UserError(
                            f"{request.ofas_ref} : passage de « {labels[request.ofas_status]} » "
                            f"à « {labels[status]} » impossible, aucune étape ne se saute.")
                    if not request._ofas_has_role(allowed[status]):
                        raise UserError("Votre rôle ne permet pas ce changement de statut.")
            vals = {**vals, 'state': NATIVE_STATE.get(status, 'normal')}
            if status not in WAITING_STATUSES:
                vals['ofas_wait'] = False
        elif 'state' in vals:
            if not self.env.su and any(r.state != vals['state'] for r in self):
                raise UserError("Utilisez les boutons du circuit pour changer le statut.")
            if vals['state'] in ('done', 'cancelled'):
                vals = {**vals, 'ofas_status': 'closed' if vals['state'] == 'done' else 'cancelled'}
        result = super().write(vals)
        if status:
            self._check_ofas_step(status)
        if vals.get('state') == 'done':
            self._check_ofas_report()
        return result

    def _check_ofas_step(self, status):
        """Données exigées pour entrer dans un statut."""
        for request in self:
            missing = {
                'sopl': not (request.ofas_tasks or '').strip()
                        and not (request.maintenance_type == 'preventive' and request.ofas_operation_ids)
                        and "les opérations à réaliser",
                'planned': not (request.schedule_date and request.schedule_end) and "les dates planifiées",
                'running': not (request.maintenance_team_id or request.user_ids) and "l'équipe ou le responsable",
                'done_exec': not (request.ofas_hours or (request.ofas_work_done or '').strip())
                             and "le temps passé ou les travaux réalisés",
                'closed': not (request.ofas_closure_notes or '').strip() and "les notes de clôture",
            }.get(status)
            if missing:
                raise ValidationError(f"{request.ofas_ref} : renseignez {missing}.")

    def action_ofas_issue_parts(self):
        """Sort du stock les pièces de l'OT qui ne le sont pas encore."""
        for request in self:
            if request.ofas_status not in ISSUE_STATUSES:
                raise UserError("Les pièces sortent du stock pour un OT planifié, en cours ou terminé.")
            if not request._ofas_has_role('technician'):
                raise UserError("Votre rôle ne permet pas de sortir des pièces.")
            request.check_access('write')
            lines = request.ofas_resource_ids.filtered(
                lambda line: line.product_id.is_storable and not line.move_id)
            if not lines:
                raise UserError("Aucune pièce gérée en stock à sortir.")
            lines._issue()
        return True

    def action_ofas_move(self):
        self.write({'ofas_status': self.env.context['ofas_to']})
        return True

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

    def _check_filling(self, vals):
        if self.env.su or not {'value', 'result', 'note'} & vals.keys():
            return
        if not self.env.user.has_group('ofas_gmao.group_inspector'):
            raise UserError("La check-list est renseignée par l'inspecteur, le technicien ou le planificateur.")
        if any(line.request_id.maintenance_type != 'preventive' for line in self):
            raise UserError("La check-list concerne les OT préventifs.")

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line, vals in zip(lines, vals_list):
            line._check_filling({key: value for key, value in vals.items() if value})
        lines._apply_results()
        return lines

    def write(self, vals):
        self._check_filling(vals)
        if (not self.env.su and not self.env.user.has_group('ofas_gmao.group_planner')
                and vals.keys() - {'value', 'result', 'note'}):
            raise UserError("Seul le planificateur modifie la liste des contrôles.")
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
