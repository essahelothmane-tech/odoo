from odoo import api, fields, models
from odoo.exceptions import UserError

# statuts pendant lesquels des pièces peuvent sortir du magasin
ISSUE_STATUSES = ('planned', 'running', 'done_exec')


class OfasRequestResource(models.Model):
    _name = 'ofas.request.resource'
    _description = "Ressource ou pièce affectée à un OT"
    _order = 'category, id'

    request_id = fields.Many2one('maintenance.request', required=True, ondelete='cascade', index=True)
    category = fields.Selection([
        ('human', 'Humain'), ('parts', 'Pièces de rechange'), ('tool', 'Outillage'),
        ('access', 'Accès'), ('handling', 'Manutention'),
    ], 'Catégorie', required=True, default='parts')
    technician_id = fields.Many2one('ofas.technician', 'Intervenant', index=True, ondelete='restrict')
    user_id = fields.Many2one('res.users', 'Compte Odoo', domain=[('share', '=', False)], index=True)
    product_id = fields.Many2one('product.product', 'Article', domain=[('type', '=', 'consu')], index=True)
    name = fields.Char('Désignation', compute='_compute_name', precompute=True, store=True, readonly=False, required=True)
    quantity = fields.Float('Quantité', default=1)
    location_id = fields.Many2one(
        'stock.location', 'Magasin', domain=[('usage', '=', 'internal')],
        compute='_compute_location_id', precompute=True, store=True, readonly=False)
    qty_available = fields.Float('En stock', compute='_compute_qty_available')
    availability = fields.Selection(
        [('available', 'Disponible'), ('order', 'À commander'), ('unavailable', 'Indisponible')],
        'Disponibilité', compute='_compute_availability', store=True, readonly=False)
    move_id = fields.Many2one('stock.move', 'Mouvement de stock', readonly=True, copy=False)
    issued = fields.Boolean('Sorti', compute='_compute_issued')

    @api.depends('product_id', 'technician_id', 'user_id')
    def _compute_name(self):
        for line in self:
            source = line.product_id or line.technician_id or line.user_id
            if source:
                line.name = source.display_name

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._assign_workers()
        return lines

    def _assign_workers(self):
        """Un intervenant affecté devient assigné de l'OT : il le voit et peut l'exécuter."""
        for line in self.filtered(lambda line: line.category == 'human' and line.user_id):
            line.request_id.check_access('write')
            line.request_id.sudo().user_ids = [fields.Command.link(line.user_id.id)]

    @api.depends('product_id')
    def _compute_location_id(self):
        # le magasin proposé est celui qui détient le plus de cet article
        for line in self:
            quants = self.env['stock.quant'].sudo().search(
                [('product_id', '=', line.product_id.id), ('location_id.usage', '=', 'internal'),
                 ('quantity', '>', 0)]) if line.product_id else []
            line.location_id = max(quants, key=lambda q: q.quantity).location_id if quants else False

    def _available(self):
        self.ensure_one()
        if not (self.product_id and self.location_id):
            return 0
        return self.env['stock.quant'].sudo()._get_available_quantity(self.product_id.sudo(), self.location_id.sudo())

    @api.depends('product_id', 'location_id')
    def _compute_qty_available(self):
        for line in self:
            line.qty_available = line._available()

    @api.depends('product_id', 'location_id', 'quantity')
    def _compute_availability(self):
        for line in self:
            if line.product_id.is_storable:
                line.availability = 'available' if line._available() >= line.quantity else 'order'

    @api.depends('move_id')
    def _compute_issued(self):
        for line in self:
            line.issued = bool(line.move_id)

    def write(self, vals):
        if not self.env.su and ('move_id' in vals or (
                {'product_id', 'quantity', 'location_id', 'request_id'} & vals.keys()
                and any(line.move_id for line in self))):
            raise UserError("Une pièce sortie du stock ne se modifie plus : faites un retour dans l'Inventaire.")
        result = super().write(vals)
        if 'user_id' in vals:
            self._assign_workers()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_issued(self):
        if not self.env.su and any(line.move_id for line in self):
            raise UserError("Une pièce sortie du stock ne se supprime pas : faites un retour dans l'Inventaire.")

    def _issue(self):
        """Sort les pièces du magasin vers la consommation, sans jamais créer de stock négatif."""
        for line in self:
            if line.quantity <= 0:
                raise UserError(f"Quantité à sortir invalide : {line.name}.")
            if not line.location_id or line._available() < line.quantity:
                raise UserError(
                    f"Stock insuffisant pour {line.name} : {line._available():g} disponible(s), "
                    f"{line.quantity:g} demandé(s).")
            company = line.request_id.company_id
            product = line.product_id.sudo().with_company(company)
            move = self.env['stock.move'].sudo().with_company(company).create({
                'product_id': product.id,
                'product_uom_qty': line.quantity,
                'uom_id': product.uom_id.id,
                'location_id': line.location_id.id,
                'location_dest_id': product.property_stock_production.id,
                'company_id': company.id,
                'origin': line.request_id.ofas_ref,
            })
            move._action_confirm()
            move.quantity = line.quantity
            move.picked = True
            move._action_done()
            line.sudo().move_id = move
