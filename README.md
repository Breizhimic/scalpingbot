# ScalpingBot

Bot de scalping sur l'or (XAUUSD) connecté à MetaTrader 5, et surtout l'étude
qui a permis de juger la stratégie avant d'y mettre de l'argent : 14 backtests
sur 19 mois de données réelles, puis 11 heures d'exécution sur un compte démo.

![Rendement net des stratégies testées](docs/apercu.png)

## Ce que disent les mesures

| Question | Réponse |
|---|---|
| TP/SL très serrés (0,01 %) | le pire réglage possible, confirmé par 3 backtests |
| Signal d'entrée | aucun des 5 signaux testés ne bat l'achat simple |
| Cadence élevée | multiplie le coût : le bras le plus rapide perd 7 fois plus par heure |

```
Meilleure stratégie trouvée      : +10,7 %   (repli maximal -18,4 %)
Acheter de l'or et ne rien faire : +68,4 %   (repli maximal -26,8 %)
```

Sur un actif où l'espérance par trade est inférieure au spread, augmenter le
nombre de trades augmente la perte. Le compte rendu détaille aussi trois
défauts de méthode trouvés et corrigés en route.

## Garde-fous

- `DRY_RUN = True` par défaut : aucun ordre n'est passé.
- `AUTORISER_COMPTE_REEL = False` : le bot refuse de démarrer si le terminal
  est connecté à un compte réel.
- `check_banc.py` vérifie l'environnement sans passer d'ordre.

## Stack

Python, API MetaTrader 5, backtests en Pine Script.

## Utilisation

Windows, MetaTrader 5 ouvert et connecté à un compte démo.

```powershell
pip install -r requirements.txt
python check_banc.py      # vérifications, aucun ordre
python diag_xauusd.py     # spread et coûts réels du courtier
```

## Documentation

- [RAPPORT.md](RAPPORT.md) : compte rendu complet des backtests et de la mesure en conditions réelles
- [PROJET.md](PROJET.md) : décisions, calculs et réglages
- [docs/GUIDE.md](docs/GUIDE.md) : commandes et fonctionnement sans surveillance
