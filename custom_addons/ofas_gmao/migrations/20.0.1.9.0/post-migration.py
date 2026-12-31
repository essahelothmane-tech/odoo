def migrate(cr, version):
    """Un préventif est un ordre de travail : il quitte les statuts de demande d'intervention."""
    cr.execute("""
        UPDATE maintenance_request SET ofas_status = 'cree'
         WHERE maintenance_type = 'preventive' AND ofas_status IN ('di_new', 'di_refused')
           AND state = 'normal'
    """)
