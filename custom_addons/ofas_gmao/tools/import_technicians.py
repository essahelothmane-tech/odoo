"""Charge les intervenants depuis un fichier « nom;équipe » (UTF-8), sans doublons.

    TECHNICIANS_FILE=intervenants.csv odoo-bin shell -d <base> < import_technicians.py

La liste nominative reste hors du dépôt.
"""
import csv
import os

with open(os.environ['TECHNICIANS_FILE'], encoding='utf-8-sig') as handle:
    rows = [row for row in csv.reader(handle, delimiter=';') if row and row[0].strip()]
Technician = env['ofas.technician'].with_context(active_test=False)
created = 0
for row in rows:
    name = ' '.join(row[0].split())
    team_name = row[1].strip() if len(row) > 1 else ''
    if Technician.search_count([('name', '=', name)]):
        continue
    team = env['maintenance.team'].search([('name', '=', team_name)], limit=1) if team_name else False
    if team_name and not team:
        raise SystemExit(f'Équipe inconnue : {team_name}')
    Technician.create({'name': name, 'team_id': team.id if team else False})
    created += 1
env.cr.commit()
print(f'{created} intervenant(s) créé(s) sur {len(rows)} ligne(s)')
