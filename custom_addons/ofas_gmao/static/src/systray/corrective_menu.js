import { Component, onWillDestroy, onWillStart, proxy } from "@odoo/owl";

import { Dropdown } from "@web/core/dropdown/dropdown";
import { registry } from "@web/core/registry";
import { user } from "@web/core/user";
import { useService } from "@web/core/utils/hooks";

const DOMAIN = [["ofas_status", "=", "di_new"], ["maintenance_type", "=", "corrective"]];
// filet de sécurité si la notification en direct n'arrive pas
const REFRESH_DELAY = 30000;

export class OfasCorrectiveMenu extends Component {
    static components = { Dropdown };
    static template = "ofas_gmao.CorrectiveMenu";

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.notification = useService("notification");
        const bus = useService("bus_service");
        this.state = proxy({ allowed: false, count: 0, requests: [] });

        const onNewRequest = (request) => {
            this.notification.add(`${request.title} (${request.equipment})`, {
                title: "Nouvelle demande corrective",
                type: "warning",
                sticky: true,
                buttons: [{ name: "Ouvrir", primary: true, onClick: () => this.open(request.id) }],
            });
            this.load();
        };
        let timer;
        onWillStart(async () => {
            this.state.allowed = await user.hasGroup("ofas_gmao.group_planner");
            if (this.state.allowed) {
                bus.subscribe("ofas_gmao/new_request", onNewRequest);
                bus.start();
                timer = setInterval(() => this.load(), REFRESH_DELAY);
                await this.load();
            }
        });
        onWillDestroy(() => {
            clearInterval(timer);
            bus.unsubscribe("ofas_gmao/new_request", onNewRequest);
        });
    }

    async load() {
        const { records, length } = await this.orm.silent.webSearchRead("maintenance.request", DOMAIN, {
            specification: { ofas_ref: {}, name: {}, equipment_id: { fields: { display_name: {} } } },
            order: "id desc",
            limit: 8,
        });
        this.state.requests = records;
        this.state.count = length;
    }

    open(id) {
        return this.action.doAction(
            { type: "ir.actions.act_window", res_model: "maintenance.request", res_id: id, views: [[false, "form"]] },
            { clearBreadcrumbs: true }
        );
    }

    openAll() {
        return this.action.doAction(
            {
                type: "ir.actions.act_window",
                name: "Demandes correctives à valider",
                res_model: "maintenance.request",
                views: [[false, "list"], [false, "form"]],
                domain: DOMAIN,
            },
            { clearBreadcrumbs: true }
        );
    }
}

registry.category("systray").add("ofas_gmao.corrective_menu", { Component: OfasCorrectiveMenu }, { sequence: 30 });
