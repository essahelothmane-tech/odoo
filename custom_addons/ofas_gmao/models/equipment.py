from odoo import api, fields, models
from odoo.exceptions import ValidationError

CRITICALITY = [('a', 'A - Critique'), ('b', 'B - Important'), ('c', 'C - Courant')]


class MaintenanceEquipment(models.Model):
    _inherit = 'maintenance.equipment'

    ofas_tag = fields.Char(
        'Repère', compute='_compute_ofas_tag', store=True, readonly=False, index='trigram',
        help="Repère terrain. Proposé à partir de la désignation « REPÈRE - libellé ».")
    ofas_location_id = fields.Many2one('ofas.location', 'Localisation fonctionnelle', index=True, tracking=True)
    ofas_parent_id = fields.Many2one('maintenance.equipment', 'Équipement parent', index=True)
    ofas_child_ids = fields.One2many('maintenance.equipment', 'ofas_parent_id', 'Sous-équipements')
    ofas_criticality = fields.Selection(CRITICALITY, 'Criticité', tracking=True)
    ofas_gamme_ids = fields.One2many('ofas.gamme', 'equipment_id', 'Gammes préventives')
    ofas_gamme_count = fields.Integer('Nombre de gammes', compute='_compute_ofas_gamme_count')
    ofas_missing = fields.Char('Données manquantes', compute='_compute_ofas_completeness', store=True)
    ofas_complete = fields.Boolean('Fiche complète', compute='_compute_ofas_completeness', store=True)

    @api.model_create_multi
    def create(self, vals_list):
        # Un canevas importé avec la colonne « Date d'effet » vide enverrait une valeur
        # nulle sur un champ obligatoire : on laisse alors la valeur par défaut d'Odoo.
        vals_list = [
            {key: value for key, value in vals.items() if key != 'effective_date' or value}
            for vals in vals_list
        ]
        return super().create(vals_list)

    @api.depends('name')
    def _compute_ofas_tag(self):
        for equipment in self:
            if not equipment.ofas_tag:
                head, separator, _tail = (equipment.name or '').partition(' - ')
                equipment.ofas_tag = head.strip() if separator else False

    def _compute_ofas_gamme_count(self):
        for equipment in self:
            equipment.ofas_gamme_count = len(equipment.ofas_gamme_ids)

    @api.depends('ofas_tag', 'ofas_location_id', 'ofas_criticality', 'category_id',
                 'ofas_gamme_ids.state', 'ofas_gamme_ids.active')
    def _compute_ofas_completeness(self):
        for equipment in self:
            missing = [label for label, present in (
                ('repère', equipment.ofas_tag),
                ('localisation', equipment.ofas_location_id),
                ('criticité', equipment.ofas_criticality),
                ('catégorie', equipment.category_id),
                ('gamme validée', equipment.ofas_gamme_ids.filtered(lambda g: g.state == 'validated')),
            ) if not present]
            equipment.ofas_missing = ', '.join(missing) or False
            equipment.ofas_complete = not missing

    @api.constrains('ofas_parent_id')
    def _check_ofas_parent(self):
        if self._has_cycle('ofas_parent_id'):
            raise ValidationError("Un équipement ne peut pas être son propre parent.")
