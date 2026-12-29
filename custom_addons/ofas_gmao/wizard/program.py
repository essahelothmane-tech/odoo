"""Programme annuel : crée les OT préventifs d'une année en lissant la charge."""
from collections import defaultdict
from datetime import date, datetime, time, timedelta

import pytz
from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError

BATCH = 500
# au-delà, les positions de départ sont échantillonnées pour garder un calcul rapide
MAX_CANDIDATES = 40


class OfasProgram(models.TransientModel):
    _name = 'ofas.program'
    _description = 'Programme préventif annuel'

    year = fields.Integer('Année', required=True, default=lambda self: fields.Date.context_today(self).year + 1)
    include_daily = fields.Boolean("Quotidiennes sur toute l'année")
    daily_month = fields.Selection(
        [(str(number), label) for number, label in enumerate((
            'Janvier', 'Février', 'Mars', 'Avril', 'Mai', 'Juin', 'Juillet', 'Août',
            'Septembre', 'Octobre', 'Novembre', 'Décembre'), start=1)],
        'Quotidiennes sur un mois')
    work_saturday = fields.Boolean('Planifier aussi le samedi')
    report = fields.Text('Compte rendu', readonly=True)

    def _workday(self, day, gamme_is_daily):
        """Reporte une échéance tombant un jour non travaillé sur le jour travaillé voisin."""
        if gamme_is_daily:
            return day
        last = 5 if self.work_saturday else 4
        if day.weekday() <= last:
            return day
        # premier jour chômé : on avance au vendredi (ou samedi) ; sinon on recule au lundi
        if day.weekday() == last + 1:
            return day - timedelta(days=1)
        return day + timedelta(days=7 - day.weekday())

    def _occurrences(self, gamme, first):
        start, end = date(self.year, 1, 1), date(self.year, 12, 31)
        step = relativedelta(**{f'{gamme.unit}s': gamme.interval})
        daily = gamme.unit == 'day' and gamme.interval == 1
        result, count, due = [], 0, first
        while due <= end:
            day = min(max(self._workday(due, daily), start), end)
            result.append(day)
            count += 1
            due = first + step * count
        return result

    def _level(self, gammes):
        """Choisit pour chaque gamme la date de départ qui charge le moins son équipe.

        Les gammes les plus lourdes sont placées en premier ; les départs possibles
        couvrent la première période de la gamme (un mois pour une gamme mensuelle).
        """
        load = defaultdict(float)
        plan = {}
        start = date(self.year, 1, 1)

        def weight(gamme):
            return (gamme.duration or 0.25) * (gamme.workers or 1)

        for gamme in gammes.sorted(lambda g: (-weight(g), g.code or '', g.id)):
            period = (start + relativedelta(**{f'{gamme.unit}s': gamme.interval}) - start).days
            candidates = [start + timedelta(days=i) for i in range(min(period, 365))]
            if not (gamme.unit == 'day' and gamme.interval == 1):
                last = 5 if self.work_saturday else 4
                candidates = [day for day in candidates if day.weekday() <= last] or candidates
            candidates = candidates[::max(len(candidates) // MAX_CANDIDATES, 1)]
            team = gamme.team_id.id
            days = min(
                (self._occurrences(gamme, first) for first in candidates),
                key=lambda dates: (
                    max((load[team, day] for day in dates), default=0),
                    sum(load[team, day] for day in dates) / (len(dates) or 1),
                ),
            )
            for day in days:
                load[team, day] += weight(gamme)
            plan[gamme.id] = days
        return plan, load

    def _schedule(self, gamme, day):
        tz = pytz.timezone(self.env.user.tz or 'Africa/Casablanca')
        begin = tz.localize(datetime.combine(day, time(8))).astimezone(pytz.utc).replace(tzinfo=None)
        return {
            'schedule_date': begin,
            'schedule_end': begin + relativedelta(seconds=round((gamme.duration or 1) * 3600)),
        }

    def action_generate(self):
        self.ensure_one()
        if not self.env.user.has_group('maintenance.group_equipment_manager'):
            raise UserError("Réservé au responsable maintenance.")
        start, end = date(self.year, 1, 1), date(self.year, 12, 31)
        if start <= fields.Date.context_today(self):
            raise UserError("Le programme annuel se prépare pour une année qui n'a pas commencé.")
        Request = self.env['maintenance.request'].with_context(
            tracking_disable=True, mail_create_nolog=True, mail_create_nosubscribe=True)
        gammes = self.env['ofas.gamme'].search([
            ('state', '=', 'validated'), ('equipment_id.active', '=', True)])
        done = {gamme.id for [gamme] in Request._read_group(
            [('ofas_program_year', '=', self.year)], ['ofas_gamme_id'])}
        daily = gammes.filtered(lambda g: g.unit == 'day' and g.interval == 1)
        month_days = []
        if self.daily_month and not self.include_daily:
            first = date(self.year, int(self.daily_month), 1)
            month_days = [first + timedelta(days=i) for i in range((first + relativedelta(months=1) - first).days)]
            # une gamme quotidienne déjà programmée sur ce mois n'est pas reprise
            done_month = {gamme.id for [gamme] in Request._read_group(
                [('ofas_gamme_id', 'in', daily.ids), ('ofas_program_year', '=', self.year),
                 ('ofas_due_date', '>=', month_days[0]), ('ofas_due_date', '<=', month_days[-1])],
                ['ofas_gamme_id'])}
            daily = daily.filtered(lambda g: g.id not in done_month)
        others = gammes.filtered(lambda g: not (g.unit == 'day' and g.interval == 1) and g.id not in done)
        if self.include_daily:
            others |= daily.filtered(lambda g: g.id not in done)
        plan, load = self._level(others)
        if month_days:
            plan.update({gamme.id: month_days for gamme in daily})
            for gamme in daily:
                for day in month_days:
                    load[gamme.team_id.id, day] += (gamme.duration or 0.25) * (gamme.workers or 1)
        gammes = others | (daily if month_days else daily.browse())

        # les OT déjà ouverts et non commencés sont replacés dans le programme, pas doublés
        existing = defaultdict(list)
        for request in Request.search([
                ('ofas_gamme_id', 'in', gammes.ids), ('state', '=', 'normal'),
                ('ofas_program_year', '=', False),
                ('ofas_due_date', '>=', start), ('ofas_due_date', '<=', end),
        ], order='ofas_due_date, id'):
            if not request.ofas_operation_ids.filtered('result'):
                existing[request.ofas_gamme_id.id].append(request)

        values, created, moved = [], 0, 0
        for gamme in gammes:
            days = plan[gamme.id]
            if not days:
                continue
            # les échéances antérieures au programme restent à générer au jour le jour
            resume = gamme.next_date or end + timedelta(days=1)
            gamme.next_date = days[0]
            template = gamme._prepare_request_values()
            for index, day in enumerate(days):
                schedule = self._schedule(gamme, day)
                if index < len(existing[gamme.id]):
                    existing[gamme.id][index].write(
                        {**schedule, 'ofas_due_date': day, 'ofas_program_year': self.year})
                    moved += 1
                    continue
                values.append({**template, **schedule, 'ofas_due_date': day, 'ofas_program_year': self.year})
                if len(values) >= BATCH:
                    created += len(Request.create(values))
                    values = []
            gamme.next_date = resume
        created += len(Request.create(values))
        gammes._skip_programmed()

        weeks = defaultdict(float)
        for (team, day), hours in load.items():
            weeks[day.isocalendar()[:2]] += hours
        full = [hours for (year, week), hours in weeks.items() if year == self.year and 1 < week < 52]
        lines = [f"{created} OT créés et {moved} OT existants replacés pour {len(gammes)} gamme(s)."]
        skipped = len(done - set(gammes.ids))
        if skipped:
            lines.append(f"{skipped} gamme(s) déjà programmée(s) pour {self.year}, non modifiée(s).")
        if full:
            lines.append(
                f"Charge hebdomadaire (heures-homme) : moyenne {sum(full) / len(full):.0f}, "
                f"mini {min(full):.0f}, maxi {max(full):.0f}.")
        self.report = '\n'.join(lines)
        return {
            'type': 'ir.actions.act_window', 'res_model': self._name, 'res_id': self.id,
            'view_mode': 'form', 'target': 'new',
        }
