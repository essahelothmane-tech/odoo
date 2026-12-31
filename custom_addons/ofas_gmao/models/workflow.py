"""Circuit des demandes d'intervention et des OT, repris des statuts de l'ERP OFAS."""

STATUSES = [
    ('di_new', 'DI nouvelle'),
    ('di_refused', 'DI refusée'),
    ('cree', 'Créé'),
    ('crpr', 'En cours de préparation'),
    ('sopl', 'Sous-planification'),
    ('planned', 'Planifié'),
    ('running', 'En cours'),
    ('done_exec', 'Terminé'),
    ('closed', 'Clôturé'),
    ('cancelled', 'Annulé'),
]

# statut de départ -> {statut d'arrivée : rôle minimal}
TRANSITIONS = {
    'di_new': {'cree': 'planner', 'di_refused': 'planner', 'cancelled': 'requester'},
    'cree': {'crpr': 'planner', 'cancelled': 'planner'},
    'crpr': {'sopl': 'planner', 'cancelled': 'planner'},
    'sopl': {'planned': 'planner', 'cancelled': 'planner'},
    'planned': {'running': 'technician', 'cancelled': 'planner'},
    'running': {'done_exec': 'technician'},
    'done_exec': {'closed': 'planner'},
}

# statuts pendant lesquels un OT peut être en attente
WAITING_STATUSES = ('crpr', 'sopl', 'planned')

WAITS = [
    ('atpd', 'Attente pièce de rechange'),
    ('atrs', 'Attente ressources humaines'),
    ('atml', 'Attente moyens logistiques'),
    ('aths', 'Attente technique / HSE'),
    ('shutdown', 'Attente arrêt'),
]

# statut natif d'Odoo correspondant
NATIVE_STATE = {'closed': 'done', 'cancelled': 'cancelled', 'di_refused': 'cancelled'}
