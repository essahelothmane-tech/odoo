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
    replan = fields.Boolean('Replanifier le programme existant')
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

    def _level(self, gammes, load=None):
        """Répartit les gammes sur les jours travaillés pour aplanir la charge de chaque métier.

        À charge égale, les équipements d'une même famille sont placés sur des jours
        différents. Les gammes hebdomadaires gardent un jour fixe ; à partir du mois,
        chaque échéance peut glisser de quelques jours vers un creux du planning.
        """
        load = defaultdict(float) if load is None else load
        family = defaultdict(float)
        plan = {}
        start, end = date(self.year, 1, 1), date(self.year, 12, 31)
        last = 5 if self.work_saturday else 4
        workdays = [day for day in (start + timedelta(days=i) for i in range((end - start).days + 1))
                    if day.weekday() <= last]

        def weight(gamme):
            return (gamme.duration or 0.25) * (gamme.workers or 1)

        def period(gamme):
            return (start + relativedelta(**{f'{gamme.unit}s': gamme.interval}) - start).days

        # d'abord les rythmes courts, peu déplaçables ; les autres comblent les creux
        for gamme in gammes.sorted(lambda g: (
                period(g) >= 28, -weight(g), g.equipment_id.category_id.id, g.code or '', g.id)):
            team, category = gamme.team_id.id, gamme.equipment_id.category_id.id
            length = period(gamme)

            def cost(day):
                return load[team, day], family[category, day]

            if length == 1:
                days = self._occurrences(gamme, start)
            elif length < 28:
                candidates = [day for day in workdays if (day - start).days < length] or [start]
                candidates = candidates[::max(len(candidates) // MAX_CANDIDATES, 1)]
                days = min(
                    (self._occurrences(gamme, first) for first in candidates),
                    key=lambda dates: (
                        max((load[team, day] for day in dates), default=0),
                        sum(load[team, day] for day in dates) / (len(dates) or 1),
                        sum(family[category, day] for day in dates) / (len(dates) or 1),
                    ),
                )
            else:
                step = relativedelta(**{f'{gamme.unit}s': gamme.interval})
                flex = 7 if length < 60 else 14
                first = min((day for day in workdays if (day - start).days < length), key=cost)
                days, count, theoretical = [first], 1, first + step
                while theoretical <= end:
                    window = [day for day in workdays if abs((day - theoretical).days) <= flex]
                    days.append(min(window, key=lambda d: (*cost(d), abs((d - theoretical).days))))
                    count += 1
                    theoretical = first + step * count
            for day in days:
                load[team, day] += weight(gamme)
                family[category, day] += weight(gamme)
            plan[gamme.id] = days
        return plan, load

    def _timetable(self, gammes, plan):
        """Heure de début de chaque intervention, en enchaînant le travail de chaque personne.

        Dans une équipe, la charge du jour est partagée entre les personnes disponibles ;
        chacune enchaîne les équipements d'une même famille à partir de 08:00.
        """
        work = defaultdict(list)
        for gamme in gammes:
            for day in plan[gamme.id]:
                work[gamme.team_id, day].append(gamme)
        offsets = {}
        for (team, day), items in work.items():
            if team.ofas_headcount <= 0:
                continue
            share = sum((g.duration or 0.25) * (g.workers or 1) for g in items) / team.ofas_headcount
            elapsed = 0.0
            for gamme in sorted(items, key=lambda g: (g.equipment_id.category_id.id, g.code or '', g.id)):
                duration = gamme.duration or 0.25
                if elapsed and elapsed + duration > max(share, duration):
                    elapsed = 0.0
                offsets[gamme.id, day] = min(elapsed, 14)
                elapsed += duration
        return offsets

    def _schedule(self, gamme, day, offset=0):
        tz = pytz.timezone(self.env.user.tz or 'Africa/Casablanca')
        begin = tz.localize(datetime.combine(day, time(8))).astimezone(pytz.utc).replace(tzinfo=None)
        begin += timedelta(minutes=round(offset * 60))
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
        # en replanification, seules les gammes dont un OT est déjà commencé sont laissées en place
        kept = [('ofas_program_year', '=', self.year)]
        if self.replan:
            kept += ['|', ('ofas_status', '!=', 'planned'), ('ofas_operation_ids.result', '!=', False)]
        done = {gamme.id for [gamme] in Request._read_group(kept, ['ofas_gamme_id'])}
        daily = gammes.filtered(lambda g: g.unit == 'day' and g.interval == 1)
        month_days = []
        if self.daily_month and not self.include_daily:
            first = date(self.year, int(self.daily_month), 1)
            month_days = [first + timedelta(days=i) for i in range((first + relativedelta(months=1) - first).days)]
            # une gamme quotidienne déjà programmée sur ce mois n'est pas reprise
            done_month = {gamme.id for [gamme] in Request._read_group(
                kept + [('ofas_gamme_id', 'in', daily.ids),
                        ('ofas_due_date', '>=', month_days[0]), ('ofas_due_date', '<=', month_days[-1])],
                ['ofas_gamme_id'])}
            daily = daily.filtered(lambda g: g.id not in done_month)
        others = gammes.filtered(lambda g: not (g.unit == 'day' and g.interval == 1) and g.id not in done)
        if self.include_daily:
            others |= daily.filtered(lambda g: g.id not in done)
        load = defaultdict(float)
        if month_days:
            for gamme in daily:
                for day in month_days:
                    load[gamme.team_id.id, day] += (gamme.duration or 0.25) * (gamme.workers or 1)
        plan, load = self._level(others, load)
        if month_days:
            plan.update({gamme.id: month_days for gamme in daily})
        gammes = others | (daily if month_days else daily.browse())

        # les OT déjà ouverts et non commencés sont replacés dans le programme, pas doublés
        existing = defaultdict(list)
        for request in Request.search([
                ('ofas_gamme_id', 'in', gammes.ids), ('ofas_status', '=', 'planned'),
                ('ofas_program_year', 'in', [False, self.year] if self.replan else [False]),
                ('ofas_due_date', '>=', start), ('ofas_due_date', '<=', end),
        ], order='ofas_due_date, id'):
            if not request.ofas_operation_ids.filtered('result'):
                existing[request.ofas_gamme_id.id].append(request)

        offsets = self._timetable(gammes, plan)
        values, created, moved, surplus = [], 0, 0, Request.browse()
        for gamme in gammes:
            days = plan[gamme.id]
            if not days:
                continue
            # les échéances antérieures au programme restent à générer au jour le jour
            resume = gamme.next_date or end + timedelta(days=1)
            gamme.next_date = days[0]
            template = gamme._prepare_request_values()
            current = existing[gamme.id]
            if month_days and gamme in daily:
                current = [r for r in current if month_days[0] <= r.ofas_due_date <= month_days[-1]]
            surplus += Request.concat(*[r for r in current[len(days):] if r.ofas_program_year == self.year])
            for index, day in enumerate(days):
                schedule = self._schedule(gamme, day, offsets.get((gamme.id, day), 0))
                if index < len(current):
                    current[index].write(
                        {**schedule, 'ofas_due_date': day, 'ofas_program_year': self.year})
                    moved += 1
                    continue
                values.append({**template, **schedule, 'ofas_due_date': day, 'ofas_program_year': self.year})
                if len(values) >= BATCH:
                    created += len(Request.create(values))
                    values = []
            gamme.next_date = resume
        created += len(Request.create(values))
        surplus.unlink()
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
