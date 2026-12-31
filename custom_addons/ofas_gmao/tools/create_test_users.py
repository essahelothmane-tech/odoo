"""Crée des comptes de test couvrant le circuit DI → OT, à lancer dans le shell Odoo.

    TEST_USERS_FILE=comptes.txt odoo-bin shell -d base_d_essai < create_test_users.py
Les mots de passe sont tirés au hasard et écrits dans ce fichier, jamais dans le dépôt.
Relançable : les comptes existants ne sont pas modifiés. À ne pas utiliser en production.
"""
import os
import secrets

# identifiant, nom, rôle, équipe
ACCOUNTS = [
    ('demandeur', 'Demandeur Production (test)', None, None),
    ('tech.meca', 'Technicien Mécanique (test)', 'ofas_gmao.group_technician', 'Maintenance Mécanique'),
    ('tech.elec', 'Technicien Électrique (test)', 'ofas_gmao.group_technician', 'Maintenance Électrique'),
    ('tech.instr', 'Technicien Instrumentation (test)', 'ofas_gmao.group_technician', 'Maintenance Instrumentation'),
    ('inspecteur', 'Inspecteur (test)', 'ofas_gmao.group_inspector',
     ('Maintenance Mécanique', 'Maintenance Électrique', 'Maintenance Instrumentation')),
    ('planificateur', 'Planificateur (test)', 'ofas_gmao.group_planner', None),
    ('responsable', 'Responsable Fiabilité (test)', 'maintenance.group_equipment_manager', None),
]

lang = env.ref('base.user_admin').lang
lines = []
for login, name, group, team_name in ACCOUNTS:
    if env['res.users'].with_context(active_test=False).search_count([('login', '=', login)]):
        print(f'{login} : déjà présent, non modifié')
        continue
    names = [team_name] if isinstance(team_name, str) else list(team_name or [])
    teams = env['maintenance.team'].with_context(lang=lang).search([('name', 'in', names)])
    assert len(teams) == len(names), f'Équipe introuvable : {names}'
    password = secrets.token_urlsafe(9)
    user = env['res.users'].with_context(no_reset_password=True).create({
        'name': name, 'login': login, 'password': password, 'lang': lang, 'tz': 'Africa/Casablanca',
        'group_ids': [(6, 0, [env.ref(group or 'base.group_user').id])],
    })
    for team in teams:
        team.member_ids = [(4, user.id)]
    lines.append(f'{login}\t{password}\t{name}' + (f'\t{", ".join(names)}' if names else ''))
    print(f'{login} : créé')

if lines:
    with open(os.environ['TEST_USERS_FILE'], 'a', encoding='utf-8') as output:
        output.write('\n'.join(lines) + '\n')
env.cr.commit()
