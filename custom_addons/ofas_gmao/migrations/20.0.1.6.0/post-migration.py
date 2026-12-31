def migrate(cr, version):
    """Reprend les OT existants dans le circuit OFAS."""
    cr.execute("""
        UPDATE maintenance_request SET ofas_status = CASE
            WHEN state = 'done' THEN 'closed'
            WHEN state = 'cancelled' THEN 'cancelled'
            WHEN ofas_gamme_id IS NOT NULL THEN 'planned'
            WHEN maintenance_type = 'preventive' THEN 'cree'
            ELSE 'di_new'
        END
    """)
    cr.execute("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = 'maintenance_request' AND column_name = 'ofas_backlog_state'
    """)
    if cr.rowcount:
        cr.execute("""
            UPDATE maintenance_request SET ofas_wait = CASE ofas_backlog_state
                WHEN 'parts' THEN 'atpd' WHEN 'resources' THEN 'atrs' WHEN 'shutdown' THEN 'shutdown'
            END
             WHERE ofas_status IN ('crpr', 'sopl', 'planned')
        """)
