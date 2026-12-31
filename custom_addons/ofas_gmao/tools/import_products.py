"""Import d'une extraction « Variantes de produit » d'Odoo (.xlsx) avec les quantités en stock.

Demande le module Inventaire (stock). S'exécute dans le shell Odoo :
    PRODUCTS_XLSX=chemin.xlsx odoo-bin shell -d base < import_products.py
Relançable : les produits déjà présents (référence, sinon nom) ne sont pas modifiés.
"""
import collections
import os
import re

import openpyxl

COLUMNS = ["Nom d'affichage", 'Coût moyen', 'Quantité disponible', 'Unité', 'Magasin', 'Famille']
# « ml » désigne ici le mètre linéaire (câbles, tubes), pas le millilitre
UOMS = {
    'unité': 'uom.product_uom_unit', 'kg': 'uom.product_uom_kgm', 'm': 'uom.product_uom_meter',
    'ml': 'uom.product_uom_meter', 'l': 'uom.product_uom_litre', 'ton': 'uom.product_uom_ton',
    'ton1': 'uom.product_uom_ton',
}

rows = openpyxl.load_workbook(os.environ['PRODUCTS_XLSX'], read_only=True, data_only=True).active.iter_rows(values_only=True)
header = list(next(rows))
missing = [name for name in COLUMNS if name not in header]
assert not missing, f'Colonnes absentes : {missing}'
rows = [dict(zip(header, row)) for row in rows if row and row[header.index("Nom d'affichage")]]
unknown = {row['Unité'] for row in rows if str(row['Unité']).strip().lower() not in UOMS}
assert not unknown, f'Unités inconnues : {unknown}'

env = env(context=dict(env.context, tracking_disable=True, lang=env.ref('base.user_admin').lang))
# les coûts de l'extraction sont en dirhams ; la devise par défaut d'une base neuve est le dollar
if env.company.currency_id == env.ref('base.USD'):
    env.ref('base.MAD').active = True
    env.company.currency_id = env.ref('base.MAD')
env['res.config.settings'].create({'group_stock_multi_locations': True, 'group_uom': True}).execute()

warehouses = {}


def warehouse(code):
    if code not in warehouses:
        Warehouse = env['stock.warehouse']
        found = Warehouse.search([('code', '=', code), ('company_id', '=', env.company.id)], limit=1)
        if not found and code == 'WH':
            found = Warehouse.search([('company_id', '=', env.company.id)], limit=1)
        warehouses[code] = found or Warehouse.create({'name': code, 'code': code})
    return warehouses[code]


locations = {}


def location(path):
    if path not in locations:
        code, _sep, name = (path or 'WH/Stock').partition('/')
        store = warehouse(code.strip())
        name = name.strip()
        if not name or name == 'Stock':
            locations[path] = store.lot_stock_id
        else:
            parent = store.view_location_id
            found = env['stock.location'].search([('location_id', '=', parent.id), ('name', '=', name)], limit=1)
            locations[path] = found or env['stock.location'].create(
                {'name': name, 'location_id': parent.id, 'usage': 'internal'})
    return locations[path]


categories = {}


def category(name):
    name = (name or 'Sans famille').strip()
    if name not in categories:
        Category = env['product.category']
        categories[name] = Category.search([('name', '=', name)], limit=1) or Category.create({'name': name})
    return categories[name]


created, skipped, stock = 0, 0, []
Product = env['product.product']
for row in rows:
    match = re.match(r'^\[([^\]]+)\]\s*(.*)$', str(row["Nom d'affichage"]).strip(), re.S)
    code, name = match.groups() if match else (False, str(row["Nom d'affichage"]).strip())
    name = ' '.join(name.split()) or code
    if Product.with_context(active_test=False).search_count(
            [('default_code', '=', code)] if code else [('default_code', '=', False), ('name', '=', name)], limit=1):
        skipped += 1
        continue
    product = Product.create({
        'name': name,
        'default_code': code,
        'type': 'consu',
        'is_storable': True,
        'uom_id': env.ref(UOMS[str(row['Unité']).strip().lower()]).id,
        'categ_id': category(row['Famille']).id,
        'standard_price': row['Coût moyen'] or 0,
    })
    created += 1
    if row['Quantité disponible']:
        stock.append((product, location(row['Magasin']), row['Quantité disponible']))
    elif row['Magasin']:
        location(row['Magasin'])

quants = env['stock.quant'].with_context(inventory_mode=True).create([
    {'product_id': product.id, 'location_id': place.id, 'inventory_quantity': quantity}
    for product, place, quantity in stock])
quants.action_apply_inventory()
env.cr.commit()

totals = collections.Counter()
for product, place, quantity in stock:
    totals[place.complete_name] += quantity * product.standard_price
print(f'Produits créés : {created} ; déjà présents : {skipped} ; avec stock : {len(stock)}')
print(f'Familles : {len(categories)} ; emplacements : {len(locations)}')
print(f'Valeur du stock importé (quantité x coût moyen) : {sum(totals.values()):,.0f}')
for place, value in totals.most_common():
    print(f'  {place} : {value:,.0f}')
