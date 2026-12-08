# ScalpingBot — XAUUSD sur MetaTrader 5

Bot de scalping sur l'or, connecté à MetaTrader 5 via l'API Python
officielle (Windows uniquement).

**Lis d'abord [RAPPORT.md](../RAPPORT.md)** — 14 backtests sur 19 mois de
données XAUUSD réelles, et ce qu'ils disent de la stratégie.

---

## Installation

Une seule dépendance, `MetaTrader5` — tout le reste vient de la
bibliothèque standard. Python 3.11 ou plus, Windows uniquement.

```
pip install -r requirements.txt
```

Si tu travailles dans un environnement virtuel, réinstalle le paquet
dedans : un `venv` ne voit pas les paquets du Python système.

Ouvrir MetaTrader 5 et s'y connecter à un compte **démo**. Le connecteur
Python ne sait pas ouvrir une session à la place de l'utilisateur.

---

## Les commandes

```
python check_banc.py
```

Vérifie que tout est en place avant de lancer le banc : terminal joignable,
compte démo, AutoTrading activé, cotation disponible. Ne passe aucun ordre.

```
python diag_xauusd.py
```

Mesure les conditions réelles de ton courtier : spread en direct, coût
d'un aller-retour, distance minimale SL/TP, seuil de rentabilité. Ne passe
aucun ordre.

```
python xau_banc.py --duree 3600 --cadence 120
```

Banc d'essai à entrées aléatoires. Mesure la ligne de base du coût
d'exécution — glissement compris, ce qu'aucun backtest ne donne. Sans
argument, tourne jusqu'à Ctrl+C, qui ferme les positions avant de rendre
la main.

```
python xau_comparatif.py --duree 14400
```

Compare trois géométries de sortie **en parallèle sur le même marché** :

| Bras | TP / SL | Réussite attendue |
|---|---|---|
| `asym5` | 0,46 / 2,32 | 75 % |
| `neutre` | 2,32 / 2,32 | 45 % |
| `asym2` | 2,32 / 4,64 | 63 % |

Chaque bras a son propre numéro magique et rouvre dès qu'il est à plat.
`--copies 3` lance trois exemplaires de chacun pour accumuler les trades
trois fois plus vite ; ils sont regroupés à l'analyse. Le chiffre décisif
est le résultat **par heure**, pas par trade. `--analyse` relit le journal
sans rien trader.

```
python xau_achat_seul.py --tp 0.30 --garder
```

**Mode semaine.** Lancer le lundi, le bot tourne en continu et **solde tout
de lui-même le vendredi à 22h45**, avant la fermeture du marché. Il n'y a
rien à couper à la main.

`--garder` empêche de solder si tu l'interromps en semaine : les positions
restent ouvertes et sont reprises au lancement suivant. Sans effet le
vendredi soir, où tout est soldé quoi qu'il arrive — le week-end est le
seul moment où le carnet ne peut pas être défendu.

MetaTrader démarre tout seul : le chemin du terminal Pepperstone est dans
`xau_config.CHEMIN_MT5`. Il faut simplement que le mot de passe du compte
soit enregistré dans MT5, sinon le terminal s'ouvre sur l'écran de
connexion et le bot attend.

Achat seul, take profit court, **aucun stop loss par position**. Le relevé
des trades est mécaniquement flatteur — sans stop, une position ne se ferme
que lorsqu'elle gagne — donc le script mesure en priorité l'equity, la pire
perte flottante et le niveau de marge. Tout est soldé en fin de séance,
pertes comprises.

Deux garde-fous remplacent le stop par position :

- `--ecart 0.50` — ne racheter que **sous la plus basse position ouverte**,
  moins cet écart. Le carnet devient une échelle descendante au lieu d'un
  paquet de positions coincées au même niveau.
- `--pause-panier` / `--stop-panier` — le risque vit dans le **flottant
  agrégé**, pas dans une ligne. Au premier seuil le bot cesse d'ouvrir, au
  second il solde tout.

Pour passer des simulations aux exécutions réelles sur le compte démo :
`DRY_RUN = False` dans `xau_config.py`, **et activer le bouton AutoTrading
dans MT5** — sans lui, tout ordre est rejeté (code 10027).

---

## Faire tourner la semaine sans intervention

```
powershell -ExecutionPolicy Bypass -File installer_tache.ps1
```

Installe une tâche Windows qui démarre le bot **chaque lundi à 00h05**.
Une seule tâche suffit : le bot se solde et s'arrête de lui-même le
vendredi soir. Rien à couper.

Trois conditions pour que ça tienne sans toi :

1. **La session Windows doit rester ouverte** — MetaTrader a besoin d'un
   bureau, il ne tourne pas dans une session détachée.
2. **La mise en veille doit être désactivée**, sinon le bot est coupé en
   pleine semaine avec le carnet ouvert et sans surveillance.
3. **Le mot de passe du compte doit être enregistré dans MetaTrader**,
   sinon le terminal s'ouvre sur l'écran de connexion et le bot attend.

Le chemin du terminal est détecté automatiquement (Pepperstone d'abord),
donc le même dépôt tourne sur une autre machine sans retouche. Pour le
forcer : `CHEMIN_MT5_IMPOSE` dans `xau_config.py`.

**Si le projet est dans OneDrive**, sors les journaux de la synchronisation —
ils s'écrivent toutes les cinq secondes :

```
setx SCALPINGBOT_LOGS C:\ScalpingBot-logs
```

---

## Les fichiers

| Fichier | Rôle |
|---|---|
| `RAPPORT.md` | Compte rendu des backtests — à lire en premier |
| `PROJET.md` | Décisions, mesures, calculs, pièges de l'API MT5 |
| `xau_config.py` | Tous les réglages, avec le raisonnement en commentaire |
| `xau_broker.py` | Connecteur MT5, ordres, taille de lot, journal CSV |
| `xau_banc.py` | Banc d'essai et boucle principale |
| `diag_xauusd.py` | Mesure de faisabilité, ne passe aucun ordre |
| `check_banc.py` | Contrôle des prérequis avant de lancer le banc |
| `xau_comparatif.py` | Comparatif A/B de deux réglages de TP, en parallèle |
| `xau_achat_seul.py` | Achat seul, TP court, sans stop — mesure l'equity, pas le réalisé |
| `lancer_bot.bat` | Lanceur appelé par la tâche planifiée |
| `installer_tache.ps1` | Installe la tâche du lundi |
| `backtests/` | Sources Pine des stratégies testées |
| `logs/xau_trades.csv` | Journal des trades, coût théorique et glissement |

---

## Deux verrous volontaires

`DRY_RUN = True` — aucun ordre n'est passé tant que ce n'est pas changé.

`AUTORISER_COMPTE_REEL = False` — le bot refuse de démarrer si le terminal
est connecté à un compte réel, quel que soit le reste de la configuration.
