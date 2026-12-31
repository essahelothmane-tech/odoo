from odoo import fields, models


class OfasTechnician(models.Model):
    _name = 'ofas.technician'
    _description = 'Intervenant de maintenance, avec ou sans compte Odoo'
    _order = 'team_id, name'

    name = fields.Char('Nom et prénom', required=True)
    team_id = fields.Many2one('maintenance.team', 'Équipe', index=True)
    active = fields.Boolean('Actif', default=True)

    _name_unique = models.Constraint('UNIQUE (name)', 'Cet intervenant existe déjà.')
