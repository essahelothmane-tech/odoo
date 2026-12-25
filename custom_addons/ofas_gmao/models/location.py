from odoo import api, fields, models

LEVELS = [
    ('site', 'Site'),
    ('zone', 'Zone / Atelier'),
    ('system', 'Système'),
    ('subsystem', 'Sous-système'),
]


class OfasLocation(models.Model):
    _name = 'ofas.location'
    _description = 'Localisation fonctionnelle'
    _parent_store = True
    _rec_name = 'complete_name'
    _order = 'complete_name'

    name = fields.Char('Désignation', required=True)
    code = fields.Char('Code', required=True, index=True)
    level = fields.Selection(LEVELS, 'Niveau', required=True, default='zone')
    parent_id = fields.Many2one('ofas.location', 'Parent', index=True, ondelete='restrict')
    parent_path = fields.Char(index=True)
    child_ids = fields.One2many('ofas.location', 'parent_id', 'Sous-niveaux')
    complete_name = fields.Char('Chemin', compute='_compute_complete_name', store=True, recursive=True)
    equipment_ids = fields.One2many('maintenance.equipment', 'ofas_location_id', 'Équipements')
    equipment_count = fields.Integer("Nombre d'équipements", compute='_compute_equipment_count')
    active = fields.Boolean(default=True)

    _code_unique = models.Constraint('unique(code)', 'Ce code de localisation existe déjà.')

    @api.depends('code', 'name', 'parent_id.complete_name')
    def _compute_complete_name(self):
        for location in self:
            label = f'{location.code or ""} {location.name or ""}'.strip()
            parent = location.parent_id.complete_name
            location.complete_name = f'{parent} / {label}' if parent else label

    def _compute_equipment_count(self):
        for location in self:
            location.equipment_count = self.env['maintenance.equipment'].search_count(
                [('ofas_location_id', 'child_of', location.id)])

    def action_view_equipment(self):
        self.ensure_one()
        return {
            'type': 'ir.actions.act_window',
            'name': self.name,
            'res_model': 'maintenance.equipment',
            'view_mode': 'list,kanban,form',
            'domain': [('ofas_location_id', 'child_of', self.id)],
            'context': {'default_ofas_location_id': self.id},
        }
