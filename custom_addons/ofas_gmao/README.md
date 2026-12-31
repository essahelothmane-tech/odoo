# GMAO OFAS (module Odoo 20)

Complète l'application **Maintenance** d'Odoo pour la phase de post-commissioning.

| Besoin | Où |
|---|---|
| Arborescence technique (site, zone, système, sous-système) | Maintenance > Arborescence |
| Fiche équipement : repère, localisation, criticité A/B/C, sous-équipements, données manquantes | Maintenance > Équipement |
| Gammes préventives : opérations, périodicité, durée, validation | Maintenance > Gammes préventives |
| OT numérotés (OT-C / OT-P), compte rendu | Fiche d'un OT |
| Check-list : conforme / anomalie / non applicable, mesures avec limites | Onglet « Check-list » de la gamme et de l'OT |
| Demande d'intervention automatique sur anomalie (réglable ligne par ligne) | Colonne « DI si anomalie » de la gamme |
| Backlog avec situation (attente pièces, arrêt, ressources…) | Maintenance > Backlog |
| Historique des interventions | Maintenance > Historique |
| Plan de charge hebdomadaire en Gantt, imprimable en A3 ou PDF | Maintenance > Planification |

## Installation

Il faut un Odoo **20** auto-hébergé ou Odoo.sh (Odoo Online n'accepte pas de module Python).

```
./odoo-bin -d <base> --addons-path=addons,custom_addons -i ofas_gmao --load-language=fr_FR
```

## Mise en données

1. Importer (import standard d'Odoo) : équipes, catégories, équipements.
2. Créer l'arborescence, puis affecter la localisation des équipements (filtre ou tri sur le repère,
   sélection dans la liste, modification groupée).
3. Maintenance > Configuration > Importer les gammes : fichier des demandes préventives (.xlsx),
   une ligne par gamme. Ne pas importer ce même fichier comme demandes de maintenance.
4. Vérifier puis **valider** les gammes. Seules les gammes validées créent des OT.

## Règles de génération des OT préventifs

- Tâche planifiée quotidienne ; OT créé `n` jours avant l'échéance (7 par défaut).
- Un seul OT ouvert par gamme. Les échéances manquées sont regroupées en un OT en retard.
- L'échéance suivante est calculée sur le calendrier, pas sur la date de clôture.
- La clôture d'un OT correctif exige le champ « Travaux réalisés ».

## Rôles et circuit

Rôles (fiche utilisateur, ligne « Maintenance ») : demandeur (aucun rôle), Technicien (OT de ses
équipes), Chef d'équipe / Planificateur, et Gestionnaire d'équipements (responsable fiabilité).

Circuit : DI nouvelle → Créé → En cours de préparation → Sous-planification → Planifié → En cours →
Terminé → Clôturé. Aucune étape ne se saute. Les OT issus d'une gamme naissent « Planifié ».

## Ordres de travail et demandes d'intervention

Un préventif est directement un ordre de travail : il n'a jamais le statut de demande d'intervention.
Une demande d'intervention est toujours corrective et devient un OT correctif à sa validation.
Le backlog et l'historique ont chacun deux rubriques : préventif et correctif.

## Intervenants

Les personnes sans compte Odoo se saisissent dans « Maintenance > Intervenants » (ou
`tools/import_technicians.py`), se choisissent dans l'onglet « Ressources humaines » de l'OT
et apparaissent par leur nom dans la planification.

## Pièces

Chaque OT porte ses pièces et ressources. Pour un article géré en stock, l'OT montre la quantité
disponible et « Sortir les pièces du stock » crée le mouvement dans l'Inventaire, référencé par le
numéro d'OT. Une sortie impossible faute de stock est refusée ; un retour se fait dans l'Inventaire.

## Check-list et inspection

La check-list concerne les OT préventifs. L'Inspecteur la remplit sur les OT de ses équipes, sans
toucher au reste ; technicien, planificateur et responsable peuvent aussi la remplir. Sur un OT
correctif, les « Opérations à réaliser » se saisissent dans la préparation.

## Préparation et notifications

Les ressources humaines ont leur onglet : un intervenant affecté devient assigné de l'OT. Le mode
opératoire se joint en PDF pendant la préparation. La clé mécanique, en haut de l'écran, avertit les
planificateurs et responsables des nouvelles demandes correctives.

## Capacité

Sur chaque équipe (Maintenance > Configuration > Équipes), l'effectif disponible et la durée
du poste donnent le taux de charge affiché dans la Planification. Le programme annuel s'en
sert aussi pour enchaîner les heures de début au fil de la journée.

## Programme annuel

Maintenance > Configuration > Programme annuel crée tous les OT préventifs d'une année à venir, en lissant la
charge par équipe (lundi à vendredi, samedi en option ; les gammes quotidiennes tous les jours, sur un mois choisi ou toute l'année, en option).
Il recalcule les échéances des gammes ; les OT ouverts non commencés sont replacés, pas doublés.

## Pas encore inclus

KPI (MTBF, MTTR, disponibilité, respect du préventif), pièces de rechange et stock, coûts,
matrice de criticité.

## Tests

```
./odoo-bin -d <base_de_test> --addons-path=addons,custom_addons -i ofas_gmao --test-enable --test-tags /ofas_gmao --stop-after-init
```
