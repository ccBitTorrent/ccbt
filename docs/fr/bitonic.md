# Bitonic - Tableau de Bord Terminal

**Bitonic** est le point d'entrée principal de ccBitTorrent, fournissant un tableau de bord terminal interactif en direct pour surveiller et gérer les torrents, les pairs, les vitesses et les métriques système.

- Point d'entrée : [ccbt/interface/terminal_dashboard.py:main](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3914)
- Défini dans : [pyproject.toml:81](https://github.com/ccBittorrent/ccbt/blob/main/pyproject.toml#L81)
- Classe principale : [ccbt/interface/terminal_dashboard.py:TerminalDashboard](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3009)

## Lancement de Bitonic

Lancez Bitonic en utilisant le point d'entrée dédié :
```bash
uv run bitonic
```

Ou via la CLI :
```bash
uv run ccbt dashboard
```

Avec options :
```bash
# Intervalle de rafraîchissement personnalisé (secondes)
uv run bitonic --refresh 2.0

# Via CLI avec règles d'alerte
uv run ccbt dashboard --rules /path/to/alert-rules.json
```

Implémentation : [ccbt/cli/monitoring_commands.py:dashboard](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/cli/monitoring_commands.py#L20)

## Exemple Complet de Parcours Utilisateur

![Bitonic Add Torrent Wizard](../assets/screenshots/tui/add-torrent-wizard.png)

## Visualisation du Tableau de Bord Terminal

### Disposition du Tableau de Bord Principal

![Bitonic Dashboard Overview](../assets/screenshots/tui/dashboard-overview.png)

### Raccourcis Clavier

#### Actions du Tableau de Bord Principal
- `p` - Mettre en pause le torrent
- `r` - Reprendre le torrent
- `q` - Quitter
- `i` - Ajout rapide de torrent
- `o` - Ajout avancé de torrent
- `b` - Parcourir pour ajouter un torrent
- `?` - Aide

#### Configuration
- `g` - Configuration globale
- `t` - Configuration du torrent

#### Écrans de Surveillance
- `s` - Ressources Système
- `m` - Métriques de Performance
- `n` - Qualité du Réseau
- `h` - Tendances Historiques
- `a` - Tableau de Bord des Alertes
- `e` - Explorateur de Métriques
- `x` - Analyse de Sécurité

#### Gestion des Protocoles
- `Ctrl+X` - Gestion Xet
- `Ctrl+Y` - Gestion IPFS
- `Ctrl+S` - Configuration SSL
- `Ctrl+P` - Configuration Proxy
- `Ctrl+R` - Résultats de Scrape
- `Ctrl+N` - Gestion NAT
- `Ctrl+U` - Configuration uTP

#### Navigation
- `F2` - Menu de Navigation

## Ajouter un Torrent 

L'écran Ajouter Torrent est un formulaire modal complet en 11 étapes qui guide les utilisateurs pour ajouter un torrent avec toutes les options de configuration disponibles. Il fournit une interface structurée et conviviale pour configurer les téléchargements de torrents avec des fonctionnalités avancées.

### Flux de Processus

![Bitonic Global Configuration](../assets/screenshots/tui/config-global.png)

### Étape 1 : Entrée Torrent

```

### Étape 2 : Répertoire de Sortie

```

### Step 3: Fichier Sélectionnerion

```

### Étape 4 : Limites de Débit

```

### Étape 5 : Priorité de la File

```

### Étape 6 : Option de Reprise

```

### Étape 7 : Options du Protocole Xet

```

### Étape 8 : Options du Protocole IPFS

```

### Étape 9 : Options de Scrape

```

### Étape 10 : Options du Protocole uTP

```

### Étape 11 : Options de Traversée NAT

```

## Hiérarchie des Widgets

```

## Écrans Disponibles

### Écrans de Surveillance
1. **SystemResourcesScreen** - CPU, memory, disk, network usage
2. **PerformanceMetricsScreen** - Performance metrics from MetricsCollector
3. **NetworkQualityScreen** - Network quality metrics for peers
4. **HistoricalTrendsScreen** - Historical trends with sparklines
5. **AlertsDashboardScreen** - Enhanced alerts with filtering
6. **MetricsExplorerScreen** - Explore all metrics with export
7. **QueueMetricsScreen** - Queue metrics (position, priority, waiting time)
8. **DiskIOMetricsScreen** - Disk I/O statistics
9. **TrackerMetricsScreen** - Tracker metrics (announce/scrape success)
10. **PerformanceAnalysisScreen** - Performance analysis from CLI
11. **DiskAnalysisScreen** - Disk analysis from disk-detect/stats

### Écrans de Configuration
1. **GlobalConfigMainScreen** - Main global config with section selector
2. **GlobalConfigDetailScreen** - Detail screen for global config sections
3. **PerTorrentConfigMainScreen** - Main per-torrent config with torrent selector
4. **TorrentConfigDetailScreen** - Detail screen for per-torrent config

### Écrans de Gestion des Protocoles
1. **XetManagementScreen** - Xet protocol management
2. **IPFSManagementScreen** - IPFS protocol management
3. **SSLConfigScreen** - SSL/TLS configuration
4. **ProxyConfigScreen** - Proxy configuration
5. **ScrapeResultsScreen** - View cached scrape results
6. **NATManagementScreen** - NAT traversal (NAT-PMP, UPnP)
7. **UTPConfigScreen** - uTP configuration

### Écrans Utilitaires
1. **AideScreen** - Keyboard shortcuts and help
2. **NavigationMenuScreen** - Navigation menu/sidebar
3. **AddTorrentScreen** - Advanced torrent addition (multi-step form)
4. **FichierSélectionnerionScreen** - Fichier selection management
5. **ConfirmationDialog** - Modal confirmation dialog

## Exemples de Disposition d'Écran

### Ressources Système Screen
![Bitonic Terminal Dashboard](../assets/screenshots/tui/dashboard-overview.png)

### Métriques de Performance Screen
```

### Qualité du Réseau Screen
![Bitonic Network Quality](../assets/screenshots/tui/monitoring-network-quality.png)

### Tendances Historiques Screen
```

### Tableau de Bord des Alertes Screen
![Bitonic Alerts Dashboard](../assets/screenshots/tui/monitoring-alerts.png)

### Explorateur de Métriques Screen
```

### Queue Metrics Screen
```

### Disk I/O Metrics Screen
```

### Tracker Metrics Screen
```

### Menu de Navigation Screen
![Bitonic Navigation Menu](../assets/screenshots/tui/navigation-menu.png)

### Aide Screen
![Bitonic Quick Add Modal](../assets/screenshots/tui/quick-add-modal.png)

### Global Config Main Screen
```

### Global Config Detail Screen
```

### Per-Torrent Config Main Screen
```

### Torrent Config Detail Screen
```

### Fichier Sélectionnerion Screen
```

### Add Torrent Screen (Multi-step Form)
```

### Gestion Xet Screen
![Bitonic XET Workspace Tab](../assets/screenshots/tui/xet-workspace-tab.png)

### Gestion IPFS Screen
![Bitonic IPFS Tab](../assets/screenshots/tui/ipfs-content-tab.png)

### Configuration SSL Screen
```

### Configuration Proxy Screen
```

### Résultats de Scrape Screen
```

### Gestion NAT Screen
```

### Configuration uTP Screen
```

### Confirmation Dialog (Modal)
```

## Fonctionnalités

### Mises à Jour en Temps Réel
Suivi en direct du statut et de la progression des torrents, mis à jour à intervalles configurables. See [ccbt/interface/terminal_dashboard.py:_poll_once](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L389).

### Surveillance des Pairs
Voir les pairs connectés, leurs vitesses et les informations du client. See [ccbt/interface/terminal_dashboard.py:PeersTable](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L228).

### Visualisation de la Vitesse
Graphiques de vitesse de téléchargement/téléversement avec sparklines. See [ccbt/interface/terminal_dashboard.py:SpeedSparklines](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L250).

### Système d'Alertes
Notifications en temps réel pour les événements importants. See [ccbt/interface/terminal_dashboard.py:491](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L491) for alert display.

### Contrôles Interactifs
Raccourcis clavier pour les opérations courantes. See [ccbt/interface/terminal_dashboard.py:on_key](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3240).

### Support Multi-Torrent
Surveiller plusieurs téléchargements simultanément. See [ccbt/interface/terminal_dashboard.py:TorrentsTable](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L221).

### Écrans de Surveillance
Écrans spécialisés pour les métriques de surveillance détaillées :
- **Ressources Système** (`s`) - Utilisation CPU, mémoire, disque, I/O réseau
- **Métriques de Performance** (`m`) - Données de performance de MetricsCollector et MetricsPlugin
- **Qualité du Réseau** (`n`) - Qualité de connexion des pairs et statistiques réseau
- **Tendances Historiques** (`h`) - Tendances de métriques historiques avec sparklines
- **Tableau de Bord des Alertes** (`a`) - Règles d'alerte, alertes actives et historique des alertes
- **Explorateur de Métriques** (`e`) - Parcourir et explorer toutes les métriques disponibles

Voir la section [Écrans de Surveillance](#monitoring-screens) pour plus de détails.

## Disposition du Tableau de Bord

Le tableau de bord est construit avec [Textual](https://textual.textualize.io/) et organisé en panneaux:

### Structure de Disposition
- **En-tête**: Horloge et titre de l'application. Voir [ccbt/interface/terminal_dashboard.py:323](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L323)
- **Corps**: Divisé en sections gauche et droite. Voir [ccbt/interface/terminal_dashboard.py:324](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L324)
- **Panneau Gauche**: Vue d'ensemble et graphiques de vitesse
- **Panneau Droit**: Torrents, pairs, détails et journaux
- **Pied de page**: Barre d'état et alertes. Voir [ccbt/interface/terminal_dashboard.py:333-334](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L333-L334)

Style CSS : [ccbt/interface/terminal_dashboard.py:279-297](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L279-L297)

### Panneaux

#### Panneau de Vue d'Ensemble
Affiche les statistiques globales. Implémentation : [ccbt/interface/terminal_dashboard.py:Overview](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L174)
- Vitesse de Téléchargement: Taux de téléchargement global actuel
- Vitesse de Téléversement: Taux de téléversement global actuel
- Pairs Connectés: Nombre total de pairs connectés
- Torrents Actifs: Nombre de torrents en téléchargement/partage
- Progressionion Moyenne: Pourcentage de progression global

#### Panneau des Torrents
Affiche tous les torrents actifs dans un tableau. Implémentation : [ccbt/interface/terminal_dashboard.py:TorrentsTable](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L196)
- Hash d'Information: Identifiant du torrent
- Nom: Nom du torrent
- Statut: Statut actuel (téléchargement, partage, en pause)
- Progression: Pourcentage de complétion
- Taux Descendant/Montant: Vitesses de transfert

#### Panneau des Pairs
Affiche les pairs pour le torrent sélectionné. Implémentation : [ccbt/interface/terminal_dashboard.py:PeersTable](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L228)
- Adresse IP: Adresse IP du pair
- Port: Port du pair
- Taux Descendant/Montant: Vitesses de transfert vers/depuis le pair
- Étranglé: Si le pair est étranglé
- Client: Identification du client BitTorrent

#### Sparklines de Vitesse
Visualisation de vitesse en temps réel. Implémentation : [ccbt/interface/terminal_dashboard.py:SpeedSparklines](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L250)
- Graphique de Téléchargement: Sparkline affichant l'historique de la vitesse de téléchargement
- Graphique de Téléversement: Sparkline affichant l'historique de la vitesse de téléversement
- Maintient les 120 derniers échantillons (~2 minutes à 1s de rafraîchissement). Voir [ccbt/interface/terminal_dashboard.py:269](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L269)

#### Panneau de Détails
Affiche des informations détaillées pour le torrent sélectionné. Implémentation : [ccbt/interface/terminal_dashboard.py:428-439](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L428-L439)

#### Panneau d'Alertes
Affiche les règles d'alerte et les alertes actives. Implémentation : [ccbt/interface/terminal_dashboard.py:3059-3102](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3059-L3102)

## Écrans de Surveillance

Bitonic fournit des écrans de surveillance spécialisés accessibles depuis le tableau de bord principal. Chaque écran se concentre sur un domaine de surveillance spécifique avec des métriques et visualisations détaillées.

### Écran des Ressources Système

**Accès** : Appuyez sur `s` depuis le tableau de bord principal

**Objectif** : Afficher l'utilisation des ressources système (CPU, mémoire, disque, I/O réseau).

**Fonctionnalités** :
- Pourcentage d'utilisation CPU avec barre de progression
- Pourcentage d'utilisation mémoire avec barre de progression
- Pourcentage d'utilisation disque avec barre de progression
- Nombre de processus
- Statistiques I/O réseau (octets envoyés/reçus)

**Implémentation** : [ccbt/interface/terminal_dashboard.py:SystemResourcesScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L690)

**Navigation** : Appuyez sur `Échap` ou `q` pour revenir au tableau de bord principal

### Écran des Métriques de Performance

**Accès** : Appuyez sur `m` depuis le tableau de bord principal

**Objectif** : Afficher les métriques de performance de MetricsCollector et MetricsPlugin.

**Fonctionnalités** :
- Nombre de connexions de pairs
- Vitesses de téléchargement/téléversement
- Statistiques de pièces complétées/échouées
- Statistiques de requêtes/réponses du tracker
- Métriques basées sur les événements de MetricsPlugin (si disponible)
- Statistiques de collecte de métriques

**Implémentation** : [ccbt/interface/terminal_dashboard.py:PerformanceMetricsScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L811)

**Sources de Données** :
- `MetricsCollector.get_performance_metrics()`
- `MetricsCollector.get_metrics_statistics()`
- `MetricsPlugin.get_aggregates()` (si disponible)

**Navigation** : Appuyez sur `Échap` ou `q` pour revenir au tableau de bord principal

### Écran de Qualité du Réseau

**Accès** : Appuyez sur `n` depuis le tableau de bord principal

**Objectif** : Afficher les métriques de qualité réseau pour les pairs et les connexions.

**Fonctionnalités** :
- Statistiques réseau globales
- Tableau de qualité réseau par torrent
- Métriques de qualité de connexion des pairs avec indicateurs visuels
- Score de qualité de connexion (0-100)

**Implémentation** : [ccbt/interface/terminal_dashboard.py:NetworkQualityScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L889)

**Calcul de Qualité** :
- Basé sur les vitesses des pairs et le statut d'étranglement
- Indicateurs visuels : ████████ (excellent), ██████░░ (bon), ████░░░░ (moyen), ██░░░░░░ (faible)

**Navigation** : Appuyez sur `Échap` ou `q` pour revenir au tableau de bord principal

### Écran des Tendances Historiques

**Accès** : Appuyez sur `h` depuis le tableau de bord principal

**Objectif** : Afficher les tendances historiques pour diverses métriques en utilisant des sparklines.

**Fonctionnalités** :
- Plusieurs widgets sparkline pour différentes métriques
- Stockage de données historiques (120 derniers échantillons, ~2 minutes)
- Tableau récapitulatif avec valeurs actuelles, min, max et moyennes
- Formatage automatique des métriques (taux, pourcentages, compteurs)

**Métriques Suivies** :
- Taux de téléchargement/téléversement
- Utilisation CPU
- Utilisation mémoire
- Connexions de pairs

**Implémentation** : [ccbt/interface/terminal_dashboard.py:HistoricalTrendsScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L1059)

**Navigation** : Appuyez sur `Échap` ou `q` pour revenir au tableau de bord principal

### Écran du Tableau de Bord des Alertes

**Accès** : Appuyez sur `a` depuis le tableau de bord principal

**Objectif** : Affichage amélioré des alertes avec filtrage et gestion.

**Fonctionnalités** :
- Tableau des règles d'alerte (nom, métrique, condition, sévérité, statut activé)
- Tableau des alertes actives (sévérité, règle, métrique, valeur, horodatage)
- Historique des alertes (50 dernières alertes avec statut de résolution)
- Statistiques des alertes (déclenchées, résolues, notifications envoyées)

**Implémentation** : [ccbt/interface/terminal_dashboard.py:AlertsDashboardScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L1201)

**Formatage de Sévérité** :
- **CRITIQUE** : Rouge gras
- **ERREUR** : Rouge
- **AVERTISSEMENT** : Jaune
- **INFO** : Atténué

**Navigation** : Appuyez sur `Échap` ou `q` pour revenir au tableau de bord principal

### Écran de l'Explorateur de Métriques

**Accès** : Appuyez sur `e` depuis le tableau de bord principal

**Objectif** : Explorer toutes les métriques disponibles avec filtrage et vues détaillées.

**Fonctionnalités** :
- Liste complète des métriques de MetricsCollector
- Filtrer/rechercher par nom ou description de métrique
- Panneau d'informations détaillées sur les métriques
- Type de métrique, description, agrégation, rétention
- Valeurs actuelles et agrégées
- Étiquettes et métadonnées

**Implémentation** : [ccbt/interface/terminal_dashboard.py:MetricsExplorerScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L1376)

**Utilisation** :
- Tapez dans le champ de filtre et appuyez sur `Entrée` pour filtrer les métriques
- Naviguez avec les touches fléchées pour sélectionner les métriques
- Consultez les informations détaillées dans le panneau de détails ci-dessous

**Navigation** : Appuyez sur `Échap` ou `q` pour revenir au tableau de bord principal

## Écrans de Configuration

Bitonic fournit des écrans de configuration pour gérer les paramètres globaux et par torrent.

### Écran de Configuration Globale

**Accès** : Appuyez sur `g` depuis le tableau de bord principal

**Objectif** : Configurer les paramètres globaux de l'application.

**Fonctionnalités** :
- Navigation de configuration basée sur les sections
- Champs de configuration modifiables avec validation
- Enregistrer en temps d'exécution ou dans un fichier
- Détection des modifications non enregistrées avec dialogue de confirmation

**Implémentation** : [ccbt/interface/terminal_dashboard.py:GlobalConfigMainScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L1793)

**Sections Disponibles** :
- Configuration réseau
- Paramètres I/O disque
- Découverte (DHT, PEX, trackers)
- Observabilité (journalisation, métriques, traçage)
- Paramètres de sécurité
- Et plus encore...

**Navigation** : Appuyez sur `Échap` ou `q` pour revenir au tableau de bord principal

### Écran de Configuration par Torrent

**Accès** : Appuyez sur `t` depuis le tableau de bord principal

**Objectif** : Configurer les paramètres pour les torrents individuels.

**Fonctionnalités** :
- Interface de sélection de torrent
- Configuration des limites de débit (téléchargement/téléversement)
- Gestion de la priorité de la file
- Statut de sélection des fichiers
- Opérations sur les torrents (annonce, scrape, pause, reprise, etc.)

**Implémentation** : [ccbt/interface/terminal_dashboard.py:PerTorrentConfigMainScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L2241)

**Opérations Disponibles** :
- Définir les limites de débit (KiB/s, 0 = illimité)
- Changer la priorité de la file
- Forcer l'annonce (touche `a`)
- Forcer le scrape (touche `s`)
- Actualiser PEX (touche `e`)
- Recalculer le hash du torrent (touche `h`)
- Mettre en pause/Reprendre le torrent (touches `p`/`r`)
- Supprimer le torrent (touche `Suppr`)

**Navigation** : Appuyez sur `Échap` ou `q` pour revenir au tableau de bord principal

## Raccourcis Clavier

Tous les raccourcis clavier sont définis dans [ccbt/interface/terminal_dashboard.py:on_key](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L505) et [ccbt/interface/terminal_dashboard.py:BINDINGS](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L337).

### Navigation
- `↑/↓` - Naviguer dans la liste des torrents (navigation DataTable)
- `Entrée` - Gérer la sélection du navigateur de fichiers. Voir [ccbt/interface/terminal_dashboard.py:714](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L714)

### Contrôle des Torrents
- `P` / `p` - Mettre en pause le torrent sélectionné. Voir [ccbt/interface/terminal_dashboard.py:534](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L534)
- `R` / `r` - Reprendre le torrent sélectionné. Voir [ccbt/interface/terminal_dashboard.py:541](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L541)
- `Suppr` - Supprimer le torrent sélectionné (avec confirmation). Voir [ccbt/interface/terminal_dashboard.py:510](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L510)
- `y` - Confirmer la suppression. Voir [ccbt/interface/terminal_dashboard.py:523](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L523)
- `n` - Annuler la suppression. Voir [ccbt/interface/terminal_dashboard.py:530](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L530)

### Actions Avancées
- `a` / `A` - Forcer l'annonce (lorsqu'un torrent est sélectionné). Voir [ccbt/interface/terminal_dashboard.py:3182](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3182)
- `s` / `S` - Forcer le scrape (lorsqu'un torrent est sélectionné). Voir [ccbt/interface/terminal_dashboard.py:3197](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3197)
- `e` / `E` - Actualiser PEX (lorsqu'un torrent est sélectionné). Voir [ccbt/interface/terminal_dashboard.py:3207](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3207)
- `h` / `H` - Recalculer le hash du torrent (lorsqu'un torrent est sélectionné). Voir [ccbt/interface/terminal_dashboard.py:3217](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3217)
- `x` / `X` - Exporter un instantané de session. Voir [ccbt/interface/terminal_dashboard.py:3227](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3227)

### Navigation des Écrans de Surveillance
- `s` - Ouvrir l'écran des Ressources Système. Voir [ccbt/interface/terminal_dashboard.py:action_system_resources](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3880)
- `m` - Ouvrir l'écran des Métriques de Performance. Voir [ccbt/interface/terminal_dashboard.py:action_performance_metrics](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3884)
- `n` - Ouvrir l'écran de Qualité du Réseau. Voir [ccbt/interface/terminal_dashboard.py:action_network_quality](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3888)
- `h` - Ouvrir l'écran des Tendances Historiques. Voir [ccbt/interface/terminal_dashboard.py:action_historical_trends](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3892)
- `a` - Ouvrir l'écran du Tableau de Bord des Alertes. Voir [ccbt/interface/terminal_dashboard.py:action_alerts_dashboard](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3896)
- `e` - Ouvrir l'écran de l'Explorateur de Métriques. Voir [ccbt/interface/terminal_dashboard.py:action_metrics_explorer](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3900)

### Écrans de Configuration
- `g` - Ouvrir l'écran de Configuration Globale. Voir [ccbt/interface/terminal_dashboard.py:action_global_config](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3870)
- `t` - Ouvrir l'écran de Configuration par Torrent. Voir [ccbt/interface/terminal_dashboard.py:action_torrent_config](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3875)

### Limitation de Débit
- `1` - Désactiver les limites de débit. Voir [ccbt/interface/terminal_dashboard.py:627](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L627)
- `2` - Définir les limites de débit à 1024 KiB/s. Voir [ccbt/interface/terminal_dashboard.py:635](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L635)

### Contrôle du Tableau de Bord
- `Q` / `q` - Quitter le tableau de bord. Voir [ccbt/interface/terminal_dashboard.py:507](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L507)
- `/` - Ouvrir le champ de filtre. Voir [ccbt/interface/terminal_dashboard.py:548](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L548)
- `:` - Ouvrir la palette de commandes. Voir [ccbt/interface/terminal_dashboard.py:561](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L561)
- `m` / `M` - Basculer l'intervalle de collecte des métriques. Voir [ccbt/interface/terminal_dashboard.py:645](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L645)
- `R` - Basculer l'intervalle de rafraîchissement du tableau de bord. Voir [ccbt/interface/terminal_dashboard.py:659](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L659)
- `t` / `T` - Basculer le thème clair/sombre. Voir [ccbt/interface/terminal_dashboard.py:673](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L673)
- `c` / `C` - Basculer le mode compact. Voir [ccbt/interface/terminal_dashboard.py:681](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L681)
- `k` / `K` - Reconnaître toutes les alertes actives. Voir [ccbt/interface/terminal_dashboard.py:723](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L723)

### Ajout de Torrents
- `i` / `I` - Ajout rapide de torrent. Voir [ccbt/interface/terminal_dashboard.py:702](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L702)
- `o` / `O` - Ajout avancé de torrent. Voir [ccbt/interface/terminal_dashboard.py:706](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L706)
- `b` / `B` - Parcourir pour un fichier torrent. Voir [ccbt/interface/terminal_dashboard.py:710](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L710)

## Configuration

Les paramètres du tableau de bord sont configurés dans [ccbt.toml:185-191](https://github.com/ccBittorrent/ccbt/blob/main/ccbt.toml#L185-L191) :

- `refresh_interval` : Intervalle de rafraîchissement de l'interface utilisateur en secondes (par défaut : 1.0)
- `default_view` : Vue par défaut du tableau de bord

Les règles d'alerte sont chargées depuis le chemin spécifié dans [ccbt.toml:170](https://github.com/ccBittorrent/ccbt/blob/main/ccbt.toml#L170) (`alerts_rules_path`). Voir [ccbt/interface/terminal_dashboard.py:363-381](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L363-L381) pour le chargement automatique.

## Palette de Commandes

Appuyez sur `:` pour ouvrir la palette de commandes. Commandes disponibles :
- `pause` - Mettre en pause le torrent sélectionné
- `resume` - Reprendre le torrent sélectionné
- `remove` - Supprimer le torrent sélectionné
- `announce` - Forcer l'annonce
- `scrape` - Forcer le scrape
- `pex` - Actualiser PEX
- `rehash` - Recalculer le hash du torrent
- `limit <down> <up>` - Définir les limites de débit (KiB/s)
- `backup <path>` - Sauvegarder un point de contrôle
- `restore <path>` - Restaurer un point de contrôle

Implémentation : [ccbt/interface/terminal_dashboard.py:_run_command](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L776)

## Filtrage

Appuyez sur `/` pour filtrer les torrents par nom ou statut. Implémentation : [ccbt/interface/terminal_dashboard.py:_apply_filter_and_update](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L762)

## Intégration avec la Surveillance

Bitonic s'intègre avec le système de surveillance de ccBitTorrent :
- Collecte de métriques via [ccbt/monitoring/metrics_collector.py](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/monitoring/metrics_collector.py)
- Gestion des alertes via [ccbt/monitoring/alert_manager.py](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/monitoring/alert_manager.py)
- Système de plugins via [ccbt/plugins/base.py](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/plugins/base.py)
- Intégration MetricsPlugin pour les métriques basées sur les événements. Voir [ccbt/interface/terminal_dashboard.py:_get_metrics_plugin](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L626)
- Suivi des métriques système. Voir [ccbt/interface/terminal_dashboard.py:3001-3019](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L3001-L3019)

### Sources de Métriques

Bitonic affiche les métriques de plusieurs sources :

1. **MetricsCollector** : Métriques au niveau système et de performance
   - Utilisation CPU, mémoire, disque
   - Statistiques I/O réseau
   - Connexions de pairs, vitesses, statistiques de pièces

2. **MetricsPlugin** : Métriques basées sur les événements
   - Vitesses de téléchargement de pièces
   - Vitesses moyennes des torrents
   - Agrégations basées sur les événements

3. **AsyncSessionManager** : Statistiques au niveau de la session
   - Taux globaux de téléchargement/téléversement
   - Statut par torrent
   - Informations sur les pairs

### Intégration du Gestionnaire de Plugins

Bitonic utilise le singleton du gestionnaire de plugins global pour accéder aux plugins :
- Accès via la fonction `get_plugin_manager()`. Voir [ccbt/plugins/base.py:get_plugin_manager](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/plugins/base.py#L403)
- Découverte de MetricsPlugin via plusieurs méthodes (PluginManager, bus d'événements, attributs de session)
- Gestion gracieuse lorsque les plugins ne sont pas disponibles

## Dépannage

### Le Tableau de Bord ne Démarre Pas
1. Vérifiez si Textual est installé : `uv pip install textual>=0.73.0`
2. Vérifiez que le terminal supporte Unicode et les couleurs
3. Vérifiez les messages d'erreur dans le terminal

L'implémentation gère la disponibilité de Textual : [ccbt/interface/terminal_dashboard.py:46-172](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L46-L172)

### Problèmes de Performance
1. Augmentez l'intervalle de rafraîchissement : `--refresh 2.0` ou appuyez sur `R` pour faire défiler les intervalles
2. Utilisez le mode compact : Appuyez sur `c` pour basculer
3. Désactivez les graphiques de vitesse si non nécessaires

### Données Manquantes
1. Assurez-vous que les torrents téléchargent activement
2. Vérifiez la connectivité réseau
3. Vérifiez que les connexions de pairs sont établies

## Architecture

Bitonic utilise :
- **Textual** : Framework d'interface utilisateur terminal. Voir [ccbt/interface/terminal_dashboard.py:47-60](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L47-L60)
- **Rich** : Texte enrichi et formatage élégant
- **AsyncSessionManager** : Gestion de session. Voir [ccbt/session/session.py:AsyncSessionManager](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/session/session.py#L605)
- **MetricsCollector** : Collecte de métriques (singleton via `get_metrics_collector()`)
- **AlertManager** : Gestion des alertes (singleton via `get_alert_manager()`)
- **PluginManager** : Gestion des plugins (singleton via `get_plugin_manager()`)

### Architecture des Écrans

Bitonic suit une structure d'écrans hiérarchique :

```

**Classes de Base** :
- **MonitoringScreen** : Classe de base pour tous les écrans de surveillance avec fonctionnalités communes (intervalles de rafraîchissement, navigation, gestion des erreurs). Voir [ccbt/interface/terminal_dashboard.py:MonitoringScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L558)
- **ConfigScreen** : Classe de base pour les écrans de configuration avec détection des modifications non enregistrées. Voir [ccbt/interface/terminal_dashboard.py:ConfigScreen](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L433)

**Widgets Réutilisables** :
- **ProgressBarWidget** : Barres de progression pour les pourcentages. Voir [ccbt/interface/terminal_dashboard.py:ProgressBarWidget](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L309)
- **MetricsTableWidget** : Affichage des métriques en format tableau. Voir [ccbt/interface/terminal_dashboard.py:MetricsTableWidget](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L335)
- **SparklineGroup** : Plusieurs sparklines avec étiquettes. Voir [ccbt/interface/terminal_dashboard.py:SparklineGroup](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L379)

**Dialogues de Confirmation** :
- **ConfirmationDialog** : Dialogue modal pour les invites de confirmation (par exemple, modifications non enregistrées). Voir [ccbt/interface/terminal_dashboard.py:ConfirmationDialog](https://github.com/ccBittorrent/ccbt/blob/main/ccbt/interface/terminal_dashboard.py#L471)

Pour plus d'informations, voir :
- [Référence API](API.md) - Documentation de l'API Python incluant les fonctionnalités de surveillance
- [btbt CLI Reference](btbt-cli.md) - Command-line interface