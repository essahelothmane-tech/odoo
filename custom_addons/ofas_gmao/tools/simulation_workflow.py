"""Simulation filmée du circuit DI → OT → clôture, à lancer sur une base d'essai uniquement.

    pip install playwright && playwright install ffmpeg
    ACCOUNTS_FILE=COMPTES_DE_TEST.txt OUT_DIR=videos python simulation_workflow.py
Utilise les comptes de create_test_users.py ; crée une demande et sort réellement des pièces du stock.
"""
import os
import re
import time

from playwright.sync_api import sync_playwright

URL = os.environ.get('BASE_URL', 'http://localhost:8069')
OUT = os.environ.get('OUT_DIR', 'videos')
EQUIPMENT = os.environ.get('EQUIPMENT', 'G-BC-1 - ')
PART = os.environ.get('PART', 'PMEC-24-45-112-18')
HEADLESS = os.environ.get('HEADLESS') == '1'

with open(os.environ['ACCOUNTS_FILE'], encoding='utf-8') as handle:
    PASSWORDS = dict(line.split('\t')[:2] for line in handle.read().splitlines() if '\t' in line)

with sync_playwright() as p:
    browser = p.chromium.launch(
        headless=HEADLESS, channel=os.environ.get('CHANNEL') or None,
        executable_path=os.environ.get('BROWSER_PATH') or None, slow_mo=250)
    context = browser.new_context(
        viewport={'width': 1440, 'height': 860}, record_video_dir=OUT,
        record_video_size={'width': 1440, 'height': 860}, locale='fr-FR')
    page = context.new_page()
    page.set_default_timeout(60000)
    caption = {'text': ''}

    def banner(text=None, pause=2.5):
        caption['text'] = text or caption['text']
        page.evaluate("""text => {
            let el = document.getElementById('ofas-sim');
            if (!el) {
                el = document.createElement('div');
                el.id = 'ofas-sim';
                el.style.cssText = 'position:fixed;left:50%;bottom:14px;transform:translateX(-50%);z-index:99999;'
                    + 'background:#1f4d2e;color:#fff;font:600 19px sans-serif;padding:12px 22px;border-radius:8px;'
                    + 'box-shadow:0 4px 18px rgba(0,0,0,.35);pointer-events:none;max-width:90%;text-align:center';
                document.body.appendChild(el);
            }
            el.textContent = text;
        }""", caption['text'])
        time.sleep(pause)

    def settle():
        page.wait_for_load_state('load')
        time.sleep(1.2)

    def login(account, text):
        context.clear_cookies()
        if page.url.startswith(URL):
            # sinon la page de connexion propose les comptes déjà utilisés au lieu du formulaire
            page.evaluate('localStorage.clear()')
        page.goto(f'{URL}/web/login')
        page.fill('input[name=login]', account)
        page.fill('input[name=password]', PASSWORDS[account])
        banner(text, 2)
        page.locator('button[type=submit]').first.click()
        page.wait_for_selector('.o_main_navbar')
        settle()

    def open_request(request_id):
        page.goto(f'{URL}/odoo/action-ofas_gmao.backlog_action/{request_id}')
        page.wait_for_selector('.o_form_view')
        settle()
        banner(pause=1)

    def field(name):
        return page.locator(f'.o_form_view .o_field_widget[name="{name}"]').first

    def choose(locator, text):
        locator.click()
        locator.fill(text)
        option = page.locator('.o-autocomplete--dropdown-item', has_text=text).first
        option.wait_for()
        option.click()
        time.sleep(0.6)

    def text(name, value):
        field(name).locator('textarea, input').first.fill(value)
        page.keyboard.press('Tab')

    def save():
        button = page.locator('.o_form_button_save').first
        if button.is_visible():
            button.click()
            time.sleep(1.5)

    def tab(name):
        page.get_by_role('tab', name=name).click()
        time.sleep(1)

    def status():
        return page.locator('.o_field_widget[name="ofas_status"] .o_arrow_button_current').first.inner_text().strip()

    def move(label, expected):
        page.locator('.o_form_view header button, .o_control_panel button, .o_statusbar_buttons button') \
            .filter(has_text=re.compile(f'^\\s*{re.escape(label)}\\s*$')).first.click()
        page.wait_for_function(
            """expected => [...document.querySelectorAll('.o_field_widget[name="ofas_status"] .o_arrow_button_current')]
                   .some(el => el.textContent.trim() === expected)""", arg=expected)
        print(f'{label} -> {status()}', flush=True)
        banner(f'{label} → statut « {expected} »', 2.5)

    # 1. demande d'intervention
    login('demandeur', '1/9 · Le DEMANDEUR (production) se connecte')
    page.goto(f'{URL}/odoo/action-ofas_gmao.backlog_action/new')
    page.wait_for_selector('.o_form_view')
    settle()
    banner(f'2/9 · Demande d\'intervention sur le convoyeur {EQUIPMENT.strip(" -")}', 2)
    text('name', 'SIMULATION - Bruit anormal au palier tendeur')
    choose(field('equipment_id').locator('input'), EQUIPMENT)
    choose(field('maintenance_team_id').locator('input'), 'Maintenance Mécanique')
    save()
    page.wait_for_url(re.compile(r'/\d+$'))
    request_id = page.url.rstrip('/').split('/')[-1]
    print('demande', request_id, status(), flush=True)
    banner('Demande enregistrée : statut « DI nouvelle »', 3)

    # 2. validation et préparation
    login('planificateur', '3/9 · Le PLANIFICATEUR se connecte')
    open_request(request_id)
    banner('4/9 · Il approuve la demande', 1.5)
    move('Valider la demande', 'Créé')
    move('Préparer', 'En cours de préparation')
    banner('5/9 · Préparation : mode opératoire, sécurité, check-list, pièce de rechange', 2)
    tab('Préparation')
    text('ofas_technical_description', 'Remplacement du palier tendeur UCT 208 du convoyeur.')
    text('ofas_method', 'Consigner, détendre la bande, déposer le palier, poser le neuf, régler la tension, essayer.')
    text('ofas_skills', 'Mécanicien convoyeur')
    text('ofas_safety', 'Consignation électrique du convoyeur et cadenassage.')
    text('ofas_constraints', 'Arrêt du convoyeur nécessaire.')
    banner(pause=2.5)
    tab('Check-list')
    for index, operation in enumerate(('Consigner le convoyeur', 'Remplacer le palier tendeur', 'Essai et centrage de bande')):
        field('ofas_operation_ids').locator('.o_field_x2many_list_row_add a, .o_field_x2many_list_row_add button').first.click()
        row = field('ofas_operation_ids').locator('.o_selected_row')
        row.locator('[name="name"] input').fill(operation)
        time.sleep(0.4)
    save()
    banner(pause=2)
    tab('Pièces et ressources')
    banner('6/9 · Affectation de la PDR depuis l\'Inventaire : le stock disponible s\'affiche', 1.5)
    field('ofas_resource_ids').locator('.o_field_x2many_list_row_add a, .o_field_x2many_list_row_add button').first.click()
    row = field('ofas_resource_ids').locator('.o_selected_row')
    choose(row.locator('[name="product_id"] input'), PART)
    row.locator('[name="quantity"] input').fill('2')
    page.keyboard.press('Tab')
    save()
    banner(pause=4)
    move('Préparation terminée', 'Sous-planification')
    banner('7/9 · Planification de l\'OT', 1.5)
    move('Planifier', 'Planifié')

    # 3. exécution
    login('tech.meca', '8/9 · Le TECHNICIEN MÉCANIQUE se connecte')
    open_request(request_id)
    move('Démarrer', 'En cours')
    tab('Pièces et ressources')
    banner('Il sort la pièce du magasin', 1.5)
    page.get_by_role('button', name='Sortir les pièces du stock').click()
    page.locator('.modal-footer .btn-primary').click()
    time.sleep(2)
    banner('Pièce sortie : le stock a diminué et la ligne est verrouillée', 4)
    tab('Check-list')
    banner('Il remplit la check-list', 1)
    rows = field('ofas_operation_ids').locator('.o_data_row')
    for index in range(rows.count()):
        rows.nth(index).locator('[name="result"]').click()
        select = field('ofas_operation_ids').locator('.o_selected_row [name="result"]')
        if select.locator('select').count():
            select.locator('select').select_option(label='Conforme')
        else:
            select.locator('input').click()
            page.locator('.o_select_menu_item, .dropdown-item', has_text='Conforme').first.click()
        time.sleep(0.5)
    save()
    banner(pause=2)
    tab('Compte rendu')
    text('ofas_cause', 'Roulement du palier usé, défaut de graissage.')
    text('ofas_work_done', 'Palier tendeur remplacé, bande recentrée, essai sans bruit.')
    text('ofas_hours', '02:00')
    save()
    banner('Compte rendu saisi', 2.5)
    move('Terminer', 'Terminé')

    # 4. clôture
    login('planificateur', '9/9 · Le PLANIFICATEUR réceptionne et clôture')
    open_request(request_id)
    tab('Compte rendu')
    text('ofas_closure_notes', 'Travaux réceptionnés avec la production.')
    save()
    move('Clôturer', 'Clôturé')
    banner('Circuit terminé : DI → préparation → planification → exécution → clôture', 5)

    video = page.video
    context.close()
    target = os.path.join(OUT, 'simulation-circuit-OT.webm')
    video.save_as(target)
    video.delete()
    browser.close()
    print('VIDEO', target, f'OT {request_id}', flush=True)
