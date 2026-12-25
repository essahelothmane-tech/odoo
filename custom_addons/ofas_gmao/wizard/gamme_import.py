"""Transforme le canevas « demandes préventives » (une ligne = une gamme) en gammes."""
import io
import re
from datetime import datetime

import openpyxl

from odoo import fields, models
from odoo.exceptions import UserError

HEADERS = {
    'subject': 'Sujets',
    'equipment': 'Équipement',
    'team': 'Équipe',
    'date': 'Date planifiée',
    'interval': 'Répéter tou(te)s les',
    'unit': "Répéter jusqu'au",
}
UNITS = {'jours': 'day', 'semaines': 'week', 'mois': 'month', 'ans': 'year'}
DISCIPLINE_CODES = {'mécanique': 'mechanical', 'électrique': 'electrical', 'instrumentation': 'instrumentation'}
OPERATION = re.compile(r'^\s*(\d+)\.\s*(.+?)(?:\s*\[([^\]]*)\])?\s*$')


def parse_subject(text):
    """Découpe la cellule « Sujets » : code, intitulé, discipline, durée, effectif, opérations."""
    lines = [line.strip() for line in str(text).splitlines() if line.strip()]
    code, separator, title = lines[0].partition(' — ')
    result = {
        'code': code.strip() if separator else False,
        'name': (title if separator else lines[0]).strip().removeprefix('Gamme ').strip(),
        'discipline': 'other',
        'duration': 0.0,
        'workers': 1,
        'operations': [],
    }
    for line in lines[1:]:
        operation = OPERATION.match(line)
        if operation:
            result['operations'].append((int(operation[1]), operation[2], operation[3] or False))
        elif line.startswith('Discipline'):
            value = line.partition(':')[2].strip().lower()
            result['discipline'] = DISCIPLINE_CODES.get(value, 'other')
        elif line.startswith('Durée prévue'):
            minutes = re.search(r'(\d+)\s*min', line)
            workers = re.search(r'Effectif\s*:\s*(\d+)', line)
            result['duration'] = int(minutes[1]) / 60 if minutes else 0.0
            result['workers'] = int(workers[1]) if workers else 1
    return result


class OfasGammeImport(models.TransientModel):
    _name = 'ofas.gamme.import'
    _description = 'Import des gammes préventives'

    file = fields.Binary('Fichier Excel (.xlsx)', required=True, attachment=False)
    report = fields.Text('Compte rendu', readonly=True)

    def _read_rows(self):
        try:
            sheet = openpyxl.load_workbook(io.BytesIO(self.file.content), read_only=True, data_only=True).worksheets[0]
            rows = sheet.iter_rows(values_only=True)
            header = list(next(rows))
        except Exception as error:
            raise UserError("Fichier illisible : un classeur Excel .xlsx est attendu.") from error
        missing = [label for label in HEADERS.values() if label not in header]
        if missing:
            raise UserError("Colonnes absentes : " + ', '.join(missing))
        columns = {key: header.index(label) for key, label in HEADERS.items()}
        for number, row in enumerate(rows, start=2):
            if any(row):
                yield number, {key: row[index] if index < len(row) else None for key, index in columns.items()}

    def action_import(self):
        self.ensure_one()
        Gamme = self.env['ofas.gamme'].with_context(active_test=False, tracking_disable=True)
        equipments, duplicated = {}, set()
        for equipment in self.env['maintenance.equipment'].search([]):
            if equipment.name in equipments:
                duplicated.add(equipment.name)
            equipments[equipment.name] = equipment
        teams = {team.name: team.id for team in self.env['maintenance.team'].search([])}
        existing = {gamme.code: gamme for gamme in Gamme.search([('code', '!=', False)])}
        to_create, seen, errors = [], set(), []
        updated = kept = 0

        for number, row in self._read_rows():
            if not row['subject']:
                errors.append(f"Ligne {number} : sujet vide.")
                continue
            data = parse_subject(row['subject'])
            name = str(row['equipment'] or '').strip()
            unit = UNITS.get(str(row['unit'] or '').strip().lower())
            try:
                interval = int(row['interval'])
                date = row['date']
                if isinstance(date, str):
                    date = datetime.fromisoformat(date.strip()) if date.strip() else None
            except (TypeError, ValueError):
                interval, date = 0, None
            if not data['code']:
                errors.append(f"Ligne {number} : code de gamme introuvable.")
            elif data['code'] in seen:
                errors.append(f"Ligne {number} : code {data['code']} en double dans le fichier.")
            elif name not in equipments or name in duplicated:
                errors.append(f"Ligne {number} : équipement « {name} » introuvable ou en double.")
            elif not unit or interval <= 0:
                errors.append(f"Ligne {number} : périodicité invalide.")
            else:
                seen.add(data['code'])
                team_name = str(row['team'] or '').strip()
                if team_name and team_name not in teams:
                    errors.append(f"Ligne {number} : équipe « {team_name} » inconnue, gamme importée sans équipe.")
                values = {
                    'code': data['code'],
                    'name': data['name'],
                    'equipment_id': equipments[name].id,
                    'discipline': data['discipline'],
                    'team_id': teams.get(team_name, False),
                    'interval': interval,
                    'unit': unit,
                    'next_date': date.date() if isinstance(date, datetime) else date or False,
                    'duration': data['duration'],
                    'workers': data['workers'],
                    'operation_ids': [fields.Command.create(
                        {'sequence': seq, 'name': label, 'component': component},
                    ) for seq, label, component in data['operations']],
                }
                gamme = existing.get(data['code'])
                if not gamme:
                    to_create.append(values)
                elif gamme.state == 'draft':
                    values['operation_ids'].insert(0, fields.Command.clear())
                    gamme.write(values)
                    updated += 1
                else:
                    kept += 1
        Gamme.create(to_create)
        self.report = '\n'.join([
            f"{len(to_create)} gamme(s) créée(s), {updated} mise(s) à jour, "
            f"{kept} validée(s) laissée(s) telle(s) quelle(s).",
            f"{len(errors)} remarque(s).",
            *errors,
        ])
        return {
            'type': 'ir.actions.act_window',
            'res_model': self._name,
            'res_id': self.id,
            'view_mode': 'form',
            'target': 'new',
        }
