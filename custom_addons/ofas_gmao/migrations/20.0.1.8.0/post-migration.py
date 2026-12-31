def migrate(cr, version):
    """La check-list devient réservée au préventif : les opérations des OT correctifs restent lisibles."""
    cr.execute("""
        UPDATE maintenance_request r SET ofas_tasks = lines.text
          FROM (SELECT request_id, string_agg(name, E'\\n' ORDER BY sequence, id) AS text
                  FROM ofas_request_operation GROUP BY request_id) lines
         WHERE r.id = lines.request_id AND r.maintenance_type = 'corrective' AND r.ofas_tasks IS NULL
    """)
