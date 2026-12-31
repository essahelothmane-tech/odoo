"""Plan de charge : OT planifiés et échéances prévisionnelles, présentés jour par jour."""
from datetime import datetime, time, timedelta

import pytz
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models

from .gamme import DISCIPLINES

DAYS = ['lun', 'mar', 'mer', 'jeu', 'ven', 'sam', 'dim']
NO_ZONE = 'Sans localisation'
MAX_WEEKS = 4


class OfasPlanning(models.AbstractModel):
    _name = 'ofas.planning'
    _description = 'Plan de charge de maintenance'

    @api.model
    def get_data(self, start, weeks=1, discipline=None, team_id=None, location_id=None,
                 maintenance_type=None, forecast=True):
        start -= timedelta(days=start.weekday())
        weeks = min(max(weeks, 1), MAX_WEEKS)
        days = [start + timedelta(days=i) for i in range(7 * weeks)]
        rows = {}

        self._add_requests(rows, days, discipline, team_id, location_id, maintenance_type)
        if forecast and maintenance_type != 'corrective':
            self._add_forecast(rows, days, discipline, team_id, location_id)

        totals = [{'count': 0, 'hours': 0.0} for _ in days]
        zones = {}
        for row in sorted(rows.values(), key=lambda r: (r['zone'], r['tag'], r['name'], r['ref'])):
            for index, cell in enumerate(row['cells']):
                if cell:
                    totals[index]['count'] += 1
                    totals[index]['hours'] += cell['hours']
            zones.setdefault(row['zone'], []).append(row)
        number = 0
        for zone_rows in zones.values():
            for row in zone_rows:
                number += 1
                row['number'] = number
        capacity = []
        domain = [('ofas_headcount', '>', 0)]
        if team_id:
            domain.append(('id', '=', team_id))
        for team in self.env['maintenance.team'].search(domain):
            available = team.ofas_headcount * team.ofas_day_hours
            hours = [sum(row['cells'][index]['hours'] for row in rows.values()
                         if row['cells'][index] and row['cells'][index]['team'] == team.id)
                     for index in range(len(days))]
            capacity.append({
                'name': team.name,
                'headcount': team.ofas_headcount,
                'available': available,
                'days': [{'hours': value, 'rate': round(100 * value / available)} for value in hours],
            })
        today = fields.Date.context_today(self)
        return {
            'capacity': capacity,
            'start': days[0],
            'end': days[-1],
            'weeks': weeks,
            'days': [{
                'label': f'{DAYS[day.weekday()]} {day:%d/%m}',
                'weekend': day.weekday() >= 5,
                'today': day == today,
                **total,
            } for day, total in zip(days, totals)],
            'zones': [{'name': name, 'rows': zone_rows} for name, zone_rows in sorted(zones.items())],
            'row_count': number,
            'count': sum(total['count'] for total in totals),
            'hours': sum(total['hours'] for total in totals),
            'late_count': self.env['maintenance.request'].search_count(
                self._request_domain(discipline, team_id, location_id, maintenance_type) + [
                    ('state', 'not in', ['done', 'cancelled']),
                    ('schedule_date', '!=', False),
                    # un OT à venir n'est pas en retard, même s'il précède la période affichée
                    ('schedule_date', '<', self._utc(min(days[0], today))),
                ]),
        }

    def _timezone(self):
        return pytz.timezone(self.env.user.tz or 'Africa/Casablanca')

    def _utc(self, day):
        return self._timezone().localize(datetime.combine(day, time())).astimezone(pytz.utc).replace(tzinfo=None)

    def _local_day(self, value):
        return pytz.utc.localize(value).astimezone(self._timezone()).date()

    def _request_domain(self, discipline, team_id, location_id, maintenance_type):
        domain = [('company_id', 'in', self.env.companies.ids)]
        if discipline:
            domain.append(('ofas_discipline', '=', discipline))
        if team_id:
            domain.append(('maintenance_team_id', '=', team_id))
        if location_id:
            domain.append(('ofas_location_id', 'child_of', location_id))
        if maintenance_type:
            domain.append(('maintenance_type', '=', maintenance_type))
        return domain

    def _row(self, rows, key, equipment, days, **values):
        if key not in rows:
            location = equipment.ofas_location_id
            rows[key] = {
                'zone': location.name or NO_ZONE,
                'tag': equipment.ofas_tag or equipment.name or '',
                'equipment': equipment.name or '',
                'criticality': (equipment.ofas_criticality or '').upper(),
                'cells': [None] * len(days),
                **values,
            }
        return rows[key]

    def _add_requests(self, rows, days, discipline, team_id, location_id, maintenance_type):
        requests = self.env['maintenance.request'].search(
            self._request_domain(discipline, team_id, location_id, maintenance_type) + [
                ('state', '!=', 'cancelled'),
                ('schedule_date', '<', self._utc(days[-1] + timedelta(days=1))),
                ('schedule_end', '>=', self._utc(days[0])),
            ], order='schedule_date, id')
        labels = dict(DISCIPLINES)
        for request in requests:
            gamme = request.ofas_gamme_id
            workers = gamme.workers or 1
            first = self._local_day(request.schedule_date)
            # une fin à minuit pile n'occupe pas le jour suivant
            last = max(first, self._local_day(request.schedule_end - timedelta(seconds=1)))
            span = (last - first).days + 1
            kind = 'corrective' if request.maintenance_type == 'corrective' else 'preventive'
            row = self._row(
                rows, ('gamme', gamme.id) if gamme else ('request', request.id), request.equipment_id, days,
                ref=gamme.code or request.ofas_ref or '',
                name=request.name,
                type=kind,
                discipline=request.ofas_discipline or 'other',
                discipline_label=labels.get(request.ofas_discipline, ''),
                duration=request.duration,
                resources=self._resources(
                    request.user_ids, request.maintenance_team_id, workers,
                    request.ofas_human_ids.technician_id),
            )
            names = request.ofas_human_ids.technician_id.mapped('name')
            if names:
                row.setdefault('technicians', {}).update(dict.fromkeys(names))
                row['resources'] = ', '.join(row['technicians'])
            # charge en heures-homme ; au-delà d'une journée, on compte 8 h par jour et par personne
            hours = (request.duration if span == 1 else min(request.duration / span, 8)) * workers
            for index, day in enumerate(days):
                if first <= day <= last:
                    row['cells'][index] = {
                        'team': request.maintenance_team_id.id,
                        'status': 'done' if request.state == 'done' else 'planned',
                        'hours': hours,
                        'title': f'{request.ofas_ref} - {request.name}',
                        'id': request.id,
                    }

    def _add_forecast(self, rows, days, discipline, team_id, location_id):
        domain = [('state', '=', 'validated'), ('next_date', '!=', False), ('next_date', '<=', days[-1]),
                  ('equipment_id.active', '=', True), ('company_id', 'in', self.env.companies.ids + [False])]
        if discipline:
            domain.append(('discipline', '=', discipline))
        if team_id:
            domain.append(('team_id', '=', team_id))
        if location_id:
            domain.append(('location_id', 'child_of', location_id))
        labels = dict(DISCIPLINES)
        for gamme in self.env['ofas.gamme'].search(domain):
            step = relativedelta(**{f'{gamme.unit}s': gamme.interval})
            count, due = 0, gamme.next_date
            covered = gamme._programmed()
            while due <= days[-1]:
                if due >= days[0] and not covered(due):
                    row = self._row(
                        rows, ('gamme', gamme.id), gamme.equipment_id, days,
                        ref=gamme.code or '',
                        name=gamme.name,
                        type='preventive',
                        discipline=gamme.discipline,
                        discipline_label=labels[gamme.discipline],
                        duration=gamme.duration,
                        resources=self._resources(self.env['res.users'], gamme.team_id, gamme.workers),
                    )
                    index = (due - days[0]).days
                    row['cells'][index] = row['cells'][index] or {
                        'team': gamme.team_id.id,
                        'status': 'forecast',
                        'hours': gamme.duration * (gamme.workers or 1),
                        'title': f'Prévision - {gamme.name}',
                        'id': False,
                    }
                count += 1
                due = gamme.next_date + step * count

    def _resources(self, users, team, workers, technicians=None):
        # les intervenants nommés à la préparation priment sur les comptes assignés
        if technicians:
            return ', '.join(technicians.mapped('name'))
        label = ', '.join(users.mapped('name')) or team.name or ''
        return f'{label} ({workers} pers.)' if workers > 1 else label
