from odoo import api, fields, models
from odoo.exceptions import ValidationError


class MaintenanceTeam(models.Model):
    _inherit = 'maintenance.team'

    ofas_headcount = fields.Integer('Effectif disponible')
    ofas_day_hours = fields.Float('Heures par personne et par jour', default=8)

    @api.constrains('ofas_headcount', 'ofas_day_hours')
    def _check_ofas_capacity(self):
        for team in self:
            if team.ofas_headcount < 0 or not 0 < team.ofas_day_hours <= 24:
                raise ValidationError("Effectif ou durée de poste invalide : " + team.name)
