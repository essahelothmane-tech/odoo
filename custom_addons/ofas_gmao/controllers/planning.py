from datetime import date, timedelta

from odoo import fields, http
from odoo.http import request

from ..models.gamme import DISCIPLINES


def _integer(value):
    return int(value) if value and value.isdigit() else None


class OfasPlanningController(http.Controller):

    @http.route('/ofas/planning', type='http', auth='user', methods=['GET'])
    def planning(self, week=None, weeks='1', discipline=None, team=None, location=None, type=None,
                 forecast=None, filtered=None, **kwargs):
        if not request.env.user._is_internal():
            raise request.not_found()
        try:
            year, number = week.split('-W')
            start = date.fromisocalendar(int(year), int(number), 1)
        except (AttributeError, ValueError):
            today = fields.Date.context_today(request.env.user)
            start = today - timedelta(days=today.weekday())
        filters = {
            'discipline': discipline if discipline in dict(DISCIPLINES) else None,
            'team_id': _integer(team),
            'location_id': _integer(location),
            'maintenance_type': type if type in ('preventive', 'corrective') else None,
            # case à cocher : absente de l'URL quand elle est décochée dans le formulaire
            'forecast': bool(forecast) if filtered else True,
        }
        data = request.env['ofas.planning'].get_data(start, weeks=_integer(weeks) or 1, **filters)

        def iso_week(day):
            calendar = day.isocalendar()
            return f'{calendar.year}-W{calendar.week:02d}'

        now = fields.Datetime.context_timestamp(request.env.user, fields.Datetime.now())
        return request.render('ofas_gmao.planning_page', {
            'data': data,
            'filters': filters,
            'week': iso_week(data['start']),
            'week_number': data['start'].isocalendar().week,
            'previous_week': iso_week(data['start'] - timedelta(days=7)),
            'next_week': iso_week(data['start'] + timedelta(days=7)),
            'disciplines': DISCIPLINES,
            'teams': request.env['maintenance.team'].search([]),
            'locations': request.env['ofas.location'].search([]),
            'edited': now.strftime('%d/%m/%Y à %H:%M'),
        })
